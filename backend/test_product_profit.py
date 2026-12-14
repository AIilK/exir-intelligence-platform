from __future__ import annotations

from io import BytesIO
from unittest.mock import patch

from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.services import product_profit_service as svc


def _memory_session():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    svc.init_tables(eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    return Session()


def test_compute_channel_profit_defaults_discount_negative_and_missing():
    # کارآمد: 25% Opex, 0% discount -> price=1000, cogs=600 -> opex=250, profit=150 (15%)
    r1 = svc.compute_channel_profit(1000.0, 600.0, 25.0, 0.0)
    assert r1 is not None
    assert r1["net_price_rial"] == 1000.0
    assert r1["opex_rial"] == 250.0
    assert r1["profit_rial"] == 150.0
    assert r1["margin_pct"] == 15.0

    # راهکاران: 15% Opex, 10% manual discount -> price=1000 -> net=900 -> opex=135 -> cogs=500 -> profit=265
    r2 = svc.compute_channel_profit(1000.0, 500.0, 15.0, 10.0)
    assert r2 is not None
    assert r2["discount_rial"] == 100.0
    assert r2["net_price_rial"] == 900.0
    assert r2["opex_rial"] == 135.0
    assert r2["profit_rial"] == 265.0
    assert r2["margin_pct"] == round((265.0 / 900.0) * 100.0, 2)

    # زنجیره‌ای / آنلاین / صادرات: 10% Opex, negative profit when COGS is high
    r3 = svc.compute_channel_profit(1000.0, 950.0, 10.0, 0.0)
    assert r3 is not None
    assert r3["opex_rial"] == 100.0
    assert r3["profit_rial"] == -50.0
    assert r3["margin_pct"] == -5.0

    # Missing COGS returns price/opex metrics with None profit & margin
    r4 = svc.compute_channel_profit(1000.0, None, 10.0, 5.0)
    assert r4 is not None
    assert r4["net_price_rial"] == 950.0
    assert r4["opex_rial"] == 95.0
    assert r4["profit_rial"] is None
    assert r4["margin_pct"] is None

    # Zero/None price returns None
    assert svc.compute_channel_profit(None, 500.0, 15.0, 0.0) is None
    assert svc.compute_channel_profit(0.0, 500.0, 15.0, 0.0) is None


def test_settings_round_trip_in_memory():
    db = _memory_session()
    try:
        initial = svc.get_settings(db=db)
        assert initial["opex_pct"] == svc.DEFAULT_OPEX_PCT
        assert initial["channel_discounts"] == {}
        assert initial["sku_discounts"] == {}

        saved = svc.save_settings(
            opex_pct={"karamad": 24, "rahkaran": 16, "chain": 11, "online": 12, "export": 9},
            channel_discounts={"karamad": 5.0, "rahkaran": None, "chain": 0},
            sku_discounts={"SKU-1": 7.5, "SKU-2": ""},
            updated_by="مدیر تست",
            db=db,
        )
        assert saved["opex_pct"]["karamad"] == 24.0
        assert saved["opex_pct"]["rahkaran"] == 16.0
        assert saved["channel_discounts"] == {"karamad": 5.0}
        assert saved["sku_discounts"] == {"SKU-1": 7.5}
        assert saved["updated_by"] == "مدیر تست"

        loaded = svc.get_settings(db=db)
        assert loaded["opex_pct"] == saved["opex_pct"]
        assert loaded["channel_discounts"] == {"karamad": 5.0}
        assert loaded["sku_discounts"] == {"SKU-1": 7.5}
    finally:
        db.close()


def _mock_sources():
    cp_overview = {
        "generated_at": "1405/09/21 12:00",
        "sold_from_jalali": "1405/01/01",
        "errors": [],
        "brands": ["برند الف", "برند ب"],
        "categories": ["کرم", "شامپو"],
        "chain_columns": [{"price_type_id": 10, "name": "افق کوروش"}],
        "matrix": [
            {
                "code": "SKU-100",
                "name": "کرم مرطوب‌کننده",
                "brand": "برند الف",
                "category": "کرم",
                "hybrid_karamad_rial": 1_000_000.0,
                "b2b_rial": 850_000.0,
                "hybrid_rahkaran_rial": None,
                "chain_prices": {"10": 900_000.0},
                "chain_min_rial": 900_000.0,
                "chain_max_rial": 900_000.0,
                "internet_rial": 950_000.0,
                "export_price": 2.0,
                "export_currency": "دلار",
                "b2b_list": {"title": "لیست B2B"},
                "hybrid_rahkaran_list": None,
                "hybrid_karamad_source": "تک‌فروشی",
            },
            {
                "code": "SKU-200",
                "name": "شامپو تقویت‌کننده",
                "brand": "برند ب",
                "category": "شامپو",
                "hybrid_karamad_rial": 500_000.0,
                "b2b_rial": None,
                "hybrid_rahkaran_rial": 450_000.0,
                "chain_prices": {},
                "chain_min_rial": None,
                "chain_max_rial": None,
                "internet_rial": None,
                "export_price": None,
                "export_currency": None,
                "b2b_list": None,
                "hybrid_rahkaran_list": {"title": "هیبرید راهکاران"},
                "hybrid_karamad_source": "تک‌فروشی",
            },
        ],
    }
    stale_cogs = {
        "warnings": [],
        "usd_rate": {"effective_usd_rate_rial": 700_000.0},
        "skus": [
            {
                "code": "SKU-100",
                "name": "کرم مرطوب‌کننده",
                "group": "کرم",
                "unit_cost_m2": 500_000.0,
                "price_source": "rahkaran",
                "alarm_level": "ok",
                "packaging_cost_unit": 100_000.0,
                "semi_finished_cost_unit": 300_000.0,
                "qty": 120,
            }
        ],
    }
    return cp_overview, stale_cogs


def test_get_overview_and_export_excel():
    db = _memory_session()
    cp_overview, stale_cogs = _mock_sources()
    try:
        with (
            patch.object(svc.channel_prices_service, "overview", return_value=cp_overview),
            patch.object(svc.pnl_stale_cogs_service, "get_stale_cogs", return_value=stale_cogs),
            patch.object(svc, "_lookup_missing_cogs", return_value={}),
        ):
            ov = svc.get_overview(cogs_profile="cogs", refresh=False, db=db)
            assert ov["status"] == "success"
            assert ov["default_opex_pct"] == svc.DEFAULT_OPEX_PCT
            assert ov["usd_rate_rial"] == 700_000.0

            by_code = {it["code"]: it for it in ov["items"]}
            assert by_code["SKU-100"]["cogs_rial"] == 500_000.0
            assert by_code["SKU-100"]["prices"]["karamad"] == 1_000_000.0
            assert by_code["SKU-100"]["prices"]["rahkaran"] == 850_000.0
            assert by_code["SKU-100"]["prices"]["chain"] == 900_000.0
            assert by_code["SKU-100"]["prices"]["online"] == 950_000.0
            assert by_code["SKU-100"]["prices"]["export"] == 1_400_000.0

            # SKU-200 has missing COGS and falls back to hybrid_rahkaran_rial for rahkaran
            assert by_code["SKU-200"]["cogs_rial"] is None
            assert by_code["SKU-200"]["prices"]["rahkaran"] == 450_000.0

            content, fname = svc.export_excel(
                cogs_profile="cogs",
                opex_pct={"karamad": 25, "rahkaran": 15, "chain": 10, "online": 10, "export": 10},
                channel_discounts={"karamad": 5},
                sku_discounts={},
                visible_channels=["karamad", "rahkaran", "chain"],
                db=db,
            )
            assert fname.startswith("product-profit-") and fname.endswith(".xlsx")
            wb = load_workbook(BytesIO(content))
            assert wb.sheetnames == ["سود به ریز SKU", "سود به تفکیک گروه کالا"]
            ws1 = wb["سود به ریز SKU"]
            ws2 = wb["سود به تفکیک گروه کالا"]
            assert ws1.max_row == 3  # header + 2 SKUs
            assert ws2.max_row == 3  # header + 2 groups (کرم, شامپو)
    finally:
        db.close()
