"""تست ارسال واتساپ و گزارش‌ساز اکسل (app/services/whatsapp و excel_reports_service) با داده ساختگی — بدون SQL Server و ارسال واقعی.

اجرا: pytest test_whatsapp_notify.py   یا   python test_whatsapp_notify.py
"""

from __future__ import annotations

import json
import tempfile
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from app.core.config import settings
from app.services import excel_reports_service
from app.services.whatsapp import runner, store
from app.services.whatsapp.composer import Composer, PhoneResolver
from app.services.whatsapp.evolution_client import EvolutionClient, get_client
from app.services.whatsapp.phone_importer import import_phones_excel
from app.services.whatsapp.waha_client import WahaError, normalize_mobile


class FakeSource:
    def customers(self):
        return [
            {"id": 1, "dl_ref": 101, "name": "فروشگاه الف", "code": "C1", "mobile": "09121234567", "branch_ref": 1, "branch": "هیبرید تهران"},
            {"id": 2, "dl_ref": 102, "name": "فروشگاه ب", "code": "C2", "mobile": "", "branch_ref": 1, "branch": "هیبرید تهران"},
            {"id": 3, "dl_ref": 103, "name": "فروشگاه ج", "code": "C3", "mobile": "۰۹۳۵۱۱۱۲۲۳۳", "branch_ref": 2, "branch": "هیبرید اصفهان"},
        ]

    def positions(self):
        return {101: {"balance_rial": 250_000_000}, 102: {"balance_rial": 90_000_000}, 103: {"balance_rial": -5_000}}

    def upcoming_cheques(self, days_ahead):
        return [
            {"id": 1, "number": "123456", "due_date": date(2026, 11, 12), "amount_rial": 40_000_000, "dl_ref": 999, "dl2_ref": 103, "dl3_ref": None, "bank": "ملت", "status": "نزد صندوق"},
            {"id": 2, "number": "777", "due_date": date(2026, 11, 11), "amount_rial": 10_000_000, "dl_ref": 101, "dl2_ref": None, "dl3_ref": None, "bank": None, "status": "غیرقطعی"},
        ]

    def visitors(self):
        return [
            {"id": 7, "name": "ویزیتور یک", "code": "V7", "seller_key": "1-V7", "mobile": "9120000001", "branch_ref": 1, "branch": "هیبرید تهران", "dl_ref": 701, "user_ref": 11},
            {"id": 8, "name": "ویزیتور دو", "code": "V8", "seller_key": "1-V8", "mobile": "", "branch_ref": 1, "branch": "هیبرید تهران", "dl_ref": 702, "user_ref": 12},
            {"id": 9, "name": "ویزیتور مبهم", "code": "V9", "seller_key": "1-V9", "mobile": "", "branch_ref": 1, "branch": "هیبرید تهران", "dl_ref": None, "user_ref": None},
        ]

    def supervisors(self):
        return [
            {"id": 21, "name": "سرپرست یک", "code": "S21", "mobile": "09120000021", "branch_ref": 1, "branch": "هیبرید تهران", "dl_ref": 801},
        ]

    def user_phones(self):
        return [
            {"id": 11, "name": "ویزیتور یک", "mobile": "09129999999", "emp_ref": None},
            {"id": 12, "name": "ویزیتور دو", "mobile": "09120000002", "emp_ref": 502},
        ]

    def employee_phones(self):
        return [
            {"id": 503, "name": "پرسنلی یکتا", "first_name": "پرسنلی", "last_name": "یکتا", "mobile": "09120000003", "dl_ref": 703, "leave_date": None},
            {"id": 504, "name": "ویزیتور مبهم", "first_name": "ویزیتور", "last_name": "مبهم", "mobile": "09120000004", "dl_ref": None, "leave_date": None},
            {"id": 505, "name": "ویزیتور مبهم", "first_name": "ویزیتور", "last_name": "مبهم", "mobile": "09120000005", "dl_ref": None, "leave_date": None},
        ]

    def customer_visitor(self):
        return {101: 7, 102: 7, 103: 7}

    def branches(self):
        return [{"id": 1, "code": 1, "name": "هیبرید تهران"}, {"id": 2, "code": 2, "name": "هیبرید اصفهان"}]


def _synthetic_excel_data():
    sellers = [
        {
            "key": "1-V7", "label": "ویزیتور یک", "seller_code": "V7", "branch": "هیبرید تهران",
            "supervisor": "سرپرست یک", "city": "تهران", "net": 120_000_000, "gross": 135_000_000,
            "returns_net": 5_000_000, "customers": 12, "groups_n": 3, "qty": 40, "invoices": 14,
            "req_docs": 16, "daily_avg": 8_000_000, "forecast": 200_000_000,
            "target_rial": 150_000_000, "target_day": 100_000_000, "target_gross": 135_000_000,
            "target_progress": 0.90, "target_ach": 1.35, "target_remaining": 15_000_000,
            "ar_rial": 250_000_000, "debtors": 2, "ret_cheque_count": 1, "ret_cheque_rial": 10_000_000,
            "up_cheque_count": 2, "up_cheque_rial": 50_000_000,
            "vol_disc_rate": 0.03, "cash_disc_rate": 0.02, "mgmt_disc_rate": 0.01,
            "branch_ach": 0.92, "branch_target_rial": 500_000_000, "branch_target_day": 320_000_000,
            "branch_gross": 294_400_000, "branch_progress": 0.5888, "branch_remaining": 205_600_000,
            "last_date": "1405/09/16", "inactive": False, "status": "فعال",
            "debtor_list": [{"customer_code": "C1", "customer_name": "فروشگاه الف", "amount_rial": 250_000_000}],
            "cheque_list": [{"customer_code": "C1", "customer_name": "فروشگاه الف", "number": "900", "serial": "S1", "due_date_jalali": "1405/08/10", "status": "برگشتی نزد صندوق", "amount_rial": 10_000_000}],
            "upcoming_cheque_list": [
                {"customer_code": "C1", "customer_name": "فروشگاه الف", "number": "777", "serial": "A1", "due_date_jalali": "1405/09/20", "days_to_due": 3, "bank": "ملی", "status": "غیرقطعی", "amount_rial": 10_000_000},
                {"customer_code": "C3", "customer_name": "فروشگاه ج", "number": "123456", "serial": "A2", "due_date_jalali": "1405/09/25", "days_to_due": 8, "bank": "ملت", "status": "نزد صندوق", "amount_rial": 40_000_000},
            ],
        },
        {
            "key": "1-V_OLD", "label": "ویزیتور غیرفعال", "seller_code": "VO", "branch": "هیبرید تهران",
            "supervisor": "سرپرست یک", "city": "تهران", "net": 0, "gross": 0, "returns_net": 0,
            "customers": 0, "groups_n": 0, "qty": 0, "invoices": 0, "req_docs": 0, "daily_avg": 0, "forecast": 0,
            "ar_rial": 0, "debtors": 0, "ret_cheque_count": 0, "ret_cheque_rial": 0,
            "up_cheque_count": 0, "up_cheque_rial": 0,
            "vol_disc_rate": 0.0, "cash_disc_rate": 0.0, "mgmt_disc_rate": 0.0, "branch_ach": 0.92,
            "inactive": True, "status": "غیرفعال (در لیست ماه نیست و ۹۰ روز در کارآمد فعالیتی ندارد)",
            "debtor_list": [], "cheque_list": [], "upcoming_cheque_list": [],
        },
    ]
    supervisors = [
        {
            "key": "سرپرست یک", "label": "سرپرست یک", "branch": "هیبرید تهران", "city": "تهران",
            "net": 120_000_000, "gross": 135_000_000, "returns_net": 5_000_000,
            "customers": 12, "groups_n": 3, "qty": 40, "req_docs": 16, "daily_avg": 8_000_000,
            "branch_ach": 0.92, "branch_target_rial": 500_000_000, "branch_target_day": 320_000_000,
            "branch_gross": 294_400_000, "branch_progress": 0.5888, "branch_remaining": 205_600_000,
            "vol_disc_rate": 0.03, "cash_disc_rate": 0.02, "mgmt_disc_rate": 0.01,
            "inactive": False, "status": "فعال",
            "_commission_target": {
                "branch": "هیبرید تهران", "name": "سرپرست یک",
                "target_rial": 400_000_000, "target_t2_rial": 550_000_000,
                "target_day": 250_000_000, "target_gross": 135_000_000,
                "target_progress": 0.3375, "target_ach": 0.54, "target_remaining": 265_000_000,
            },
        },
    ]
    people = {
        "sellers": sellers,
        "idle": [],
        "listed_idle": [],
        "supervisors": supervisors,
        "branches": [{"key": "هیبرید تهران", "label": "هیبرید تهران", "city": "تهران", "net": 120_000_000, "gross": 135_000_000, "returns_net": 5_000_000, "customers": 12, "groups_n": 3, "req_docs": 16, "daily_avg": 8_000_000, "branch_ach": 0.92, "branch_target_rial": 500_000_000, "branch_target_day": 320_000_000, "branch_gross": 294_400_000, "ach_rank": 1}],
        "seller_products": [{"key": "1-V7", "group": "گروه الف", "items": 5, "qty": 40, "net": 120_000_000}],
        "seller_brands": [{"key": "1-V7", "brand": "پادینا", "items": 5, "qty": 40, "net": 120_000_000}],
        "seller_skus": [
            {"key": "1-V7", "brand": "پادینا", "group": "رنگ مو", "product_code": "P-100", "product": "رنگ مو پادینا 100 میل", "qty": 25, "net": 80_000_000},
            {"key": "1-V7", "brand": "پادینا", "group": "اکسیدان", "product_code": "P-125", "product": "اکسیدان 125 میل پادینا", "qty": 15, "net": 40_000_000},
        ],
    }
    return {"people": people, "branch_debt": {}, "distribution": {}, "has_roster": True, "upcoming_days": 14}


class FakeGateway:
    supports_file_fallback = False

    def __init__(self, file_fails=False):
        self.sent: list[tuple] = []
        self.file_fails = file_fails

    def session_info(self):
        return {"status": "WORKING"}

    def check_exists(self, phone):
        return None if phone.endswith("0000") else f"{phone}@s.whatsapp.net"

    def send_text(self, chat, text):
        self.sent.append(("text", chat, text))

    def send_file(self, chat, content, filename, caption=""):
        if self.file_fails:
            raise WahaError("Evolution 500: upload failed", 500)
        self.sent.append(("file", chat, filename, caption, len(content)))


class FakeWahaCore:
    supports_file_fallback = True

    def __init__(self):
        self.sent: list[tuple] = []

    def session_info(self):
        return {"status": "WORKING"}

    def check_exists(self, phone):
        return f"{phone}@c.us"

    def send_text(self, chat, text):
        self.sent.append(("text", chat, text))

    def send_file(self, chat, content, filename, caption=""):
        raise WahaError("WAHA 422: plus only", 422)


def _fresh_db():
    tmp = Path(tempfile.mkdtemp())
    settings.whatsapp_db = str(tmp / "wa.db")
    store._ready = False
    return tmp


def _rule(kind):
    return next(r for r in store.list_rules() if r["kind"] == kind)


def test_normalize_mobile():
    assert normalize_mobile("09121234567") == "989121234567"
    assert normalize_mobile("۰۹۱۲ ۱۲۳ ۴۵۶۷") == "989121234567"
    assert normalize_mobile("+98 912 123 4567") == "989121234567"
    assert normalize_mobile("00989121234567") == "989121234567"
    assert normalize_mobile("9121234567") == "989121234567"
    assert normalize_mobile("02188776655") is None
    assert normalize_mobile("") is None


def test_clean_name_and_mobile_in_name():
    from app.services.whatsapp.composer import clean_name, mobile_in_name
    assert clean_name("مرادي سعيد/09120000003") == "مرادی سعید"
    assert clean_name("علی رضایی - ۰۹۱۲ ۱۲۳ ۴۵۶۷") == "علی رضایی"
    assert clean_name("فروشگاه الف (41)") == "فروشگاه الف (41)"
    assert mobile_in_name("مرادي سعيد/09120000003") == "989120000003"
    assert mobile_in_name("فروشگاه بدون شماره") is None


def test_format_person_name_ordering():
    from app.services.whatsapp.composer import format_person_name
    resolver = PhoneResolver(FakeSource())
    # LastName FirstName -> FirstName LastName
    assert format_person_name("احمدزاده سعید") == "سعید احمدزاده"
    assert format_person_name("کریمی محمد رضا") == "محمد رضا کریمی"
    assert format_person_name("تست‌زاده علی/09120000001") == "علی تست‌زاده"
    # Already FirstName LastName -> unchanged
    assert format_person_name("علی اکبر نادری") == "علی اکبر نادری"
    assert format_person_name("سعید کریمی") == "سعید کریمی"
    # Single word -> unchanged
    assert format_person_name("عزیزی") == "عزیزی"
    # Branch affix stripped
    assert format_person_name("آذربایجان غربی- فرزاد تستی") == "فرزاد تستی"
    assert format_person_name("کاوه تستی - تهران شرق") == "کاوه تستی"
    # tblPR_Employee FirstName + LastName matched by dl_ref
    assert format_person_name("یکتا پرسنلی", dl_ref=703, resolver=resolver) == "پرسنلی یکتا"


def test_default_rules_seeded_sat_mon_wed_0800_disabled():
    _fresh_db()
    rules = store.list_rules()
    assert {r["kind"] for r in rules} == set(store.KINDS)
    assert not any(r["enabled"] or r["auto_send"] for r in rules)
    expected = {
        "visitor_report": (["sun"], 8, 0),
        "supervisor_report": (["sat", "wed"], 11, 0),
        "hybrid_report": (["sat", "wed"], 8, 0),
    }
    for k, (days, hr, mn) in expected.items():
        r = _rule(k)
        assert r["days"] == days and r["hour"] == hr and r["minute"] == mn
        assert r["params"]["upcoming_days"] == 14 and r["params"]["hybrid_only"] is True


def test_customer_debt_compose_and_dedupe():
    _fresh_db()
    rule = store.update_rule(_rule("customer_debt")["id"], {"params": {"min_debt_toman": 5_000_000}})
    comp = Composer(FakeSource(), today=date(2026, 11, 10))
    res = comp.compose(rule)
    assert res["stats"]["candidates"] == 2
    assert res["stats"]["no_phone"] == 1 and res["stats"]["no_phone_names"] == ["فروشگاه ب"]
    [item] = res["items"]
    assert item["phone"] == "989121234567"
    assert "۲۵٬۰۰۰٬۰۰۰ تومان" in item["message"] and "فروشگاه الف" in item["message"]
    assert store.enqueue(res["items"], "pending") == {"added": 1, "duplicates": 0}
    assert store.enqueue(comp.compose(rule)["items"], "pending") == {"added": 0, "duplicates": 1}


def test_overrides_phone_and_opt_out():
    _fresh_db()
    store.upsert_recipient("customer", "102", "فروشگاه ب", "989351234567", False, None)
    store.upsert_recipient("customer", "101", "فروشگاه الف", None, True, "درخواست مشتری")
    res = Composer(FakeSource()).compose(_rule("customer_debt"))
    assert [i["recipient_ref"] for i in res["items"]] == [102]
    assert res["items"][0]["phone"] == "989351234567"
    assert res["stats"]["opted_out"] == 1


def test_cheques_match_any_dl_level_and_branch_filter():
    _fresh_db()
    rule = _rule("customer_cheques")
    items = Composer(FakeSource()).compose(rule)["items"]
    assert sorted(i["recipient_ref"] for i in items) == [101, 103]
    c = next(i for i in items if i["recipient_ref"] == 103)
    assert "۱۲۳۴۵۶" in c["message"] and "(ملت)" in c["message"] and "۴٬۰۰۰٬۰۰۰" in c["message"]
    rule = store.update_rule(rule["id"], {"params": {"days_ahead": 3, "branch_ids": [2]}})
    assert [i["recipient_ref"] for i in Composer(FakeSource()).compose(rule)["items"]] == [103]


def test_excel_reports_upcoming_cheques_and_preserve_all_columns():
    data = _synthetic_excel_data()
    data["people"]["sellers"][0]["target_groups"] = [
        {"group": "اسپری مو", "qty": 396, "target": 400, "target_day": 363.6, "ach": 1.089, "remaining": 4}
    ]
    xl_v, _ = excel_reports_service.build("visitors", "1405/09/01", "1405/09/17", branch="هیبرید تهران", visitor="ویزیتور یک", data=data)
    wb_v = load_workbook(BytesIO(xl_v))
    assert "چک‌های در شرف سررسید" in wb_v.sheetnames
    assert "ریز کالا و برند (SKU)" in wb_v.sheetnames
    v_card = wb_v[wb_v.sheetnames[0]]
    card_texts = [str(c.value) for row in v_card.iter_rows() for c in row if c.value is not None]
    assert any("اسپری مو و چسب مو" in t for t in card_texts)
    assert any("مانده تا تارگت (تعداد)" in t for t in card_texts)
    assert any("تخفیف مدیریتی" in t for t in card_texts)
    assert any("درصد تحقق شعبه" in t for t in card_texts)
    assert any("درصد پیشرفت از کل ماه" in t for t in card_texts)
    assert any("مانده تا تارگت ماه" in t for t in card_texts)
    assert any("فروش به تفکیک برند و گروه کالا" in t for t in card_texts)
    assert any("رنگ مو پادینا 100 میل" in t for t in card_texts)
    assert any("اکسیدان 125 میل پادینا" in t for t in card_texts)
    assert any("چک در شرف سررسید (مبلغ)" in t for t in card_texts)
    assert any("چک‌های در شرف سررسید (تا 14 روز آینده)" in t for t in card_texts)
    v_vals = [c.value for row in v_card.iter_rows() for c in row]
    assert 50_000_000 in v_vals and 15_000_000 in v_vals  # Rial unit preserved

    xl_s, _ = excel_reports_service.build("supervisors", "1405/09/01", "1405/09/17", supervisor="سرپرست یک", data=data)
    wb_s = load_workbook(BytesIO(xl_s))
    assert "سرپرست سرپرست یک" in wb_s.sheetnames and "چک‌های در شرف سررسید" in wb_s.sheetnames
    assert "جمع ریز کالا و برند" in wb_s.sheetnames and "ریز کالا به تفکیک ویزیتور" in wb_s.sheetnames
    sup_sheet = wb_s["سرپرست سرپرست یک"]
    sup_texts = [str(c.value) for row in sup_sheet.iter_rows() for c in row if c.value is not None]
    assert any("ویزیتور غیرفعال" in t for t in sup_texts)  # inactive team rows preserved
    assert any("123456" in t for t in sup_texts)  # upcoming cheque appears
    assert any("فروش تیم به تفکیک برند و گروه کالا" in t for t in sup_texts)
    assert 400_000_000 in [c.value for row in sup_sheet.iter_rows() for c in row]  # official supervisor t1 target

    xl_h, _ = excel_reports_service.build("hybrids", "1405/09/01", "1405/09/17", branch="هیبرید تهران", data=data)
    wb_h = load_workbook(BytesIO(xl_h))
    assert "جمع ریز کالا و برند" in wb_h.sheetnames and "ریز کالا به تفکیک ویزیتور" in wb_h.sheetnames
    hyb_card = wb_h["تهران"]
    hyb_texts = [str(c.value) for row in hyb_card.iter_rows() for c in row if c.value is not None]
    assert any("فروش شعبه به تفکیک برند و گروه کالا" in t for t in hyb_texts)
    assert any("مانده تا تارگت ماه" in t for t in hyb_texts)


def test_visitor_and_supervisor_reports_compose_full_excel():
    _fresh_db()
    calls = {"load": 0}
    data = _synthetic_excel_data()

    def fake_load(df, dt, upcoming_days=14):
        calls["load"] += 1
        return data

    comp = Composer(FakeSource(), today=date(2026, 12, 8), excel_loader=fake_load, excel_builder=excel_reports_service.build)

    vres = comp.compose(_rule("visitor_report"))
    assert calls["load"] == 1
    assert len(vres["items"]) == 1  # inactive visitor excluded
    vitem = vres["items"][0]
    assert vitem["recipient_kind"] == "visitor" and vitem["recipient_ref"] == "7"
    assert vitem["phone"] == "989120000001"
    assert "۱۲۰٬۰۰۰٬۰۰۰ ریال" in vitem["message"] and "۵۰٬۰۰۰٬۰۰۰ ریال" in vitem["message"]
    assert "تارگت ماه:" in vitem["message"] and "مانده:" in vitem["message"]
    assert Path(vitem["file_path"]).exists()

    sres = comp.compose(_rule("supervisor_report"))
    assert calls["load"] == 2  # one load per rule compose
    [sitem] = sres["items"]
    assert sitem["recipient_kind"] == "supervisor" and sitem["recipient_ref"] == "21"
    assert sitem["phone"] == "989120000021"
    assert "چک در شرف سررسید تیم" in sitem["message"]
    assert "۴۰۰٬۰۰۰٬۰۰۰ ریال" in sitem["message"]  # official supervisor commission target
    assert "چک‌های در شرف سررسید" in load_workbook(sitem["file_path"]).sheetnames

    # Visitor without individual target falls back cleanly to branch target summary in caption
    from app.services.whatsapp.composer import _format_target_summary
    fb_msg = _format_target_summary("visitor_report", {
        "branch_target_rial": 500_000_000, "branch_progress": 0.5888,
        "branch_ach": 0.92, "branch_remaining": 205_600_000,
    })
    assert "تارگت فردی ثبت نشده" in fb_msg and "۵۰۰٬۰۰۰٬۰۰۰ ریال" in fb_msg and "۲۰۵٬۶۰۰٬۰۰۰ ریال" in fb_msg

    # Hybrid report + branch_all supervisor + confirmed surname-only display name
    store.upsert_recipient("hybrid", "1", "هیبریدمن تستی", "989380000001", False, "نام تاییدشده - ممیزی نهایی")
    store.upsert_recipient("supervisor", "branch_all:1", "سرپرست کل تستی", "989380000001", False, "نام تاییدشده - سرپرست کل")
    store.upsert_recipient("visitor", "7", "فقط‌فامیلی", "989120000001", False, "نام تاییدشده - فقط نام خانوادگی")

    hres = comp.compose(_rule("hybrid_report"))
    assert calls["load"] == 3
    [hitem] = hres["items"]
    assert hitem["recipient_kind"] == "hybrid" and hitem["recipient_ref"] == "1"
    assert hitem["recipient_name"] == "هیبریدمن تستی"
    assert "گزارش جامع عملکرد و مالی هیبرید تهران" in hitem["message"]
    wb_h = load_workbook(hitem["file_path"])
    assert "چک‌های در شرف سررسید" in wb_h.sheetnames and "تهران" in wb_h.sheetnames

    sres2 = comp.compose(_rule("supervisor_report"))
    assert len(sres2["items"]) == 2
    assert any(x["recipient_ref"] == "branch_all:1" and x["recipient_name"] == "سرپرست کل تستی" for x in sres2["items"])

    vres2 = comp.compose(_rule("visitor_report"))
    assert vres2["items"][0]["recipient_name"] == "فقط‌فامیلی"
    assert vres2["items"][0]["message"].startswith("فقط‌فامیلی عزیز")


def test_phone_resolver_priority_and_ambiguity():
    _fresh_db()
    src = FakeSource()
    resolver = PhoneResolver(src)
    # 1) Direct Mobile beats tblUser
    p, opted, origin = resolver.resolve("visitor", "7", branch="هیبرید تهران", raw_name="ویزیتور یک", raw_mobile="09120000001", user_ref=11)
    assert p == "989120000001" and not opted and origin == "karamad_mobile"
    # 2) tblUser fallback when Mobile empty
    p, _, origin = resolver.resolve("visitor", "8", branch="هیبرید تهران", raw_name="ویزیتور دو", raw_mobile="", user_ref=12)
    assert p == "989120000002" and origin == "tblUser_ref"
    # 3) tblPR_Employee by DLRef
    p, _, origin = resolver.resolve("visitor", "99", branch="هیبرید تهران", raw_name="کسی", dl_ref=703)
    assert p == "989120000003" and origin == "tblPR_Employee_dl"
    # 4) Ambiguous employee name rejected
    p, _, origin = resolver.resolve("visitor", "9", branch="هیبرید تهران", raw_name="ویزیتور مبهم")
    assert p is None and origin == "missing"
    # 5) recipients override & opt-out win over everything
    store.upsert_recipient("visitor", "7", "ویزیتور یک", "989351112233", False, None)
    p, opted, origin = resolver.resolve("visitor", "7", branch="هیبرید تهران", raw_name="ویزیتور یک", raw_mobile="09120000001", overrides=store.recipient_overrides("visitor"))
    assert p == "989351112233" and not opted and origin == "recipients_db"


def test_phone_importer_handles_all_cases():
    _fresh_db()
    wb = Workbook()
    ws1 = wb.active
    ws1.title = "سرپرست‌های بدون شماره"
    ws1.append(["ردیف", "شعبه هیبرید", "نام سرپرست", "کد سرپرست در کارآمد", "شناسه (ID)", "آخرین فعالیت (۹۰ روز اخیر)", "شماره موبایل (تکمیل شود)", "توضیحات"])
    ws1.append([1, "هیبرید تهران", "سرپرست الف", 1, 10, "1405/09/16", "09121112233", ""])
    ws1.append([2, "هیبرید کرمان", "سرپرست تغییرنقش", 46, 49, "1405/07/07", "09362594160", "شده ویزیتور کرمان"])

    ws2 = wb.create_sheet("ویزیتورهای بدون شماره")
    ws2.append(["ردیف", "شعبه هیبرید", "سرپرست", "نام ویزیتور", "کد ویزیتور در کارآمد", "شناسه (ID)", "آخرین فعالیت (۹۰ روز اخیر)", "شماره موبایل (تکمیل شود)", "توضیحات"])
    ws2.append([1, "هیبرید خراسان", "سرپرست ب", "ویزیتور فعال", 775, 332, "1405/09/16", "09152492041", ""])
    ws2.append([2, "هیبرید تهران", "سرپرست الف", "دفتر ۱", 517, 163, "1405/09/16", "", "نداریم"])
    ws2.append([3, "هیبرید گیلان", "سرپرست ج", "منتظر شماره", 707, 295, "1405/09/16", "", "بعدا بهت میگم"])
    ws2.append([4, "هیبرید اصفهان", "سرپرست د", "شماره غلط", 100, 101, "1405/09/16", "12345", ""])

    buf = BytesIO()
    wb.save(buf)
    res = import_phones_excel(buf.getvalue())
    assert res["imported"] == 3  # 1 supervisor + 1 visitor + 1 role-changed visitor
    assert res["role_changed_to_visitor"] == 1
    assert res["opted_out"] == 2  # role-changed supervisor + دفتر ۱
    assert res["skipped_pending"] == 1
    assert res["invalid_count"] == 1
    ov_sup = store.recipient_overrides("supervisor")
    assert ov_sup[("supervisor", "10")]["phone"] == "989121112233"
    assert ov_sup[("supervisor", "49")]["opted_out"] == 1


def test_evolution_client_mock_http_and_factory():
    calls = []

    class FakeResp:
        def __init__(self, payload):
            self._b = json.dumps(payload).encode("utf-8")

        def read(self):
            return self._b

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=60):
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        calls.append((req.get_method(), req.full_url, req.get_header("Apikey"), body))
        if "/instance/connectionState/" in req.full_url:
            return FakeResp({"instance": {"state": "open"}})
        if "/instance/fetchInstances" in req.full_url:
            return FakeResp([{"ownerJid": "989120000000@s.whatsapp.net"}])
        if "/chat/whatsappNumbers/" in req.full_url:
            return FakeResp([{"exists": True, "jid": "989121234567@s.whatsapp.net"}])
        return FakeResp({"status": "ok"})

    old_provider = settings.whatsapp_provider
    try:
        settings.whatsapp_provider = "evolution"
        client = get_client()
        assert isinstance(client, EvolutionClient)
        client = EvolutionClient(base_url="http://127.0.0.1:8085", api_key="secret", instance="exir")
        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            info = client.session_info()
            assert info["status"] == "WORKING" and info["me"]["id"].startswith("98912")
            jid = client.check_exists("09121234567")
            assert jid == "989121234567@s.whatsapp.net"
            client.send_file(jid, b"xlsx-bytes", "report.xlsx", caption="سلام")
            client.update_profile_name("exirkadus")
        prof_call = calls[-1]
        assert prof_call[0] == "POST" and prof_call[1].endswith("/chat/updateProfileName/exir") and prof_call[3] == {"name": "exirkadus"}
        media_call = calls[-2]
        assert media_call[0] == "POST" and media_call[1].endswith("/message/sendMedia/exir")
        assert media_call[2] == "secret" and media_call[3]["mediatype"] == "document" and media_call[3]["fileName"] == "report.xlsx"

        # QR caching: start_session + two qr() calls only hit Evolution once for connect/create
        qr_calls = []

        def fake_qr_urlopen(req, timeout=60):
            qr_calls.append((req.get_method(), req.full_url))
            if "/instance/connectionState/" in req.full_url:
                raise WahaError("not found", 404)
            if "/instance/create" in req.full_url:
                return FakeResp({"qrcode": {"base64": "data:image/png;base64,AAA111"}})
            if "/instance/connect/" in req.full_url:
                return FakeResp({"base64": "BBB222"})
            return FakeResp({})

        client._clear_qr_cache()
        with patch("urllib.request.urlopen", side_effect=fake_qr_urlopen):
            client.start_session()
            q1 = client.qr()
            q2 = client.qr()
        assert q1["data"] == "AAA111" and q2["data"] == "AAA111"
        assert not any("/instance/connect/" in u for _, u in qr_calls)
        client._clear_qr_cache()
    finally:
        settings.whatsapp_provider = old_provider


def test_bad_template_rejected():
    _fresh_db()
    rule = store.update_rule(_rule("customer_debt")["id"], {"template": "سلام {name"})
    try:
        Composer(FakeSource()).compose(rule)
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_due_rules_sat_wed_0800_and_sales_retry():
    _fresh_db()
    v_rule = store.update_rule(_rule("visitor_report")["id"], {"enabled": True})
    s_rule = store.update_rule(_rule("supervisor_report")["id"], {"enabled": True})
    h_rule = store.update_rule(_rule("hybrid_report")["id"], {"enabled": True})
    sat_0759 = datetime(2026, 12, 5, 7, 59, tzinfo=runner.TZ)   # شنبه
    sat_0800 = datetime(2026, 12, 5, 8, 0, tzinfo=runner.TZ)
    sat_1100 = datetime(2026, 12, 5, 11, 0, tzinfo=runner.TZ)
    sun_0800 = datetime(2026, 12, 6, 8, 0, tzinfo=runner.TZ)   # یکشنبه
    wed_0800 = datetime(2026, 12, 9, 8, 0, tzinfo=runner.TZ)   # چهارشنبه
    wed_1100 = datetime(2026, 12, 9, 11, 0, tzinfo=runner.TZ)
    assert not runner.due_rules(sat_0759)
    assert [r["id"] for r in runner.due_rules(sat_0800)] == [h_rule["id"]]
    assert [r["id"] for r in runner.due_rules(sat_1100)] == [s_rule["id"]]
    assert [r["id"] for r in runner.due_rules(sun_0800)] == [v_rule["id"]]
    assert [r["id"] for r in runner.due_rules(wed_0800)] == [h_rule["id"]]
    assert [r["id"] for r in runner.due_rules(wed_1100)] == [s_rule["id"]]

    # SalesUnavailableError should NOT lock last_run_date
    def failing_loader(*a, **kw):
        raise excel_reports_service.SalesUnavailableError("sales down")

    old_en = settings.whatsapp_enabled
    settings.whatsapp_enabled = True
    runner._sales_retry_after.clear()
    try:
        comp_fail = Composer(FakeSource(), today=sun_0800.date(), excel_loader=failing_loader, excel_builder=excel_reports_service.build)
        runner.tick(composer=comp_fail, at=sun_0800)
        r_after = store.get_rule(v_rule["id"])
        assert r_after["last_run_date"] is None
        assert r_after["last_result"]["transient"] is True
        # Once cooldown expires and Sales recovers, catch-up works inside 3-hour window
        runner._sales_retry_after.clear()
        comp_ok = Composer(FakeSource(), today=sun_0800.date(), excel_loader=lambda *a, **kw: _synthetic_excel_data(), excel_builder=excel_reports_service.build)
        runner.tick(composer=comp_ok, at=sun_0800.replace(hour=9, minute=0))
        assert store.get_rule(v_rule["id"])["last_run_date"] == sun_0800.date().isoformat()
    finally:
        settings.whatsapp_enabled = old_en
        runner._sales_retry_after.clear()


def test_run_rule_queue_modes():
    _fresh_db()
    rid = _rule("customer_debt")["id"]
    res = runner.run_rule(rid, trigger="manual", composer=Composer(FakeSource()))
    assert res["queued_as"] == "pending" and res["added"] == 1
    store.update_rule(rid, {"auto_send": True})
    old = settings.whatsapp_enabled
    settings.whatsapp_enabled = False
    try:
        res = runner.run_rule(rid, trigger="scheduled", force=True, composer=Composer(FakeSource()))
    finally:
        settings.whatsapp_enabled = old
    assert res["queued_as"] == "approved" and store.outbox_counts() == {"pending": 1, "approved": 1}


def test_send_item_test_mode_and_file_behavior():
    _fresh_db()
    comp = Composer(FakeSource(), today=date(2026, 12, 8), excel_loader=lambda *a, **kw: _synthetic_excel_data(), excel_builder=excel_reports_service.build)
    item = comp.compose(_rule("visitor_report"))["items"][0]
    gw = FakeGateway()
    old = settings.whatsapp_test_phone
    try:
        settings.whatsapp_test_phone = "09350000099"
        assert runner.send_item(item, gw) == ("sent", None)
        kind, chat, fname, caption, size = gw.sent[0]
        assert kind == "file" and chat == "989350000099@s.whatsapp.net" and caption.startswith("[آزمایشی") and size > 0
        settings.whatsapp_test_phone = ""
        # Evolution fails cleanly instead of dropping attachment
        gw_fail = FakeGateway(file_fails=True)
        status, err = runner.send_item(item, gw_fail)
        assert status == "failed" and "فایل" in err
        # WAHA Core keeps 422 text-only fallback
        waha_core = FakeWahaCore()
        status2, err2 = runner.send_item(item, waha_core)
        assert status2 == "sent" and "فایل نه" in err2 and waha_core.sent[0][0] == "text"
        assert runner.send_item({**item, "phone": "989120000000", "file_path": None}, gw)[0] == "no_whatsapp"
    finally:
        settings.whatsapp_test_phone = old


def test_approve_skip_and_stuck_reset():
    _fresh_db()
    store.enqueue(Composer(FakeSource()).compose(_rule("customer_cheques"))["items"], "pending")
    ids = [i["id"] for i in store.list_outbox()]
    assert store.set_status(ids[:1], "skipped", ("pending",)) == 1
    assert store.approve_all_pending("tester") == 1
    item = store.next_approved()
    assert item and store.get_item(item["id"])["status"] == "sending"
    store.reset_stuck_sending()
    assert store.get_item(item["id"])["status"] == "approved"


def test_anti_spam_pacing_skip_known_exists_and_stopped_recovery():
    # 1) STOPPED instance is deleted and recreated cleanly on start_session
    client = EvolutionClient(base_url="http://127.0.0.1:8085", api_key="secret", instance="exir")
    calls = []

    class FakeResp:
        def __init__(self, payload):
            self._b = json.dumps(payload).encode("utf-8")

        def read(self):
            return self._b

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_stopped_urlopen(req, timeout=60):
        calls.append((req.get_method(), req.full_url))
        if "/instance/connectionState/" in req.full_url:
            return FakeResp({"instance": {"state": "close"}})
        if "/instance/delete/" in req.full_url:
            return FakeResp({"status": "deleted"})
        if "/instance/create" in req.full_url:
            return FakeResp({"qrcode": {"base64": "NEWQR123"}})
        return FakeResp({})

    client._clear_qr_cache()
    with patch("urllib.request.urlopen", side_effect=fake_stopped_urlopen):
        client.start_session()
    assert ("DELETE", "http://127.0.0.1:8085/instance/delete/exir") in calls
    assert ("POST", "http://127.0.0.1:8085/instance/create") in calls
    assert client.qr()["data"] == "NEWQR123"
    client._clear_qr_cache()

    # 2) send_item skips check_exists when can_skip_exists_for_known=True and phone already sent before
    _fresh_db()

    class TrackingGateway(FakeGateway):
        can_skip_exists_for_known = True

        def __init__(self, fail_all=False):
            super().__init__(file_fails=fail_all)
            self.exists_calls = []

        def known_chat_id(self, phone):
            return f"{phone}@s.whatsapp.net"

        def check_exists(self, phone):
            self.exists_calls.append(phone)
            return super().check_exists(phone)

        def send_text(self, chat, text):
            if self.file_fails:
                raise WahaError("send failed", 500)
            super().send_text(chat, text)

    gw = TrackingGateway()
    first_item = {
        "rule_id": 1, "kind": "visitor_report", "recipient_kind": "visitor",
        "recipient_ref": "7", "recipient_name": "نفر یک", "branch": "تهران",
        "phone": "989120000011", "message": "سلام اول", "dedupe_key": "k-first",
    }
    store.enqueue([first_item], "approved")
    queued_first = store.next_approved()
    st, err = runner.send_item(queued_first, gw)
    store.finish(queued_first["id"], st, err)
    assert st == "sent" and gw.exists_calls == ["989120000011"]

    second_item = {**first_item, "dedupe_key": "k-second", "message": "سلام دوم"}
    st2, err2 = runner.send_item(second_item, gw)
    assert st2 == "sent" and err2 is None
    assert gw.exists_calls == ["989120000011"]  # skipped check_exists for known sent number

    # 3) _work inserts batch cooldown pause after whatsapp_batch_size and skips trailing sleep
    _fresh_db()
    batch_items = [
        {
            "rule_id": 1, "kind": "visitor_report", "recipient_kind": "visitor",
            "recipient_ref": str(i), "recipient_name": f"نفر {i}", "branch": "تهران",
            "phone": f"98912000010{i}", "message": f"پیام {i}", "dedupe_key": f"b-{i}",
        }
        for i in range(1, 4)
    ]
    store.enqueue(batch_items, "approved")
    gw_batch = TrackingGateway()
    sleeps = []
    old_vals = (
        settings.whatsapp_enabled,
        settings.whatsapp_test_phone,
        settings.whatsapp_min_delay_seconds,
        settings.whatsapp_max_delay_seconds,
        settings.whatsapp_batch_size,
        settings.whatsapp_batch_pause_min_seconds,
        settings.whatsapp_batch_pause_max_seconds,
        settings.whatsapp_hourly_limit,
        settings.whatsapp_new_chat_daily_limit,
        settings.whatsapp_daily_limit,
        settings.whatsapp_pause_until,
        settings.whatsapp_send_from_hour,
        settings.whatsapp_send_to_hour,
    )
    try:
        settings.whatsapp_enabled = True
        settings.whatsapp_test_phone = ""
        settings.whatsapp_min_delay_seconds = 25
        settings.whatsapp_max_delay_seconds = 25
        settings.whatsapp_batch_size = 2
        settings.whatsapp_batch_pause_min_seconds = 180
        settings.whatsapp_batch_pause_max_seconds = 180
        settings.whatsapp_hourly_limit = 0
        settings.whatsapp_new_chat_daily_limit = 0
        settings.whatsapp_daily_limit = 300
        settings.whatsapp_pause_until = ""
        settings.whatsapp_send_from_hour = 0
        settings.whatsapp_send_to_hour = 24
        with patch("app.services.whatsapp.runner.get_client", return_value=gw_batch), \
             patch("app.services.whatsapp.runner.time.sleep", side_effect=lambda s: sleeps.append(s)):
            runner._work()
        assert len(gw_batch.sent) == 3
        assert sleeps == [25, 180]  # 1st->25s, 2nd (batch_size=2)->180s, 3rd (last item)->no trailing sleep
        assert runner.state["stopped_reason"] is None

        # 4) _work stops cleanly after 3 consecutive failed sends
        _fresh_db()
        fail_items = [
            {
                "rule_id": 1, "kind": "visitor_report", "recipient_kind": "visitor",
                "recipient_ref": str(i), "recipient_name": f"نفر {i}", "branch": "تهران",
                "phone": f"98912000020{i}", "message": f"پیام {i}", "dedupe_key": f"f-{i}",
            }
            for i in range(1, 5)
        ]
        store.enqueue(fail_items, "approved")
        gw_fail = TrackingGateway(fail_all=True)
        with patch("app.services.whatsapp.runner.get_client", return_value=gw_fail), \
             patch("app.services.whatsapp.runner.time.sleep"):
            runner._work()
        assert store.outbox_counts() == {"failed": 3, "approved": 1}
        assert "۳ خطای پیاپی" in (runner.state["stopped_reason"] or "")
    finally:
        (
            settings.whatsapp_enabled,
            settings.whatsapp_test_phone,
            settings.whatsapp_min_delay_seconds,
            settings.whatsapp_max_delay_seconds,
            settings.whatsapp_batch_size,
            settings.whatsapp_batch_pause_min_seconds,
            settings.whatsapp_batch_pause_max_seconds,
            settings.whatsapp_hourly_limit,
            settings.whatsapp_new_chat_daily_limit,
            settings.whatsapp_daily_limit,
            settings.whatsapp_pause_until,
            settings.whatsapp_send_from_hour,
            settings.whatsapp_send_to_hour,
        ) = old_vals


def test_whatsapp_policy_guards_hourly_new_chat_pause_and_severe_stop():
    class PolicyGateway(FakeGateway):
        can_skip_exists_for_known = True

        def __init__(self, fail_msg: str | None = None):
            super().__init__()
            self.fail_msg = fail_msg

        def known_chat_id(self, phone):
            return f"{phone}@s.whatsapp.net"

        def send_text(self, chat, text):
            if self.fail_msg:
                raise WahaError(self.fail_msg, 401)
            super().send_text(chat, text)

    old_vals = (
        settings.whatsapp_enabled,
        settings.whatsapp_test_phone,
        settings.whatsapp_min_delay_seconds,
        settings.whatsapp_max_delay_seconds,
        settings.whatsapp_batch_size,
        settings.whatsapp_hourly_limit,
        settings.whatsapp_new_chat_daily_limit,
        settings.whatsapp_daily_limit,
        settings.whatsapp_pause_until,
        settings.whatsapp_send_from_hour,
        settings.whatsapp_send_to_hour,
    )
    try:
        settings.whatsapp_enabled = True
        settings.whatsapp_test_phone = ""
        settings.whatsapp_min_delay_seconds = 1
        settings.whatsapp_max_delay_seconds = 1
        settings.whatsapp_batch_size = 0
        settings.whatsapp_hourly_limit = 0
        settings.whatsapp_new_chat_daily_limit = 0
        settings.whatsapp_daily_limit = 150
        settings.whatsapp_pause_until = ""
        settings.whatsapp_send_from_hour = 0
        settings.whatsapp_send_to_hour = 24

        # 1) Polite variation varies sign-offs across consecutive item ids
        t1 = runner._apply_polite_variation("متن گزارش", seed=1)
        t2 = runner._apply_polite_variation("متن گزارش", seed=2)
        assert t1 != t2 and "اکسیر کادوس" in t1 and "اکسیر کادوس" in t2

        # 2) pause_until stops _work immediately without touching approved items
        _fresh_db()
        store.enqueue([{
            "rule_id": 1, "kind": "visitor_report", "recipient_kind": "visitor",
            "recipient_ref": "1", "recipient_name": "الف", "branch": "تهران",
            "phone": "989120000301", "message": "پیام", "dedupe_key": "p-1",
        }], "approved")
        settings.whatsapp_pause_until = "2099-01-01T10:00:00"
        gw_pause = PolicyGateway()
        with patch("app.services.whatsapp.runner.get_client", return_value=gw_pause), \
             patch("app.services.whatsapp.runner.time.sleep"):
            runner._work()
        assert len(gw_pause.sent) == 0
        assert store.outbox_counts() == {"approved": 1}
        assert "WHATSAPP_PAUSE_UNTIL" in (runner.state["stopped_reason"] or "")

        # 3) Hourly limit stops _work once rolling 60-minute cap is reached
        settings.whatsapp_pause_until = ""
        settings.whatsapp_hourly_limit = 2
        _fresh_db()
        store.enqueue([
            {
                "rule_id": 1, "kind": "visitor_report", "recipient_kind": "visitor",
                "recipient_ref": str(i), "recipient_name": f"نفر {i}", "branch": "تهران",
                "phone": f"98912000040{i}", "message": f"گزارش {i}", "dedupe_key": f"h-{i}",
            }
            for i in range(1, 5)
        ], "approved")
        gw_hour = PolicyGateway()
        with patch("app.services.whatsapp.runner.get_client", return_value=gw_hour), \
             patch("app.services.whatsapp.runner.time.sleep"):
            runner._work()
        assert len(gw_hour.sent) == 2
        assert store.outbox_counts() == {"sent": 2, "approved": 2}
        assert "ساعتی" in (runner.state["stopped_reason"] or "")

        # 4) New-chat daily limit caps brand-new phones while still allowing established chats
        settings.whatsapp_hourly_limit = 0
        settings.whatsapp_new_chat_daily_limit = 1
        _fresh_db()
        # Simulate an established phone from yesterday using an explicit earlier sent_at
        store.enqueue([{
            "rule_id": 1, "kind": "visitor_report", "recipient_kind": "visitor",
            "recipient_ref": "old", "recipient_name": "قدیمی", "branch": "تهران",
            "phone": "989120000500", "message": "قبلی", "dedupe_key": "nc-old-0",
        }], "approved")
        with store._conn() as c:
            c.execute("UPDATE outbox SET status = 'sent', sent_at = '2026-01-01T08:00:00' WHERE dedupe_key = 'nc-old-0'")
        store.enqueue([
            {
                "rule_id": 1, "kind": "visitor_report", "recipient_kind": "visitor",
                "recipient_ref": "n1", "recipient_name": "جدید ۱", "branch": "تهران",
                "phone": "989120000501", "message": "گزارش جدید ۱", "dedupe_key": "nc-1",
            },
            {
                "rule_id": 1, "kind": "visitor_report", "recipient_kind": "visitor",
                "recipient_ref": "n2", "recipient_name": "جدید ۲", "branch": "تهران",
                "phone": "989120000502", "message": "گزارش جدید ۲", "dedupe_key": "nc-2",
            },
            {
                "rule_id": 1, "kind": "visitor_report", "recipient_kind": "visitor",
                "recipient_ref": "old2", "recipient_name": "قدیمی", "branch": "تهران",
                "phone": "989120000500", "message": "گزارش تکراری امروز", "dedupe_key": "nc-old-1",
            },
        ], "approved")
        gw_new = PolicyGateway()
        with patch("app.services.whatsapp.runner.get_client", return_value=gw_new), \
             patch("app.services.whatsapp.runner.time.sleep"):
            runner._work()
        sent_chats = [x[1] for x in gw_new.sent]
        assert sent_chats == ["989120000501@s.whatsapp.net", "989120000500@s.whatsapp.net"]
        assert store.outbox_counts() == {"sent": 3, "approved": 1}  # old-0 + n1 + old2 sent; n2 left approved
        assert "شروع چت جدید" in (runner.state["stopped_reason"] or "")

        # 5) Severe gateway error (401 / restricted) stops immediately on 1st failure
        settings.whatsapp_new_chat_daily_limit = 0
        _fresh_db()
        store.enqueue([
            {
                "rule_id": 1, "kind": "visitor_report", "recipient_kind": "visitor",
                "recipient_ref": str(i), "recipient_name": f"نفر {i}", "branch": "تهران",
                "phone": f"98912000060{i}", "message": "تست", "dedupe_key": f"sev-{i}",
            }
            for i in range(1, 4)
        ], "approved")
        gw_sev = PolicyGateway(fail_msg="Evolution 401: conflict device_removed restricted")
        with patch("app.services.whatsapp.runner.get_client", return_value=gw_sev), \
             patch("app.services.whatsapp.runner.time.sleep"):
            runner._work()
        assert store.outbox_counts() == {"failed": 1, "approved": 2}
        assert "توقف فوری" in (runner.state["stopped_reason"] or "")
    finally:
        (
            settings.whatsapp_enabled,
            settings.whatsapp_test_phone,
            settings.whatsapp_min_delay_seconds,
            settings.whatsapp_max_delay_seconds,
            settings.whatsapp_batch_size,
            settings.whatsapp_hourly_limit,
            settings.whatsapp_new_chat_daily_limit,
            settings.whatsapp_daily_limit,
            settings.whatsapp_pause_until,
            settings.whatsapp_send_from_hour,
            settings.whatsapp_send_to_hour,
        ) = old_vals


if __name__ == "__main__":
    import sys
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as exc:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(exc))
    sys.exit(1 if fails else 0)
