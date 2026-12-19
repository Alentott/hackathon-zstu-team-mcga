"""Local evidence first; authorized model work never expands the preview."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from app.providers.base import ModelTask
from app.repositories.courses import require_course
from app.services import answer_cache, meter
from app.services.budget import Budget
from app.services.claims import (
    LectureRefusal, calculate, inspect_lecture, parse_object, safe_text, verify_draft,
)
from app.services.evidence_gate import Decision, check_specifics, insufficient, practice, quoted
from app.services.ingest import revision
from app.services.search import evidence, normalize_for_search, search


_PROMPTS = Path(__file__).resolve().parents[2] / "prompts"
_NO_USAGE = {"calls": 0, **meter.normalize(0, 0, 0)}


@dataclass(frozen=True)
class Plan:
    stage: str
    reason: str
    model: str
    caps: tuple[int, int]


def plan(intent, items, settings, question=""):
    if intent == "compare" or len(items) > 1 or re.search(r"比较|对比|区别|差异|同时|并且|多前提", question):
        return Plan("complex", "comparison", settings.reasoning_model_id, (1800, 320))
    return Plan("explain", "short_explanation", settings.fast_model_id, (1000, 180))


def _lookup(db, cid, term, required=None):
    rows = search(db, cid, term, role="textbook", limit=12)
    for row in rows:
        text = normalize_for_search(row["quote"])
        if "目录" in text or not safe_text(row["quote"]):
            continue
        if required and re.search(required, text):
            return row
        if not required and normalize_for_search(term) in text:
            return row
    return None


def _textbook(db, cid, q):
    # Never drop a qualifier to match a different data structure.
    if re.search(r"双端队列|循环队列|链栈|顺序栈|优先队列|复杂度|发明|空间占用|容量", q):
        return _literal(db, cid, q)
    stack, queue = "栈" in q, bool(re.search("队列|入队|出队|队首|队尾", q))
    if not (stack or queue) and "读取" not in q:
        return _literal(db, cid, q)
    if re.search(r"与|和|及|、", q) and re.search(r"比较|对比|区别|不同|差异|顺序|次序", q):
        # A comparison mentioning two familiar topics may also contain a
        # third, unsupported entity. Don't silently discard the extra topic.
        topic = r"(?:栈|(?:普通)?队列)"
        pair = rf"(?:请|请问|解释|讲解|分析|比较|对比|一下|简述)*{topic}[与和及、]{topic}"
        aspect = r"(?:的|在)?(?:出入|进出|操作|读取|读写|元素出入)?(?:顺序|次序|规律|原则|特点|操作)?"
        suffix = r"(?:上)?(?:的|有何|有什么|有哪些|有何种|有啥|有何等)?(?:比较|对比|区别|差异|不同|异同)?[？?。]?"
        if not re.fullmatch(pair + aspect + suffix, q):
            return _literal(db, cid, q)
    elif not (stack and queue) and re.search(r"与|和|对比.+、", q):
        return _literal(db, cid, q)
    if "空栈" in q and re.search(r"出栈|弹出", q):
        return quoted_or_missing(_lookup(db, cid, "空栈", r"空栈.*出栈.*返回"))
    if re.search(r"读取|看一眼|查看|观察|移除元素|少一个|读栈顶|读队首", q):
        targets = []
        if stack or (not queue and "读取" in q):
            targets.append(_lookup(db, cid, "读取栈顶"))
        if queue or (not stack and "读取" in q):
            targets.append(_lookup(db, cid, "读取队首"))
        if targets:
            return quoted_or_missing(*targets)
    if queue and re.search(r"哪端|哪一端|队尾|队首|哪[里边]|从哪|加入.*移出|入队.*出队", q):
        return quoted_or_missing(_lookup(db, cid, "入队", r"队尾.*入队.*队首.*出队"))
    if stack and re.search(r"哪端|栈顶|哪[里边]|从哪", q):
        return quoted_or_missing(_lookup(db, cid, "栈顶", r"入栈.*出栈.*栈顶"))
    topic = r"(?:栈(?:弹出)?|(?:普通)?队列(?:移出)?)"
    generic = rf"(?:请|解释|讲解|什么是|介绍|比较|对比)*(?:{topic})(?:[和与、]{topic})?(?:是什么|的定义)?[？?。]?"
    if re.search(r"次序|顺序|规律|原则|特点|遵循|先进先出|后进先出|区别|不同", q) or re.fullmatch(generic, q):
        targets = []
        if stack:
            targets.append(_lookup(db, cid, "栈", r"^栈(?:遵循|是|采用)"))
        if queue:
            targets.append(_lookup(db, cid, "普通队列", r"^普通队列(?:遵循|是|采用)"))
        if targets:
            return quoted_or_missing(*targets)
    return _literal(db, cid, q)


def _subject(q):
    q = re.sub(r"^(?:请问|请|教材中|教材|帮我)?(?:解释|讲解|介绍|查找|什么是|比较|对比)?(?:一下)?", "", q)
    return re.sub(r"(?:是什么|的定义|的概念|的原文|在哪里|(?:有何|有什么|的)?(?:区别|差异|不同)|[？?。])+$", "", q)


def _alias_options(db, cid, term):
    """Only confirmed aliases with a visible title in a current definition."""
    rows = db.execute(
        """SELECT c.title, l.span_id FROM concepts c JOIN links l ON c.id=l.concept_id
           JOIN spans sp ON sp.id=l.span_id JOIN pages p ON sp.page_id=p.id
           JOIN sources s ON s.id=p.source_id
           WHERE c.course_id=? AND s.course_id=? AND s.role='textbook' AND s.superseded_at IS NULL
           AND c.state='confirmed' AND l.confirmed=1 AND l.kind='definition'
           AND EXISTS (SELECT 1 FROM json_each(c.aliases_json) WHERE value=? COLLATE NOCASE)
           ORDER BY c.title, sp.id""", (cid, cid, term))
    options = {}
    for row in rows:
        title = row["title"]
        item = evidence(db, cid, row["span_id"])
        if title in item["quote"] and safe_text(item["quote"]) and safe_text(title):
            options.setdefault(title, item)
    return options


def _literal(db, cid, q):
    term = _subject(q)
    if not term or term in {"什么", "如何", "为什么", "掌握", "了解", "原文", "概念"}:
        return insufficient()
    if item := _lookup(db, cid, term):
        return quoted_or_missing(item)
    parts = re.split(r"和|与|、", term)
    if len(parts) == 2 and all(parts):
        return quoted_or_missing(*(_lookup(db, cid, part) for part in parts))
    options = _alias_options(db, cid, term)
    if 1 <= len(options) <= 3:
        return quoted_or_missing(*options.values())
    return insufficient()


def quoted_or_missing(*items):
    if not all(items):
        return insufficient()
    return quoted(list({item["id"]: item for item in items}.values()), "textbook")


def _v2_textbook(db, cid, question, intent):
    from app.services.retrieval import engine, facts, relations, support
    from app.services.retrieval.types import Query, Subject

    if re.search(r"出处|原文|第几页|哪一页|在哪页|在哪一页|来自哪", question):
        intent = "source"
    from dataclasses import replace

    core = relations.unwrap(question)
    query = support.refine(engine.prepare(db, cid, core, intent))
    if core != question:
        query = replace(query, raw=question)
    query = facts.refine(query)
    # The existing alias chooser may select one whole, confirmed definition.
    # Never let it split a multi-span group or choose for an unknown alias.
    if query.ambiguous and len(query.subjects) == 1 and intent == "explain":
        choices = _alias_options(db, cid, _subject(question))
        if 1 < len(choices) <= 3 and len({i["id"] for i in choices.values()}) == len(choices):
            for title, item in choices.items():
                # This title came from a confirmed definition. Expanding its
                # shared alias again would reintroduce every competing title.
                specific = Query(title, intent, (Subject(title),), aspect="definition",
                                 constraints=query.constraints)
                stats = {}
                hits = engine.retrieve(db, cid, specific, role="textbook", stats=stats)
                checked = support.assess(db, cid, specific, hits)
                if (not checked.ok or stats.get("needs_backfill") or len(checked.groups) != 1
                        or checked.groups[0].block.span_ids != (item["id"],)):
                    return insufficient("ambiguous_subject")
            return quoted(list(choices.values()), "textbook")
    stats = {}
    hits = engine.retrieve(db, cid, query, role="textbook", stats=stats, hybrid=True)
    checked = support.assess(db, cid, query, hits)
    if not checked.ok and checked.reason != "conflict":
        if stats.get("needs_backfill"):
            return insufficient("needs_backfill", "部分资料需要补建索引，请先补建再查证。")
        if checked.reason == "ambiguous_subject":
            return insufficient(checked.reason, "请明确要查证的概念或章节。")
        from .retrieval import semantic
        return semantic.resolve(db, cid, query) or insufficient()
    items = [evidence(db, cid, sid) for hit in checked.groups for sid in hit.block.span_ids]
    if not checked.ok:
        return Decision("conflict", "conflict", "教材说法不一致，请对照原文。", items)
    if checked.reason == "local_only":
        result = quoted(items, "local_only")
        result.notice = "已逐项核对教材原文，仅在本地展示。"
        return result
    if any(h.reasons == ("local:semantic",) for h in checked.groups):
        result = quoted(items, "local_only")
        result.notice = "本地语义检索找到了匹配的教材原文，仅在本地展示。"
        return result
    if len(items) > 4 or stats.get("needs_backfill"):
        result = quoted(items, "local_only")
        result.notice = "当前只能展示本地原文，无法完整核验在线讲解。"
        return result
    return quoted(items, "source" if intent == "source" else "textbook")


def _located_definition(question):
    from app.services.retrieval.relations import located_definition

    return located_definition(re.sub(r"\s+", "", question))


def decide(db, cid, question, intent, *, engine="legacy"):
    q = re.sub(r"\s+", "", question)
    specific = check_specifics(db, cid, q, intent)
    if specific:
        # Allow a complete verbal equation only for V2 textbook calculations.
        # Scope, exam, exercise and symbolic-only requests keep their strict gate.
        if (engine == "v2" and intent == "explain" and specific.status == "insufficient"
                and re.fullmatch(r"[一-龥]{1,24}的计算公式是什么[？?]?", q)
                and not re.search(r"考试|必考|老师|课件|期末|原题|练习|分值|范围|教材给出", q)):
            return _v2_textbook(db, cid, question, intent)
        return specific
    sheet = practice(db, cid, q)
    if isinstance(sheet, Decision):
        return sheet
    if sheet:
        item, statement = sheet
        if intent == "source" or re.search(r"题干|出处|原文|在哪", q):
            return quoted([item])
        if re.search(r"改成|如果|换成|改为|假如|剩余|剩下|第[二三四五六七八九十\d]+[个次]|压入什么", q):
            return insufficient("changed_conditions", "提问改变了题干条件，不能套用原题结果。")
        return calculate(db, cid, statement, item)
    decision = calculate(db, cid, q)
    if not decision:
        decision = (_v2_textbook(db, cid, question, intent) if engine == "v2"
                    else _textbook(db, cid, q))
    if decision.route_reason == "textbook":
        if intent == "source" or re.search(r"出处|原文|第几页|哪一页|在哪页|在哪一页|来自哪", q):
            decision.route_reason = "source"
        elif not safe_text(question):
            decision.route_reason = "local_only"
        elif engine == "v2" and _located_definition(question):
            # 「X在书里是怎么定义的」asks for the textbook's own wording; the
            # quoted span is the complete answer. Like the pre-unwrap baseline
            # (semantic local_only fallback), never schedule remote work for it.
            decision.route_reason = "local_only"
            decision.notice = "教材原文已给出完整定义，仅在本地展示。"
    return decision


def _alternatives(db, cid, question, items):
    if len(items) < 2:
        return {}
    options = _alias_options(db, cid, _subject(re.sub(r"\s+", "", question)))
    if len(options) != len(items) or list(options.values()) != items:
        return {}
    return {title: item["id"] for title, item in options.items()}


def _narrow(items, options, rewrite):
    if not options:
        return items if rewrite is None else None
    # Never retrieve a new span based on a model response. Only choose from
    # the confirmed links already shown in the local preview.
    for title, eid in options.items():
        if rewrite == {"terms": [title]}:
            return [item for item in items if item["id"] == eid]
    return None


def _review_pairs(answer, selected, settings):
    if not settings.review_enabled or answer.status != "derived":
        return []
    quotes = {item["id"]: item["quote"] for item in answer.evidence}
    pairs = []
    for claim in answer.claims:
        if claim["kind"] == "quote":
            continue
        quote = quotes[claim["evidence_ids"][0]]
        if selected.stage == "complex" or claim["conditions"] or re.search(r"\d|不|未|若|如果|除非", quote):
            pairs.append([quote, claim["text"], claim["conditions"]])
    return pairs


def _approved(review, pairs):
    if not pairs:
        return review is None
    if not isinstance(review, dict) or set(review) != {"checks"}:
        return False
    checks = review["checks"]
    if not isinstance(checks, list) or len(checks) != len(pairs):
        return False
    pending = set(range(len(pairs)))
    for check in checks:
        if not isinstance(check, dict) or type(check.get("index")) is not int:
            return False
        index = check["index"]
        if index not in pending or check != {"index": index, "verdict": "supported", "reason_code": "ok"}:
            return False
        pending.remove(index)
    return True


def _cached_answer(raw, items, options, selected, settings):
    saved = parse_object(raw)
    if not saved or set(saved) != {"rewrite", "draft", "review"}:
        return None
    narrowed = _narrow(items, options, saved["rewrite"])
    if not narrowed:
        return None
    answer = verify_draft(saved["draft"], narrowed, selected.stage)
    if answer and _approved(saved["review"], _review_pairs(answer, selected, settings)):
        return answer
    return None


_FAILURES = {
    "reasoning_only": "只返回了推理信息，缺少最终正文",
    "review_budget": "剩余预算不足，未发送复核请求",
    "call_limit": "已达每问两次调用上限",
    "budget_exhausted": "额度或单次预算不足", "timeout": "超时", "rate_limited": "请求过于频繁",
    "rejected": "未通过证据核验", "auth_error": "认证失败", "forbidden": "权限不足",
    "model_unavailable": "模型不可用", "quota": "供应商额度不足", "business_error": "服务返回错误",
    "protocol_error": "响应格式异常", "empty_content": "响应为空", "model_mismatch": "返回模型未获确认",
    "truncated": "输出被截断", "incomplete": "响应不完整", "configuration_changed": "配置已更改",
    "model_insufficient": "判断现有片段不足",
}

_FORMAT_CODES = frozenset({
    "empty_body", "too_long", "json_invalid", "duplicate_key", "root_not_object",
    "schema_invalid", "unsupported_status", "claim_count_mismatch",
})


def lecture_notice(report):
    if report.reason_code in _FORMAT_CODES:
        return "讲解格式无法核对，已显示教材原文。"
    if report.reason_code == "missing_evidence" and report.claim_index is None:
        return "有教材依据未被逐条对应，已显示教材原文。"
    if report.claim_index is None:
        return "讲解依据未能核实，已显示教材原文。"
    return f"第 {report.claim_index + 1} 条讲解的依据未能核实，已显示教材原文。"


def visible_diagnosis(app_mode, report):
    if app_mode == "public" or report is None or report.outcome == "accepted":
        return None
    return report.diagnosis()


def route(db, cid, session_id, body, request_id, settings, now, gateway=None, *, decision=None):
    from app.services.model_execution import available, combine_usage, invoke

    require_course(db, session_id, cid)
    revision(db, cid, body.revision)
    if decision is None:
        decision = decide(db, cid, body.question, body.intent, engine=settings.retrieval_engine)
    if decision.route_reason != "textbook" or body.intent not in ("compare", "explain"):
        return decision, "bypass", _NO_USAGE, None
    if body.allow_remote is not True or not available(settings, gateway):
        if re.search(r"生成|写一篇|编写|编个|编一", body.question):
            decision = Decision("unavailable", "generation_disabled", "未启用生成，以下仅提供原文。", decision.evidence)
        else:
            decision.route_reason = "local_only"
            decision.notice = "本地检索，未使用在线模型。以下为教材原文。"
        return decision, "bypass", _NO_USAGE, None

    items = decision.evidence
    options = _alternatives(db, cid, body.question, items)
    selected = plan(body.intent, items, settings, body.question)
    stages = [selected.stage]
    if options:
        stages.append("rewrite")
    if settings.review_enabled:
        stages.append("review")
    try:
        templates = {f"{stage}.v1": (_PROMPTS / f"{stage}.v1.txt").read_text("utf-8") for stage in stages}
    except (OSError, UnicodeError):
        decision.route_reason = "unavailable"
        decision.notice = "在线讲解模板不可用，以下为教材原文。"
        return decision, "bypass", _NO_USAGE, None
    key = answer_cache.cache_key(session_id, cid, body, items, selected, templates, settings, options)
    cached = answer_cache.read(db, cid, body.revision, key, now)
    if cached and (answer := _cached_answer(cached, items, options, selected, settings)):
        return answer, "hit", _NO_USAGE, None

    budget = Budget(settings.max_tokens_per_request)
    usages = []
    saved = {"rewrite": None, "draft": None, "review": None}
    reports = []

    def run(step, payload, validate):
        timeout_seconds = {
            "complex": settings.complex_timeout_seconds,
            "review": settings.review_timeout_seconds,
        }.get(step.stage, 15)
        task = ModelTask(request_id, step.stage, step.model, f"{step.stage}.v1", payload,
                         step.caps[1], timeout_seconds * 1000,
                         disable_thinking=step.stage == "review" and settings.disable_review_thinking)

        def check(text):
            if step.stage in {"explain", "complex"}:
                report = inspect_lecture(text, items, step.stage)
                reports.append(report)
                if report.outcome == "accepted":
                    saved["draft"] = report.normalized
                    return report.decision
                if report.outcome == "insufficient":
                    raise LectureRefusal("model_insufficient")
                return None
            data = parse_object(text)
            value = validate(data)
            if not value:
                return None
            saved[step.stage] = data
            return value

        value, status, usage = invoke(db, cid, session_id, body.revision, settings, now, gateway,
                                      budget, task, step.reason, step.caps[0], check)
        usages.append(usage)
        return value, status

    def fallback(stage, status, report=None):
        decision.route_reason = status
        decision.notice = f"在线{stage}{_FAILURES.get(status, '暂不可用')}，仅展示教材原文。"
        if status == "timeout":
            if stage == "讲解" and selected.stage == "complex":
                decision.notice = "在线复杂讲解超时，未进入复核。未自动重试，仅展示教材原文。"
            elif stage == "复核":
                decision.notice = "在线复核超时，讲解未通过核验。未自动重试，仅展示教材原文。"
        elif report and report.outcome == "insufficient":
            decision.status = "insufficient"
            decision.route_reason = "model_insufficient"
            decision.notice = "模型判断现有片段不足以回答，已显示教材原文。"
        elif report and report.outcome == "rejected" and status == "rejected":
            decision.notice = lecture_notice(report)
        usage = combine_usage(usages)
        shown = report if report and report.outcome != "accepted" else None
        return decision, "miss" if usage["calls"] else "bypass", usage, visible_diagnosis(settings.app_mode, shown)

    if options:
        rewrite = Plan("rewrite", "ambiguous_alias", settings.fast_model_id, (300, 60))
        narrowed, status = run(rewrite, {"question": body.question, "allowed_terms": list(options)},
                               lambda data: _narrow(items, options, data))
        if not narrowed:
            return fallback("别名核对", status)
        items = narrowed

    payload = {"question": body.question, "evidence": [
        {"id": e["id"], "role": e["role"], "text": e["quote"]} for e in items
    ]}
    answer, status = run(selected, payload, lambda data: verify_draft(data, items, selected.stage))
    if not answer:
        report = reports[-1] if reports else None
        return fallback("讲解", status, report)
    pairs = _review_pairs(answer, selected, settings)
    if pairs:
        if options:
            return fallback("复核", "call_limit")
        review = Plan("review", "independent_review", settings.review_model_id,
                      (900, settings.review_output_tokens))
        passed, status = run(review, {"pairs": pairs}, lambda data: _approved(data, pairs))
        if not passed:
            return fallback("复核", status)

    answer_cache.write(db, cid, body.revision, key, json.dumps(saved, ensure_ascii=False), now)
    return answer, "miss", combine_usage(usages), None
