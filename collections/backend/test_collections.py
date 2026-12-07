"""Unit and integration tests for the standalone Receivables Collections backend."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from db import SYSTEM_OUTCOMES, init_db
from finance_client import FinanceApiError, FinanceClient
from service import CollectionsService, ConflictError


class CollectionsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_collections.db"
        init_db(self.db_path)
        self.svc = CollectionsService(self.db_path)
        self.user = {"id": 1, "username": "ali_c", "full_name": "علی کارشناس"}

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_01_system_outcomes_seeded(self) -> None:
        items = self.svc.list_outcomes(include_inactive=True)
        codes = {i["code"] for i in items}
        expected = {o["code"] for o in SYSTEM_OUTCOMES}
        self.assertEqual(codes, expected)
        self.assertEqual(len(items), 9)  # 8 official + other

    def test_02_custom_outcome_and_snapshot_preservation(self) -> None:
        created = self.svc.create_custom_outcome(
            {
                "label": "اختلاف قیمت فاکتور",
                "category": "custom",
                "default_workflow_status": "in_progress",
                "fields": [{"key": "invoice_no", "label": "شماره فاکتور", "type": "text"}],
            },
            self.user,
        )
        code = created["code"]
        self.assertFalse(created["is_system"])
        self.assertTrue(any(o["code"] == code for o in self.svc.list_outcomes(include_inactive=False)))

        opened = self.svc.get_or_create_case(
            {
                "source_system": "karamad",
                "external_ref": "99001",
                "customer_name": "داروخانه نمونه",
                "debt_rial": 50_000_000,
            },
            self.user,
        )
        case_id = opened["case"]["id"]
        self.svc.create_followup_action(
            case_id,
            {
                "channel": "call",
                "outcomes": [{"outcome_code": code, "details": {"invoice_no": "F-12"}}],
            },
            self.user,
        )

        # Rename / deactivate custom outcome
        self.svc.update_custom_outcome(code, {"label": "عنوان جدید", "is_active": False}, self.user)
        self.assertFalse(any(o["code"] == code for o in self.svc.list_outcomes(include_inactive=False)))

        # Historical snapshot must preserve the label recorded at action time
        detail = self.svc.get_case_detail(case_id)
        self.assertEqual(detail["actions"][0]["outcomes"][0]["outcome_label"], "اختلاف قیمت فاکتور")

    def test_03_atomic_multi_outcome_promise_task_and_idempotency(self) -> None:
        opened = self.svc.get_or_create_case(
            {
                "source_system": "karamad",
                "external_ref": "12345",
                "customer_code": "C-100",
                "customer_name": "پخش آلفا",
                "branch_id": 2,
                "branch_name": "تهران",
                "debt_rial": 120_000_000,
                "returned_rial": 20_000_000,
            },
            self.user,
        )
        case_id = opened["case"]["id"]
        payload = {
            "idempotency_key": "req-abc-123",
            "channel": "call",
            "note": "مشتری چک داده ولی هنوز صیادی و سیستم ثبت نشده",
            "outcomes": [
                {"outcome_code": "cheque_no_sayadi", "details": {"cheque_no": "CH-77"}},
                {"outcome_code": "cheque_branch_unregistered", "details": {"cheque_no": "CH-77", "branch_name": "تهران"}},
            ],
            "promise": {
                "promise_type": "sayadi_registration",
                "amount_rial": 20_000_000,
                "due_date": "2026-12-10",
                "note": "ثبت صیادی تا فردا",
            },
            "next_task": {
                "title": "چک کردن ثبت صیادی CH-77",
                "due_date": "2026-12-10",
            },
        }
        res1 = self.svc.create_followup_action(case_id, payload, self.user)
        self.assertFalse(res1["duplicate"])
        res2 = self.svc.create_followup_action(case_id, payload, self.user)
        self.assertTrue(res2["duplicate"])

        detail = self.svc.get_case_detail(case_id)
        self.assertEqual(len(detail["actions"]), 1)
        self.assertEqual(len(detail["actions"][0]["outcomes"]), 2)
        self.assertEqual(len(detail["promises"]), 1)
        self.assertEqual(len(detail["tasks"]), 1)
        self.assertEqual(detail["case"]["workflow_status"], "pending_finance_review")

    def test_04_return_conflict_and_other_validation(self) -> None:
        opened = self.svc.get_or_create_case(
            {"source_system": "rahkaran", "external_ref": "R-55", "customer_name": "شرکت بتا"},
            self.user,
        )
        case_id = opened["case"]["id"]

        with self.assertRaises(ValueError):
            self.svc.create_followup_action(
                case_id,
                {
                    "channel": "call",
                    "outcomes": [
                        {"outcome_code": "goods_returned", "details": {"invoice_no": "INV-10"}},
                        {"outcome_code": "goods_returning", "details": {"invoice_no": "INV-10"}},
                    ],
                },
                self.user,
            )

        with self.assertRaises(ValueError):
            self.svc.create_followup_action(
                case_id,
                {
                    "channel": "call",
                    "outcomes": [{"outcome_code": "other", "custom_title": "فقط عنوان", "details": {}}],
                },
                self.user,
            )

        res = self.svc.create_followup_action(
            case_id,
            {
                "channel": "call",
                "outcomes": [
                    {
                        "outcome_code": "other",
                        "custom_title": "بسته بودن داروخانه",
                        "custom_description": "داروخانه به دلیل تغییر مالکیت موقتا بسته است",
                        "details": {},
                    }
                ],
            },
            self.user,
        )
        self.assertEqual(res["detail"]["actions"][0]["outcomes"][0]["custom_title"], "بسته بودن داروخانه")

    def test_05_optimistic_locking_on_case_update(self) -> None:
        opened = self.svc.get_or_create_case(
            {"source_system": "karamad", "external_ref": "777", "customer_name": "مشتری قفل"},
            self.user,
        )
        case_id = opened["case"]["id"]
        v1 = opened["case"]["version"]
        self.svc.update_case(case_id, {"version": v1, "priority": "high"}, self.user)
        with self.assertRaises(ConflictError):
            self.svc.update_case(case_id, {"version": v1, "priority": "low"}, self.user)

    def test_06_stale_snapshot_fallback(self) -> None:
        client = FinanceClient(base_url="http://127.0.0.1:1", db_path=self.db_path, timeout=0.5)
        sample = {"karamad": {"open_account_receivable_rial": 1000, "branches": []}, "rahkaran": {"customers": []}}
        client._save_snapshot("receivables_summary", sample)

        res = client.fetch_receivables_summary("dummy-token")
        self.assertTrue(res["is_stale"])
        self.assertEqual(res["source"], "cache")
        self.assertEqual(res["data"]["karamad"]["open_account_receivable_rial"], 1000)


if __name__ == "__main__":
    unittest.main()
