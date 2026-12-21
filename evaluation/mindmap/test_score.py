"""Scorer unit checks. Does not import generation code."""
import json
from pathlib import Path

from .score import format_metric, score

ROOT = Path(__file__).resolve().parent


def test_zero_denominator_is_na():
    result = score({"facts": [], "pages": []}, {"nodes": []})
    assert result["coverage"] is None
    assert result["support"] is None
    assert result["jump"] is None
    assert format_metric(result["coverage"]) == "N/A"


def test_gold_samples_score_themselves():
    for name in ("physics", "structures", "economics"):
        gold = json.loads((ROOT / "gold" / f"{name}.json").read_text())
        predicted = {"nodes": [
            {"id": fact["id"], "kind": "concept", "summary": fact["quote"], "refs": [{"quote": fact["quote"]}]}
            for fact in gold["facts"]
        ]}
        result = score(gold, predicted)
        assert result["coverage"] == 1
        assert result["support"] == 1


def test_adversarial_cases_keep_denominators():
    payload = json.loads((ROOT / "adversarial.json").read_text())
    empty = score(payload["cases"][0]["gold"], payload["cases"][0]["predicted"])
    assert empty["coverage"] == 0
    assert empty["support"] is None
    wrong = score(payload["cases"][1]["gold"], payload["cases"][1]["predicted"])
    assert wrong["coverage"] == 0
    assert wrong["support"] == 0
    negation = score(payload["cases"][2]["gold"], payload["cases"][2]["predicted"])
    assert negation["coverage"] == 1
    unicode_case = score(payload["cases"][3]["gold"], payload["cases"][3]["predicted"])
    assert unicode_case["coverage"] == 1
