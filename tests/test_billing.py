"""Unit tests for micro-USD Pay-Per-Event billing ledger and infinite-budget safety."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from src.billing import (
    BillingLedger,
    EVENT_ACTOR_START,
    EVENT_OPPORTUNITY_ENRICHED,
    EVENT_RECORD_EMITTED,
    EVENT_SOURCE_QUERY,
    PPE_PRICES_MICRO_USD,
    normalize_budget_micro_usd,
)
from src.models import RadarConfig


class TestBillingLedger(unittest.TestCase):
    def test_infinite_and_nan_budgets_normalize_safely(self) -> None:
        self.assertIsNone(normalize_budget_micro_usd(None))
        self.assertIsNone(normalize_budget_micro_usd(float("inf")))
        self.assertIsNone(normalize_budget_micro_usd(float("-inf")))
        self.assertIsNone(normalize_budget_micro_usd(float("nan")))
        self.assertEqual(normalize_budget_micro_usd(0.25), 250_000)

        with self.assertRaises(ValueError):
            normalize_budget_micro_usd(-0.01)

        cfg = RadarConfig.from_input(
            {"maxBudgetUsd": float("inf")},
            env_max_charge_usd="Infinity",
        )
        self.assertIsNone(cfg.max_budget_usd)

        ledger = BillingLedger(max_budget_usd=float("inf"))
        self.assertTrue(ledger.is_unlimited)
        self.assertTrue(ledger.charge(EVENT_ACTOR_START, 1))
        self.assertTrue(ledger.charge(EVENT_SOURCE_QUERY, 2))
        self.assertEqual(ledger.total_micro_usd, 25_000)
        self.assertEqual(ledger.total_usd, 0.025)

    def test_finite_budget_soft_stop_and_exact_arithmetic(self) -> None:
        recorded = []
        ledger = BillingLedger(
            max_budget_usd=0.020,
            charge_callback=lambda ev, cnt: recorded.append((ev, cnt)),
        )
        self.assertFalse(ledger.is_unlimited)
        self.assertTrue(ledger.charge(EVENT_ACTOR_START, 1))       # $0.005 -> $0.005
        self.assertTrue(ledger.charge(EVENT_SOURCE_QUERY, 1))      # $0.010 -> $0.015
        self.assertTrue(ledger.charge(EVENT_OPPORTUNITY_ENRICHED, 1))  # $0.004 -> $0.019
        self.assertFalse(ledger.charge(EVENT_RECORD_EMITTED, 1))   # needs $0.003 -> stop
        self.assertTrue(ledger.budget_stopped)
        self.assertEqual(ledger.total_micro_usd, 19_000)
        self.assertEqual(ledger.remaining_micro_usd(), 1_000)
        self.assertEqual(len(recorded), 3)

        summary = ledger.to_dict()
        self.assertEqual(summary["total_usd"], 0.019)
        self.assertEqual(summary["budget_cap_usd"], 0.02)
        self.assertEqual(summary["remaining_usd"], 0.001)
        self.assertTrue(summary["budget_stopped"])

    def test_plan_json_matches_code_prices(self) -> None:
        plan_path = _PROJECT_ROOT / ".actor" / "pay_per_event_plan.json"
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan_map = {e["eventName"]: e["priceMicroUsd"] for e in plan["events"]}
        self.assertEqual(plan_map, PPE_PRICES_MICRO_USD)


if __name__ == "__main__":
    unittest.main()
