"""جدول ریز کارت‌های نمای مدیر: جمع ردیف‌ها باید همان عدد کارت باشد."""
from datetime import date
from types import SimpleNamespace

import pytest

from app.services import manager_combined_service as mcs
from app.services.liquidity import received_cheques
from test_liquidity_received_cheques import _service


@pytest.fixture(autouse=True)
def _fresh_cache():
    received_cheques.clear_cache()
    mcs._cache.clear()
    yield
    received_cheques.clear_cache()
    mcs._cache.clear()


def test_open_list_rows_add_up_to_future_cheques_card():
    svc = _service()
    report = svc.report(horizon_days=365)["data"]
    detail = svc.open_list(horizon_days=365)
    assert detail["count"] == report["kpis"]["horizon"]["count"]
    assert detail["amount_rial"] == pytest.approx(report["kpis"]["horizon"]["definite_rial"])
    assert sum(r["amount_rial"] for r in detail["cheques"]) == pytest.approx(detail["amount_rial"])
    # تسویه هیبرید و چک سررسیدگذشته داخل جدول نیست
    assert all(r["days_to_due"] >= 0 for r in detail["cheques"])
    assert not any("هیبرید" in r["customer_name"] for r in detail["cheques"] if r["system"] == "rahkaran")
    assert all(r["holding_label"] for r in detail["cheques"])


def test_open_list_flags_raw_material_buyers():
    from test_liquidity_received_cheques import KARAMAD, TODAY, _prediction

    rahkaran = [
        _prediction(10, 5, 1000, 80, name="نماینده الف", ref=712345),
        _prediction(11, 6, 2000, 80, name="شرکت شیمی - خرید مواد اولیه", ref=106123),
        _prediction(12, 7, 3000, 80, name="زرسیما نامی رسا", ref=106200),
        _prediction(13, 8, 4000, 80, name="هیبرید غرب - مواد اولیه", ref=106999),
        _prediction(14, 9, 5000, 80, name="نماینده مواد آرایشی", ref=820001),
    ]
    svc = received_cheques.ReceivedChequeService(
        today=TODAY,
        fetchers={
            "rahkaran": lambda: list(rahkaran),
            "rahkaran_returned": lambda: [],
            "rahkaran_raw_material_codes": lambda: ["106200"],
            "karamad": lambda: list(KARAMAD),
        },
    )
    report = svc.report(horizon_days=365)["data"]
    detail = svc.open_list(horizon_days=365)
    assert detail["amount_rial"] == pytest.approx(report["kpis"]["horizon"]["definite_rial"])
    by_id = {r["cheque_id"]: r for r in detail["cheques"]}
    assert "rahkaran:13" not in by_id  # تسویه هیبرید همچنان حذف می‌شود
    assert by_id["rahkaran:10"]["is_raw_material"] is False
    assert by_id["rahkaran:11"]["is_raw_material"] is True   # نام شامل «مواد» خارج از ۷-۹xxxxx
    assert by_id["rahkaran:12"]["is_raw_material"] is True   # کد در rahkaran_raw_material_codes
    assert by_id["rahkaran:14"]["is_raw_material"] is False  # کد ۷-۹xxxxx نماینده محسوب می‌شود
    assert all(r["is_raw_material"] is False for r in detail["cheques"] if r["channel"] == "hybrid")


def _move(day, code, name, account, method, amount, count=1):
    return SimpleNamespace(day=day, counterpart_code=code, counterpart_name=name, account_code=account,
                           account_name="حساب", method=method, count=count, amount_rial=amount)


MOVES = [
    ("product", _move(date(2026, 10, 1), "712345", "نماینده الف", "123003", "bank", 1000.0), 1000.0),
    ("product", _move(date(2026, 10, 2), "712345", "نماینده الف", "123003", "cash", 250.0), 250.0),
    ("product", _move(date(2026, 10, 3), "500001", "مشتری صادراتی", "123010", "bank", 4000.0), 4000.0),
    ("product", _move(date(2026, 10, 3), "300001", "مشتری دیگر", "123004", "bank", 90.0), 90.0),
    ("raw_material", _move(date(2026, 10, 4), "400001", "خریدار مواد", "124046", "bank", 700.0), 700.0),
    ("raw_material", _move(date(2026, 10, 5), "400001", "خریدار مواد", "124046", "cash", 30.0), 30.0),
]


def test_collection_detail_rows_match_card_totals(monkeypatch):
    monkeypatch.setattr(mcs, "_collection_movements", lambda y, m: list(MOVES))
    summary = mcs.rahkaran_collections(1405, 8)
    raw = mcs.card_detail("raw", 1405, 8)
    coll = mcs.card_detail("coll", 1405, 8)
    assert raw["amount_rial"] == pytest.approx(summary["raw_material"]["amount_rial"]) == pytest.approx(730.0)
    assert coll["amount_rial"] == pytest.approx(summary["product"]["amount_rial"])
    assert len(raw["rows"]) == 2 and len(coll["rows"]) == 4
    # بخش هر ردیف همان بخش کارت (segments) است
    by_seg = {}
    for r in coll["rows"]:
        by_seg[r["segment"]] = by_seg.get(r["segment"], 0) + r["amount_rial"]
    for g in summary["product"]["segments"]:
        assert by_seg.get(g["key"], 0) == pytest.approx(g["amount_rial"])
    assert {r["method_label"] for r in raw["rows"]} == {"نقد (صندوق)", "حواله / بانکی"}


def test_open_detail_rows_and_overview_hides_full_list(monkeypatch):
    rep = {"balance_rial": 900.0, "returned_rial": 100.0, "customer_count": 2, "debtor_count": 2, "top": [],
           "debtors": [{"code": "712345", "name": "الف", "balance_rial": 600.0, "returned_rial": 100.0},
                       {"code": "712346", "name": "ب", "balance_rial": 300.0, "returned_rial": 0.0}]}
    monkeypatch.setattr(mcs, "_receivables_report", lambda: rep)
    detail = mcs.card_detail("open", 1405, 8)
    assert detail["amount_rial"] == 1000.0
    assert sum(r["total_rial"] for r in detail["rows"]) == pytest.approx(detail["amount_rial"])

    for name in ("rahkaran_sales", "rahkaran_export", "karamad_sales", "rahkaran_receivables", "today_inflows"):
        monkeypatch.setattr(mcs, name, lambda *a: {})
    monkeypatch.setattr(mcs, "rahkaran_collections", lambda *a: {})
    out = mcs.overview(1405, 8)
    assert "debtors" not in out["receivables_report"]
    assert out["receivables_report"]["balance_rial"] == 900.0


def test_unknown_card_is_rejected():
    with pytest.raises(ValueError):
        mcs.card_detail("nope", 1405, 8)


def test_detail_routes_follow_existing_module_rules():
    from app.auth.modules import api_allowed

    sales_user = {"modules": ["sales"]}
    nobody = {"modules": ["pnl"]}
    assert api_allowed(sales_user, "/api/v1/finance/manager-combined/detail/raw")
    assert not api_allowed(nobody, "/api/v1/finance/manager-combined/detail/raw")


def test_process_health_rows_only_in_detail(monkeypatch):
    """ردیف‌های کارت‌های فرصت بهبود فقط از detail می‌آیند؛ پاسخ اصلی فقط row_count دارد."""
    import time as _t

    import pytest

    from app.services import process_health_service as s
    data = {"status": "ready", "items": [{"key": "voucher_lag", "title": "t", "rows": [{"n": 1}, {"n": 2}]}],
            "errors": [], "built_at": "x", "from_jalali": "a", "to_jalali": "b"}
    monkeypatch.setitem(s._state, "data", data)
    monkeypatch.setitem(s._state, "at", _t.time())
    item = s.load()["items"][0]
    assert "rows" not in item and item["row_count"] == 2
    assert s.detail("voucher_lag")["rows"] == [{"n": 1}, {"n": 2}]
    with pytest.raises(KeyError):
        s.detail("nope")
    from app.auth.modules import API_RULES
    path = "/api/v1/finance/process-health/detail/voucher_lag"
    assert next(m for pre, m in API_RULES if path.startswith(pre)) == ("management",)
