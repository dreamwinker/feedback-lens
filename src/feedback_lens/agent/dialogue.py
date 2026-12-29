"""A7.3 binds ellipses to verified structured state, never to previous prose."""

import re

from feedback_lens.analytics.ratings import AnalysisScope, base
from feedback_lens.records import load

from .dialogue_details import describe, quality_context
from .focus_edit import check_examples
from .plan import Clarify
from .ratings import from_pair
from .scope_frame import RESTART, target_stars
from .structured_plan import BoundPlan, interpret

PLATFORM = {
    "安卓": "Android",
    "android": "Android",
    "苹果": "iOS",
    "ios": "iOS",
    "全平台": "",
    "全部平台": "",
}
VERSION = {"旧版": "old", "新版": "new", "旧版本": "old", "新版本": "new", "两版": "pair"}
SEMANTIC = {"release": None, "intent": "", "topic": "", "flag": "", "view": "merged"}


SUBJECT_PROMPT = "上一轮有多个指标范围，请明确星级和指标。"


REFERENCES = {
    "existence": re.compile(
        r"(?:它|这个问题|这类问题)?(?:是|是不是|是否)?(?:新版|新版本|更新后)才(?:出现|有)(?:的)?(?:吗)?"
    ),
    "cause": re.compile(
        r"(?:它|这个问题|这类问题|该问题)(?:是|是不是|是否)?(?:版本)?更新(?:造成|导致|引起)(?:的)?(?:吗)?"
    ),
    "risk": re.compile(
        r"(?:这些|这批|是|有)?(?:水军|刷屏|刷评)(?:刷屏|刷评)?(?:的)?(?:概率|可能性)?(?:大|高)?(?:吗|呢)?"
    ),
    "members": re.compile(
        r"(?:他们|这些人|这些评论|它们)(?:都|在|主要|到底)*(?:吐槽|投诉|抱怨)(?:了)?(?:什么|哪些问题)"
    ),
    "exclude": re.compile(
        r"(?:暂排|排除|剔除)(?:这些|所选|全部)(?:疑似)?(?:评论)?后(?:还成立吗|呢|如何|怎么样)?"
    ),
}


class Dialogue:
    def __init__(self, old, turn, q):
        self.turn = turn
        self.q = q
        self.old = old
        self.replay = None
        self.clear_only = False
        self.unbound = {}
        self.selected_version = None
        self.mode = "analysis"
        self.missing = None
        self.resolution = {}
        given = turn.analysis or (from_pair(turn.confirmed) if turn.confirmed else None)
        original = old["base"] or {}
        self.base = given.model_dump(mode="json") if given else dict(original)
        if (
            given
            and original
            and given.snapshot_id == original["snapshot_id"]
            and not given.label_version
        ):
            self.base["label_version"] = original["label_version"]
        self.changed = {k for k in self.base if original.get(k) != self.base[k]}
        reset = bool(original and "snapshot_id" in self.changed)
        self.parent = None if reset else old["active_id"]
        self.previous = None if reset else old["focus"]
        self.waiting = None if reset else old["pending"]
        # Carry only the unresolved filters across turns, never a result or a run ID.
        self.subject = (
            self.waiting
            if self.waiting and self.waiting.get("missing") == "subject"
            else self.subject_from_focus(self.previous)
        )
        self.valid_base = None if reset else old["base"]
        self.risk_source = None
        self.run = turn.quality_run or (original.get("quality_run") if not reset else None)
        if original and self.run != original.get("quality_run"):
            self.changed.add("quality_run")
            self.resolution["changed"] = sorted(self.changed)
        self.selection = list(turn.quality_groups)
        self.preview = None
        self.resolution.update(
            source="confirmed" if given else "inherited",
            changed=sorted(self.changed) if original else [],
            reset=reset,
        )

    def pending(self, message):
        if self.missing == "subject" or self.subject is not None:
            origin = self.subject or self.previous or {}
            return {
                "missing": "subject",
                "message": message,
                "metric_scopes": origin.get("metric_scopes", {}),
                "version": getattr(self, "subject_version", origin.get("version", "same")),
                "platform": getattr(self, "platform", origin.get("platform", "")),
            }
        if self.missing:
            return {
                "missing": self.missing,
                "message": message,
                "question": self.q,
                "version": self.version,
                "platform": self.platform if hasattr(self, "platform") else None,
                "selection_context": self.previous if self.missing == "selection" else None,
            }
        if self.waiting and self.mode == "blocked":
            return self.waiting
        return {"missing": "new_query", "message": message}

    @staticmethod
    def candidates(previous):
        # Compare semantic filters, not coincidentally equal counts or example IDs.
        scopes = previous.get("metric_scopes") or previous["intent"]["metric_stars"]
        return {tuple(stars) for stars in scopes.values()}

    @classmethod
    def subject_from_focus(cls, focus):
        if not focus or len(cls.candidates(focus)) <= 1:
            return None
        return {
            "missing": "subject",
            "message": SUBJECT_PROMPT,
            "metric_scopes": focus.get("metric_scopes") or focus["intent"]["metric_stars"],
            "version": focus["version"],
            "platform": focus["platform"],
        }

    def require_subject(self, q, scope, follow):
        """Apply one gate to both a fresh multi-metric focus and a pending choice."""
        origin = self.subject
        if not self.changed.intersection({"versions", "mode"}):
            self.version = origin.get("version", "same")
        if "platform" not in self.changed:
            self.platform = origin.get("platform", scope.platform)
        plan, _, reason = interpret(q, unbound=self.unbound)
        # Version and platform change the comparison window, not the population.
        # Count, share and examples alone do not select a population either.
        if plan and (
            plan.topic
            or plan.opinion
            or plan.stars != "same"
            or plan.order
            or plan.metrics == ["mean"]
            or ("stars" in self.changed and scope.stars)
        ):
            # An explicitly selected mean retains a narrower contributing set.
            stars = origin.get("metric_scopes", {}).get("mean")
            if (
                plan.metrics == ["mean"]
                and plan.stars == "same"
                and not scope.stars
                and stars
                and set(stars) != set(range(1, 6))
            ):
                scope = scope.model_copy(update={"stars": stars})
            self.resolution["subject_resolved"] = True
            self.subject = None
            return scope.model_copy(update={"platform": self.platform})

        self.subject_version = self.version
        if follow:
            value = follow[1].lower()
            if value in PLATFORM:
                self.platform = PLATFORM[value]
            else:
                self.subject_version = VERSION[value]
        elif plan:
            if plan.version != "same":
                self.subject_version = plan.version
            if plan.platform != "same":
                self.platform = "" if plan.platform == "all" else plan.platform
        self.missing = "subject"
        raise Clarify(
            SUBJECT_PROMPT if self.subject.get("metric_scopes") else reason or "请明确查询对象。"
        )

    def resolve_output(self, q, prev, scope):
        # A new subject overrides the old one. A mere output type does not.
        plan, _, reason = interpret(q, unbound=self.unbound)
        choices = self.candidates(prev)
        if not plan:
            if prev["topic"]:
                self.missing = "subject"
                raise Clarify(reason or "请明确查询对象及输出方式，不能扩大上轮范围。")
            return q, scope
        if (
            prev["topic"]
            and plan.stars == "low"
            and not plan.topic
            and not plan.opinion
            and set(plan.operations) <= {"ratings", "quotes"}
            and not self.resolution.get("all_low")
        ):
            self.resolution["inherited_issue"] = prev["topic"]
            return prev["topic"] + q, scope
        if (
            plan.topic
            or plan.opinion
            or plan.stars != "same"
            or not set(plan.operations) <= {"ratings", "quotes"}
        ):
            return q, scope
        if prev["intent"]["opinion"]:
            if (
                set(plan.metrics) - {"count", "share"}
                or plan.platform != "same"
                or plan.version != "same"
            ):
                raise Clarify("请明确要重查的正文意见和范围。")
            self.replay = BoundPlan.model_validate(prev["intent"])
            self.mode = "members"
            return q, scope
        if prev["topic"]:
            if set(plan.metrics) - {"count", "share"}:
                raise Clarify("主问题只支持低分数量、占比和原文，请明确新范围。")
            self.resolution["inherited_issue"] = prev["topic"]
            return prev["topic"] + "差评" + q, scope
        if "rank" in prev["intent"]["operations"]:
            raise Clarify("请明确要查看哪个主题。")
        if choices and not set(plan.metrics) - {"count", "share"}:
            stars = list(next(iter(choices)))
            if not stars:
                raise Clarify("上一轮没有可用的计分星级，请明确星级。")
            if set(stars) == set(range(6)):
                stars = []
            self.resolution["inherited_stars"] = stars
            scope = scope.model_copy(update={"stars": stars})
        return q, scope

    def resolve(self, c):
        q = re.sub(r"[\s。？?！!]+$", "", self.q).strip()
        self.version = self.selected_version or "same"
        projected = self.resolution.get("frame", {}).get("action")
        restart = bool(projected or RESTART.match(q))
        if restart:
            self.previous = None
            self.waiting = None
            self.subject = None
            if not projected:
                q = RESTART.sub("查", q, count=1)
            q = re.sub(r"(?:全部|所有|全体)(?=评论|评价|反馈)", "", q)
            self.resolution["restart"] = True
        resume = q in {
            "继续",
            "按当前筛选",
            "按当前筛选查询",
            "确认",
            "确认范围",
            "重试",
            "按当前发布继续",
        }
        if resume:
            if (
                not self.waiting
                or not self.waiting.get("question")
                or not (self.turn.analysis or self.turn.confirmed or self.turn.quality_groups)
            ):
                self.mode = "blocked"
                raise Clarify("请明确补齐条件或重新提出完整查询，不能沿用旧结论。")
            q = self.waiting["question"]
            self.q = q
            self.version = self.waiting["version"]
            self.resolution["resumed"] = self.parent
            if self.waiting.get("selection_context") and not self.changed:
                self.previous = self.waiting["selection_context"]
        if not self.base:
            self.missing = "scope"
            raise Clarify("请先确认来源快照、时间窗口及有序比较版本，再按当前筛选查询。")
        scope = AnalysisScope.model_validate(
            {k: v for k, v in self.base.items() if k != "quality_run"}
        )
        _, snap, label = base(c, scope)
        if scope.release:
            load(c, scope.release, "release", scope.snapshot_id)
        if self.run:
            load(c, self.run, "quality", scope.snapshot_id)
        scope = scope.model_copy(update={"label_version": label})
        self.base = {**scope.model_dump(mode="json"), "quality_run": self.run}
        self.valid_base = self.base
        self.resolution.update(app=snap["app"], channel=snap["channel"])
        prev = self.previous
        if prev and self.changed.intersection(
            {"versions", "mode", "start", "end", "stars", "topic", "intent", "flag"}
        ):
            prev = self.previous = None
        if (
            prev
            and self.run == prev["quality_run"]
            and not self.selection
            and not self.turn.quality_run
        ):
            self.selection = prev["selected"]
        if prev and not self.changed.intersection({"platform"}) and not restart:
            scope = scope.model_copy(update={"platform": prev["platform"]})
        if resume and self.waiting.get("platform") is not None and "platform" not in self.changed:
            scope = scope.model_copy(update={"platform": self.waiting["platform"]})
        self.platform = scope.platform
        compact = re.sub(r"\s+", "", q)
        compact = re.sub(r"[。？?！!]+$", "", compact)
        topic = prev["topic"] if prev else None
        if prev and self.version == "same":
            self.version = prev["version"]
        follow = re.fullmatch(
            r"(?:那|换成|只看|看|改看|切到|再看)*(安卓|Android|苹果|iOS|全平台|全部平台|新版本?|旧版本?|两版)(?:呢|如何)?",
            compact,
            re.IGNORECASE,
        )
        if prev and "quality" in prev["intent"]["operations"] and not self.turn.analysis:
            raise Clarify("上一轮包含多个暂排场景，请明确范围并重新查询。")
        q = q.replace("双版", "两版").replace("版本更新整体", "两版整体")
        q, all_low = re.subn(r"(?:所有|全部)(?=低分|差评|一二星|低星)", "", q)
        if all_low:
            self.resolution["all_low"] = True
        if self.subject is not None:
            scope = self.require_subject(q, scope, follow)
            prev = self.previous = None
        if self.clear_only:
            if not prev:
                raise Clarify("请明确要保留的查询对象。")
            # Re-run the verified selection. Never reuse its counts or eligibility.
            self.replay = BoundPlan.model_validate(prev["intent"]).model_copy(
                update={"platform": "same", "version": self.version}
            )
            scope = scope.model_copy(update={"stars": prev["stars"]})
            self.mode = "refilter"
        elif follow:
            if not prev:
                raise Clarify("请先明确要重查的指标。")
            value = follow[1].lower()
            plan = BoundPlan.model_validate(prev["intent"])
            if value in PLATFORM:
                scope = scope.model_copy(update={"platform": PLATFORM[value]})
            else:
                self.version = VERSION[value]
            if "quality" in plan.operations:
                raise Clarify("请先在新条件下重新查看疑似组。")
            if "rank" in plan.operations and value in VERSION and topic:
                q = topic + "差评原文"
            else:
                self.replay = plan.model_copy(update={"version": self.version, "platform": "same"})
            self.mode = "refilter"
        elif REFERENCES["existence"].fullmatch(compact):
            self.mode = "existence"
        elif REFERENCES["cause"].fullmatch(compact):
            self.mode = "cause"
        elif REFERENCES["risk"].fullmatch(compact):
            self.mode = "risk"
        elif REFERENCES["members"].fullmatch(compact):
            if not prev or prev["intent"]["opinion"] != "投诉" or not prev["member_key"]:
                raise Clarify("请先确认唯一的投诉评论集合和语义发布。")
            if self.changed.intersection({"release", "view", "platform", "label_version"}):
                raise Clarify("发布或范围已变化，请重新查询投诉集合。")
            self.replay = BoundPlan.model_validate(prev["intent"])
            self.mode = "members"
        elif REFERENCES["exclude"].fullmatch(compact):
            if (
                not prev
                or not prev["preview"]
                or self.run != prev["quality_run"]
                or self.changed.intersection({"platform", "label_version", "release", "view"})
            ):
                raise Clarify("请先查看本范围的检测组并明确选择。")
            self.mode = "exclude"
            self.all_groups = "全部" in compact
            if not self.all_groups and not self.selection:
                eligible = prev["preview"]["eligible"]
                if len(eligible) > 1:
                    self.missing = "selection"
                    raise Clarify("有多个疑似组，请明确编号或要求暂排全部。")
                self.selection = eligible
            q = "暂排疑似评论后两版整体评价如何"
        elif re.match(r"^(它|这个问题|这类问题)", compact):
            if not topic:
                raise Clarify("请明确唯一的主问题。")
            q = topic + re.sub(r"^(它|这个问题|这类问题)", "", compact)
        if self.mode in {"cause", "existence", "risk"}:
            if not topic or scope.mode != "pair":
                raise Clarify("请先指定唯一的低分主问题及有序比较版本。")
            self.version = "pair"
            q = topic + ("是不是更新导致的" if self.mode == "cause" else "差评原文")
        q = re.sub(r"(?<=里)也?有人(?=投诉)", "", q)
        q = re.sub(r"投诉吗$", "投诉举例", q)
        if prev and re.match(r"^(其中|这些评论里|里面)", q):
            if prev["intent"]["metric_stars"] or prev["intent"]["opinion"] or prev["topic"]:
                raise Clarify("请明确要交叉查询的对象。")
            q = re.sub(r"^(其中|这些评论里|里面)", "", q)
            scope = scope.model_copy(update={"stars": prev["stars"]})
        if prev and self.mode == "analysis" and not self.replay:
            q, scope = self.resolve_output(q, prev, scope)
        plan = self.replay or interpret(q, unbound=self.unbound)[0]
        if plan and plan.version != "same":
            self.version = plan.version
        elif plan and (
            "compare" in plan.operations or plan.order in {"increase", "rise", "fall", "impact"}
        ):
            self.version = "pair"
        if self.version in {"new", "old"} and (not plan or plan.version == "same"):
            if scope.mode != "pair":
                raise Clarify("请先确认原比较对。")
            scope = scope.model_copy(
                update={"mode": "single", "versions": [scope.versions[int(self.version == "new")]]}
            )
        if plan and plan.opinion:
            if not scope.release:
                self.missing = "release"
                raise Clarify("请为当前快照选择已发布的语义版本后确认。")
            if (
                prev
                and plan.stars == "same"
                and prev["stars"]
                and not prev["intent"]["metric_stars"]
            ):
                scope = scope.model_copy(update={"stars": prev["stars"]})
        else:
            if scope.intent or scope.topic or scope.flag:
                if not plan or not (
                    "ratings" in plan.operations and (plan.metrics or plan.stars != "same")
                ):
                    raise Clarify("请明确是否移除当前正文筛选。")
                self.resolution["cleared"] = "正文筛选"
            scope = scope.model_copy(update=SEMANTIC)
            if (
                prev
                and plan
                and plan.stars == "same"
                and not plan.topic
                and "inherited_stars" not in self.resolution
                and set(plan.operations) <= {"ratings", "quotes"}
                and not prev["intent"]["metric_stars"]
            ):
                scope = scope.model_copy(update={"stars": prev["stars"]})
        target_stars(self, scope, plan)
        self.resolution.update(mode=self.mode, version=self.version, topic=topic, normalized=q)
        return self.turn.model_copy(update={"analysis": scope, "confirmed": None, "question": q})

    def bind_exclusion(self):
        """Restore a batch only for an explicit exclusion of the last risk analysis."""
        prior = self.risk_source
        if not prior or not self.previous or self.parent != prior["run_id"]:
            raise Clarify("需要当前会话已核验的风险分析，请重新查看。")
        trace = prior.get("model_trace", {})
        proposal = (
            trace.get("normalized") or trace.get("local_proposal") or trace.get("proposal") or {}
        )
        fields = prior["tool_plan"]["intent"]
        if (
            not trace.get("verified")
            or not any(g["指标"] == "风险" for g in proposal.get("目标", []))
            or not {"compare", "rank"} <= set(fields["operations"])
            or "quality" in fields["operations"]
            or fields["topic"]
            or fields["opinion"]
            or fields != self.previous["intent"]
            or self.turn.quality_groups
        ):
            raise Clarify("请先确认风险分析和暂排范围。")
        batch = prior["archive_context"]["run"]
        if self.turn.quality_run is not None and self.turn.quality_run != batch:
            raise Clarify("检测批次不一致，请重新查看。")
        self.run = batch
        self.resolution["quality_source"] = {
            "run_id": prior["run_id"],
            "batch": batch,
            "generation": prior["generation"],
            "scope_key": prior["tool_plan"]["scope_key"],
            "preview": self.previous["preview"],
        }

    def prepare(self, c, scope, plan):
        check_examples(self, scope, plan)
        if self.mode == "exclude" and self.resolution.get("arm") == "N":
            expected = self.risk_source["tool_plan"]["scope"]
            actual = scope.model_dump(mode="json")
            if any(expected.get(k) != v for k, v in actual.items()):
                raise Clarify("暂排必须与风险分析的范围一致，请重新查看。")
        if (
            self.resolution.get("inherited_issue")
            and plan.topic != self.resolution["inherited_issue"]
        ):
            raise Clarify("未能保留上轮主问题，请明确主题。")
        if self.replay and self.replay.metric_stars:
            plan.metric_stars = self.replay.metric_stars
        if "rank" in plan.operations and "quotes" not in plan.operations:
            plan.operations.append("quotes")
        if plan.opinion and "quotes" not in plan.operations:
            plan.operations.append("quotes")
        if "quality" in plan.operations and self.mode != "exclude":
            raise Clarify("请先查看整体分析并确认暂排集合。")
        if self.mode == "risk" or ("compare" in plan.operations and "rank" in plan.operations):
            self.preview = quality_context(c, self, scope, plan)
            if self.mode == "exclude":
                return self.preview["selection"]
        elif self.turn.quality_groups:
            raise Clarify("请在整体分析中选择检测组。")
        return None

    def details(self, c, scope, plan, outputs):
        return describe(c, self, scope, plan, outputs)

    def focus(self, result, rid):
        out = result["tool_results"]
        details = out["context_details"]
        plan = result["tool_plan"]
        return {
            "run_id": rid,
            "intent": plan["intent"],
            "version": self.version,
            "platform": plan["scope"]["platform"],
            "stars": plan["scope"]["stars"],
            "topic": details["topic"],
            "member_key": details.get("member_key"),
            "quality_run": self.run,
            "selected": self.selection,
            "preview": details.get("preview"),
            "scope_key": plan["scope_key"],
            "metric_scopes": details.get("metric_scopes", {}),
            "metric_keys": out["verify_result"]["fields"],
            "conclusion": details["conclusion"],
            "evidence_keys": [b["scope_key"] for b in out.get("retrieve_evidence", [])],
        }
