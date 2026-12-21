"""Opt-in course conversation. Prior dialogue is context, never evidence."""
import re
import sqlite3
from dataclasses import replace
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.ask import AskUsage, Evidence
from app.db import get_db
from app.errors import ApiError
from app.providers.base import ModelTask
from app.providers.platform import serialized_messages
from app.services.budget import Budget
from app.services.consent import RemotePreview, consent
from app.services.ingest import revision
from app.services.model_execution import available, combine_usage, invoke
from app.services.search import evidence, search, normalize_for_search, _terms
from itertools import groupby
from heapq import nlargest

router = APIRouter()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


ChatMode = Literal["strict", "tutor"]


class ChatInput(Strict):
    mode: ChatMode = "strict"
    revision: int = Field(ge=1)
    question: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00]+$")
    context: str = Field(default="", max_length=180, pattern=r"^[^\x00]*$")
    role: Literal["textbook", "slides", "exercise"] | None = None
    allow_remote: bool = False
    consent_token: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


class Reference(Strict):
    index: int = Field(ge=1, le=12)
    quote: str = Field(min_length=1, max_length=500)


class Reply(Strict):
    answer: str = Field(max_length=1500)
    refs: list[Reference] = Field(max_length=4)


class TutorReply(Reply):
    supplement: str = Field(default="", max_length=1500)


class ChatResult(BaseModel):
    mode: ChatMode = "strict"
    supplement: str = ""
    answer: str = ""
    notice: str
    evidence: list[Evidence]
    preview: RemotePreview | None = None
    usage: AskUsage
    model: str | None = None


def _windows(db, cid, role, hits, question, context):
    """Rank short page-local windows. Keep every original span ID and offset."""
    rows = db.execute("""SELECT p.id,sp.id,substr(p.text,sp.start+1,sp.end-sp.start)
        FROM sources s JOIN pages p ON p.source_id=s.id JOIN spans sp ON sp.page_id=p.id
        WHERE s.course_id=? AND s.superseded_at IS NULL AND (? IS NULL OR s.role=?)
        AND sp.start>=0 AND sp.end>sp.start AND sp.end<=length(p.text)
        ORDER BY s.id,p.ordinal,p.id,sp.start,sp.id""", (cid,role,role))
    generic = {"资料","这份","内容","核心","概括","总结","一下","帮我","讲讲","哪些","解释","请帮","说说"}
    def keys(q):
        return _terms(normalize_for_search(q)) - generic
    terms, prior = keys(question), keys(context)
    numbered = re.compile(r"(?:第[一二三四五六七八九十百零〇0-9]+(?:章节|部分|[章节题篇])|[题例章][一二三四五六七八九十百零〇0-9]+)")
    labels = set(numbered.findall(question))
    overview = bool(re.search(r"概括|总结|概述|哪些|核心内容", question)) and not labels
    for page, group in groupby(rows, lambda row: row[0]):
        lines = [(sid, text) for _,sid,text in group if text.strip()]
        for i,(sid,text) in enumerate(lines):
            # Include continuation lines, but never cross a page or source.
            start = i
            exact = bool(labels and labels.intersection(numbered.findall(text)))
            if not exact and i and not lines[i-1][1].rstrip().endswith(("。","！","？",".","；")):
                start -= 1
            window = lines[start:i+(12 if exact else 4)]
            words = keys(text)
            overlap = len(terms & words)
            weight = overlap * 6 + min(3,len(prior & words))
            if sid in hits:
                weight += 10 - hits[sid]
            if exact:
                weight += 80
                for j,(_,line) in enumerate(window[1:],1):
                    if numbered.search(line[:6]) and not labels.intersection(numbered.findall(line)):
                        window = window[:j]
                        break
            if overview and numbered.search(text) and len(text) <= 42:
                weight += 20
                window = lines[i:i+1]
            quality = min(len(text),80)/80 + int(text.endswith(("。","！","？",".")))
            yield weight + quality, page, tuple(t[0] for t in window), weight, sid, exact


def candidates(db, cid, body, engine):
    question = body.question.strip("。！？?! ")
    query = re.sub(r"^(?:请问|解释一下|请解释|什么是)", "", question)
    query = re.sub(r"(?:是什么|怎么(?:算|计算|理解)|是什么意思|的定义)$", "", query)
    prior = body.context.splitlines()[0] if body.context else ""
    hits = {}
    for term in dict.fromkeys((question, query, prior)):
        if term:
            found = search(db, cid, term, role=body.role, limit=4, engine=engine)
            if found:
                hits = {item["id"]: i for i,item in enumerate(found)}
                break
    ranked = nlargest(48, _windows(db,cid,body.role,hits,question,prior), key=lambda w:w[0])
    opening = not ranked or not ranked[0][3]
    chosen, pages = [], set()
    for _, page, ids, weight, anchor, exact in ranked:
        if ranked[0][5] and not exact:
            continue
        if anchor in chosen or (not opening and not weight):
            continue
        if opening and page in pages:
            continue
        pages.add(page)
        chosen.extend(s for s in ids if s not in chosen)
        if len(chosen) >= 12:
            break
    return [evidence(db,cid,sid) for sid in chosen[:12]], opening


def check_reply(raw, items, mode: ChatMode = "strict"):
    schema = TutorReply if mode == "tutor" else Reply
    reply = schema.model_validate_json(raw)
    if not reply.answer:
        return reply if not reply.refs else None
    if not reply.refs:
        return None
    for ref in reply.refs:
        if ref.index > len(items):
            return None
        text = items[ref.index-1]["quote"]
        if ref.quote not in text or len(ref.quote) < min(4, len(text.strip())):
            return None
    return reply


def prepare_chat(task, items, limit):
    """Use source order as the 1-based ID. Charge exact serialized bytes once per candidate."""
    ceiling = min(limit, 2800)
    # Preserve a useful excerpt on long follow-ups or smaller configured budgets.
    for reserve in (1200, 896, 640, 480):
        chosen = []
        payload = {**task.payload, "sources": []}
        if not payload.get("context"):
            payload.pop("context", None)
        if len({item["role"] for item in items}) == 1:
            payload["role"] = items[0]["role"]
        candidate = replace(task, payload=payload)
        for item in items:
            source = {"text": item["quote"]}
            if "role" not in payload:
                source["role"] = item["role"]
            payload["sources"].append(source)
            if len(serialized_messages(candidate).encode()) + reserve > ceiling:
                payload["sources"].pop()
                if not chosen:
                    break
                continue
            chosen.append(item)
        if chosen:
            remaining = ceiling - len(serialized_messages(candidate).encode())
            return replace(candidate, max_output_tokens=min(1600, remaining)), chosen
    return task, []


@router.post("/courses/{cid}/chat")
def chat(cid: str, body: ChatInput, request: Request, db: sqlite3.Connection = Depends(get_db)) -> ChatResult:
    revision(db, cid, body.revision)
    state = request.app.state
    with state.models.lease() as (settings, gateway, nonce):
        items, opening = candidates(db, cid, body, settings.retrieval_engine)
        result = ChatResult(mode=body.mode, evidence=items, usage=combine_usage([]),
                            notice="当前范围没有可用原文，请先导入文字资料或切换范围。")
        if not items:
            return result
        if not available(settings, gateway):
            result.notice = "在线模型尚不可用。请在设置中启用远程生成并配置模型服务。"
            return result
        payload = {"question": body.question, "context": body.context}
        task = ModelTask(request.state.request_id, "chat", settings.fast_model_id,
                         "chat.tutor.v1" if body.mode == "tutor" else "chat.v1", payload, 0, settings.complex_timeout_seconds * 1000)
        task, chosen = prepare_chat(task, items, settings.max_tokens_per_request)
        if not chosen:
            result.notice = "片段超出本次预算，请缩短问题、关闭追问或选择更短的资料。"
            return result
        result.evidence = [Evidence(**e) for e in chosen]
        result.model = task.model_id
        result.preview = consent(request, cid, settings, nonce, body, chosen)
        if not body.allow_remote:
            result.notice = ("以下为抽取的代表片段，未覆盖全文。请确认与问题相关。" if opening
                             else "已匹配课程原文，确认后发送给模型。")
            return result
        reply, status, usage = invoke(db, cid, request.state.session_id, body.revision, settings,
            state.clock(), gateway, Budget(settings.max_tokens_per_request), task, "course_chat",
            min(settings.max_tokens_per_request, 2800) - task.max_output_tokens, lambda raw: check_reply(raw, chosen, body.mode))
        result.usage = AskUsage(**usage)
        if isinstance(reply, TutorReply):
            result.supplement = reply.supplement
        if reply and reply.answer:
            result.answer = reply.answer
            result.evidence = [result.evidence[i-1] for i in dict.fromkeys(r.index for r in reply.refs)]
            result.notice = "已核对引文位置，AI 解释请结合原文判断。"
            if result.supplement:
                result.notice = "已核对资料引文。AI 补充使用通用知识，请自行核对。"
        elif result.supplement:
            result.evidence = []
            result.notice = "原文未直接给出答案。以下辅导仅供参考。"
        elif reply:
            result.notice = "模型已返回，但所选原文不足以回答。请补充章节名或原文关键词，再预览。"
        else:
            result.notice = {
                "truncated":"回答达到输出长度上限，未展示不完整内容。请缩小问题范围或分开提问。",
                "reasoning_only":"模型未返回正文，请缩短问题后重新预览。",
                "timeout":"在线模型超时，请稍后重新提问。",
                "auth_error":"认证失败，请检查模型服务密钥。",
                "budget_exhausted":"本次预算或当日额度不足。",
                "unavailable":"模型服务连接失败，请检查网络和服务地址。",
                "rejected":"回答格式或引用未通过核对，已隐藏回答。",
            }.get(status, f"未获得可用回答（{status}），请核对模型设置。")
        return result
