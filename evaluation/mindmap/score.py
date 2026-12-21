"""Independent mind map scorer. Does not import generation code."""
from math import isnan


def ratio(hit: int, total: int):
    if total <= 0:
        return None
    return hit / total


def score(gold: dict, predicted: dict) -> dict:
    gold_facts = {item["id"]: item for item in gold.get("facts", [])}
    pred_facts = [node for node in predicted.get("nodes", []) if node.get("kind") not in {"group", "supplement"}]
    covered = 0
    for fact in gold_facts.values():
        if any(fact["quote"] in (node.get("summary") or "") or any(ref.get("quote") == fact["quote"] for ref in node.get("refs") or [])
               for node in pred_facts):
            covered += 1
    supported = 0
    for node in pred_facts:
        quotes = [ref.get("quote") or "" for ref in node.get("refs") or []]
        if quotes and all(any(quote in page for page in gold.get("pages", [])) for quote in quotes):
            supported += 1
    jumps = predicted.get("jumps") or []
    jump_hit = sum(1 for item in jumps if item.get("ok"))
    return {
        "coverage": ratio(covered, len(gold_facts)),
        "support": ratio(supported, len(pred_facts)),
        "relation": None,
        "jump": ratio(jump_hit, len(jumps)),
        "gold_facts": len(gold_facts),
        "predicted_facts": len(pred_facts),
        "supplement": sum(1 for node in predicted.get("nodes", []) if node.get("kind") == "supplement"),
    }


def format_metric(value):
    if value is None or (isinstance(value, float) and isnan(value)):
        return "N/A"
    return f"{value:.0%}"
