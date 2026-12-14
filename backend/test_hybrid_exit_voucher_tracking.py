from datetime import date
from io import BytesIO
from openpyxl import load_workbook

from app.services.hybrid_exit_voucher_tracking_service import HybridExitVoucherTrackingService


def _sample_data():
    return {
        "orders": [
            # Tier 1: matched by OrderNo (Persian digits in Karamad Description)
            {
                "OrderID": 101,
                "OrderNo": "31001",
                "OrderDate": date(2026, 11, 10),
                "OrderState": 4,
                "OrderDesc": "",
                "CustName": "هیبرید قزوین - جوو",
                "StoreName": "انبار مرکزی",
                "SkuCount": 2,
                "OrderedQty": 100,
            },
            # Tier 2: matched by Rahkaran InvoiceNo in SupplierFactorNo
            {
                "OrderID": 102,
                "OrderNo": "31002",
                "OrderDate": date(2026, 11, 12),
                "OrderState": 4,
                "OrderDesc": "",
                "CustName": "هیبرید البرز - وینا",
                "StoreName": "انبار مرکزی",
                "SkuCount": 4,
                "OrderedQty": 200,
            },
            # Tier 3: matched by Region + NetPrice
            {
                "OrderID": 103,
                "OrderNo": "31003",
                "OrderDate": date(2026, 11, 14),
                "OrderState": 3,
                "OrderDesc": "",
                "CustName": "هیبرید اصفهان - پادینا",
                "StoreName": "انبار مرکزی",
                "SkuCount": 1,
                "OrderedQty": 50,
            },
            # Tier 4: matched by Region + OrderedQty (zero-price Karamad entry)
            {
                "OrderID": 104,
                "OrderNo": "31004",
                "OrderDate": date(2026, 11, 15),
                "OrderState": 3,
                "OrderDesc": "",
                "CustName": "هیبرید آذربایجان شرقی - بیس",
                "StoreName": "انبار مرکزی",
                "SkuCount": 1,
                "OrderedQty": 75,
            },
            # Unmatched (excluded Karamad row shouldn't match it)
            {
                "OrderID": 105,
                "OrderNo": "31005",
                "OrderDate": date(2026, 11, 16),
                "OrderState": 1,
                "OrderDesc": "",
                "CustName": "هیبرید کرمان - جوو",
                "StoreName": "انبار چهار",
                "SkuCount": 3,
                "OrderedQty": 30,
            },
        ],
        "link_rows": [
            {"OrderID": 101, "VoucherID": 1001, "VoucherNo": "37001", "VoucherDate": date(2026, 11, 10), "PartInvoicePermitID": 501},
            {"OrderID": 102, "VoucherID": 1002, "VoucherNo": "37002", "VoucherDate": date(2026, 11, 12), "PartInvoicePermitID": 502},
            {"OrderID": 103, "VoucherID": 1003, "VoucherNo": "37003", "VoucherDate": date(2026, 11, 14), "PartInvoicePermitID": 503},
            {"OrderID": 104, "VoucherID": 1004, "VoucherNo": "37004", "VoucherDate": date(2026, 11, 15), "PartInvoicePermitID": 504},
        ],
        "inv_rows": [
            {
                "InvoiceID": 901,
                "InvNo": "45001",
                "InvDate": date(2026, 11, 11),
                "NetPrice": 1_000_000,
                "RefsXml": "<ReferenceRefs><Ref>501</Ref></ReferenceRefs>",
            },
            {
                "InvoiceID": 902,
                "InvNo": "45002",
                "InvDate": date(2026, 11, 13),
                "NetPrice": 2_500_000,
                "RefsXml": "<ReferenceRefs><Ref>502</Ref></ReferenceRefs>",
            },
            {
                "InvoiceID": 903,
                "InvNo": "45003",
                "InvDate": date(2026, 11, 14),
                "NetPrice": 8_765_432,
                "RefsXml": "<ReferenceRefs><Ref>503</Ref></ReferenceRefs>",
            },
            {
                "InvoiceID": 904,
                "InvNo": "45004",
                "InvDate": date(2026, 11, 16),
                "NetPrice": 500_000,
                "RefsXml": "<ReferenceRefs><Ref>504</Ref></ReferenceRefs>",
            },
        ],
        "kd_rows": [
            {
                "ID": 1,
                "FactorCode": 11,
                "DateE": date(2026, 11, 13),
                "BranchCode": 13,
                "BranchName": "هیبرید قزوین",
                "SupplierFactorNo": "",
                "Description": "حواله فروش ۳۱۰۰۱",
                "TotalQty": 100,
                "NetPrice": 1_000_000,
            },
            {
                "ID": 2,
                "FactorCode": 12,
                "DateE": date(2026, 11, 14),
                "BranchCode": 2,
                "BranchName": "هیبرید البرز",
                "SupplierFactorNo": "45002",
                "Description": "",
                "TotalQty": 200,
                "NetPrice": 2_500_000,
            },
            {
                "ID": 3,
                "FactorCode": 13,
                "DateE": date(2026, 11, 18),
                "BranchCode": 8,
                "BranchName": "هیبرید اصفهان",
                "SupplierFactorNo": "",
                "Description": "",
                "TotalQty": 50,
                "NetPrice": 8_765_432,
            },
            {
                "ID": 4,
                "FactorCode": 14,
                "DateE": date(2026, 11, 19),
                "BranchCode": 21,
                "BranchName": "هیبرید آذربایجان شرقی",
                "SupplierFactorNo": "",
                "Description": "",
                "TotalQty": 75,
                "NetPrice": 0,
            },
            # Excluded Karamad row (باطل شده)
            {
                "ID": 5,
                "FactorCode": 15,
                "DateE": date(2026, 11, 17),
                "BranchCode": 15,
                "BranchName": "هیبرید کرمان",
                "SupplierFactorNo": "31005",
                "Description": "باطل شده",
                "TotalQty": 30,
                "NetPrice": 0,
            },
        ],
    }


def test_four_tier_matching_and_deltas():
    rows = HybridExitVoucherTrackingService._match_orders(_sample_data())
    by_id = {r["order_id"]: r for r in rows}

    assert by_id[101]["match_method"] == "order_or_voucher_no"
    assert by_id[101]["days_order_to_invoice"] == 1
    assert by_id[101]["days_order_to_karamad"] == 3
    assert by_id[101]["days_invoice_to_karamad"] == 2
    assert by_id[101]["status"] == "complete"
    assert by_id[101]["sku_count"] == 2

    assert by_id[102]["match_method"] == "invoice_no"
    assert by_id[102]["karamad_code"] == 12
    assert by_id[102]["days_order_to_karamad"] == 2

    assert by_id[103]["match_method"] == "amount_region"
    assert by_id[103]["karamad_code"] == 13
    assert by_id[103]["days_order_to_karamad"] == 4

    assert by_id[104]["match_method"] == "qty_region"
    assert by_id[104]["karamad_code"] == 14
    assert by_id[104]["days_order_to_karamad"] == 4

    assert by_id[105]["has_karamad"] is False
    assert by_id[105]["has_invoice"] is False
    assert by_id[105]["status"] == "pending_both"


def test_report_summary_and_excel_export(monkeypatch):
    HybridExitVoucherTrackingService._clear_cache()
    svc = HybridExitVoucherTrackingService(rahkaran_engine=object(), karamad_engine=object())
    monkeypatch.setattr(svc, "_fetch_data", lambda f, t: _sample_data())

    rep = svc.report(from_date="2026-11-01", refresh=True)
    assert rep["summary"]["total_orders"] == 5
    assert rep["summary"]["with_invoice_count"] == 4
    assert rep["summary"]["with_karamad_count"] == 4
    assert rep["summary"]["without_karamad_count"] == 1
    assert set(rep["stores"]) == {"انبار چهار", "انبار مرکزی"}
    assert len(rep["by_region"]) == 5

    xlsx_bytes = svc.build_excel(from_date="2026-11-01", refresh=False)
    wb = load_workbook(BytesIO(xlsx_bytes), read_only=True)
    assert wb.sheetnames == ["خلاصه هیبریدها", "ریز حواله‌های فروش"]
    ws2 = wb["ریز حواله‌های فروش"]
    assert ws2.max_row == 6
    wb.close()
