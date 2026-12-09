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
