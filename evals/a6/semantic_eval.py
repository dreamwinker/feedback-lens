"""生成器和真值不调用被测规则，先封存预测再评分。"""

import hashlib
import json
import random
import statistics
import sys
import time
from pathlib import Path

from feedback_lens import language
from feedback_lens.language import decision

topics = ["播放", "课程", "下载", "登录", "付费", "通知", "界面", "稳定性"]
objects = [
    "视频|倍速播放|音频|直播画面",
    "课程|老师|单词|课后题目",
    "离线课|下载|缓存|下载管理",
    "验证码|登录|账号|注册",
    "会员|订阅|退款|付款",
    "通知|提醒|推送|打卡提醒",
    "页面|字体|按钮|夜间模式",
    "启动|启动过程|启动页|启动动画",
]
families = [
    ("昨天试听时", "无法使用", "投诉"),
    ("出差的时候", "很好用", "表扬"),
    ("用了两天", "希望改进", "建议"),
    ("在平板上", "没有反应", "投诉"),
    ("晚上自习时", "很流畅", "表扬"),
    ("换了网络之后", "报错 E42", "投诉"),
    ("体验版里", "能否调整", "建议"),
    ("在公交上", "太慢", "投诉"),
    ("升级以后", "好像有点问题", "不确定"),
    ("刚才测试", "出错", "投诉"),
    ("准备考试时", "很满意", "表扬"),
    ("重启后", "恢复正常了", "表扬"),
    ("午休打开时", "用不了", "投诉"),
    ("在家学习时", "很清晰", "表扬"),
    ("之前试过，现在", "不能用", "投诉"),
    ("我的手机上", "可真好用啊呵呵", "不确定"),
    ("这学期", "太难用", "投诉"),
    ("每天早读时", "不太确定", "不确定"),
    ("切换账号后", "无响应", "投诉"),
    ("这周末", "挺不错", "表扬"),
    ("睡前复习时", "建议改善", "建议"),
    ("重新安装后", "一直失败", "投诉"),
    ("我觉得", "还算方便", "表扬"),
    ("今天早上", "没反应", "投诉"),
    ("课间休息时", "总是出错", "投诉"),
    ("打开新版后", "真不错", "表扬"),
    ("问一下", "能否优化", "建议"),
    ("断网重连后", "突然打不开", "投诉"),
    ("试了几次", "实在好用", "表扬"),
    ("临考前", "异常缓慢", "投诉"),
]


def corpus(split):
    for f in {"dev": range(18), "cal": range(18, 24), "test": range(24, 30)}[split]:
        rng = random.Random(4100 + f)
        prefix, suffix, intent = families[f]
        seen = set()
        while len(seen) < 100:
            k, j = rng.sample(range(8), 2)
            noun = lambda i, rng=rng: rng.choice(objects[i].split("|"))
            a = prefix + noun(k) + suffix
            extra = ["但", "而且", "不过", "可是"][f % 4]
            other = [
                ("一直卡住", "投诉"),
                ("很稳定", "表扬"),
                ("希望更好", "建议"),
                ("很方便", "表扬"),
                ("一直失败", "投诉"),
                ("真清晰", "表扬"),
            ][f // 5]
            b = noun(j) + other[0]
            text = a + "，" + extra + b + "。"
            if text in seen:
                continue
            seen.add(text)
            yield {
                "family": f,
                "text": text,
                "labels": [[topics[k], intent, a], [topics[j], other[1], b]],
            }


def save(p, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1))


def predict(rows, method):
    for r in rows:
        t = time.perf_counter()
        try:
            out = method(r["text"])
        except (ValueError, OSError, KeyError, IndexError, RuntimeError) as e:
            out = {"error": type(e).__name__}
        yield {"out": out, "ms": round((time.perf_counter() - t) * 1000, 3)}


def score(rows, preds):
    metrics = {}
    for what in ["投诉", "表扬", "建议", "主题", "支持", "定位"]:
        tp = fp = fn = valid = 0
        for r, p in zip(rows, preds, strict=True):
            ops = p["out"].get("opinions", [])
            gold = r["labels"]
            if what == "定位":
                tp += sum(r["text"][o["start"] : o["end"]] == o["quote"] for o in ops)
                fp += sum(r["text"][o["start"] : o["end"]] != o["quote"] for o in ops)
                valid += bool(ops)
                continue
            if what in ["主题", "支持"]:
                g = {t if what == "主题" else (t, i, s) for t, i, s in gold}
                found = set()
                for o in ops:
                    if what == "主题":
                        found.add(o["topic"])
                    else:
                        # 支持要求完整包含真值分句，并且不能拿另一主题的整句代替
                        matches = [s for t, i, s in gold if s in o["quote"]]
                        found.add(
                            (o["topic"], o["intent"], matches[0] if len(matches) == 1 else "")
                        )
                valid += bool(ops)
            else:
                g = {t for t, i, s in gold if i == what}
                found = {t for t in topics if ops and decision(p["out"], t, what)}
                valid += bool(ops) and decision(p["out"], intent=what) is not None
            tp += len(g & found)
            fp += len(found - g)
            fn += len(g - found)
        metrics[what] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": round(tp / (tp + fp), 4) if tp + fp else None,
            "recall": round(tp / (tp + fn), 4) if tp + fn and what != "定位" else None,
            "coverage": round(valid / len(rows), 4),
            "undecided": len(rows) - valid,
        }
    return {
        "n": len(rows),
        "failures": sum("error" in p["out"] for p in preds),
        "timeouts": sum(p["out"].get("error") == "TimeoutError" for p in preds),
        "median_ms": statistics.median(p["ms"] for p in preds),
        "metrics": metrics,
    }


def freeze():
    return {
        "model": "rules",
        "code": hashlib.sha256(Path(language.__file__).read_bytes()).hexdigest(),
        "generator": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "prompt": language.PROMPT,
        "split": [18, 6, 6],
        "minimum": {k: [0.9, 0.85, 0.85] for k in ["投诉", "表扬", "建议", "主题", "支持"]},
        "location": 1,
        "policy": "失败不删除，漏判记 FN，不自动发布",
    }


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(exist_ok=True, parents=True)
    mode = sys.argv[2]
    if mode == "freeze":
        assert not (folder / "freeze.json").exists()
        save(folder / "freeze.json", freeze())
        sys.exit()
    if mode == "test":
        assert json.loads((folder / "freeze.json").read_text()) == freeze()
    rows = list(corpus("dev" if mode.startswith("sample") else mode))
    if mode.startswith("sample"):
        rows = rows[::100] + [
            {"text": t, "labels": [[topic, i, t]]}
            for t, topic, i in [
                ("之前播放会卡，现在不卡了", "播放", "表扬"),
                ("别人说登录很慢", "登录", "不确定"),
                ("下载可真好用啊呵呵", "下载", "不确定"),
                ("我用过这个页面，它打不开", "界面", "投诉"),
                ("订阅并没有失败", "付费", "表扬"),
                ("提醒及时", "通知", "表扬"),
            ]
        ]
    path = folder / mode
    path.mkdir()
    preds = list(predict(rows, language.local if mode == "sample-qwen" else language.rules))
    save(path / "pred.json", preds)
    save(path / "gold.json", rows)
    data = score(rows, preds)
    save(path / "scores.json", data)
    print(mode, data["failures"], data["metrics"]["投诉"])
