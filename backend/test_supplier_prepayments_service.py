"""Tests for SupplierPrepaymentsService parsing, regexes, and Excel export."""

from __future__ import annotations

import unittest
from io import BytesIO
from unittest.mock import patch

from openpyxl import load_workbook

from app.services.supplier_prepayments_service import (
    ATTACHMENT_ENTITY_LABELS,
    INVENTORY_VOIDED,
    PRC_DOC_VOIDED,
    PRC_INVOICE_VOIDED,
    SupplierPrepaymentsService,
    extract_proforma_refs,
    parse_foreign_dl4,
)


class TestSupplierPrepaymentsService(unittest.TestCase):
    def test_attachment_entity_labels(self):
        self.assertEqual(ATTACHMENT_ENTITY_LABELS[419], "دستور پرداخت")
        self.assertEqual(ATTACHMENT_ENTITY_LABELS[735], "پیش‌فاکتور / پیشنهاد")
        self.assertEqual(ATTACHMENT_ENTITY_LABELS[747], "فاکتور خرید")

    def test_get_attachment_mime_and_bytes(self):
        class FakeConn:
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def execute(self, *a, **kw):
                class Res:
                    def mappings(self):
                        return self
                    def first(self):
                        return {"AttachmentID": 10, "Title": "فاکتور", "FileName": "inv.pdf", "FileContents": b"%PDF-1.4"}
                return Res()
        class FakeEng:
            def connect(self):
                return FakeConn()
        att = SupplierPrepaymentsService(engine=FakeEng()).get_attachment(10)
        self.assertEqual(att["content_type"], "application/pdf")
        self.assertEqual(att["content"], b"%PDF-1.4")

    def test_extract_proforma_refs_variants(self):
        self.assertEqual(extract_proforma_refs("پرداخت الباقی پ ف 231 - بابت تیوب آلومینیومی"), ["231"])
        self.assertEqual(extract_proforma_refs("پرداخت پ ف 1404513 - بابت لیبل اکسیدان"), ["1404513"])
        self.assertEqual(extract_proforma_refs("پرداخت 30% ش ف 140508130 - بابت استند"), ["140508130"])
        self.assertEqual(extract_proforma_refs("پرداخت ۶۰% پیش فاکتور ۹۷۲ - پ.ف ۱۴۰۰/۱۲"), ["972", "1400/12"])
        self.assertEqual(extract_proforma_refs("PI: AZAR-110-137 و پ ف 231 و پ ف 231"), ["AZAR-110-137", "231"])
        self.assertEqual(extract_proforma_refs("هزینه ناهار پرسنل"), [])

    def test_parse_foreign_dl4_titles(self):
        p1 = parse_foreign_dl4("shandong zhi-PI:azar-110-137-cetearath-25-25/000kg-63000eur-اکسیر")
        self.assertTrue(p1["pi_number"].startswith("azar-110-137"))
        self.assertEqual(p1["weight_kg"], "25/000")
        self.assertEqual(p1["foreign_amount"], "63000")
        self.assertEqual(p1["currency"], "EUR")
        self.assertEqual(p1["company"], "اکسیر")

        p2 = parse_foreign_dl4(
            "kalekimya-PI :2024000680-potassium persulfate-24150kg-49522 Dollar-کادوس-اصلی-ش ثبت سفارش 73845811"
        )
        self.assertTrue(p2["pi_number"].startswith("2024000680"))
        self.assertEqual(p2["registration_no"], "73845811")
        self.assertEqual(p2["weight_kg"], "24150")
        self.assertEqual(p2["foreign_amount"], "49522")
        self.assertEqual(p2["currency"], "USD")
        self.assertEqual(p2["company"], "کادوس")

    def test_workbook_generation_with_stubbed_service(self):
        svc = SupplierPrepaymentsService(engine=object())
        dom_payload = {
            "suppliers": [
                {
                    "dl_code": "130587",
                    "dl_id": None,
                    "supplier_name": "سبز گلشن - آریانپور",
                    "balance_rial": 104_524_917_200,
                    "debit_rial": 602_902_983_100,
                    "credit_rial": 498_378_065_900,
                    "payment_count": 23,
                    "payment_rial": 559_171_889_100,
                    "open_cheque_count": 10,
                    "open_cheque_rial": 50_000_000_000,
                    "proforma_refs": ["231", "972"],
                    "order_count": 25,
                    "ordered_qty": 1000.0,
                    "permanent_receipt_count": 50,
                    "temp_receipt_count": 4,
                    "unposted_receipt_count": 2,
                    "invoice_count": 0,
                    "invoice_rial": 0.0,
                    "status_label": "ورود خورده · بدون فاکتور/سند",
                }
            ]
        }
        for_payload = {
            "orders": [
                {
                    "dl4_code": "750975",
                    "dl4_title": "shandong zhi-PI:azar-110-137-63000eur-اکسیر",
                    "dl5_code": "760062",
                    "dl5_title": "cetearath -25",
                    "pi_number": "azar-110-137",
                    "registration_no": "73937605",
                    "weight_kg": "25/000",
                    "foreign_amount": "63000",
                    "currency": "EUR",
                    "company": "اکسیر",
                    "debit_rial": 194_831_941_089,
                    "credit_rial": 0.0,
                    "balance_rial": 194_831_941_089,
                    "first_date_jalali": "1405/02/10",
                    "last_date_jalali": "1405/08/15",
                    "days_open": 180,
                    "status_label": "باز · بدون تسویه",
                }
            ]
        }
        with patch.object(svc, "domestic", return_value=dom_payload), patch.object(svc, "foreign", return_value=for_payload):
            buf: BytesIO = svc.workbook(scope="all")

        wb = load_workbook(buf)
        self.assertEqual(
            wb.sheetnames,
            [
                "پیش‌پرداخت داخلی (۵۱۱۰۰۲)",
                "چک‌های در جریان تامین‌کنندگان",
                "سفارشات خارجی (۱۲۱۰۰۶)",
            ],
        )
        self.assertEqual(wb["پیش‌پرداخت داخلی (۵۱۱۰۰۲)"].max_row, 2)
        self.assertEqual(wb["سفارشات خارجی (۱۲۱۰۰۶)"].max_row, 2)

    def test_procurement_document_detail_invalid_and_mocked(self):
        from datetime import date

        svc = SupplierPrepaymentsService(engine=object())
        with self.assertRaises(ValueError):
            svc.procurement_document_detail("unknown_type", 1)

        class _FakeResult:
            def __init__(self, rows):
                self._rows = rows

            def mappings(self):
                return self

            def first(self):
                return self._rows[0] if self._rows else None

            def all(self):
                return self._rows

        class _FakeConn:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, stmt, params=None):
                sql = str(stmt)
                if "FROM PRC3.Inquiry i" in sql:
                    return _FakeResult([{
                        "InquiryID": 55,
                        "Number": "942",
                        "InquiryDate": date(2026, 5, 14),
                        "InquiryDeadLineDate": date(2026, 5, 20),
                        "State": 8,
                        "Description": "استعلام تیوپ",
                        "CreatorName": "کاربر تست",
                    }])
                if "FROM PRC3.InquiryItem ii" in sql:
                    return _FakeResult([{
                        "RowNumber": 1,
                        "PartCode": "3110801015",
                        "PartName": "تیوپ خمیر دندان 60 میل",
                        "UnitName": "عدد",
                        "Quantity": 33048.0,
                        "MajorUnitQuantity": 33048.0,
                        "Description": "فوری",
                    }])
                return _FakeResult([])

        class _FakeEngine:
            def connect(self):
                return _FakeConn()

        svc2 = SupplierPrepaymentsService(engine=_FakeEngine())
        with patch.object(svc2, "_load_notes_and_attachments", return_value=([], [], {})):
            res = svc2.procurement_document_detail("inquiry", 55)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["doc_type"], "inquiry")
        self.assertEqual(res["header"]["number"], "942")
        self.assertEqual(len(res["items"]), 1)
        self.assertEqual(res["items"][0]["part_code"], "3110801015")
        self.assertEqual(res["items"][0]["quantity"], 33048.0)

    def test_voided_constants_and_temp_to_perm_receipt_sql(self):
        import inspect
        import app.services.supplier_prepayments_service as mod

        self.assertEqual(INVENTORY_VOIDED, 3)
        self.assertEqual(PRC_INVOICE_VOIDED, 4)
        self.assertEqual(PRC_DOC_VOIDED, (5, 6))

        src = inspect.getsource(mod)
        # Ensure PRC3.Invoice never filters State <> 3 (3 is Confirmed in PRC3.Invoice)
        self.assertNotIn("i.State <> {VOIDED}", src)
        self.assertNotIn("o.State <> {VOIDED}", src)
        self.assertNotIn("d.State <> {VOIDED}", src)
        self.assertNotIn("q.State <> {VOIDED}", src)
        # Ensure 2-hop temp->perm receipt traversal is present in domestic_detail
        self.assertIn("ivi1.ReferenceType = 1 AND ivi1.ReferenceRef = ivi0.InventoryVoucherItemID", src)


if __name__ == "__main__":
    unittest.main()
