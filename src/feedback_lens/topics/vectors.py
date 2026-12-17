"""可选 E5。模型只读本地文件，词法路径不依赖任何数值包。"""

from functools import lru_cache

from feedback_lens.storage.db import ROOT

MODEL_DIR = ROOT / "work/e5"


@lru_cache(maxsize=1)
def encoder():
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError:
        raise ValueError("请先运行 scripts/embeddings.ps1 或选择 TF-IDF。") from None
    if (
        not (MODEL_DIR / "model_quantized.onnx").is_file()
        or not (MODEL_DIR / "tokenizer.json").is_file()
    ):
        raise ValueError("缺少 E5 模型，请运行 scripts/embeddings.ps1。")
    tokenizer = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=256)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    model = ort.InferenceSession(
        str(MODEL_DIR / "model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
    )
    return tokenizer, model


@lru_cache(maxsize=2048)
def vector(text, prefix="query"):
    tokenizer, model = encoder()
    import numpy as np

    # 单条推理不补齐，所有位置都有效。对每个 token 的 384 维输出求均值。
    tokens = tokenizer.encode(f"{prefix}: {text}")
    ids = np.array([tokens.ids], dtype=np.int64)
    feed = {
        "input_ids": ids,
        "attention_mask": np.ones_like(ids),
        "token_type_ids": np.zeros_like(ids),
    }
    hidden = model.run(["last_hidden_state"], feed)[0]
    mean = hidden[0].mean(axis=0)
    return mean / max(float(np.linalg.norm(mean)), 1e-12)
