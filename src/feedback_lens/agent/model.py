"""只向回环地址发送脱敏问题。响应必须匹配受限工具及平台参数。"""

import json
import os
import re
from urllib.request import ProxyHandler, Request, build_opener

from .plan import OfflinePlanner, Proposal

INSTRUCTIONS = """你是一名中文意图分类器。正在进行版本差评分析，需要选择最符合当前问题的一个操作。只输出 JSON。
优先判断用户是不是在追问原因，例如“是不是更新造成的？”必须选 cause。
追问“集中在哪里”“集中在哪些方面”“哪些影响最大”都是请求拆解差评，选 explain。
action 可用值：
compare 表示比较版本、确认范围或切换平台、日期。
evidence 表示查看原话、原文、评论样例。
explain 表示拆解主问题的贡献、集中在哪。
cause 表示询问原因、是否是改版造成的。
clarify 表示无关问题。
platform 只提取本句话明确指定的平台，未提到平台用 keep，全部平台用 all。
示例：
新版评价变差了吗 → {"action":"compare","platform":"keep"}
确认按所选的两个版本查 → {"action":"compare","platform":"keep"}
改看安卓 → {"action":"compare","platform":"Android"}
找出新版登录的用户原话 → {"action":"evidence","platform":"keep"}
主要有哪些问题 → {"action":"explain","platform":"keep"}
是升级导致的吗 → {"action":"cause","platform":"keep"}"""


class LocalPlanner:
    name = "qwen2.5-0.5b-instruct-q5_k_m"

    def __init__(self, observe=None):
        self.observe = observe

    def propose(self, question):
        schema = Proposal.model_json_schema()
        schema["required"] = ["action", "platform"]
        # 当前话语没有平台词时，模型只允许继承。真正的范围仍由服务端核验。
        if not re.search("平台|安卓|苹果|Android|iOS|恢复全量", question, re.IGNORECASE):
            schema["properties"]["platform"]["enum"] = ["keep"]
        body = {
            "model": self.name,
            "temperature": 0,
            "max_tokens": 64,
            "seed": 20261216,
            "messages": [
                {"role": "system", "content": INSTRUCTIONS},
                {"role": "user", "content": "差评集中在什么地方？"},
                {"role": "assistant", "content": '{"action":"explain","platform":"keep"}'},
                {"role": "user", "content": "这就是新功能造成的么？"},
                {"role": "assistant", "content": '{"action":"cause","platform":"keep"}'},
                {"role": "user", "content": "换到 iOS"},
                {"role": "assistant", "content": '{"action":"compare","platform":"iOS"}'},
                {"role": "user", "content": question},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "proposal", "strict": True, "schema": schema},
            },
        }
        request = Request(
            "http://127.0.0.1:18765/v1/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        if self.observe:
            self.observe({"allowed": schema["properties"]["platform"].get("enum"), "sent": True})
        try:
            with build_opener(ProxyHandler({})).open(request, timeout=35) as response:
                data = json.load(response)
            if self.observe:
                self.observe({"usage": data.get("usage"), "raw": data.get("choices")})
            return Proposal.model_validate_json(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError("本地模型响应格式无效") from exc


def configured_planner():
    return LocalPlanner() if os.getenv("LENS_MODEL") == "local" else OfflinePlanner()
