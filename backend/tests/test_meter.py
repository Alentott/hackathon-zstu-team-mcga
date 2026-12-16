import unittest
from datetime import datetime, timezone
from decimal import Decimal


class MeterTests(unittest.TestCase):
    def test_tariff_weights_not_money(self):
        from app.services.pricing import weighted, half_price_window

        flash, plus, deep = "Qwen3.8-flash", "qwen3.7-plus", "Deepseek-v4.1-flash"
        self.assertEqual(weighted(flash, 2000, 0, 300), 241000)
        self.assertEqual(weighted(plus, 2000, 0, 300), 640000)
        self.assertEqual(weighted(deep, 2000, 0, 300, Decimal(".5")), 320000)
        self.assertEqual(weighted(flash, 4000, 3600, 100), 95000)
        self.assertEqual(weighted(deep, 4000, 3600, 100, Decimal(".5")), 87200)
        self.assertIsNone(weighted(plus, 256000, 0, 0))
        self.assertEqual(weighted(plus, 255999, 0, 0), 255999 * 200)
        self.assertEqual(weighted(plus, 256001, 0, 0), 256001 * 600)
        monday = datetime(2026, 1, 5, 2, tzinfo=timezone.utc)
        self.assertFalse(half_price_window(monday, "Asia/Shanghai"))
        self.assertTrue(half_price_window(monday, "UTC"))
        self.assertTrue(half_price_window(monday.replace(day=4), "Asia/Shanghai"))

    def test_unknown_usage_is_not_zero(self):
        from app.services.meter import aggregate, normalize

        known = normalize(50, 45, 12)
        self.assertEqual(known["usage_state"], "known")
        for inputs in ((11, 12, 5), (11, 1, None), (11, None, 2), (-1, 0, 0), (True, 0, 0)):
            unknown = normalize(*inputs)
            self.assertEqual(unknown["usage_state"], "unknown")
            self.assertIsNone(aggregate([unknown])["input_total"])
            totals = aggregate([known, unknown])
            self.assertEqual(totals["calls"], 2)
            self.assertEqual(totals["unknown_calls"], 1)
            self.assertEqual(totals["input_total"], 50)
            self.assertIsNone(totals["estimated_cost"])

    def test_budget_counts_serialized_input_and_all_attempts(self):
        from app.services.budget import Budget

        budget = Budget()
        self.assertFalse(budget.reserve("长" * 400, 1000, 180))
        self.assertTrue(budget.reserve("test input", 1000, 180))
        self.assertTrue(budget.reserve("test again", 600, 80))
        self.assertFalse(budget.reserve("last", 600, 80))
