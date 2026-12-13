"""Unit and integration tests for the standalone Receivables Collections backend."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from auth_store import AuthStore
from db import SYSTEM_OUTCOMES, init_db
from excel_export import build_receivables_excel, build_report_excel
from finance_client import FinanceApiError, FinanceClient
from main import reconcile_finance_summary
from service import (
    CollectionsService,
    ConflictError,
    compute_auto_priority,
    group_debt_by_month,
)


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

    def test_07_reconcile_finance_summary_net_credit_and_return_split(self) -> None:
        raw = {
            "karamad": {
                "open_account_receivable_rial": 900_000_000.0,
                "gross_open_account_receivable_rial": 1_000_000_000.0,
                "customer_credit_rial": 100_000_000.0,
                "balance_rial": 850_000_000.0,
                "returned_rial": 50_000_000.0,
                "branches": [
                    {
                        "branch_id": 1,
                        "branch_name": "تهران",
                        "debt_rial": 900_000_000.0,
                        "gross_debt_rial": 1_000_000_000.0,
                        "credit_rial": 100_000_000.0,
                        "balance_rial": 850_000_000.0,
                        "returned_rial": 50_000_000.0,
                        "debtor_count": 10,
                    }
                ],
            },
            "karamad_return_report": {
                "remaining_rial": 80_000_000.0,
                "in_ledger_rial": 60_000_000.0,
                "outside_ledger_rial": 20_000_000.0,
                "rows": [
                    {
                        "branch_id": 1,
                        "branch_name": "تهران",
                        "remaining_rial": 80_000_000.0,
                        "in_ledger_rial": 60_000_000.0,
                    }
                ],
            },
            "rahkaran": {
                "balance_rial": 400_000_000.0,
                "returned_rial": 30_000_000.0,
            },
        }
        reconciled = reconcile_finance_summary(raw)
        k = reconciled["karamad"]
        self.assertEqual(k["balance_rial"] + k["returned_rial"], k["open_account_receivable_rial"])
        self.assertEqual(k["returned_rial"], 60_000_000.0)
        self.assertEqual(k["balance_rial"], 840_000_000.0)
        self.assertEqual(k["returned_outside_ledger_rial"], 20_000_000.0)
        self.assertEqual(k["branches"][0]["returned_rial"], 60_000_000.0)
        self.assertEqual(k["branches"][0]["balance_rial"], 840_000_000.0)

        totals = reconciled["totals"]
        self.assertEqual(totals["karamad_net_rial"], 900_000_000.0)
        self.assertEqual(totals["karamad_gross_rial"], 1_000_000_000.0)
        self.assertEqual(totals["karamad_credit_rial"], 100_000_000.0)
        self.assertEqual(totals["rahkaran_total_rial"], 430_000_000.0)
        self.assertEqual(totals["grand_total_rial"], 1_330_000_000.0)

    def test_08_exclude_online_and_chain_channels(self) -> None:
        raw = {
            "karamad": {
                "open_account_receivable_rial": 600_000_000.0,
                "gross_open_account_receivable_rial": 650_000_000.0,
                "customer_credit_rial": 50_000_000.0,
                "balance_rial": 580_000_000.0,
                "returned_rial": 20_000_000.0,
                "branches": [
                    {
                        "branch_id": 1,
                        "branch_name": "هیبرید تهران",
                        "debt_rial": 200_000_000.0,
                        "gross_debt_rial": 220_000_000.0,
                        "credit_rial": 20_000_000.0,
                        "balance_rial": 190_000_000.0,
                        "returned_rial": 10_000_000.0,
                        "debtor_count": 20,
                    },
                    {
                        "branch_id": 3,
                        "branch_name": "زنجیره ای",
                        "debt_rial": 250_000_000.0,
                        "gross_debt_rial": 270_000_000.0,
                        "credit_rial": 20_000_000.0,
                        "balance_rial": 245_000_000.0,
                        "returned_rial": 5_000_000.0,
                        "debtor_count": 15,
                    },
                    {
                        "branch_id": 19,
                        "branch_name": "اینترنتی",
                        "debt_rial": 150_000_000.0,
                        "gross_debt_rial": 160_000_000.0,
                        "credit_rial": 10_000_000.0,
                        "balance_rial": 145_000_000.0,
                        "returned_rial": 5_000_000.0,
                        "debtor_count": 8,
                    },
                ],
            },
            "rahkaran": {
                "balance_rial": 300_000_000.0,
                "returned_rial": 10_000_000.0,
                "customers": [
                    {"code": "101", "name": "شرکت پخش پارس", "balance_rial": 200_000_000.0, "returned_rial": 10_000_000.0},
                    {"code": "102", "name": "فروشگاه اینترنتی دیجی", "balance_rial": 70_000_000.0, "returned_rial": 0.0},
                    {"code": "103", "name": "فروشگاه زنجیره ای رفاه", "balance_rial": 30_000_000.0, "returned_rial": 0.0},
                ],
            },
        }
        reconciled = reconcile_finance_summary(raw)
        self.assertEqual([b["branch_id"] for b in reconciled["karamad"]["branches"]], [1])
        self.assertEqual(reconciled["karamad"]["open_account_receivable_rial"], 200_000_000.0)
        self.assertEqual(reconciled["karamad"]["customer_credit_rial"], 20_000_000.0)
        self.assertEqual(len(reconciled["rahkaran"]["customers"]), 1)
        self.assertEqual(reconciled["rahkaran"]["balance_rial"], 200_000_000.0)
        self.assertEqual(reconciled["totals"]["grand_total_rial"], 410_000_000.0)

    def test_09_local_users_roles_and_sessions(self) -> None:
        store = AuthStore(self.db_path)
        admin = store.sync_exir_user(
            {"username": "sysadmin", "full_name": "مدیر سیستم", "is_admin": True},
            exir_token="tok-exir-admin",
            modules=["management"],
        )
        self.assertEqual(admin["role"], "admin")
        self.assertEqual(store.get_finance_bridge_token(), "tok-exir-admin")

        fm = store.create_local_user(
            username="mali_mgr",
            full_name="رضا مدیر مالی",
            password="secret123",
            role="finance_manager",
            actor_username="sysadmin",
        )
        officer = store.create_local_user(
            username="sara_col",
            full_name="سارا کارشناس وصول",
            password="secret123",
            role="officer",
            actor_username="sysadmin",
        )
        self.assertEqual(fm["role_label"], "مدیر مالی")
        self.assertEqual(officer["role_label"], "کارشناس وصول")

        authed = store.authenticate_local("sara_col", "secret123")
        self.assertIsNotNone(authed)
        self.assertEqual(authed["full_name"], "سارا کارشناس وصول")
        self.assertIsNone(store.authenticate_local("sara_col", "wrong"))

        raw_tok = store.create_session(authed["id"])
        sess = store.get_session_user(raw_tok)
        self.assertEqual(sess["user"]["username"], "sara_col")

        # Cannot deactivate or demote the last active admin
        with self.assertRaises(ValueError):
            store.update_user(admin["id"], is_active=False)
        with self.assertRaises(ValueError):
            store.update_user(admin["id"], role="officer")

        # Finance manager review workflow
        opened = self.svc.get_or_create_case(
            {"source_system": "karamad", "external_ref": "555", "customer_name": "مشتری بررسی مالی"},
            officer,
        )
        cid = opened["case"]["id"]
        self.svc.create_followup_action(
            cid,
            {"channel": "call", "outcomes": [{"outcome_code": "transfer_hybrid_account", "details": {}}]},
            officer,
        )
        reviewed = self.svc.finance_review_case(cid, "approve", "تأیید واریز", fm)
        self.assertEqual(reviewed["case"]["workflow_status"], "closed")

    def test_10_import_exir_user_and_preserve_assigned_role(self) -> None:
        store = AuthStore(self.db_path)
        imported = store.upsert_exir_member(
            username="mali_exir",
            full_name="مدیر مالی اکسیر",
            role="finance_manager",
            actor_username="sadaf",
        )
        self.assertEqual(imported["role"], "finance_manager")
        self.assertEqual(imported["auth_source"], "exir")

        # Simulate login via Exir where user happens to have is_admin=True on the main dashboard;
        # Collections role must stay finance_manager.
        synced = store.sync_exir_user(
            {"username": "mali_exir", "full_name": "مدیر مالی اکسیر", "is_admin": True},
            exir_token="tok-mali",
            modules=["management"],
        )
        self.assertEqual(synced["role"], "finance_manager")

    def test_11_search_by_phone_and_branch_name(self) -> None:
        raw = [
            {
                "source_system": "karamad",
                "external_ref": "1001",
                "customer_code": "C1",
                "customer_name": "گالری آرنیکا",
                "branch_name": "هیبرید تهران",
                "mobile": "09121234567",
                "tel": "2270452",
                "debt_rial": 50_000_000,
                "returned_cheque_rial": 0,
            },
            {
                "source_system": "karamad",
                "external_ref": "1002",
                "customer_code": "C2",
                "customer_name": "گالری عسل",
                "branch_name": "هیبرید اصفهان",
                "mobile": "09139998877",
                "tel": "3220011",
                "debt_rial": 30_000_000,
                "returned_cheque_rial": 0,
            },
        ]
        by_mobile = self.svc.merge_and_filter_customers(source_system="karamad", raw_customers=raw, search="0912123")
        self.assertEqual(by_mobile["total"], 1)
        self.assertEqual(by_mobile["items"][0]["external_ref"], "1001")

        by_tel = self.svc.merge_and_filter_customers(source_system="karamad", raw_customers=raw, search="3220011")
        self.assertEqual(by_tel["total"], 1)
        self.assertEqual(by_tel["items"][0]["external_ref"], "1002")

        by_branch = self.svc.merge_and_filter_customers(source_system="karamad", raw_customers=raw, search="اصفهان")
        self.assertEqual(by_branch["total"], 1)
        self.assertEqual(by_branch["items"][0]["external_ref"], "1002")

    def test_12_sort_by_oldest_receivable_date(self) -> None:
        raw = [
            {
                "source_system": "karamad",
                "external_ref": "A",
                "customer_name": "جدید",
                "oldest_unpaid_invoice_date_jalali": "1405/08/10",
                "debt_rial": 90_000_000,
                "returned_cheque_rial": 0,
            },
            {
                "source_system": "karamad",
                "external_ref": "B",
                "customer_name": "بدون تاریخ",
                "oldest_unpaid_invoice_date_jalali": "",
                "debt_rial": 500_000_000,
                "returned_cheque_rial": 0,
            },
            {
                "source_system": "karamad",
                "external_ref": "C",
                "customer_name": "قدیمی",
                "oldest_unpaid_invoice_date_jalali": "1404/11/02",
                "debt_rial": 20_000_000,
                "returned_cheque_rial": 0,
            },
        ]
        res = self.svc.merge_and_filter_customers(
            source_system="karamad",
            raw_customers=raw,
            sort="oldest_date_asc",
        )
        self.assertEqual([r["external_ref"] for r in res["items"]], ["C", "A", "B"])

    def test_13_auto_priority_scoring_and_filter(self) -> None:
        today = date(2026, 12, 12)  # ~1405/09/21
        crit = compute_auto_priority(
            {
                "debt_rial": 1_200_000_000,
                "returned_cheque_rial": 150_000_000,
                "oldest_unpaid_invoice_date_jalali": "1405/01/15",
                "last_payment_date_jalali": "",
            },
            today=today,
        )
        self.assertEqual(crit["auto_priority"], "critical")
        self.assertGreaterEqual(crit["priority_score"], 65)

        low = compute_auto_priority(
            {
                "debt_rial": 10_000_000,
                "returned_cheque_rial": 0,
                "oldest_unpaid_invoice_date_jalali": "1405/09/18",
            },
            today=today,
        )
        self.assertEqual(low["auto_priority"], "low")

        zero = compute_auto_priority({"debt_rial": 0}, today=today)
        self.assertEqual(zero["priority_score"], 0)
        self.assertEqual(zero["auto_priority"], "low")

    def test_14_group_debt_by_month(self) -> None:
        slices = [
            {"kind": "invoice", "date_jalali": "1405/08/10", "amount_rial": 100_000},
            {"kind": "returned_cheque", "date_jalali": "1405/08/15", "amount_rial": 50_000},
            {"kind": "invoice", "date_jalali": "1405/06/01", "amount_rial": 200_000},
        ]
        grouped = group_debt_by_month(slices)
        self.assertEqual([g["month_key"] for g in grouped], ["1405/06", "1405/08"])
        self.assertEqual(grouped[1]["invoice_rial"], 100_000)
        self.assertEqual(grouped[1]["returned_cheque_rial"], 50_000)
        self.assertEqual(grouped[1]["total_rial"], 150_000)

    def test_15_sort_last_invoice_and_last_payment_empty_last(self) -> None:
        raw = [
            {
                "source_system": "karamad",
                "external_ref": "1",
                "customer_name": "الف",
                "last_invoice_date_jalali": "1405/07/01",
                "last_payment_date_jalali": "",
                "debt_rial": 100_000_000,
                "returned_cheque_rial": 0,
            },
            {
                "source_system": "karamad",
                "external_ref": "2",
                "customer_name": "ب",
                "last_invoice_date_jalali": "1405/09/01",
                "last_payment_date_jalali": "1405/09/10",
                "debt_rial": 50_000_000,
                "returned_cheque_rial": 0,
            },
            {
                "source_system": "karamad",
                "external_ref": "3",
                "customer_name": "ج",
                "last_invoice_date_jalali": "",
                "last_payment_date_jalali": "1405/05/01",
                "debt_rial": 200_000_000,
                "returned_cheque_rial": 0,
            },
        ]
        inv_desc = self.svc.merge_and_filter_customers(
            source_system="karamad", raw_customers=raw, sort="last_invoice_desc"
        )
        self.assertEqual([r["external_ref"] for r in inv_desc["items"]], ["2", "1", "3"])

        pay_asc = self.svc.merge_and_filter_customers(
            source_system="karamad", raw_customers=raw, sort="last_payment_asc"
        )
        self.assertEqual([r["external_ref"] for r in pay_asc["items"]], ["3", "2", "1"])

    def test_16_excel_export_receivables_and_reports(self) -> None:
        raw = [
            {
                "source_system": "karamad",
                "external_ref": "77",
                "customer_code": "K-77",
                "customer_name": "مشتری نمونه",
                "branch_name": "تهران",
                "debt_rial": 800_000_000,
                "returned_cheque_rial": 100_000_000,
                "oldest_unpaid_invoice_date_jalali": "1405/02/01",
                "last_invoice_date_jalali": "1405/08/10",
                "last_payment_date_jalali": "1405/07/01",
            }
        ]
        merged = self.svc.merge_and_filter_customers(
            source_system="karamad", raw_customers=raw, paginate=False
        )
        xlsx = build_receivables_excel(merged["items"], source="karamad", unit="toman")
        wb = load_workbook(BytesIO(xlsx))
        ws = wb["مطالبات"]
        self.assertTrue(ws.views.sheetView[0].rightToLeft)
        self.assertEqual(ws.cell(row=2, column=5).value, "مشتری نمونه")

        rep_xlsx = build_report_excel("by_date", {"events": []}, unit="toman")
        wb2 = load_workbook(BytesIO(rep_xlsx))
        self.assertIn("گزارش روزانه", wb2.sheetnames)

    def test_17_three_mode_reports_by_date_officer_customer(self) -> None:
        opened = self.svc.get_or_create_case(
            {
                "source_system": "karamad",
                "external_ref": "555",
                "customer_code": "C-555",
                "customer_name": "داروخانه پارسیان",
                "branch_name": "تهران",
                "debt_rial": 300_000_000,
            },
            self.user,
        )
        cid = opened["case"]["id"]
        self.svc.create_followup_action(
            cid,
            {
                "channel": "call",
                "occurred_at": "2026-12-12T10:00:00+00:00",
                "note": "پیگیری تلفنی انجام شد",
                "outcomes": [{"outcome_code": "delivered_unpaid", "details": {"invoice_no": "F-90"}}],
            },
            self.user,
        )

        by_date = self.svc.get_report_by_date("2026-12-12")
        self.assertEqual(by_date["selected_date"], "2026-12-12")
        self.assertTrue(any(e["kind"] == "followup" and e["case_id"] == cid for e in by_date["events"]))

        by_officer = self.svc.get_report_by_officer(username="ali_c", period="all")
        self.assertIsNotNone(by_officer["selected_officer"])
        self.assertEqual(by_officer["selected_officer"]["total_actions"], 1)
        self.assertEqual(len(by_officer["actions"]), 1)

        by_customer = self.svc.get_report_by_customer(search="پارسیان", case_id=cid)
        self.assertEqual(len(by_customer["customers"]), 1)
        self.assertIsNotNone(by_customer["detail"])
        self.assertTrue(any(t["kind"] == "followup" for t in by_customer["timeline"]))


if __name__ == "__main__":
    unittest.main()
