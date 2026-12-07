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
    assert api_allowed(cogs_only_user, "/api/v1/finance/pnl/b2b") is False
    pnl_user = {"is_admin": False, "modules": ["pnl"]}
    assert api_allowed(pnl_user, "/api/v1/finance/pnl/stale-cogs") is True
