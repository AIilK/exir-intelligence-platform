"""Unit tests for Package 7 P02 KPI pillars, ROI model, and readiness gates."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.services.p02.access import Config
from app.services.p02.fixtures import seed
from app.services.p02.kpi_roi import build_kpi_roi
from app.services.p02.store import Store
from app.services.p02.workspace import Workspace


def _ws(tmp: Path, *, seeded: bool = True, mode: str = "fixture"):
    db_path = tmp / "p02.sqlite3"
    grants_path = tmp / "grants.json"
    grants_path.write_text(
        json.dumps({
            "mode": mode,
            "users": {
                "10": {
                    "role": "hybrid",
                    "scopes": {"k:1": ["read", "work", "assign", "draft"], "k:8": ["read", "work", "assign", "draft"], "r:780": ["read", "work"]},
                    "fields": ["customer", "approval_actor", "quantities"],
                }
            },
        }),
        encoding="utf-8",
    )
    store = Store(db_path, mode)
    store.initialize()
    if seeded:
        seed(store)
    cfg = Config(mode=mode, database=db_path, grants=grants_path)
    reg = cfg.registry()
    return Workspace(store, cfg, reg[10], reg, lambda ids: set(ids), lambda ids: {10: "کاربر تست"})


class KpiRoiAndReadinessTest(unittest.TestCase):
    def test_kpi_roi_computes_metrics_and_scales_with_assumptions(self):
        with TemporaryDirectory() as d, patch.dict("os.environ", {"P02_UI_ENABLED": "1", "P02_FIXTURE_ENABLED": "1", "P02_CUSTOMER_ENABLED": "1", "P02_WORKFLOW_ENABLED": "1"}):
            ws = _ws(Path(d), seeded=True, mode="fixture")
            out1 = build_kpi_roi(ws, include_live=True, minutes_per_approval=5.0, minutes_per_followup=10.0, minutes_per_draft=15.0, hourly_cost_toman=200_000, shortage_recovery_pct=10.0)
            out2 = build_kpi_roi(ws, include_live=True, minutes_per_approval=10.0, minutes_per_followup=20.0, minutes_per_draft=30.0, hourly_cost_toman=400_000, shortage_recovery_pct=20.0)

            self.assertEqual(out1["kpis"]["shortage_sku_count"], 3)
            self.assertGreater(out1["roi"]["estimated_total_impact_toman"], 0)
            self.assertAlmostEqual(out2["roi"]["estimated_minutes_saved"], out1["roi"]["estimated_minutes_saved"] * 2, places=1)
            self.assertEqual(out2["roi"]["estimated_recoverable_shortage_toman"], out1["roi"]["estimated_recoverable_shortage_toman"] * 2)

    def test_empty_store_zero_denominators_and_readiness_flags(self):
        with TemporaryDirectory() as d, patch.dict("os.environ", {"P02_UI_ENABLED": "1", "P02_FIXTURE_ENABLED": "1", "EXIR_P02_CONTROLLED_RUNTIME": "1"}):
            ws = _ws(Path(d), seeded=False, mode="fixture")
            out = build_kpi_roi(ws, include_live=False)
            self.assertIsNone(out["kpis"]["task_closure_rate_pct"])
            self.assertIsNone(out["kpis"]["avg_resolution_hours"])
            self.assertIsNone(out["kpis"]["feed_health_pct"])
            checks = {c["key"]: c for c in out["readiness"]["checks"]}
            self.assertEqual(checks["production_host_mode"]["status"], "warn")
            self.assertIn("پیش‌نمایش", checks["production_host_mode"]["detail"])


if __name__ == "__main__":
    unittest.main()
