"""Hypothetical weights only. Neither a currency nor a billing protocol is confirmed."""

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo


TARIFF = json.loads((Path(__file__).resolve().parents[2] / "config/tariffs.json").read_text("utf-8"))


def half_price_window(when: datetime, assumed_timezone: str) -> bool:
    if when.tzinfo is None:
        raise ValueError("A timezone-aware timestamp is required")
    local = when.astimezone(ZoneInfo(assumed_timezone))
    discount = TARIFF["discount"]
    if local.weekday() >= 5:
        return discount["weekends_all_day"]
    return any(start <= local.hour < end for start, end in discount["weekdays_hours"])


def weighted(model, inputs, hits, outputs, factor=Decimal(1)) -> Decimal | None:
    if any(type(n) is not int or n < 0 for n in (inputs, hits, outputs)) or hits > inputs:
        return None
    tiers = TARIFF["weights"].get(model)
    threshold = TARIFF["tier"]["threshold"]
    if not tiers or (inputs == threshold and tiers[0] != tiers[1]):
        return None
    standard, cached, out = tiers[int(inputs > threshold)]
    return Decimal((inputs - hits) * standard + hits * cached + outputs * out) * factor
