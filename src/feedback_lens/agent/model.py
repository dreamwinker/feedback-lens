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

    def propose_tools(self, question, scope, timeout):
        from .structured_plan import ToolProposal

        instructions = (
            "为中文评论分析提议JSON计划，输出用户所需全部operations及明确的筛选。"
            "ratings是评分统计，compare比较版本，rank按低分主问题排名，opinions统计正文表扬或投诉，"
            "quotes查看原文，quality是暂排疑似对照，cause是归因证据。"
            "metrics只列明问的指标：均分mean、分布distribution、占比share、数量count，无则[]。"
            "星级好评是high，差评是low，五星five，无评分missing。"
            "新版new，旧版old，两版pair。未改条件用same。"
            "排序count数量，increase增加条数，rise上升贡献，fall下降贡献，impact绝对贡献。"
            "整体版本评价需要compare、rank、quotes，优先impact。"
            "明确评分筛选时加ratings，正文意见用opinions。含无法支持的条件时只选clarify，不要漏掉条件。不要自己计算数字或执行操作。"
        )
        examples = [
            (
                "旧版一星占多少",
                {"operations": ["ratings"], "version": "old", "stars": "one", "metrics": ["share"]},
            ),
            (
                "比较两版均分，并给原文",
                {
                    "operations": ["compare", "ratings", "quotes"],
                    "version": "pair",
                    "metrics": ["mean"],
                },
            ),
            (
                "界面有没有正文表扬",
                {"operations": ["opinions"], "opinion": "表扬", "topic": "界面"},
            ),
            ("把低分按收藏数排一下", {"operations": ["clarify"]}),
        ]
        schema = ToolProposal.model_json_schema()
        schema["required"] = list(schema["properties"])
        messages = [
            {
                "role": "system",
                "content": instructions
                + "必填全部字段。没有明确表达的order、opinion、topic用null，其他筛选用same。",
            }
        ]
        for text, example in examples:
            defaults = ToolProposal.model_validate(example).model_dump()
            messages.extend(
                [
                    {"role": "user", "content": json.dumps({"question": text}, ensure_ascii=False)},
                    {"role": "assistant", "content": json.dumps(defaults, ensure_ascii=False)},
                ]
            )
        messages.append(
            {
                "role": "user",
                "content": json.dumps({"question": question, "scope": scope}, ensure_ascii=False),
            }
        )
        return self._structured_request(messages, schema, timeout)

    def propose_output(self, question, timeout):
        from .structured_plan import OutputChoice

        messages = [
            {
                "role": "system",
                "content": "判断用户要求的输出类型。平均打几分选均分，各分数的人数选分布，摘录评论选原文。要求两项就组合。无法支持的条件或排序选澄清。",
            },
            {"role": "user", "content": "低星中每档多少人？"},
            {"role": "assistant", "content": '{"output":"分布"}'},
            {"role": "user", "content": "我想读几条实际留言"},
            {"role": "assistant", "content": '{"output":"原文"}'},
            {"role": "user", "content": "总分除以打分人数"},
            {"role": "assistant", "content": '{"output":"均分"}'},
            {"role": "user", "content": "先列各分数的人数再摘录评论"},
            {"role": "assistant", "content": '{"output":"分布和原文"}'},
            {"role": "user", "content": "按转发量排"},
            {"role": "assistant", "content": '{"output":"澄清"}'},
            {"role": "user", "content": question},
        ]
        return self._structured_request(messages, OutputChoice.model_json_schema(), timeout)

    def _structured_request(self, messages, schema, timeout):
        body = {
            "model": self.name,
            "temperature": 0,
            "seed": 20261216,
            "max_tokens": 220,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "tool_proposal",
                    "strict": True,
                    "schema": schema,
                },
            },
        }
        request = Request(
            "http://127.0.0.1:18765/v1/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        with build_opener(ProxyHandler({})).open(request, timeout=timeout) as response:
            data = json.load(response)
        return {
            "raw": data["choices"][0]["message"]["content"],
            "finish_reason": data["choices"][0].get("finish_reason"),
            "usage": data.get("usage"),
        }


def configured_planner():
    if arm := os.getenv("LENS_P22"):
        from .semantic import Planner

        return Planner(arm)
    mode = os.getenv("LENS_MODEL", "hybrid")
    if mode in {"hybrid", "qwen4b"}:
        from .hybrid import Hybrid, Qwen

        return Hybrid(Qwen() if mode == "qwen4b" else None)
    return LocalPlanner() if mode == "local" else OfflinePlanner()
