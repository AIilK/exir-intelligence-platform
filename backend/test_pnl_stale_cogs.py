from datetime import date
from fastapi.testclient import TestClient

from app.main import app
from app.services import pnl_stale_cogs_service as svc


def test_direct_purchased_skus_stale_and_fresh():
    as_of = date(2026, 12, 7)
    sku_sales = {
        "SKU_STALE": {"qty": 100, "brands": {"Padina"}, "channels": {"B2B"}},
        "SKU_FRESH": {"qty": 50, "brands": {"Base"}, "channels": {"هیبرید"}},
        "SKU_ZERO": {"qty": 0, "brands": {"Padina"}, "channels": {"B2B"}},
    }
    purchase_info = {
        "SKU_STALE": {"name": "کالای قدیمی", "unit_price": 1000.0, "inv_date": date(2026, 8, 1), "inv_no": "101"},
        "SKU_FRESH": {"name": "کالای جدید", "unit_price": 2000.0, "inv_date": date(2026, 11, 15), "inv_no": "102"},
    }
    res = svc.analyze_stale_cogs(
        sku_sales=sku_sales,
        boms={},
        purchase_info=purchase_info,
        part_names={"SKU_STALE": "کالای قدیمی", "SKU_FRESH": "کالای جدید"},
        group_of=lambda c: "گروه تست",
        unit_cost_fallback={},
        as_of=as_of,
        days=90,
    )

    by_code = {r["code"]: r for r in res["skus"]}
    assert "SKU_ZERO" not in by_code
    assert by_code["SKU_STALE"]["needs_repricing"] is True
    assert by_code["SKU_STALE"]["alarm_level"] == "critical"
    assert by_code["SKU_STALE"]["stale_cost_share"] == 1.0
    assert by_code["SKU_STALE"]["max_age_days"] == (as_of - date(2026, 8, 1)).days
    assert by_code["SKU_STALE"]["cogs_mrial"] == round(100 * 1000.0 * 1.3 * 1.2 / 1e6, 2)

    assert by_code["SKU_FRESH"]["needs_repricing"] is False
    assert by_code["SKU_FRESH"]["alarm_level"] == "ok"
    assert by_code["SKU_FRESH"]["stale_cost_share"] == 0.0
    assert res["summary"]["alarm_skus"] == 1
    assert res["summary"]["critical_skus"] == 1
    assert res["summary"]["ok_skus"] == 1


def test_multilevel_bom_mixed_leaves_and_reverse_index():
    as_of = date(2026, 12, 7)
    boms = {
        "SKU_MIX": {
            1: {
                "major": True,
                "active": True,
                "dq": 2.0,
                "nodes": [
                    {"node": 10, "parent": None, "part": "SKU_MIX", "std": 0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 11, "parent": 10, "part": "SEMI_1", "std": 2.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 12, "parent": 10, "part": "RAW_FRESH", "std": 2.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                ],
            }
        },
        "SEMI_1": {
            2: {
                "major": True,
                "active": True,
                "dq": 1.0,
                "nodes": [
                    {"node": 20, "parent": None, "part": "SEMI_1", "std": 0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 21, "parent": 20, "part": "RAW_STALE", "std": 1.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 22, "parent": 20, "part": "RAW_MISSING", "std": 1.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                ],
            }
        },
    }
    sku_sales = {
        "SKU_MIX": {"qty": 1000, "brands": {"Padina"}, "channels": {"B2B", "هیبرید"}},
        "SKU_WARN": {"qty": 500, "brands": {"Base"}, "channels": {"B2B"}},
    }
    boms["SKU_WARN"] = {
        3: {
            "major": True,
            "active": True,
            "dq": 1.0,
            "nodes": [
                {"node": 30, "parent": None, "part": "SKU_WARN", "std": 0, "waste": 0, "waste_pct": 0, "ineffective": False},
                {"node": 31, "parent": 30, "part": "RAW_STALE", "std": 1.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                {"node": 32, "parent": 30, "part": "RAW_FRESH", "std": 3.0, "waste": 0, "waste_pct": 0, "ineffective": False},
            ],
        }
    }
    purchase_info = {
        "RAW_STALE": {"name": "ماده قدیمی", "unit_price": 600.0, "inv_date": date(2026, 6, 1), "inv_no": "F-1"},
        "RAW_FRESH": {"name": "ماده تازه", "unit_price": 400.0, "inv_date": date(2026, 11, 20), "inv_no": "F-2"},
    }
    res = svc.analyze_stale_cogs(
        sku_sales=sku_sales,
        boms=boms,
        purchase_info=purchase_info,
        part_names={"SKU_MIX": "محصول ترکیبی", "SKU_WARN": "محصول هشدار", "RAW_MISSING": "ماده بدون فاکتور"},
        group_of=lambda c: "رنگ مو",
        unit_cost_fallback={},
        as_of=as_of,
        days=90,
    )

    by_code = {r["code"]: r for r in res["skus"]}
    mix = by_code["SKU_MIX"]
    # SKU_MIX: 1 * RAW_STALE (600) + 1 * RAW_FRESH (400) + 1 * RAW_MISSING (0) => stale share = 0.6
    assert mix["total_components"] == 3
    assert mix["stale_components"] == 1
    assert mix["missing_components"] == 1
    assert mix["stale_cost_share"] == 0.6
    assert mix["alarm_level"] == "critical"
    assert mix["material_cost_unit"] == 1000.0
    assert mix["cogs_mrial"] == round(1000 * 1000.0 * 1.3 * 1.2 / 1e6, 2)
    assert mix["stale_cogs_mrial"] == round(mix["cogs_mrial"] * 0.6, 2)

    warn = by_code["SKU_WARN"]
    # SKU_WARN: 1 * RAW_STALE (600) + 3 * RAW_FRESH (1200) => stale share = 600/1800 = 0.3333 -> warning
    assert warn["alarm_level"] == "warning"
    assert warn["stale_cost_share"] == 0.3333

    mats = {m["code"]: m for m in res["stale_materials"]}
    assert list(mats.keys()) == ["RAW_STALE"]
    assert mats["RAW_STALE"]["affected_sku_count"] == 2
    expected_impact = (1000 * 600.0 + 500 * 600.0) * 1.3 * 1.2 / 1e6
    assert mats["RAW_STALE"]["cogs_impact_mrial"] == round(expected_impact, 2)


def test_stale_cogs_route_does_not_hit_pnl_channel(monkeypatch):
    sentinel = {
        "status": "ready",
        "period": {"key": "1405", "label": "1405"},
        "summary": {"as_of_jalali": "1405/09/16", "threshold_days": 90, "total_skus": 0, "alarm_skus": 0,
                    "critical_skus": 0, "warning_skus": 0, "ok_skus": 0, "total_cogs_mrial": 0.0,
                    "alarm_cogs_mrial": 0.0, "stale_weighted_cogs_mrial": 0.0, "stale_cogs_ratio": 0.0,
                    "stale_materials_count": 0},
        "skus": [],
        "stale_materials": [],
        "warnings": [],
    }
    called = {}

    def fake_get_stale_cogs(period=None, days=90, refresh=False):
        called["args"] = (period, days, refresh)
        return sentinel

    monkeypatch.setattr(svc, "get_stale_cogs", fake_get_stale_cogs)
    from app.auth import guard

    client = TestClient(app)
    r = client.get(
        "/api/v1/finance/pnl/stale-cogs?days=90&period=1405",
        headers={guard.INTERNAL_HEADER: guard.INTERNAL_TOKEN},
    )
    assert r.status_code == 200
    assert called["args"] == ("1405", 90, False)
    assert r.json()["summary"]["threshold_days"] == 90


def test_cogs_module_permissions():
    from app.auth.modules import MODULES, allowed_views, api_allowed

    assert "cogs" in MODULES
    assert "cogs" in MODULES["cogs"]["views"]
    cogs_only_user = {"is_admin": False, "modules": ["cogs"]}
    assert "cogs" in allowed_views(cogs_only_user)
    assert "pnl" not in allowed_views(cogs_only_user)
    assert api_allowed(cogs_only_user, "/api/v1/finance/pnl/stale-cogs") is True
    assert api_allowed(cogs_only_user, "/api/v1/finance/cogs/overrides") is True
    assert api_allowed(cogs_only_user, "/api/v1/finance/cogs/price-history") is True
    assert api_allowed(cogs_only_user, "/api/v1/finance/pnl/b2b") is False
    pnl_user = {"is_admin": False, "modules": ["pnl"]}
    assert api_allowed(pnl_user, "/api/v1/finance/pnl/stale-cogs") is True
    assert api_allowed(pnl_user, "/api/v1/finance/cogs/overrides") is True


def _bind_isolated_cogs_db(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.services import cogs_override_service as cov

    db_file = tmp_path / "test_cogs_overrides.db"
    test_engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    monkeypatch.setattr(cov, "engine", test_engine)
    monkeypatch.setattr(cov, "SessionLocal", TestSessionLocal)
    cov.init_tables(test_engine)
    return cov


def test_packaging_and_semi_finished_breakdown_and_overrides(tmp_path, monkeypatch):
    cov = _bind_isolated_cogs_db(tmp_path, monkeypatch)
    as_of = date(2026, 12, 7)
    boms = {
        "SKU_1": {
            1: {
                "major": True,
                "active": True,
                "dq": 1.0,
                "nodes": [
                    {"node": 1, "parent": None, "part": "SKU_1", "std": 0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 2, "parent": 1, "part": "3110110001", "std": 1.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 3, "parent": 1, "part": "3160110001", "std": 1.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 4, "parent": 1, "part": "8750100001", "std": 1.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                ],
            }
        },
        "8750100001": {
            2: {
                "major": True,
                "active": True,
                "dq": 1.0,
                "nodes": [
                    {"node": 10, "parent": None, "part": "8750100001", "std": 0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 11, "parent": 10, "part": "201001", "std": 2.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 12, "parent": 10, "part": "202001", "std": 3.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                ],
            }
        },
    }
    purchase_info = {
        "3110110001": {"name": "تیوب", "unit": "عدد", "unit_price": 5000.0, "inv_date": date(2026, 11, 25), "inv_no": "P1"},
        "3160110001": {"name": "جعبه", "unit_price": 3000.0, "inv_date": date(2026, 11, 26), "inv_no": "P2"},
        "201001": {"name": "اسانس", "unit_price": 10000.0, "inv_date": date(2026, 6, 1), "inv_no": "R1"},
        "202001": {"name": "حلال", "unit_price": 5000.0, "inv_date": date(2026, 7, 1), "inv_no": "R2"},
    }
    sku_sales = {"SKU_1": {"qty": 10, "brands": {"Padina"}, "channels": {"B2B"}}}

    res = svc.analyze_stale_cogs(
        sku_sales=sku_sales,
        boms=boms,
        purchase_info=purchase_info,
        part_names={"SKU_1": "رنگ مو"},
        group_of=lambda c: "رنگ مو",
        unit_cost_fallback={},
        as_of=as_of,
        days=90,
        part_units={"201001": "گرم", "202001": "کیلوگرم"},
    )
    row = res["skus"][0]
    assert row["packaging_components"] == 2
    assert row["semi_finished_components"] == 2
    assert row["packaging_cost_unit"] == 8000.0
    assert row["semi_finished_cost_unit"] == 35000.0  # 2*10000 + 3*5000
    assert row["material_cost_unit"] == 43000.0
    units_by_code = {c["code"]: c["unit"] for c in row["components"]}
    assert units_by_code["201001"] == "گرم"
    assert units_by_code["202001"] == "کیلوگرم"
    assert units_by_code["3110110001"] == "عدد"

    # ۱. تغییر دستی قیمت یک ماده اولیه و بررسی رفع آلارم آن ماده
    cov.set_override(
        "material",
        "201001",
        12000.0,
        part_name="اسانس",
        system_price=10000.0,
        note="استعلام جدید",
        effective_date=as_of,
        user={"id": 7, "username": "ali", "full_name": "علی"},
    )
    ov = cov.list_active_overrides()
    res_mat_ov = svc.analyze_stale_cogs(
        sku_sales=sku_sales,
        boms=boms,
        purchase_info=purchase_info,
        part_names={"SKU_1": "رنگ مو"},
        group_of=lambda c: "رنگ مو",
        unit_cost_fallback={},
        as_of=as_of,
        days=90,
        material_overrides=ov["materials"],
        sku_overrides=ov["skus"],
    )
    r_mat = res_mat_ov["skus"][0]
    assert r_mat["semi_finished_cost_unit"] == 39000.0  # 2*12000 + 3*5000
    assert r_mat["price_source"] == "manual_components"
    c201 = next(c for c in r_mat["components"] if c["code"] == "201001")
    assert c201["price_source"] == "manual"
    assert c201["system_unit_price"] == 10000.0
    assert c201["status"] == "fresh"

    # ۲. بازگشت ماده اولیه به راهکاران و ثبت تغییر دستی مستقیم روی خود SKU
    cov.reset_override("material", "201001", system_price=10000.0, user={"id": 7, "username": "ali", "full_name": "علی"})
    cov.set_override(
        "sku",
        "SKU_1",
        65000.0,
        part_name="رنگ مو",
        system_price=r_mat["system_unit_cost_m2"],
        note="قیمت مستقیم SKU",
        effective_date=as_of,
        user={"id": 7, "username": "ali", "full_name": "علی"},
    )
    ov2 = cov.list_active_overrides()
    res_sku_ov = svc.analyze_stale_cogs(
        sku_sales=sku_sales,
        boms=boms,
        purchase_info=purchase_info,
        part_names={"SKU_1": "رنگ مو"},
        group_of=lambda c: "رنگ مو",
        unit_cost_fallback={},
        as_of=as_of,
        days=90,
        material_overrides=ov2["materials"],
        sku_overrides=ov2["skus"],
    )
    r_sku = res_sku_ov["skus"][0]
    assert r_sku["price_source"] == "manual"
    assert r_sku["unit_cost_m2"] == 65000.0
    assert r_sku["alarm_level"] == "ok"
    assert r_sku["needs_repricing"] is False

    # ۳. بررسی تاریخچه کامل قیمت‌ها (ثبت دستی ماده + بازگشت + ثبت دستی SKU)
    hist = cov.list_price_history()
    assert len(hist) == 3
    assert [h["action"] for h in hist] == ["set", "reset", "set"]
    assert hist[0]["user_display"] == "علی"


def test_allocate_semi_finished_proportional_and_zero_fallback(tmp_path, monkeypatch):
    cov = _bind_isolated_cogs_db(tmp_path, monkeypatch)
    components = [
        {"code": "31101", "name": "تیوب", "category": "packaging", "qty_per_unit": 1.0, "unit_price": 5000.0, "system_unit_price": 5000.0},
        {"code": "20101", "name": "اسانس", "category": "semi_finished", "qty_per_unit": 2.0, "unit_price": 10000.0, "system_unit_price": 10000.0},
        {"code": "20201", "name": "حلال", "category": "semi_finished", "qty_per_unit": 3.0, "unit_price": 5000.0, "system_unit_price": 5000.0},
    ]
    # جمع فعلی نیمه‌ساخته: 2*10000 + 3*5000 = 35000 -> هدف دو برابر: 70000
    alloc = cov.allocate_semi_finished_total(
        "SKU_1",
        70000.0,
        components,
        note="تسهیم تست",
        effective_date=date(2026, 12, 7),
        user={"id": 1, "username": "admin", "full_name": "مدیر"},
    )
    assert alloc["updated_count"] == 2
    assert alloc["ratio"] == 2.0
    by_code = {i["code"]: i for i in alloc["items"]}
    assert by_code["20101"]["new_price"] == 20000.0
    assert by_code["20201"]["new_price"] == 10000.0
    # پکیجینگ نباید تغییر کند
    ov = cov.list_active_overrides()
    assert "31101" not in ov["materials"]
    assert ov["materials"]["20101"]["override_price"] == 20000.0

    # بررسی تاریخچه با batch_id مشترک
    hist = cov.list_price_history(source_sku="SKU_1")
    assert len(hist) == 2
    assert all(h["action"] == "allocate_semi_finished" for h in hist)
    assert hist[0]["batch_id"] == hist[1]["batch_id"] == alloc["batch_id"]

    # حالت خاص: وقتی هیچ‌کدام از متریال‌های نیمه‌ساخته قیمت ندارند (current_total == 0)
    zero_comps = [
        {"code": "20901", "name": "ماده A", "category": "semi_finished", "qty_per_unit": 2.0, "unit_price": 0.0, "system_unit_price": 0.0},
        {"code": "20902", "name": "ماده B", "category": "semi_finished", "qty_per_unit": 3.0, "unit_price": 0.0, "system_unit_price": 0.0},
    ]
    alloc_zero = cov.allocate_semi_finished_total("SKU_ZERO", 50000.0, zero_comps)
    assert alloc_zero["ratio"] is None
    assert all(i["new_price"] == 10000.0 for i in alloc_zero["items"])  # 50000 / (2 + 3)


def test_cogs_override_api_endpoints(tmp_path, monkeypatch):
    _bind_isolated_cogs_db(tmp_path, monkeypatch)
    from app.auth import guard

    monkeypatch.setattr(
        svc,
        "get_sku_components_for_allocation",
        lambda sku_code, period=None: [
            {"code": "20101", "name": "اسانس", "category": "semi_finished", "qty_per_unit": 2.0, "unit_price": 10000.0, "system_unit_price": 10000.0},
            {"code": "31101", "name": "تیوب", "category": "packaging", "qty_per_unit": 1.0, "unit_price": 5000.0, "system_unit_price": 5000.0},
        ],
    )

    client = TestClient(app)
    headers = {guard.INTERNAL_HEADER: guard.INTERNAL_TOKEN}

    r_post = client.post(
        "/api/v1/finance/cogs/overrides",
        json={"scope": "material", "part_code": "20101", "part_name": "اسانس", "price_rial": 15000, "system_price": 10000, "note": "تست API"},
        headers=headers,
    )
    assert r_post.status_code == 200
    assert r_post.json()["override"]["override_price"] == 15000.0

    r_list = client.get("/api/v1/finance/cogs/overrides", headers=headers)
    assert r_list.status_code == 200
    assert "20101" in r_list.json()["materials"]

    r_alloc = client.post(
        "/api/v1/finance/cogs/overrides/allocate-semi-finished",
        json={"sku_code": "SKU_1", "target_total_rial": 40000, "note": "تسهیم API"},
        headers=headers,
    )
    assert r_alloc.status_code == 200
    assert r_alloc.json()["updated_count"] == 1

    r_del = client.delete("/api/v1/finance/cogs/overrides/material/20101", headers=headers)
    assert r_del.status_code == 200
    assert r_del.json()["reset"] is True

    r_hist = client.get("/api/v1/finance/cogs/price-history?part_code=20101", headers=headers)
    assert r_hist.status_code == 200
    actions = [x["action"] for x in r_hist.json()["items"]]
    assert actions == ["reset", "allocate_semi_finished", "set"]


def test_semi_finished_usd_pricing_allocation_and_history(tmp_path, monkeypatch):
    cov = _bind_isolated_cogs_db(tmp_path, monkeypatch)
    user = {"id": 9, "username": "mgr", "full_name": "مدیر مالی"}

    # ۱. ثبت نرخ دلار مرجع (۸۵٬۰۰۰ تومان = ۸۵۰٬۰۰۰ ریال)
    rate_res = cov.set_usd_rate(850_000.0, note="نرخ اولیه", user=user)
    assert rate_res["usd_rate_rial"] == 850_000.0
    assert rate_res["usd_rate_toman"] == 85_000.0

    # ۲. قیمت‌گذاری کد نیمه‌ساخته بر حسب دلار (۱۰ دلار/کیلوگرم * ۸۵۰٬۰۰۰ = ۸٬۵۰۰٬۰۰۰ ریال/کیلوگرم)
    sf_ov = cov.set_semi_finished_override(
        "8100400003",
        usd_price_per_kg=10.0,
        part_name="نیمه‌ساخته پودر دکلره سفید",
        system_price_per_kg=5_000_000.0,
        note="بالک وارداتی",
        user=user,
    )
    assert sf_ov["override_price"] == 8_500_000.0
    assert sf_ov["usd_price"] == 10.0
    assert sf_ov["usd_rate_rial"] == 850_000.0

    # ۳. ساخت دو SKU که هر دو از یک کد نیمه‌ساخته مشترک استفاده می‌کنند (۳۰۰ گرم و ۲۰۰۰ گرم)
    boms = {
        "SKU_300G": {
            1: {
                "major": True,
                "active": True,
                "dq": 1.0,
                "nodes": [
                    {"node": 1, "parent": None, "part": "SKU_300G", "std": 0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 2, "parent": 1, "part": "8100400003", "std": 300.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 3, "parent": 1, "part": "31001", "std": 1.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                ],
            }
        },
        "SKU_2KG": {
            2: {
                "major": True,
                "active": True,
                "dq": 1.0,
                "nodes": [
                    {"node": 10, "parent": None, "part": "SKU_2KG", "std": 0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 11, "parent": 10, "part": "8100400003", "std": 2000.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 12, "parent": 10, "part": "31002", "std": 1.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                ],
            }
        },
        "8100400003": {
            3: {
                "major": True,
                "active": True,
                "dq": 1.0,
                "nodes": [
                    {"node": 20, "parent": None, "part": "8100400003", "std": 0, "waste": 0, "waste_pct": 0, "ineffective": False},
                    {"node": 21, "parent": 20, "part": "20100", "std": 1.0, "waste": 0, "waste_pct": 0, "ineffective": False},
                ],
            }
        },
    }
    sku_sales = {
        "SKU_300G": {"qty": 10, "brands": {"Padina"}, "channels": {"B2B"}},
        "SKU_2KG": {"qty": 5, "brands": {"Vina"}, "channels": {"B2B"}},
    }
    purchase_info = {
        "31001": {"name": "قوطی ۳۰۰", "unit_price": 500_000.0, "inv_date": date(2026, 11, 1), "inv_no": "P1"},
        "31002": {"name": "سطل ۲ کیلویی", "unit_price": 1_000_000.0, "inv_date": date(2026, 11, 1), "inv_no": "P2"},
        "20100": {"name": "پودر پایه", "unit_price": 5_000.0, "inv_date": date(2026, 5, 1), "inv_no": "R1"},
    }
    part_units = {"8100400003": "گرم", "31001": "عدد", "31002": "عدد", "20100": "گرم"}

    overrides = cov.list_active_overrides()
    res = svc.analyze_stale_cogs(
        sku_sales=sku_sales,
        boms=boms,
        purchase_info=purchase_info,
        part_names={"SKU_300G": "دکلره ۳۰۰", "SKU_2KG": "دکلره ۲ کیلویی", "8100400003": "نیمه‌ساخته پودر دکلره سفید"},
        group_of=lambda c: "پودر دکلره",
        unit_cost_fallback={},
        as_of=date(2026, 12, 10),
        days=90,
        material_overrides=overrides["materials"],
        sku_overrides=overrides["skus"],
        part_units=part_units,
        semi_finished_overrides=overrides["semi_finished"],
    )
    by_code = {r["code"]: r for r in res["skus"]}
    # ۳۰۰ گرم = ۰.۳ کیلوگرم * ۸٬۵۰۰٬۰۰۰ = ۲٬۵۵۰٬۰۰۰؛ پکیجینگ = ۵۰۰٬۰۰۰؛ با ۳۰٪ سربار = ۳٬۹۶۵٬۰۰۰
    assert by_code["SKU_300G"]["semi_finished_cost_unit"] == 2_550_000.0
    assert by_code["SKU_300G"]["packaging_cost_unit"] == 500_000.0
    assert by_code["SKU_300G"]["unit_cost_m2"] == round((2_550_000.0 + 500_000.0) * 1.3, 2)
    # ۲۰۰۰ گرم = ۲ کیلوگرم * ۸٬۵۰۰٬۰۰۰ = ۱۷٬۰۰۰٬۰۰۰؛ پکیجینگ = ۱٬۰۰۰٬۰۰۰؛ با ۳۰٪ سربار = ۲۳٬۴۰۰٬۰۰۰
    assert by_code["SKU_2KG"]["semi_finished_cost_unit"] == 17_000_000.0
    assert by_code["SKU_2KG"]["packaging_cost_unit"] == 1_000_000.0
    assert by_code["SKU_2KG"]["unit_cost_m2"] == round((17_000_000.0 + 1_000_000.0) * 1.3, 2)

    assert len(res["semi_finished_catalog"]) == 1
    assert res["semi_finished_catalog"][0]["code"] == "8100400003"
    assert res["semi_finished_catalog"][0]["sku_count"] == 2

    # ۴. تغییر نرخ دلار به ۹۰٬۰۰۰ تومان و بازمحاسبه خودکار کدهای دلاری
    rate2 = cov.set_usd_rate(900_000.0, apply_to_usd_overrides=True, user=user)
    assert rate2["recalculated_count"] == 1
    ov2 = cov.list_active_overrides()
    assert ov2["semi_finished"]["8100400003"]["override_price"] == 9_000_000.0

    # ۵. بازگشت به راهکاران و بررسی تاریخچه
    reset_res = cov.reset_override("semi_finished", "8100400003", system_price=5_000_000.0, user=user)
    assert reset_res["reset"] is True
    hist = cov.list_price_history()
    assert [h["action"] for h in hist] == [
        "reset",
        "reprice_usd_rate",
        "set_usd_rate",
        "set_semi_finished",
        "set_usd_rate",
    ]


def test_cogs_usd_rate_and_semi_finished_api(tmp_path, monkeypatch):
    _bind_isolated_cogs_db(tmp_path, monkeypatch)
    from app.auth import guard

    client = TestClient(app)
    headers = {guard.INTERNAL_HEADER: guard.INTERNAL_TOKEN}

    r1 = client.post(
        "/api/v1/finance/cogs/usd-rate",
        json={"usd_rate_rial": 880000, "apply_to_usd_overrides": False},
        headers=headers,
    )
    assert r1.status_code == 200
    assert r1.json()["usd_rate_toman"] == 88000.0

    r2 = client.post(
        "/api/v1/finance/cogs/semi-finished/price",
        json={"sf_code": "8100400003", "part_name": "نیمه‌ساخته تست", "usd_price_per_kg": 5.0},
        headers=headers,
    )
    assert r2.status_code == 200
    assert r2.json()["override"]["override_price"] == 4_400_000.0

    r3 = client.get("/api/v1/finance/cogs/usd-rate", headers=headers)
    assert r3.status_code == 200
    assert r3.json()["usd_rate_rial"] == 880000.0

    r4 = client.post(
        "/api/v1/finance/cogs/usd-rate",
        json={"usd_rate_rial": 900000, "apply_to_usd_overrides": True},
        headers=headers,
    )
    assert r4.status_code == 200
    assert r4.json()["recalculated_count"] == 1


def test_cogs_and_cogs2_profiles_are_isolated(tmp_path, monkeypatch):
    cov = _bind_isolated_cogs_db(tmp_path, monkeypatch)
    cogs2_file = tmp_path / "test_cogs2_overrides.db"
    monkeypatch.setattr(cov, "COGS2_DB_PATH", cogs2_file)
    monkeypatch.setattr(cov, "_cogs2_engine", None)
    monkeypatch.setattr(cov, "_cogs2_session_local", None)

    from app.auth import guard

    client = TestClient(app)
    headers = {guard.INTERNAL_HEADER: guard.INTERNAL_TOKEN}

    # ۱. تغییر در تب اصلی (cogs)
    r_sf = client.post(
        "/api/v1/finance/cogs/semi-finished/price",
        json={
            "sf_code": "8100400002",
            "part_name": "نیمه‌ساخته پودر آبی",
            "usd_price_per_kg": 4.0,
            "usd_rate_rial": 2_800_000,
            "profile": "cogs",
        },
        headers=headers,
    )
    assert r_sf.status_code == 200

    # ۲. تغییر جداگانه در تب نسخه دوم (cogs2)
    r_mat = client.post(
        "/api/v1/finance/cogs/overrides",
        json={
            "scope": "material",
            "part_code": "20101",
            "part_name": "اسانس نسخه ۲",
            "price_rial": 99_000,
            "system_price": 50_000,
            "profile": "cogs2",
        },
        headers=headers,
    )
    assert r_mat.status_code == 200

    # ۳. بررسی جداسازی کامل قیمت‌های فعال
    ov_cogs = client.get("/api/v1/finance/cogs/overrides?profile=cogs", headers=headers).json()
    ov_cogs2 = client.get("/api/v1/finance/cogs/overrides?profile=cogs2", headers=headers).json()
    assert "8100400002" in ov_cogs["semi_finished"]
    assert "20101" not in ov_cogs["materials"]
    assert "8100400002" not in ov_cogs2["semi_finished"]
    assert "20101" in ov_cogs2["materials"]

    # ۴. بررسی جداسازی کامل تاریخچه
    h_cogs = client.get("/api/v1/finance/cogs/price-history?profile=cogs", headers=headers).json()["items"]
    h_cogs2 = client.get("/api/v1/finance/cogs/price-history?profile=cogs2", headers=headers).json()["items"]
    assert {x["part_code"] for x in h_cogs} == {"8100400002", "usd_rate_rial"}
    assert {x["part_code"] for x in h_cogs2} == {"20101"}


def test_set_overrides_batch_updates_atomically_with_batch_id(tmp_path, monkeypatch):
    cov = _bind_isolated_cogs_db(tmp_path, monkeypatch)
    res = cov.set_overrides_batch(
        items=[
            {"part_code": "3160110001", "part_name": "جعبه رنگ مو ۱۰۰ میل ۰-۱", "system_price": 45000.0, "old_price": 45000.0},
            {"part_code": "3160110002", "part_name": "جعبه رنگ مو ۱۰۰ میل ۰-۳", "system_price": 45000.0, "old_price": 45000.0},
            {"part_code": "3160110001", "part_name": "جعبه تکراری", "system_price": 45000.0, "old_price": 45000.0},
        ],
        price_rial=60000.0,
        note="بروزرسانی گروهی جعبه رنگ مو ۱۰۰ میل",
        effective_date=date(2026, 12, 19),
        user={"id": 3, "username": "pricing", "full_name": "مسئول قیمت‌گذاری"},
        source_sku="1100101001",
    )
    assert res["updated_count"] == 2
    assert bool(res["batch_id"])
    assert {it["part_code"] for it in res["items"]} == {"3160110001", "3160110002"}

    ov = cov.list_active_overrides()
    assert ov["materials"]["3160110001"]["override_price"] == 60000.0
    assert ov["materials"]["3160110002"]["override_price"] == 60000.0

    hist = cov.list_price_history(action="batch_packaging")
    assert len(hist) == 2
    assert {h["part_code"] for h in hist} == {"3160110001", "3160110002"}
    assert all(h["batch_id"] == res["batch_id"] for h in hist)
    assert all(h["new_price"] == 60000.0 for h in hist)
    assert all(h["action"] == "batch_packaging" for h in hist)


def test_import_raw_materials_usd_kg_and_usd_repricing(tmp_path, monkeypatch):
    cov = _bind_isolated_cogs_db(tmp_path, monkeypatch)
    res = cov.import_raw_materials_usd_kg(
        items=[
            {"part_code": "201001", "part_name": "اسانس گرمی", "unit": "گرم", "usd_per_kg": 10.0, "system_price": 5000.0},
            {"part_code": "202001", "part_name": "حلال کیلویی", "unit": "کیلوگرم", "usd_per_kg": 4.0, "system_price": 3000000.0},
        ],
        usd_rate_rial=1_000_000.0,
        note="آپلود تست اکسل",
        effective_date=date(2026, 12, 19),
        user={"id": 5, "username": "mat", "full_name": "مدیر مواد"},
    )
    assert res["updated_count"] == 2
    assert bool(res["batch_id"])

    ov = cov.list_active_overrides()
    # گرم: (10 * 1,000,000) / 1000 = 10,000 ریال/گرم و 0.01 دلار/گرم
    assert ov["materials"]["201001"]["override_price"] == 10_000.0
    assert ov["materials"]["201001"]["usd_price"] == 0.01
    assert ov["materials"]["201001"]["usd_rate_rial"] == 1_000_000.0
    # کیلوگرم: 4 * 1,000,000 = 4,000,000 ریال/کیلوگرم و 4 دلار/کیلوگرم
    assert ov["materials"]["202001"]["override_price"] == 4_000_000.0
    assert ov["materials"]["202001"]["usd_price"] == 4.0

    # تغییر نرخ دلار به ۱٬۲۰۰٬۰۰۰ ریال باید هر دو ماده اولیه دلاری را بازمحاسبه کند
    rate_res = cov.set_usd_rate(
        1_200_000.0,
        apply_to_usd_overrides=True,
        user={"id": 5, "username": "mat", "full_name": "مدیر مواد"},
    )
    assert rate_res["recalculated_count"] == 2
    ov2 = cov.list_active_overrides()
    assert ov2["materials"]["201001"]["override_price"] == 12_000.0
    assert ov2["materials"]["202001"]["override_price"] == 4_800_000.0


def test_raw_materials_excel_preview_endpoint(tmp_path, monkeypatch):
    import io
    from openpyxl import Workbook
    from app.auth import guard

    _bind_isolated_cogs_db(tmp_path, monkeypatch)

    fake_stale = {
        "skus": [
            {
                "code": "SKU_1",
                "name": "رنگ مو تست",
                "components": [
                    {
                        "code": "201001",
                        "name": "اسانس گرمی",
                        "unit": "گرم",
                        "category": "semi_finished",
                        "unit_price": 8000.0,
                        "system_unit_price": 8000.0,
                        "price_source": "rahkaran",
                        "override_meta": None,
                    },
                    {
                        "code": "202001",
                        "name": "حلال کیلویی",
                        "unit": "کیلوگرم",
                        "category": "semi_finished",
                        "unit_price": 3000000.0,
                        "system_unit_price": 3000000.0,
                        "price_source": "rahkaran",
                        "override_meta": None,
                    },
                ],
            }
        ]
    }
    monkeypatch.setattr(svc, "get_stale_cogs", lambda period=None, days=90, refresh=False, profile="cogs": fake_stale)

    wb = Workbook()
    ws = wb.active
    ws.append(["کد راهکاران", "نام ماده اولیه", "قیمت هر کیلوگرم (دلار)", "توضیح (اختیاری)"])
    ws.append(["201001", "اسانس گرمی", 12.5, "استعلام جدید"])
    ws.append(["202001", "حلال کیلویی", "", "ردیف بدون قیمت باید نادیده گرفته شود"])
    ws.append(["999999", "کد ناموجود", 5.0, ""])
    ws.append(["201001", "نامعتبر", "abc", ""])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    client = TestClient(app)
    r = client.post(
        "/api/v1/finance/cogs/raw-materials/excel-preview?profile=cogs2",
        files={"file": ("raw.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers={guard.INTERNAL_HEADER: guard.INTERNAL_TOKEN},
    )
    assert r.status_code == 200
    body = r.json()
    assert len(body["matched"]) == 1
    assert body["matched"][0]["part_code"] == "201001"
    assert body["matched"][0]["divisor"] == 1000.0
    assert body["matched"][0]["usd_per_kg"] == 12.5
    assert body["skipped_empty"] == 1
    assert len(body["unmatched"]) == 1
    assert body["unmatched"][0]["code"] == "999999"
    assert len(body["invalid"]) == 1


def test_cogs2_wal_mode_and_auto_backup(tmp_path, monkeypatch):
    import sqlite3
    from app.services import cogs_override_service as cov

    db_file = tmp_path / "cogs_v2.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(cov, "COGS2_DB_PATH", db_file)
    monkeypatch.setattr(cov, "COGS2_BACKUP_DIR", backup_dir)
    monkeypatch.setattr(cov, "_cogs2_engine", None)
    monkeypatch.setattr(cov, "_cogs2_session_local", None)
    monkeypatch.setattr(cov, "_last_auto_backup_ts", {})

    # First call initializes the isolated cogs_v2 DB in WAL mode
    cov.list_active_overrides(profile="cogs2")
    con = sqlite3.connect(str(db_file))
    try:
        jm = con.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        con.close()
    assert str(jm).lower() == "wal"

    # Bulk Excel import must trigger an automatic backup before writing
    cov.import_raw_materials_usd_kg(
        items=[{"part_code": "201001", "part_name": "اسانس", "unit": "گرم", "usd_per_kg": 10.0}],
        usd_rate_rial=1_000_000.0,
        profile="cogs2",
    )
    backups = list(backup_dir.glob("cogs_v2_*.db"))
    assert len(backups) == 1
    bcon = sqlite3.connect(str(backups[0]))
    try:
        ic = bcon.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        bcon.close()
    assert str(ic).lower() == "ok"



