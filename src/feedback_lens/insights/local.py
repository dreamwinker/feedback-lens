"""Constrained generation on the same loopback-only Qwen instance as A7."""

import json

from feedback_lens.agent.hybrid import Qwen


class GenerationLimit(ValueError):
    """The server returned a partial document. Never parse or reuse it."""


def generate(system: str, user: str, schema: dict, max_tokens: int) -> dict:
    if not 0 < max_tokens <= 1536:
        raise ValueError("生成长度超出本地限制")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    try:
        response = Qwen()._structured_request(messages, schema, 180, max_tokens=max_tokens)
        if response["finish_reason"] == "length":
            raise GenerationLimit("本机 Qwen 输出超长，已丢弃不完整结果。")
        if response["finish_reason"] != "stop":
            raise ValueError("本地模型输出不完整")
        result = json.loads(response["raw"])
        if not isinstance(result, dict):
            raise TypeError("模型输出格式不符")
        return result
    except GenerationLimit:
        raise
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        raise ValueError("本机 Qwen 未就绪或返回无效，请检查 18766 服务及上下文长度。") from exc
