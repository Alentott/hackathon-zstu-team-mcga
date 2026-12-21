"""Locate quotes in authorized spans and check numbers, units and negation."""
import json
import re
import unicodedata
from decimal import Decimal

from app.errors import ApiError

# Compare complete signed quantities. Never search for a number or a unit
# independently in concatenated excerpts (12 m/s does not support 2 m/s).
_MEASURE = re.compile(
    r"(?P<number>(?:[+-]\s*)?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?"
    r"|(?:[+-]\s*)?\.\d+)\s*"
    r"(?P<unit>(?:[a-zA-ZμΩ°]+(?:\^?[23])?)(?:\s*[/·*]\s*[a-zA-ZμΩ°]+(?:\^?[23])?)*"
    r"|[%‰]|(?:平方|立方)?(?:千米|公里|厘米|毫米|米)(?:每(?:平方)?(?:小时|秒))?"
    r"|毫秒|微秒|分钟|小时|秒|千克|公斤|毫克|克|摄氏度|度|元|牛顿|焦耳|瓦特|帕斯卡)?"
)
_NEGATION = re.compile(
    r"禁止|拒绝|无法|并非|没有|不能|不得|不可|不允许|不|非|无|未|否认|严禁|≠|!=|"
    r"\b(?:not|never|no|cannot|without|forbidden)\b", re.I
)


def _quantities(text):
    text = unicodedata.normalize("NFKC", text.replace("−", "-").replace("²", "^2").replace("³", "^3"))
    for match in _MEASURE.finditer(text):
        number = re.sub(r"[\s,]", "", match["number"])
        unit = re.sub(r"\s+", "", match["unit"] or "")
        yield Decimal(number), unit


def _polarity(text):
    return tuple(_NEGATION.findall(text.lower()))


def locate_quote(span: dict, quote: str) -> dict | None:
    text = span["text"]
    if not quote or quote not in text:
        return None
    first = text.find(quote)
    if text.find(quote, first + 1) != -1:
        return None
    # Do not allow a cropped excerpt to hide a sign, unit or negation.
    prefix = re.split(r"[。！？；;\n]", text[:first])[-1]
    suffix = re.split(r"[。！？；;\n]", text[first + len(quote):])[0]
    context = prefix + quote + suffix
    if _polarity(context) != _polarity(quote):
        return None
    if not set(_quantities(quote)).issubset(set(_quantities(context))):
        return None
    start = span["start"] + first
    return {
        "source_id": span["source_id"], "version": span["version"], "ordinal": span["ordinal"],
        "span_id": span["sid"], "start": start, "end": start + len(quote), "quote": quote,
    }


def parse_json(raw: str) -> dict:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ApiError(422, "INVALID_JSON", "模型输出不是有效 JSON") from exc
    if not isinstance(data, dict):
        raise ApiError(422, "INVALID_JSON", "模型输出必须是对象")
    return data


def numbers_supported(summary: str, quotes: list[str]) -> bool:
    if not quotes or not summary.strip():
        return False
    # A review must also pass local checks. Mixed directions cannot be
    # resolved safely by borrowing a negation from a different sentence.
    clauses = [part.strip() for quote in quotes for part in re.split(r"[。！？；;\n]", quote)
               if part.strip()]
    for part in re.split(r"[。！？；;\n]", summary):
        claim = part.strip()
        if not claim or claim in clauses:
            continue
        polarity = _polarity(claim)
        if len(polarity) > 1 or not clauses or any(_polarity(c) != polarity for c in clauses):
            return False
        evidence = {value for clause in clauses for value in _quantities(clause)}
        if not set(_quantities(claim)).issubset(evidence):
            return False
    return bool(clauses)


def verify_facts(facts: list[dict], spans: dict[str, dict]) -> list[dict]:
    verified = []
    for fact in facts:
        refs = []
        for item in fact.get("refs") or []:
            span = spans.get(item.get("sid"))
            located = locate_quote(span, item.get("quote", "")) if span else None
            if located:
                refs.append(located)
        verified.append({**fact, "refs": refs, "status": "pending", "located": bool(refs)})
    return verified


def apply_review(facts: list[dict], review: dict) -> list[dict]:
    items = review.get("items")
    if not isinstance(items, list):
        raise ApiError(422, "REVIEW_INCOMPLETE", "复核结果缺项")
    by_id = {}
    for item in items:
        if not isinstance(item, dict) or item.get("id") in by_id:
            raise ApiError(422, "REVIEW_INCOMPLETE", "复核结果重复或缺项")
        by_id[item.get("id")] = item
    updated = []
    for fact in facts:
        item = by_id.get(fact["id"])
        if item is None:
            raise ApiError(422, "REVIEW_INCOMPLETE", "复核未覆盖全部节点")
        verdict = item.get("verdict")
        status = fact.get("status") or "pending"
        quotes = [r["quote"] for r in fact.get("refs") or []]
        title = fact.get("title") or ""
        title_ok = not (list(_quantities(title)) or _polarity(title)) or numbers_supported(title, quotes)
        if (title_ok and fact.get("located") and verdict == "supported"
                and numbers_supported(fact.get("summary") or "", quotes)):
            status = "verified"
        elif verdict == "conflict":
            status = "conflict"
        else:
            status = "pending"
        updated.append({**fact, "status": status, "review_reason": item.get("reason") or ""})
    if set(by_id) != {fact["id"] for fact in facts}:
        raise ApiError(422, "REVIEW_INCOMPLETE", "复核包含未知节点")
    return updated
