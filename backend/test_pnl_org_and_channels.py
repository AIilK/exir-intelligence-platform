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
        {"gl": "7110", "gl_title": "حقوق", "sl": "711002", "sl_title": "حقوق دفتر", "dl4": "500004", "dl4_title": "دفتر", "amount": 12_000_000},
        {"gl": "7110", "gl_title": "حقوق", "sl": "711056", "sl_title": "پورسانت دفتر", "dl4": "500004", "dl4_title": "دفتر", "amount": 5_000_000},
        {"gl": "7190", "gl_title": "کارکنان", "sl": "719011", "sl_title": "تاراکارت", "dl4": "500004", "dl4_title": "دفتر", "amount": 8_000_000},
        {"gl": "7130", "gl_title": "فروش", "sl": "713001", "sl_title": "تبلیغات", "dl4": "570000", "dl4_title": "عمومی", "amount": 40_000_000},
        {"gl": "7120", "gl_title": "عملیاتی", "sl": "712045", "sl_title": "کارگران روزمزد", "dl4": "", "dl4_title": "", "amount": 6_000_000},
        {"gl": "7120", "gl_title": "عملیاتی", "sl": "712022", "sl_title": "کارمزد", "dl4": "", "dl4_title": "", "amount": 10_000_000},
    ]
    karamad_rows = [
        {"gl": "81", "sl": "8101", "sl_name": "حقوق شعبه", "branch": "زنجیره ای", "amount": 25_000_000},
        {"gl": "81", "sl": "8138", "sl_name": "پورسانت", "branch": "هیبرید تهران", "amount": 15_000_000},
        {"gl": "81", "sl": "8137", "sl_name": "بهره وری", "branch": "هیبرید تهران", "amount": 7_000_000},
        {"gl": "83", "sl": "8315", "sl_name": "اداری", "branch": "هیبرید تهران", "amount": 9_000_000},
        {"gl": "87", "sl": "8707", "sl_name": "حمل", "branch": "هیبرید تهران", "amount": 11_000_000},
        {"gl": "87", "sl": "8704", "sl_name": "بهره وری توزیع", "branch": "هیبرید تهران", "amount": 3_000_000},
        {"gl": "85", "sl": "8511", "sl_name": "سود وام", "branch": "هیبرید تهران", "amount": 4_000_000},
    ]
    part = service._partition_org_expenses(
        rahkaran_rows,
        karamad_rows,
        conversion_sl_codes={"711001"},
        cost_center_dls={"500001"},
    )
    assert part["production_absorbed"] == 100.0
    assert part["financial_expenses"] == 14.0
    assert part["opex_by_category"]["هزینه‌های حقوق، دستمزد و کارکنان"] == 45.0
    assert part["opex_by_category"]["هزینه‌های فروش، توزیع، اداری و عمومی"] == 60.0
    assert part["opex_by_category"]["سایر هزینه‌های عملیاتی"] == 6.0
    assert part["opex_by_category"]["هزینه پورسانت"] == 20.0
    assert part["opex_by_category"]["بهره‌وری"] == 10.0
    assert part["grand_total_all_expenses"] == 255.0
    assert len(part["audit_rows"]) == 14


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
    labels = [r["label"] for r in out["report"].rows]
    assert not any(lbl.startswith("راهکاران —") or lbl.startswith("کارآمد —") for lbl in labels)


def test_build_org_merges_rahkaran_and_karamad_expenses():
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
        {"gl": "7110", "gl_title": "حقوق", "sl": "711056", "sl_title": "پورسانت دفتر", "dl4": "500004", "dl4_title": "دفتر", "amount": 10_000_000},
        {"gl": "7190", "gl_title": "کارکنان", "sl": "719011", "sl_title": "تاراکارت", "dl4": "500004", "dl4_title": "دفتر", "amount": 20_000_000},
        {"gl": "7130", "gl_title": "فروش", "sl": "713001", "sl_title": "دفتر", "dl4": "570000", "dl4_title": "عمومی", "amount": 100_000_000},
        {"gl": "7120", "gl_title": "عملیاتی", "sl": "712022", "sl_title": "کارمزد", "dl4": "", "dl4_title": "", "amount": 20_000_000},
    ]
    k_exp = [
        {"gl": "81", "sl": "8101", "sl_name": "حقوق شعبه", "branch": "زنجیره ای", "amount": 30_000_000},
        {"gl": "81", "sl": "8138", "sl_name": "پورسانت", "branch": "هیبرید تهران", "amount": 25_000_000},
        {"gl": "83", "sl": "8315", "sl_name": "اداری", "branch": "هیبرید تهران", "amount": 15_000_000},
        {"gl": "85", "sl": "8511", "sl_name": "سود وام", "branch": "هیبرید تهران", "amount": 5_000_000},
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

    by_label = {r["label"]: r["periods"]["p0"]["value"] for r in out["report"].rows}
    assert not any(lbl.startswith("راهکاران —") or lbl.startswith("کارآمد —") for lbl in by_label)
    assert by_label["هزینه‌های حقوق، دستمزد و کارکنان"] == 50.0  # 20 (7190) + 30 (81)
    assert by_label["هزینه‌های فروش، توزیع، اداری و عمومی"] == 115.0  # 100 (7130) + 15 (83)
    assert by_label["هزینه پورسانت"] == 35.0  # 10 (711056) + 25 (8138)
    assert by_label[service.ORG_FINANCIAL_LABEL] == 25.0  # 20 (712022) + 5 (85)

    by_canon = {r["canon"]: r["periods"]["p0"]["value"] for r in out["report"].rows if r.get("canon")}
    assert by_canon["opex"] == 200.0
    assert by_canon["op"] == 600.0  # 800 - 200
    assert by_canon["tax"] == 143.75  # 25% of (600 - 25)
    assert by_canon["np"] == 431.25  # 575 - 143.75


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


def test_is_b2b_excluded_matches_hybrid_and_distribution_warehouse_only():
    # موارد حذفی: هیبرید و انبار پخش (با حروف فارسی/عربی و نیم‌فاصله) یا کانال‌های hybrid / tehran wh
    assert service._is_b2b_excluded("هیبرید غرب (پادینا)- تهران")
    assert service._is_b2b_excluded("هيبريد اصفهان - جوو")
    assert service._is_b2b_excluded("انبار پخش(پادینا) - زنجیره ای")
    assert service._is_b2b_excluded("انبارپخش مرکزی")
    assert service._is_b2b_excluded("مشتری عادی", channel="hybrid")
    assert service._is_b2b_excluded("مشتری عادی", channel="tehran wh")

    # نمایندگان واقعی B2B که «پخش» در نامشان هست نباید حذف شوند
    assert not service._is_b2b_excluded("پخش آزادآرا (جوو) - کردستان", channel="b2b")
    assert not service._is_b2b_excluded(". رهاپخش (بیس) - اردبیل", channel="b2b")
    assert not service._is_b2b_excluded(". فهیمی (پادینا)- شیراز", channel="b2b")


def test_build_ledger_b2b_excludes_hybrid_and_distribution_warehouse():
    master_data = {
        "channel": {
            "810074": "b2b",   # مشتری واقعی B2B
            "890022": "b2b",   # نماینده واقعی با کلمه «پخش» در نام
            "810126": "b2b",   # حتی اگر در Map اشتباهاً b2b باشد باید حذف شود
            "810210": "b2b",   # انبار پخش حتی اگر در Map اشتباهاً b2b باشد باید حذف شود
        },
        "brand": {
            "810074": "Padina",
            "890022": "Jevo",
            "810126": "Padina",
            "810210": "Padina",
        },
        "product_brand": {},
        "unit_cost": {"P1": 1_000_000.0},
    }
    gl_rows = [
        {"sl": "611001", "dl4": "810074", "dl5": None, "dl5_title": None, "dl4_title": ". فهیمی (پادینا)- شیراز", "debit": 0, "credit": 100_000_000},
        {"sl": "611001", "dl4": "890022", "dl5": None, "dl5_title": None, "dl4_title": "پخش آزادآرا (جوو) - کردستان", "debit": 0, "credit": 200_000_000},
        {"sl": "611001", "dl4": "810126", "dl5": None, "dl5_title": None, "dl4_title": "هیبرید غرب (پادینا)- تهران", "debit": 0, "credit": 500_000_000},
        {"sl": "611001", "dl4": "810210", "dl5": None, "dl5_title": None, "dl4_title": "انبار پخش(پادینا) - زنجیره ای", "debit": 0, "credit": 400_000_000},
        {"sl": "611001", "dl4": "850117", "dl5": None, "dl5_title": None, "dl4_title": "انبار پخش(کالیون) - زنجیره ای", "debit": 0, "credit": 300_000_000},
        {"sl": "611001", "dl4": "820109", "dl5": None, "dl5_title": None, "dl4_title": "هیبرید خراسان جنوبی - بیس", "debit": 0, "credit": 250_000_000},
    ]
    qty_rows = [
        {"dl": "810074", "dl_title": ". فهیمی (پادینا)- شیراز", "part": "P1", "qty": 10},
        {"dl": "890022", "dl_title": "پخش آزادآرا (جوو) - کردستان", "part": "P1", "qty": 20},
        {"dl": "810126", "dl_title": "هیبرید غرب (پادینا)- تهران", "part": "P1", "qty": 50},
        {"dl": "810210", "dl_title": "انبار پخش(پادینا) - زنجیره ای", "part": "P1", "qty": 40},
        {"dl": "850117", "dl_title": "انبار پخش(کالیون) - زنجیره ای", "part": "P1", "qty": 30},
    ]
    std_cost = {
        "dm": {"P1": 1_000_000.0},
        "made": set(),
        "labour_rate": 0.0,
        "overhead_rate": 0.0,
        "summary": {"labour": 0.0, "overhead": 0.0, "dm_production": 0.0, "units_produced": 0.0, "by_gl": {}},
    }

    def fake_rahkaran(sql, params):
        if sql is service.GL_SQL:
            return gl_rows
        if sql is service.QTY_SQL:
            return qty_rows
        return []

    with (
        patch.object(service, "master", return_value=master_data),
        patch.object(service, "_rahkaran_rows", side_effect=fake_rahkaran),
        patch.object(service, "bom_costs", return_value={"P1": 1_000_000.0}),
        patch.object(service, "standard_cost", return_value=std_cost),
        patch.object(service, "_part_names", return_value={"P1": "محصول ۱"}),
    ):
        out = service.build_ledger("b2b", {"key": "1405-Q2", "label": "1405 Q2", "from": "2026-06-22", "to": "2026-09-22"})

    by_canon = {r["canon"]: r["periods"]["p0"]["value"] for r in out["report"].rows if r.get("canon")}
    assert by_canon["gross"] == 300.0
    assert by_canon["net"] == 300.0
    assert by_canon["qty"] == 30.0
    cust_detail = next(d for d in out["details"] if d["key"] == "customers")
    cust_codes = {row[0] for row in cust_detail["table"]["rows"]}
    assert cust_codes == {"810074", "890022"}
    assert not any("شیت Map کانال ندارد" in w for w in out["warnings"])
