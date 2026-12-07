from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

from app.services import pnl_live_service as service


def test_hybrid_sql_includes_chain_online_and_tehran_east():
    for keyword in ("هیبرید", "زنجیره", "اینترنت", "تهران - شرق"):
        assert keyword in service.HYBRID_SQL
        assert keyword in service.HYBRID_EXPENSE_SQL


def test_merge_purchase_prices_prefers_rahkaran_and_fills_from_karamad():
    rahkaran = {"1001": 500.0, "1002": 700.0}
    karamad = {"1002": 999.0, "2001": 300.0}
    merged = service._merge_purchase_prices(rahkaran, karamad)
    assert merged == {"1001": 500.0, "1002": 700.0, "2001": 300.0}


def test_partition_org_expenses_avoids_double_counting():
    rahkaran_rows = [
        {"gl": "7110", "gl_title": "حقوق", "sl": "711001", "sl_title": "دستمزد", "dl4": "500001", "dl4_title": "تولید", "amount": 100_000_000},
        {"gl": "7130", "gl_title": "فروش", "sl": "713001", "sl_title": "تبلیغات", "dl4": "570000", "dl4_title": "عمومی", "amount": 40_000_000},
        {"gl": "7120", "gl_title": "عملیاتی", "sl": "712022", "sl_title": "کارمزد", "dl4": "", "dl4_title": "", "amount": 10_000_000},
    ]
    karamad_rows = [
        {"gl": "81", "sl": "8101", "sl_name": "حقوق شعبه", "branch": "زنجیره ای", "amount": 25_000_000},
        {"gl": "81", "sl": "8138", "sl_name": "پورسانت", "branch": "هیبرید تهران", "amount": 15_000_000},
    ]
    part = service._partition_org_expenses(
        rahkaran_rows,
        karamad_rows,
        conversion_sl_codes={"711001"},
        cost_center_dls={"500001"},
    )
    assert part["production_absorbed"] == 100.0
    assert part["bank_fees"] == 10.0
    assert part["rahkaran_opex_by_gl"]["7130"]["amount"] == 40.0
    assert "7110" not in part["rahkaran_opex_by_gl"]
    assert part["karamad_opex_by_line"]["هزینه های حقوق و دستمزد"] == 25.0
    assert part["karamad_opex_by_line"]["هزینه پورسانت هیبرید من"] == 15.0
    assert part["grand_total_all_expenses"] == 190.0
    assert len(part["audit_rows"]) == 5


def _fake_channel_res(brands, qty, gross, ret, disc, cogs, part_code):
    rep = service.Report(brands)
    rep.add("Net Sales(QqtY)", qty, canon="qty")
    rep.add("Gross Sales (Mrials)", gross, canon="gross")
    rep.add("Return", ret, canon="return")
    rep.add("Discounts", disc, canon="discount", ratio_base="gross")
    net = {b: gross.get(b, 0) - ret.get(b, 0) - disc.get(b, 0) for b in brands}
    rep.add("Total Net Sales", net, kind="total", canon="net")
    rep.add("cost of goods sold", cogs, canon="cogs")
    rep.add("مراقبت پوست", cogs, group="cogs_group", ratio_base="cogs")
    return {
        "report": rep,
        "details": [],
        "warnings": [],
        "brand_parts": {b: {part_code: [qty.get(b, 0), cogs.get(b, 0)]} for b in brands if qty.get(b, 0)},
    }


def test_build_org_combines_channels_and_computes_net_profit():
    brands = service.HYBRID_BRANDS
    h_res = _fake_channel_res(brands, {"Padina": 10}, {"Padina": 1000}, {"Padina": 50}, {"Padina": 50}, {"Padina": 400}, "P1")
    b_res = _fake_channel_res(service.BRANDS, {"Padina": 10}, {"Padina": 500}, {"Padina": 0}, {"Padina": 50}, {"Padina": 200}, "P2")
    e_res = _fake_channel_res(service.BRANDS, {}, {}, {}, {}, {}, "P3")

    std_cost = {
        "dm": {"P1": 25_000_000.0, "P2": 15_000_000.0},
        "made": {"P1"},
        "labour_rate": 0.2,
        "overhead_rate": 0.4,
        "summary": {"labour": 0.0, "overhead": 0.0, "dm_production": 0.0, "units_produced": 0.0, "by_gl": {}},
    }
    r_exp = [
        {"gl": "7110", "gl_title": "حقوق", "sl": "711001", "sl_title": "دستمزد", "dl4": "500001", "dl4_title": "تولید", "amount": 150_000_000},
        {"gl": "7130", "gl_title": "فروش", "sl": "713001", "sl_title": "دفتر", "dl4": "570000", "dl4_title": "عمومی", "amount": 100_000_000},
        {"gl": "7120", "gl_title": "عملیاتی", "sl": "712022", "sl_title": "کارمزد", "dl4": "", "dl4_title": "", "amount": 20_000_000},
    ]
    k_exp = [
        {"gl": "81", "sl": "8101", "sl_name": "حقوق شعبه", "branch": "زنجیره ای", "amount": 30_000_000},
    ]

    def fake_rahkaran(sql, params):
        if sql is service.ORG_RAHKARAN_EXPENSE_SQL:
            return r_exp
        if sql is service.CONVERSION_SL_SQL:
            return [{"code": "711001"}]
        if sql is service.COST_CENTER_DL_SQL:
            return [{"dl": "500001"}]
        if sql is service.RAHKARAN_PURCHASE_SUMMARY_SQL:
            return [{"currency": "ریال", "cnt": 2, "total_rial": 300_000_000}]
        return []

    def fake_karamad(sql, params):
        if sql is service.ORG_KARAMAD_EXPENSE_SQL:
            return k_exp
        if sql is service.KARAMAD_PURCHASE_SUMMARY_SQL:
            return [{"supplier": "شرکت پادینا", "cnt": 1, "total_rial": 120_000_000}]
        return []

    service._sub_cache.clear()
    service._bom_cache.clear()
    with (
        patch.object(service, "build_hybrid", return_value=h_res),
        patch.object(service, "build_ledger", side_effect=[b_res, e_res]),
        patch.object(service, "standard_cost", return_value=std_cost),
        patch.object(service, "_rahkaran_rows", side_effect=fake_rahkaran),
        patch.object(service, "_karamad_rows", side_effect=fake_karamad),
        patch.object(service, "_part_names", return_value={"P1": "کرم", "P2": "شامپو"}),
    ):
        out = service.build_org({"key": "1405-Q2", "label": "1405 Q2", "from": "2026-06-22", "to": "2026-09-22"})

    by_canon = {r["canon"]: r["periods"]["p0"]["value"] for r in out["report"].rows if r.get("canon")}
    assert by_canon["gross"] == 1500.0
    assert by_canon["net"] == 1350.0
    # P1: 10*25*(1+0.2+0.4)=400, P2: 10*15=150 -> 550
    assert by_canon["cogs"] == 550.0
    assert by_canon["gp"] == 800.0
    # opex = 100 (7130) + 30 (Karamad 81); 711001 absorbed in cogs_std, 712022 after op
    assert by_canon["opex"] == 130.0
    assert by_canon["op"] == 670.0
    # pre-tax = 670 - 20 = 650; tax = 25% = 162.5; np = 487.5
    assert by_canon["tax"] == 162.5
    assert by_canon["np"] == 487.5

    detail_keys = {d["key"] for d in out["details"]}
    assert {"org_expenses", "purchases", "channels_summary", "cogs_groups"} <= detail_keys


def test_singleflight_deduplicates_concurrent_calls():
    cache = {}
    calls = 0

    def slow_builder():
        nonlocal calls
        calls += 1
        time.sleep(0.05)
        return {"ok": True}

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: service._singleflight(cache, "sf-test", 60, slow_builder), range(6)))

    assert calls == 1
    assert all(r == {"ok": True} for r in results)


def test_build_channel_returns_isolated_copies():
    service._sub_cache.clear()
    p = {"key": "1405-Q2", "label": "1405 Q2", "from": "2026-06-22", "to": "2026-09-22"}
    fake = _fake_channel_res(["Padina"], {"Padina": 5}, {"Padina": 100}, {"Padina": 0}, {"Padina": 0}, {"Padina": 40}, "P1")
    with patch.object(service, "build_hybrid", return_value=fake) as mocked:
        first = service._build_channel("hybrid", p)
        first["report"].rows[0]["values"]["Padina"] = 999999
        second = service._build_channel("hybrid", p)

    assert mocked.call_count == 1
    assert second["report"].rows[0]["values"]["Padina"] == 5


def test_disk_cache_serves_cold_memory_immediately():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        payload = {"key": "all", "status": "ready", "live": True, "report": {"brands": [], "periods": [], "rows": []}}
        period = {"key": "1405-Q2", "label": "1405 Q2", "from": "2026-06-22", "to": "2026-09-22"}
        service._results.clear()
        with (
            patch.object(service.pnl_service, "CACHE_DIR", tmp_dir),
            patch.object(service, "_period", return_value=period),
            patch.object(service, "_build", side_effect=AssertionError("should not rebuild when fresh on disk")),
        ):
            service._write_disk_cache("all", "1405-Q2", payload)
            loaded = service.load("all", "1405-Q2")
            assert loaded["status"] == "ready"
            assert loaded["key"] == "all"
