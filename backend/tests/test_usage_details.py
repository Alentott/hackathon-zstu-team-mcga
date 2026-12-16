import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256

import pytest

from app.db import MIGRATIONS
from app.providers.base import ModelTask
from app.services import meter, pricing


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        for migration in sorted(MIGRATIONS.glob("*.sql")):
            conn.executescript(migration.read_text(encoding="utf-8"))
        yield conn


def task(stage):
    return ModelTask("request", stage, "Qwen3.8-flash", "v1", {}, 180, 5000)


def test_attempt_details_hit_failure_and_stage_totals(db, clock):
    digest = sha256(b"synthetic-request").hexdigest()[:16]
    meter.record(db, "course", task("explain"), "short_explanation", "ok",
                 meter.normalize(50, 45, 12), 38, clock(),
                 actual_model="vendor/flash-2026", provider_request_id=digest)
    meter.record(db, "course", task("review"), "review", "timeout",
                 meter.normalize(None, None, None), 5000, clock())
    meter.record(db, "course", task("explain"), "short_explanation", "rejected",
                 meter.normalize(12, 0, 2), 41, clock())
    usage = meter.usage_for_course(db, "course")
    assert usage["totals"] == {
        "calls": 3, "unknown_calls": 1, "input_total": 62, "cached_input": 45,
        "output_total": 14, "estimated_cost": None, "unit": None,
    }
    explain, review = usage["by_stage"]
    assert (explain["stage"], explain["calls"], explain["input_total"]) == ("explain", 2, 62)
    assert (review["stage"], review["unknown_calls"], review["input_total"]) == ("review", 1, None)
    rejected, timeout, hit = usage["recent"]
    assert rejected["status"] == "rejected" and rejected["cached_input"] == 0
    assert timeout["status"] == "timeout" and timeout["provider_request_id"] is None
    assert timeout["usage_state"] == "unknown" and timeout["input_total"] is None
    assert hit == {
        "stage": "explain", "route_reason": "short_explanation", "model": "vendor/flash-2026",
        "latency_ms": 38, "status": "ok", "provider_request_id": digest, **meter.normalize(50, 45, 12),
    }
    empty = meter.usage_for_course(db, "other")
    assert empty["totals"]["calls"] == 0 and empty["recent"] == []


@pytest.mark.parametrize("usage", [
    {"usage_state": "unknown", "input_total": 0, "cached_input": 0, "output_total": 0},
    {"usage_state": "known", "input_total": 1, "cached_input": 2, "output_total": 0},
    {"usage_state": "known", "input_total": True, "cached_input": 0, "output_total": 0},
    {"usage_state": "known", "input_total": 2**63, "cached_input": 0, "output_total": 0},
])
def test_invalid_usage_and_untrusted_model_are_not_persisted(db, clock, usage):
    meter.record(db, "course", task("align"), "alignment", "protocol_error",
                 usage, 8, clock(), actual_model="unexpected\nresponse data", provider_request_id="raw-id")
    row = db.execute("SELECT * FROM model_calls").fetchone()
    assert row["usage_state"] == "unknown"
    assert row["provider_request_id"] is None
    assert all(row[field] is None for field in meter.TOKEN_FIELDS)
    assert "response data" not in str(dict(row))
    assert meter.usage_for_course(db, "course")["recent"][0]["model"] == "Qwen3.8-flash"


@pytest.mark.parametrize("model,p1,p2", [
    ("Qwen3.8-flash", (80, 10, 270), (80, 10, 270)),
    ("qwen3.7-plus", (200, 40, 800), (600, 120, 2400)),
    ("Deepseek-v4.1-flash", (200, 4, 800), (200, 4, 800)),
    ("Deepseek-v4.1-flash-1017", (200, 4, 800), (200, 4, 800)),
    ("qwen3.6-flash", (120, 120, 720), (480, 480, 2880)),
    ("qwen3.6-plus", (200, 200, 1200), (800, 800, 4800)),
    ("qwen3.7-max", (1200, 240, 3600), (1200, 240, 3600)),
    ("Qwen3.8-max", (1200, 150, 3600), (1200, 150, 3600)),
])
def test_unconfirmed_weights_count_hits_once(model, p1, p2):
    for inputs, (ordinary, cached, output) in [(255999, p1), (256001, p2)]:
        assert pricing.weighted(model, inputs, 13, 7) == (inputs - 13) * ordinary + 13 * cached + 7 * output
    if p1 != p2:
        assert pricing.weighted(model, 256000, 0, 0) is None
    assert pricing.weighted(model, 50, None, 5) is None


def test_unconfirmed_returned_id_is_not_priced_as_the_requested_model():
    assert pricing.weighted("Qwen3.8-flash-20261216", 70, 0, 22) is None
    assert pricing.weighted("qwen3.8-flash", 70, 0, 22) is None


def test_discount_is_hypothetical_and_not_automatic():
    tariff = pricing.TARIFF
    assert tariff["confirmed"] is False
    assert tariff["basis"] is tariff["unit"] is tariff["timezone"] is None
    discount = tariff["discount"]
    assert discount["automatic"] is False and Decimal(discount["factor"]) == Decimal("0.5")
    assert set(discount["models"]) == {"Deepseek-v4.1-flash", "Deepseek-v4.1-flash-1017"}
    monday = datetime(2026, 1, 5, tzinfo=timezone.utc)
    for hour in range(24):
        at = monday.replace(hour=hour, minute=59)
        assert pricing.half_price_window(at, "UTC") == (hour < 9 or 12 <= hour < 14 or hour >= 18)
        assert pricing.half_price_window(at.replace(day=10), "UTC")
