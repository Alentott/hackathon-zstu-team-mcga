"""The model may narrow local link candidates. Only /concepts confirms them."""
import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.providers.base import ModelTask
from app.services import answer_cache
from app.services.alignment import align
from app.services.budget import Budget
from app.services.consent import consent
from app.services.model_execution import available, combine_usage, invoke
from app.services.search import evidence

TEMPLATE = (Path(__file__).resolve().parents[2] / "prompts/align.v1.txt").read_text("utf-8")


class Pair(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    concept_id: str
    span_id: str
    kind: Literal["definition", "scope", "practice"]


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    pairs: list[Pair] = Field(max_length=8)


def suggest(request, db, cid, body):
    local = align(db, cid, body.section)
    result = dict(candidates=local, usage=combine_usage([]), cache="bypass",
                  notice="本地匹配，关联需逐条确认。", revision=body.revision)
    if not local:
        return result
    state = request.app.state
    with state.models.lease() as (settings, gateway, nonce):
        if not available(settings, gateway):
            if body.allow_remote:
                result["notice"] = "模型服务未启用，保留本地候选。"
            return result
        options = {f"c{i}": candidate for i, candidate in enumerate(local)}
        allowed = {(key, link["span_id"], link["kind"]): link for key, candidate in options.items()
                   for link in candidate["links"]}
        if len(allowed) > 8:
            result["notice"] = "关联较多，已保留本地结果。请缩小主题后再申请在线匹配。"
            return result
        items = [evidence(db, cid, sid) for sid in dict.fromkeys(k[1] for k in allowed)]
        result["remote_preview"] = consent(request, cid, settings, nonce, body, items,
                                           terms=[c["title"] for c in local])
        if not body.allow_remote:
            return result

        def select(raw):
            if not isinstance(raw, str) or len(raw) > 4096:
                return None
            grouped = {}
            for pair in Selection.model_validate_json(raw).pairs:
                key = (pair.concept_id, pair.span_id, pair.kind)
                if key not in allowed:
                    return None
                links = grouped.setdefault(pair.concept_id, [])
                if allowed[key] in links:
                    return None
                links.append(allowed[key])
            return [dict(title=options[k]["title"], links=links, origin="model") for k, links in grouped.items()]

        session_id, now = request.state.session_id, state.clock()
        payload = {
            "section": body.section,
            "concepts": [{"id": k, "title": c["title"], "span_ids": [l["span_id"] for l in c["links"]]}
                         for k, c in options.items()],
            "spans": [{"id": e["id"], "role": e["role"], "text": e["quote"]} for e in items],
        }
        from app.services.model_identity import approved_aliases, policy_digest, provider_scope

        scope = provider_scope(settings.model_base_url)
        digest = hashlib.sha256(json.dumps([
            session_id, cid, body.revision, scope, settings.fast_model_id, TEMPLATE, payload,
            policy_digest(scope, approved_aliases()),
        ], sort_keys=True).encode()).hexdigest()
        cached = answer_cache.read(db, cid, body.revision, digest, now)
        if cached and (matches := select(cached)) is not None:
            return result | dict(cache="hit", candidates=matches, notice="应用缓存 · 仍需确认关联。")
        count = db.execute("SELECT COUNT(*) FROM model_calls WHERE course_id=? AND stage='align'", (cid,)).fetchone()[0]
        if count >= 2:
            return result | dict(notice="已达每课两批在线匹配上限，保留本地候选。")
        task = ModelTask(request.state.request_id, "align", settings.fast_model_id, "align.v1", payload, 220, 10000)

        def validate(raw):
            matches = select(raw)
            return (matches, raw) if matches is not None else None

        validated, status, usage = invoke(db, cid, session_id, body.revision, settings, now, gateway,
                                          Budget(settings.max_tokens_per_request), task, "section_links", 1500, validate)
        result.update(usage=usage, cache="miss")
        if validated is None:
            reason = {"budget_exhausted": "已超预算", "model_mismatch": "返回模型未获确认"}.get(
                status, "服务异常或返回未通过校验")
            return result | dict(notice=f"在线匹配未完成：{reason}。已保留本地候选。")
        matches, raw = validated
        answer_cache.write(db, cid, body.revision, digest, raw, now)
        return result | dict(candidates=matches, notice="在线筛选完成，请核对每条原文后确认。")
