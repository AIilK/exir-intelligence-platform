import pandas as pd

import contest as CT


def _row(**overrides):
    base = {
        "date": "1405/08/15",
        "branch": "هیبرید مرکزی",
        "seller_key": "01-101",
        "seller": "علی رضایی",
        "seller_code": "101",
        "supervisor": "حسین احمدی",
        "product_code": "P1",
        "product": "کالای یک",
        "category": "رنگ مو",
        "brand": "برند الف",
        "customer_code": "C1",
        "inv_no": "F-1",
        "inv_id": "1001",
        "qty": 100.0,
        "net": 1_000_000.0,
        "payable": 1_100_000.0,
        "is_return": False,
        "is_sample": False,
    }
    base.update(overrides)
    return base


def _contest(**overrides):
    base = {
        "id": "c1",
        "name": "مسابقه تست",
        "date_from": "1405/08/01",
        "date_to": "1405/08/30",
        "products": ["P1", "P2"],
        "targets": [{"branch": "هیبرید مرکزی", "code": "101", "name": "علی رضایی", "target": 50.0}],
        "tiers": {"هیبرید مرکزی": "B"},
        "target_unit": "qty",
    }
    base.update(overrides)
    return base


def test_compute_aggregates_invoices_net_of_returns_and_filters():
    sales = pd.DataFrame([
        _row(inv_no="F-1", qty=80.0, net=800.0, payable=880.0, customer_code="C1"),
        _row(inv_no="F-2", qty=40.0, net=400.0, payable=440.0, customer_code="C2"),
        _row(inv_no="B-1", qty=-20.0, net=-200.0, payable=-220.0, customer_code="C2", is_return=True),
        # نمونه‌کالا، شعبه غیرهیبرید، کالای غیرمسابقه و تاریخ بیرون بازه باید حذف شوند
        _row(inv_no="S-1", qty=50.0, net=500.0, is_sample=True),
        _row(inv_no="O-1", branch="فروش مستقیم", seller_key="02-201", seller_code="201", qty=60.0),
        _row(inv_no="P-9", product_code="OTHER", qty=90.0),
        _row(inv_no="D-1", date="1405/08/05", qty=30.0),
    ])
    c = _contest()

    res = CT.compute(c, sales, lambda _b: "B", vat=False, period=("1405/08/10", "1405/08/30"))

    assert "late" not in res
    assert res["last_date"] == "1405/08/15"
    assert len(res["rows"]) == 1
    row = res["rows"][0]
    assert row["sale_qty"] == 120.0
    assert row["ret_qty"] == 20.0
    assert row["qty"] == 100.0
    assert row["net"] == 1000.0
    assert row["invoices"] == 3
    assert row["customers"] == 2
    assert "done_qty" not in row
    assert "requests" not in row

    res_vat = CT.compute(c, sales, lambda _b: "B", vat=True, period=("1405/08/10", "1405/08/30"))
    assert res_vat["rows"][0]["net"] == 1100.0


def test_compute_tier_targets_adds_only_active_invoice_visitors():
    sales = pd.DataFrame([
        # ویزیتور تارگت‌دار
        _row(seller_key="01-101", seller="علی رضایی", seller_code="101", qty=60.0),
        # ویزیتور فعال بدون تارگت فایل (باید با تارگت پیش‌فرض B=1000 اضافه شود)
        _row(seller_key="01-102", seller="مهدی کریمی", seller_code="102", qty=15.0, inv_no="F-2"),
        # فقط برگشتی در ماه جاری (نباید خودکار اضافه شود)
        _row(seller_key="01-103", seller="رضا باقری", seller_code="103", qty=-5.0, is_return=True, inv_no="B-2"),
        # حساب دفتر (نباید اضافه شود)
        _row(seller_key="01-104", seller="دفتر مرکزی", seller_code="104", qty=200.0, inv_no="F-3"),
        # سرپرست (نباید اضافه شود)
        _row(seller_key="01-105", seller="حسین احمدی", seller_code="105", qty=300.0, inv_no="F-4"),
    ])
    c = _contest(tier_targets={"A": 2000, "B": 1000})

    res = CT.compute(
        c,
        sales,
        lambda _b: "B",
        vat=False,
        supervisors=[("هیبرید مرکزی", "حسین احمدی")],
    )

    people_by_key = {p["seller_key"]: p for p in res["people"]}
    assert set(people_by_key) == {"01-101", "01-102"}
    assert people_by_key["01-101"]["target"] == 50.0
    assert people_by_key["01-102"]["target"] == 1000.0
    assert people_by_key["01-102"]["auto"] is True
    assert {r["seller_key"] for r in res["rows"]} == {"01-101", "01-102"}


def test_compute_filters_by_qualified_invoices_returns_and_exception():
    sales = pd.DataFrame([
        # فروش مجاز (درخواست و فاکتور در بازه)
        _row(inv_id=101, inv_no="F-101", qty=80.0, net=800.0),
        # استثنای هیبرید مرکزی (درخواست پیش از بازه ولی فاکتور در بازه)
        _row(inv_id=102, inv_no="F-102", qty=30.0, net=300.0),
        # فاکتور بدون درخواست در بازه (در qualified نیست)
        _row(inv_id=103, inv_no="F-103", qty=50.0, net=500.0),
        # برگشتی مربوط به فاکتور مجاز (باید کم شود)
        _row(inv_id=201, inv_no="B-201", qty=-10.0, net=-100.0, is_return=True),
        # برگشتی مربوط به فاکتور قدیمی/غیرمجاز (نباید کم شود)
        _row(inv_id=202, inv_no="B-202", qty=-40.0, net=-400.0, is_return=True),
    ])
    c = _contest()
    qualified = {
        "sales": {"101", "102"},
        "returns": {"201"},
        "exception": {"102"},
    }

    res = CT.compute(c, sales, lambda _b: "B", vat=False, period=("1405/08/10", "1405/09/10"), qualified=qualified)

    assert len(res["rows"]) == 1
    row = res["rows"][0]
    assert row["sale_qty"] == 110.0
    assert row["ret_qty"] == 10.0
    assert row["qty"] == 100.0
    assert row["net"] == 1000.0
    assert row["invoices"] == 3
    assert res["rule"] == {"on": True, "exc_qty": 30.0, "exc_invoices": 1}
