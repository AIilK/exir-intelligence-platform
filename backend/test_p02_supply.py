"""Unit tests for Finance P02 full-branch /supply-tracking API & authorization guards."""

from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.api.v1 import p02
from app.services.p02.access import Config, Grant
from app.services.p02.store import Store
from app.services.p02.workspace import Workspace


def _make_ws(tmp: Path, *, mode: str = "fixture", scopes=None):
    db_path = tmp / "p02.sqlite3"
    grants_path = tmp / "grants.json"
    grants_path.write_text(json.dumps({"mode": mode, "users": {}}), encoding="utf-8")
    Store(db_path, mode).initialize()
    sc_list = scopes if scopes is not None else ["k:1", "k:8", "k:12", "r:780"]
    sc_map = {sc: ["read", "work"] for sc in sc_list}
    grant = Grant(user_id=10, role="hybrid", scopes=sc_map, fields=frozenset(["customer", "quantities"]))
    cfg = Config(mode=mode, database=db_path, grants=grants_path)
    return Workspace(Store(db_path, mode), cfg, grant, {10: grant}, lambda ids: set(ids), lambda ids: {10: "کاربر تست"})


class FinanceSupplyTrackingTest(unittest.TestCase):
    def test_fixture_returns_all_statuses_and_sku_breakdown(self):
        with TemporaryDirectory() as d, patch.dict("os.environ", {"P02_UI_ENABLED": "1", "P02_FIXTURE_ENABLED": "1"}):
            ws = _make_ws(Path(d), mode="fixture")
            res = p02.supply_tracking(ws, date_from=date(2026, 12, 1), date_to=date(2026, 12, 15))
            self.assertEqual(res["summary"]["total_orders"], 3)
            self.assertEqual(res["status_counts"]["complete"], 1)
            self.assertEqual(res["status_counts"]["no_karamad"], 1)
            self.assertEqual(res["status_counts"]["pending_both"], 1)

            filtered = p02.supply_tracking(ws, date_from=date(2026, 12, 1), date_to=date(2026, 12, 15), status="no_karamad")
            self.assertEqual([r["order_id"] for r in filtered["rows"]], [9003])

            skus = p02.supply_tracking_skus(ws, 9001)
            self.assertEqual(skus["order_no"], "33177")
            self.assertEqual(len(skus["skus"]), 2)
            self.assertEqual(skus["total_remaining_qty"], 40.0)

            with self.assertRaises(HTTPException) as ctx:
                p02.supply_tracking_skus(ws, 999999)
            self.assertEqual(ctx.exception.status_code, 404)

    def test_pilot_delegates_to_exit_voucher_service_and_enforces_scope_and_window(self):
        sample_report = {
            "from_date": "2026-11-15",
            "from_date_jalali": "1405/08/24",
            "to_date": "2026-12-15",
            "generated_at_jalali": "1405/09/24",
            "rows": [
                {
                    "order_id": 101, "order_no": "5001", "order_date_iso": "2026-12-12", "order_date_jalali": "1405/09/21",
                    "order_state": 2, "order_state_label": "تأییدشده", "order_desc": "", "region": "اصفهان",
                    "customer_name": "هیبرید اصفهان", "store_name": "مرکزی", "sku_count": 2, "ordered_qty": 50.0,
                    "voucher_nos": [], "voucher_no_display": "", "has_invoice": False, "invoice_nos": [], "invoice_no_display": "",
                    "invoice_date_iso": "", "invoice_date_jalali": "", "invoice_net_rial": 0,
                    "has_karamad": False, "karamad_id": None, "karamad_code": None, "karamad_branch": "",
                    "karamad_date_iso": "", "karamad_date_jalali": "", "karamad_net_rial": 0,
                    "days_order_to_invoice": None, "days_order_to_karamad": None, "days_invoice_to_karamad": None,
                    "match_method": "", "match_label": "—", "status": "pending_both", "status_label": "بدون فاکتور و کارآمد",
                },
                {
                    "order_id": 102, "order_no": "5002", "order_date_iso": "2026-12-10", "order_date_jalali": "1405/09/19",
                    "order_state": 3, "order_state_label": "در حال استفاده", "order_desc": "", "region": "گیلان",
                    "customer_name": "هیبرید گیلان", "store_name": "مرکزی", "sku_count": 1, "ordered_qty": 20.0,
                    "voucher_nos": ["44"], "voucher_no_display": "44", "has_invoice": True, "invoice_nos": ["99"], "invoice_no_display": "99",
                    "invoice_date_iso": "2026-12-11", "invoice_date_jalali": "1405/09/20", "invoice_net_rial": 1000,
                    "has_karamad": True, "karamad_id": 1, "karamad_code": 2, "karamad_branch": "هیبرید گیلان",
                    "karamad_date_iso": "2026-12-12", "karamad_date_jalali": "1405/09/21", "karamad_net_rial": 1000,
                    "days_order_to_invoice": 1, "days_order_to_karamad": 2, "days_invoice_to_karamad": 1,
                    "match_method": "invoice_no", "match_label": "شماره فاکتور", "status": "complete", "status_label": "تکمیل‌شده",
                },
            ],
        }
        sample_skus = {
            "order_id": 102, "order_no": "5002", "order_date_jalali": "1405/09/19",
            "order_state_label": "در حال استفاده", "customer_name": "هیبرید گیلان", "region": "گیلان",
            "store_name": "مرکزی", "order_desc": "", "sku_count": 1,
            "total_ordered_qty": 20.0, "total_issued_qty": 20.0, "total_remaining_qty": 0.0,
            "skus": [{"row_no": 1, "detail_id": 10, "part_code": "P1", "part_name": "کالا", "ordered_qty": 20.0, "issued_qty": 20.0, "remaining_qty": 0.0}],
        }

        class _FakeService:
            def report(self, **kwargs):
                return sample_report

            def order_skus(self, order_id):
                if order_id == 102:
                    return sample_skus
                raise KeyError("missing")

        with TemporaryDirectory() as d, patch.dict("os.environ", {
            "P02_UI_ENABLED": "1",
            "P02_PILOT_APPROVED": "1",
            "P02_RAHKARAN_ENABLED": "1",
        }), patch(
            "app.services.hybrid_exit_voucher_tracking_service.HybridExitVoucherTrackingService",
            return_value=_FakeService(),
        ):
            # Scoped to k:8 (اصفهان) -> only sees اصفهان, NOT گیلان
            ws_scoped = _make_ws(Path(d), mode="pilot", scopes=["k:8"])
            scoped = p02.supply_tracking(ws_scoped, date_from=date(2026, 11, 15), date_to=date(2026, 12, 15))
            self.assertEqual([r["order_id"] for r in scoped["rows"]], [101])
            self.assertEqual(scoped["regions"], ["اصفهان"])
            with self.assertRaises(HTTPException) as ctx403:
                p02.supply_tracking_skus(ws_scoped, 102)
            self.assertEqual(ctx403.exception.status_code, 403)

            # Full manager (15+ k: scopes) sees ALL regions
            all_k = [f"k:{i}" for i in range(1, 19)]
            ws_full = _make_ws(Path(d), mode="pilot", scopes=all_k)
            full = p02.supply_tracking(ws_full, date_from=date(2026, 11, 15), date_to=date(2026, 12, 15), search="5002")
            self.assertEqual([r["order_id"] for r in full["rows"]], [102])
            self.assertEqual(p02.supply_tracking_skus(ws_full, 102)["order_no"], "5002")

            # Window > 90 days rejected with 422
            with self.assertRaises(HTTPException) as ctx422:
                p02.supply_tracking(ws_full, date_from=date(2026, 8, 1), date_to=date(2026, 12, 15))
            self.assertEqual(ctx422.exception.status_code, 422)

            # Disabled capability -> 403
            with patch.dict("os.environ", {"P02_RAHKARAN_ENABLED": "0"}):
                with self.assertRaises(HTTPException) as ctx_dis:
                    p02.supply_tracking(ws_full, date_from=date(2026, 12, 1), date_to=date(2026, 12, 15))
                self.assertEqual(ctx_dis.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
