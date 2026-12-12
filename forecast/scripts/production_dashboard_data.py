"""Build the small, publishable datasets consumed by the production dashboard."""
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

import jdatetime
import numpy as np
import pandas as pd

from channel_rules import channel_of, normalize
from production_plan_io import production_quantities
from safety_calibration import apply as apply_safety

TEHRAN = ZoneInfo("Asia/Tehran")
CHANNELS = ("hybrid", "b2b")
HORIZONS = (1, 3, 6, 12)
STORE_CODES = ("1", "2", "3", "4")
FLAGS = ("missing_inventory_record", "missing_product_status", "missing_safety_history")
MANUAL_EXCLUDE_MONTHS = {
    "1396/02", "1396/03", "1396/04", "1397/01", "1398/01", "1399/01", "1401/01",
    "1403/01", "1404/10", "1404/11", "1404/12", "1405/01",
}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        try:
            json.dump(value, out, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        except BaseException:
            out.close()
            Path(out.name).unlink(missing_ok=True)
            raise
    try:
        os.replace(out.name, path)
    finally:
        Path(out.name).unlink(missing_ok=True)


def records(frame):
    return json.loads(frame.to_json(orient="records", force_ascii=False, double_precision=12))


def read(source, name, **kwargs):
    return pd.read_csv(source / name, encoding="utf-8-sig", **kwargs)


def inventory(source):
    factory = read(source, "rk_factory_stock.csv", dtype={"code": str, "store": str})
    factory = factory.loc[factory.store.isin(STORE_CODES), ["code", "store", "qty"]]
    branches = read(source, "kdb_branch_stock.csv", dtype={"code": str}, usecols=["code", "branch", "qty"])
    return factory, branches


def load_goods(source):
    goods = read(source, "kdb_goods.csv", dtype={"code": str}).drop_duplicates("code").set_index("code")
    fallback_path = source / "rk_goods.csv"
    if not fallback_path.is_file():
        return goods
    rk = read(source, "rk_goods.csv", dtype={"code": str}).drop_duplicates("code").set_index("code")
    rk = rk.reindex(columns=goods.columns)
    goods = goods.reindex(goods.index.union(rk.index)).rename_axis("code")
    for col in ("name", "brand", "category"):
        if col in goods.columns and col in rk.columns:
            cur = goods[col].fillna("").astype(str).str.strip()
            fb = rk[col].reindex(goods.index).fillna("").astype(str).str.strip()
            goods[col] = cur.where(cur.ne(""), fb)
    if "active" in goods.columns and "active" in rk.columns:
        goods["active"] = goods["active"].combine_first(rk["active"].reindex(goods.index))
    return goods


def _horizon_context(sales_source: Path, closed_month: str, forecast_months: list[str] | None = None):
    """Compute normalized 12m channel seasonal factors, mature SKU annual bases, and pace guardrail refs."""
    default_s = {"hybrid": [1.0] * 12, "b2b": [1.0] * 12}
    empty_ref = {"hyb_peak24": {}, "same_win_prior_max": {}, "pace_annual": {}}
    kdb_path = sales_source / "kdb_sales_monthly.csv"
    inv_path = sales_source / "rk_invoices_daily.csv"
    if not kdb_path.is_file() or not inv_path.is_file():
        return default_s, {}, empty_ref

    y_cl, m_cl = int(closed_month[:4]), int(closed_month[5:]) - 1
    cl_idx = y_cl * 12 + m_cl

    def mi_of(pm_str):
        return int(pm_str[:4]) * 12 + int(pm_str[5:]) - 1

    def plabel_of(i):
        yy, mm = divmod(int(i), 12)
        return f"{yy:04d}/{mm + 1:02d}"

    def calc_seasonality(monthly_series):
        rat = {m: [] for m in range(12)}
        non_farvardin_excl = {m for m in MANUAL_EXCLUDE_MONTHS if not m.endswith("/01")}
        years = sorted({int(pm[:4]) for pm in monthly_series.index})
        for yy in years:
            rows_2_12 = [
                f"{yy:04d}/{mm:02d}" for mm in range(2, 13)
                if f"{yy:04d}/{mm:02d}" in monthly_series.index and f"{yy:04d}/{mm:02d}" not in non_farvardin_excl
            ]
            if len(rows_2_12) >= 9:
                f_val = max(0.0, float(monthly_series.get(f"{yy:04d}/01", 0.0)))
                year_vals = [f_val] + [float(monthly_series.loc[pm]) for pm in rows_2_12]
                ann_mean = float(np.mean(year_vals))
                if ann_mean > 0:
                    for pm in rows_2_12:
                        rat[int(pm[5:]) - 1].append(float(monthly_series.loc[pm]) / ann_mean)
                    if yy >= 1401:
                        rat[0].append(f_val / ann_mean)
        vec = np.array(
            [np.mean(rat[0]) if rat[0] else 0.0] + [np.mean(rat[m]) if rat[m] else 1.0 for m in range(1, 12)],
            dtype=float,
        )
        vec = np.where(np.isfinite(vec) & (vec >= 0), vec, 0.0)
        if vec.mean() <= 0:
            return [1.0] * 12
        vec /= vec.mean()
        return [round(float(x), 6) for x in vec]

    kdb = read(sales_source, "kdb_sales_monthly.csv", dtype={"code": str})
    kdb = kdb.loc[kdb["pm"] <= closed_month].copy()
    hyb_tot = kdb.groupby("pm")["net_qty"].sum().clip(lower=0)

    kdb_goods = read(sales_source, "kdb_goods.csv", dtype={"code": str}).drop_duplicates("code").set_index("code")
    prod_path = sales_source / "rk_production_daily.csv"
    if prod_path.is_file():
        prod_df = pd.read_csv(prod_path, dtype={"code": str})
        today_ir = pd.Timestamp.now(tz=TEHRAN).date()
        prod_df = prod_df.loc[pd.to_datetime(prod_df["d"], errors="coerce").dt.date <= today_ir]
        prod_codes = set(prod_df["code"])
    else:
        prod_codes = set()
    finished = set(kdb_goods.index) | prod_codes

    inv = read(sales_source, "rk_invoices_daily.csv", dtype={"code": str})
    ret_path = sales_source / "rk_returns_daily.csv"
    if ret_path.is_file():
        ret = read(sales_source, "rk_returns_daily.csv", dtype={"code": str})
        ret = ret[ret["status"] == 11].copy()
        ret["qty"] = -ret["qty"]
        rk = pd.concat([inv, ret], ignore_index=True)
    else:
        rk = inv.copy()
    rk = rk.loc[rk["code"].isin(finished)].copy()
    rk = rk.loc[rk["cust"].map(normalize).map(channel_of) == "b2b"].copy()
    uniq = {d: jdatetime.date.fromgregorian(date=pd.Timestamp(d).date()) for d in pd.unique(rk["d"])}
    rk["pm"] = rk["d"].map(lambda d: f"{uniq[d].year:04d}/{uniq[d].month:02d}")
    rk = rk.loc[rk["pm"] <= closed_month].copy()
    b2b_tot = rk.groupby("pm")["qty"].sum().clip(lower=0)

    seasonality = {"hybrid": calc_seasonality(hyb_tot), "b2b": calc_seasonality(b2b_tot)}

    pm_12 = plabel_of(cl_idx - 11)
    pm_24 = plabel_of(cl_idx - 23)
    k12 = kdb.loc[kdb["pm"] >= pm_12].groupby("code")["net_qty"].sum().clip(lower=0)
    b12 = rk.loc[rk["pm"] >= pm_12].groupby("code")["qty"].sum().clip(lower=0)
    k24 = kdb.loc[kdb["pm"] >= pm_24].groupby("code")["net_qty"].sum().clip(lower=0) / 2.0
    b24 = rk.loc[rk["pm"] >= pm_24].groupby("code")["qty"].sum().clip(lower=0) / 2.0
    k12_cnt = kdb.loc[kdb["pm"] >= pm_12].groupby("code")["pm"].nunique()

    a12 = k12.add(b12, fill_value=0)
    a24 = k24.add(b24, fill_value=0)
    annual_base = {}
    pace_annual = {}
    for code in a12.index.union(a24.index):
        val = max(float(a12.get(code, 0.0)), float(a24.get(code, 0.0)))
        if val > 0:
            pace_annual[str(code)] = round(val, 2)
        mature = int(k12_cnt.get(code, 0)) >= 8 or float(b12.get(code, 0.0)) > 0
        if mature and val >= 500.0:
            annual_base[str(code)] = round(val, 1)

    # Guardrail references: 24m Hybrid monthly peak + same-window prior 1y/2y max (Hybrid + B2B)
    kdb_24 = kdb.loc[kdb["pm"] >= pm_24].groupby(["code", "pm"])["net_qty"].sum().clip(lower=0)
    hyb_peak24 = {str(c): float(v) for c, v in kdb_24.groupby(level=0).max().items() if float(v) > 0}
    same_win_prior_max = {}
    if forecast_months:
        win1 = {f"{int(m[:4]) - 1:04d}/{m[5:]}" for m in forecast_months}
        win2 = {f"{int(m[:4]) - 2:04d}/{m[5:]}" for m in forecast_months}
        k_w1 = kdb.loc[kdb["pm"].isin(win1)].groupby("code")["net_qty"].sum().clip(lower=0)
        b_w1 = rk.loc[rk["pm"].isin(win1)].groupby("code")["qty"].sum().clip(lower=0)
        t_w1 = k_w1.add(b_w1, fill_value=0)
        k_w2 = kdb.loc[kdb["pm"].isin(win2)].groupby("code")["net_qty"].sum().clip(lower=0)
        b_w2 = rk.loc[rk["pm"].isin(win2)].groupby("code")["qty"].sum().clip(lower=0)
        t_w2 = k_w2.add(b_w2, fill_value=0)
        for code in t_w1.index.union(t_w2.index):
            val = max(float(t_w1.get(code, 0.0)), float(t_w2.get(code, 0.0)))
            if val > 0:
                same_win_prior_max[str(code)] = round(val, 2)

    guardrail_ref = {
        "hyb_peak24": hyb_peak24,
        "same_win_prior_max": same_win_prior_max,
        "pace_annual": pace_annual,
    }
    return seasonality, annual_base, guardrail_ref


def _apply_pace_guardrail(plan: pd.DataFrame, months: list[str], guardrail_ref: dict,
                          *, pace_mult: float = 1.35, py_mult: float = 1.15, peak_mult: float = 1.25) -> tuple[pd.DataFrame, dict]:
    """Bound forecasts by SKU 24m monthly peak and 12m pace / prior-year same-season max."""
    hyb_peak24 = guardrail_ref.get("hyb_peak24") or {}
    same_win = guardrail_ref.get("same_win_prior_max") or {}
    pace_annual = guardrail_ref.get("pace_annual") or {}
    if not hyb_peak24 and not pace_annual:
        plan["pace_capped"] = False
        plan["pace_capped_units"] = 0.0
        return plan, {"enabled": False, "capped_skus": 0, "trimmed_units": 0.0}

    h_len = max(1, len(months))
    capped_flags = []
    trimmed_list = []
    for code in plan.index:
        c = str(code)
        h_vals = [max(0.0, float(plan.at[code, f"hybrid_{m}"] or 0.0)) for m in months]
        b_vals = [max(0.0, float(plan.at[code, f"b2b_{m}"] or 0.0)) for m in months]
        orig_tot = sum(h_vals) + sum(b_vals)
        if orig_tot <= 0:
            capped_flags.append(False)
            trimmed_list.append(0.0)
            continue

        # 1) Per-month Hybrid 24m historical peak cap
        pk = float(hyb_peak24.get(c, 0.0))
        if pk > 0:
            pk_cap = peak_mult * pk
            h_vals = [min(v, pk_cap) for v in h_vals]

        # 2) Horizon total cap: max(1.35x trailing 4m pace, 1.15x prior-year same-window max)
        ann = float(pace_annual.get(c, 0.0))
        pym = float(same_win.get(c, 0.0))
        cur_tot = sum(h_vals) + sum(b_vals)
        if (ann > 0 or pym > 0) and cur_tot > 0:
            cap_h = max(pace_mult * ann * (h_len / 12.0), py_mult * pym)
            if cap_h > 0 and cur_tot > cap_h:
                scale = cap_h / cur_tot
                h_vals = [v * scale for v in h_vals]
                b_vals = [v * scale for v in b_vals]

        new_tot = sum(h_vals) + sum(b_vals)
        trimmed = max(0.0, orig_tot - new_tot)
        if trimmed > 0.5:
            for m, hv, bv in zip(months, h_vals, b_vals):
                plan.at[code, f"hybrid_{m}"] = round(hv, 4)
                plan.at[code, f"b2b_{m}"] = round(bv, 4)
            plan.at[code, "hybrid_3m"] = round(sum(h_vals), 3)
            plan.at[code, "b2b_3m"] = round(sum(b_vals), 3)
            capped_flags.append(True)
            trimmed_list.append(round(trimmed, 1))
        else:
            capped_flags.append(False)
            trimmed_list.append(0.0)

    plan["pace_capped"] = capped_flags
    plan["pace_capped_units"] = trimmed_list
    return plan, {
        "enabled": True,
        "pace_mult": pace_mult,
        "py_mult": py_mult,
        "peak_mult": peak_mult,
        "capped_skus": int(sum(capped_flags)),
        "trimmed_units": round(float(sum(trimmed_list)), 1),
    }


def _sku_unit_prices(sales_source: Path, closed_month: str, goods: pd.DataFrame) -> dict[str, float]:
    """Compute realized net unit prices (in Toman) per SKU with category/brand/global median fallbacks."""
    disc_path = sales_source / "kdb_discount_monthly.csv"
    if not disc_path.is_file():
        return {}
    disc = read(sales_source, "kdb_discount_monthly.csv", dtype={"code": str})
    disc = disc.loc[(disc["pm"] <= closed_month) & (disc["qty"] > 0) & (disc["gross"] > 0)].copy()
    if disc.empty:
        return {}

    y_cl, m_cl = int(closed_month[:4]), int(closed_month[5:]) - 1
    pm_12_idx = y_cl * 12 + m_cl - 11
    pm_12 = f"{pm_12_idx // 12:04d}/{pm_12_idx % 12 + 1:02d}"
    recent = disc.loc[disc["pm"] >= pm_12]
    if recent.empty:
        recent = disc

    # Detect currency unit from realized gross unit prices (KDB stores Rials, typically > 500k per unit).
    med_gross = float((recent["gross"] / recent["qty"]).median())
    divisor = 10.0 if med_gross > 500_000.0 else 1.0

    recent = recent.assign(net=np.clip(recent["gross"] - recent["discount"], 0.0, None))
    by_sku = recent.groupby("code", as_index=True)[["net", "qty"]].sum()
    unit_map = {
        str(code): round(float(row["net"] / row["qty"] / divisor), 0)
        for code, row in by_sku.iterrows()
        if row["qty"] > 0 and np.isfinite(row["net"] / row["qty"])
    }
    if not unit_map:
        return {}

    sku_series = pd.Series(unit_map, dtype=float)
    global_med = round(float(sku_series.median()), 0)
    cat_of = goods["category"].fillna("").astype(str).str.strip() if "category" in goods.columns else pd.Series(dtype=str)
    brand_of = goods["brand"].fillna("").astype(str).str.strip() if "brand" in goods.columns else pd.Series(dtype=str)

    cat_df = pd.DataFrame({"price": sku_series, "cat": cat_of.reindex(sku_series.index).fillna("")})
    cat_med = cat_df[cat_df["cat"] != ""].groupby("cat")["price"].median().to_dict()
    brand_df = pd.DataFrame({"price": sku_series, "brand": brand_of.reindex(sku_series.index).fillna("")})
    brand_med = brand_df[brand_df["brand"] != ""].groupby("brand")["price"].median().to_dict()

    for code in goods.index.astype(str):
        if code in unit_map:
            continue
        cat_val = str(cat_of.get(code, "") or "").strip()
        brand_val = str(brand_of.get(code, "") or "").strip()
        if cat_val and cat_val in cat_med and np.isfinite(cat_med[cat_val]):
            unit_map[code] = round(float(cat_med[cat_val]), 0)
        elif brand_val and brand_val in brand_med and np.isfinite(brand_med[brand_val]):
            unit_map[code] = round(float(brand_med[brand_val]), 0)
        else:
            unit_map[code] = global_med
    return unit_map


def _production_recency(sales_source: Path, closed_month: str) -> tuple[dict[str, str], dict[str, int]]:
    """Compute last factory production Jalali month and months since closed_month per SKU."""
    prod_path = sales_source / "rk_production_daily.csv"
    if not prod_path.is_file():
        return {}, {}
    df = pd.read_csv(prod_path, dtype={"code": str})
    if df.empty or "d" not in df.columns or "code" not in df.columns:
        return {}, {}
    today_ir = pd.Timestamp.now(tz=TEHRAN).date()
    dt = pd.to_datetime(df["d"], errors="coerce").dt.date
    df = df.loc[dt.notna() & (dt <= today_ir)].copy()
    if df.empty:
        return {}, {}
    y_cl, m_cl = int(closed_month[:4]), int(closed_month[5:]) - 1
    cl_idx = y_cl * 12 + m_cl
    uniq = {d: jdatetime.date.fromgregorian(date=pd.Timestamp(d).date()) for d in pd.unique(df["d"])}
    df["mi"] = df["d"].map(lambda d: uniq[d].year * 12 + uniq[d].month - 1)
    last_mi = df.groupby("code")["mi"].max()
    last_pm = {}
    since = {}
    for code, mi in last_mi.items():
        yy, mm = divmod(int(mi), 12)
        last_pm[str(code)] = f"{yy:04d}/{mm + 1:02d}"
        since[str(code)] = max(0, int(cl_idx - int(mi)))
    return last_pm, since


def _inventory_and_data_health(plan: pd.DataFrame, sales_source: Path, goods: pd.DataFrame, closed_month: str) -> tuple[pd.DataFrame, dict]:
    """Attach SKU-level valuation/health flags and compute overview inventory & data-quality KPIs."""
    unit_map = _sku_unit_prices(sales_source, closed_month, goods)
    default_price = round(float(np.median(list(unit_map.values()))), 0) if unit_map else 0.0
    unit_price = plan.index.map(lambda c: float(unit_map.get(str(c), default_price))).to_numpy(dtype=float)

    factory_qty = np.nan_to_num(plan["factory_stock_1_4"].to_numpy(dtype=float), nan=0.0)
    branch_qty = np.nan_to_num(plan["branch_stock"].to_numpy(dtype=float), nan=0.0)
    total_stock = np.clip(factory_qty + branch_qty, 0.0, None)
    annual_base = np.nan_to_num(plan["annual_base"].to_numpy(dtype=float), nan=0.0)
    demand_3m = np.nan_to_num(plan["demand_3m"].to_numpy(dtype=float), nan=0.0)
    hybrid_3m = np.nan_to_num(plan["hybrid_3m"].to_numpy(dtype=float), nan=0.0)
    b2b_3m = np.nan_to_num(plan["b2b_3m"].to_numpy(dtype=float), nan=0.0)
    need_qty = np.nan_to_num(plan["production_need"].to_numpy(dtype=float), nan=0.0)

    annual_ref = np.maximum(annual_base, demand_3m * 4.0)
    monthly_ref = annual_ref / 12.0
    cover = np.divide(total_stock, monthly_ref, out=np.where(total_stock > 0.0, 999.0, 0.0), where=monthly_ref > 0.0)
    cover = np.round(np.clip(cover, 0.0, 999.0), 1)
    overstock_units = np.where((total_stock > 0.0) & (annual_ref > 0.0) & (total_stock > annual_ref), total_stock - annual_ref, 0.0)
    is_dead = (total_stock > 0.0) & (annual_base < 10.0) & (demand_3m < 10.0)
    raw_rebalance = np.clip(np.minimum(branch_qty - np.maximum(hybrid_3m, 0.0), b2b_3m), 0.0, None)
    is_rebalance = (branch_qty > 5000.0) & (factory_qty < 100.0) & (b2b_3m > 0.0) & (raw_rebalance > 0.0)
    rebalance_qty = np.where(is_rebalance, raw_rebalance, 0.0)

    status = np.where(
        is_rebalance, "rebalance",
        np.where(is_dead, "dead",
                 np.where(overstock_units > 0.0, "overstock",
                          np.where(need_qty > 0.0, "shortage", "healthy"))),
    )

    plan["unit_price_toman"] = np.round(unit_price, 0)
    plan["total_stock"] = np.round(total_stock, 1)
    plan["stock_cover_months"] = cover
    plan["overstock_units"] = np.round(overstock_units, 1)
    plan["is_dead_stock"] = is_dead
    plan["is_rebalance"] = is_rebalance
    plan["rebalance_qty"] = np.round(rebalance_qty, 1)
    plan["health_status"] = status
    plan["stock_value_toman"] = np.round(total_stock * unit_price, 0)
    plan["overstock_value_toman"] = np.round(overstock_units * unit_price, 0)
    plan["need_value_toman"] = np.round(need_qty * unit_price, 0)

    tot_stock_sum = float(total_stock.sum())
    over_units_sum = float(overstock_units.sum())
    dead_units_sum = float(total_stock[is_dead].sum())

    reb_df = plan.loc[is_rebalance].sort_values("rebalance_qty", ascending=False).head(20)
    reb_items = [
        {
            "code": str(code),
            "name": str(r.get("name") or ""),
            "brand": str(r.get("brand") or ""),
            "branch_stock": float(r["branch_stock"]),
            "factory_stock_1_4": float(r["factory_stock_1_4"]),
            "hybrid_3m": round(float(r["hybrid_3m"] or 0.0), 1),
            "b2b_3m": round(float(r["b2b_3m"] or 0.0), 1),
            "rebalance_qty": round(float(r["rebalance_qty"] or 0.0), 1),
        }
        for code, r in reb_df.iterrows()
    ]

    fc_demand = np.sort(demand_3m[plan["has_forecast"].to_numpy(dtype=bool) & (demand_3m > 0)])[::-1]
    fc_total = float(fc_demand.sum())
    if fc_total > 0 and len(fc_demand):
        cum_share = np.cumsum(fc_demand) / fc_total
        top_80_skus = int(np.searchsorted(cum_share, 0.80, side="left")) + 1
        top_80_pct_cat = round(100.0 * top_80_skus / len(fc_demand), 1)
        tail_skus = int(len(fc_demand) - top_80_skus)
        tail_vol_pct = round(100.0 * float(fc_demand[top_80_skus:].sum()) / fc_total, 1)
    else:
        top_80_skus, top_80_pct_cat, tail_skus, tail_vol_pct = 0, 0.0, 0, 0.0

    # Data quality diagnostics (all optional reads guarded for isolated unit tests)
    future_prod_quarantined = 0
    prod_path = sales_source / "rk_production_daily.csv"
    if prod_path.is_file():
        prod_dates = pd.to_datetime(pd.read_csv(prod_path, usecols=["d"])["d"], errors="coerce").dt.date
        today_ir = pd.Timestamp.now(tz=TEHRAN).date()
        future_prod_quarantined = int((prod_dates > today_ir).sum())

    branch_stockout_rate = None
    moves_path = sales_source / "kdb_stock_moves_monthly.csv"
    if moves_path.is_file():
        moves = pd.read_csv(moves_path, dtype={"code": str})
        if {"bid", "code", "pm", "fy", "net_move", "opening", "sales_out"}.issubset(moves.columns):
            moves = moves.loc[moves["pm"] <= closed_month].sort_values(["bid", "code", "fy", "pm"])
            moves["fy_close"] = (
                moves.groupby(["bid", "code", "fy"])["opening"].transform("sum")
                + moves.groupby(["bid", "code", "fy"])["net_move"].cumsum()
            )
            moves["fy_start"] = moves["fy_close"] - moves["net_move"]
            m12 = moves.loc[(moves["pm"] >= "1404/09") & ((moves["sales_out"] > 0) | (moves["fy_close"] <= 0))]
            if len(m12):
                so = ((m12["fy_start"] <= 0) | (m12["fy_close"] <= 0)) & (m12["sales_out"] > 0)
                branch_stockout_rate = round(float(so.mean()), 4)

    hybrid_return_rate = None
    kdb_path = sales_source / "kdb_sales_monthly.csv"
    if kdb_path.is_file():
        kdb = pd.read_csv(kdb_path, usecols=lambda c: c in {"pm", "sales_qty", "return_qty"})
        if {"pm", "sales_qty", "return_qty"}.issubset(kdb.columns):
            kdb = kdb.loc[kdb["pm"] <= closed_month]
            y_cl, m_cl = int(closed_month[:4]), int(closed_month[5:]) - 1
            pm_12 = f"{(y_cl * 12 + m_cl - 11) // 12:04d}/{(y_cl * 12 + m_cl - 11) % 12 + 1:02d}"
            k12 = kdb.loc[kdb["pm"] >= pm_12]
            src_ret = k12 if not k12.empty else kdb
            tot_sales = float(src_ret["sales_qty"].sum())
            if tot_sales > 0:
                hybrid_return_rate = round(float(src_ret["return_qty"].sum() / tot_sales), 4)

    health = {
        "total_stock_units": round(tot_stock_sum, 1),
        "total_stock_value_toman": round(float(plan["stock_value_toman"].sum()), 0),
        "need_value_toman": round(float(plan["need_value_toman"].sum()), 0),
        "overstock": {
            "skus": int((overstock_units > 0.0).sum()),
            "units": round(over_units_sum, 1),
            "pct_of_stock": round(100.0 * over_units_sum / tot_stock_sum, 1) if tot_stock_sum > 0 else 0.0,
            "value_toman": round(float(plan["overstock_value_toman"].sum()), 0),
        },
        "dead_stock": {
            "skus": int(is_dead.sum()),
            "units": round(dead_units_sum, 1),
            "pct_of_stock": round(100.0 * dead_units_sum / tot_stock_sum, 1) if tot_stock_sum > 0 else 0.0,
            "value_toman": round(float(plan.loc[is_dead, "stock_value_toman"].sum()), 0),
        },
        "rebalance": {
            "skus": int(is_rebalance.sum()),
            "units": round(float(rebalance_qty.sum()), 1),
            "total_branch_stock": round(float(branch_qty[is_rebalance].sum()), 1),
            "items": reb_items,
        },
        "concentration": {
            "forecast_skus": int(len(fc_demand)),
            "top_80_skus": top_80_skus,
            "top_80_pct_catalog": top_80_pct_cat,
            "tail_skus": tail_skus,
            "tail_volume_pct": tail_vol_pct,
        },
        "data_quality": {
            "future_prod_rows_quarantined": future_prod_quarantined,
            "branch_stockout_rate": branch_stockout_rate,
            "missing_inventory_skus": int(plan["missing_inventory_record"].sum()),
            "missing_category_skus": int(plan["category"].fillna("").astype(str).str.strip().eq("").sum()),
            "hybrid_return_rate": hybrid_return_rate,
        },
    }
    return plan, health


def _export_last_12m(export_source: Path, *, as_of_date=None) -> tuple[dict[str, float], dict]:
    """Compute net Rahkaran export sales over the trailing 365 days per finished-good SKU."""
    empty_meta = {
        "enabled": False,
        "factor_4m": 0.5,
        "window_days": 365,
        "skus": 0,
        "export_12m_total": 0.0,
        "export_4m_total": 0.0,
    }
    inv_path = Path(export_source) / "rk_invoices_daily.csv"
    if not inv_path.is_file():
        return {}, empty_meta

    inv = pd.read_csv(inv_path, dtype={"code": str})
    ret_path = Path(export_source) / "rk_returns_daily.csv"
    if ret_path.is_file():
        ret = pd.read_csv(ret_path, dtype={"code": str})
        if not ret.empty and "status" in ret.columns:
            ret = ret.loc[ret["status"] == 11].copy()
            ret["qty"] = -pd.to_numeric(ret["qty"], errors="coerce").fillna(0.0)
            inv["qty"] = pd.to_numeric(inv["qty"], errors="coerce").fillna(0.0)
            rk = pd.concat([inv, ret[["cust", "code", "d", "qty"]]], ignore_index=True)
        else:
            inv["qty"] = pd.to_numeric(inv["qty"], errors="coerce").fillna(0.0)
            rk = inv
    else:
        inv["qty"] = pd.to_numeric(inv["qty"], errors="coerce").fillna(0.0)
        rk = inv

    as_of = as_of_date or datetime.now(TEHRAN).date()
    cutoff = as_of - timedelta(days=365)
    dt = pd.to_datetime(rk["d"], errors="coerce").dt.date
    rk = rk.loc[dt.notna() & (dt >= cutoff) & (dt <= as_of)].copy()
    if rk.empty:
        return {}, {**empty_meta, "enabled": True, "from_date": cutoff.isoformat(), "to_date": as_of.isoformat()}

    rk["code"] = rk["code"].fillna("").astype(str).str.strip()
    rk = rk.loc[(rk["code"] != "") & (~rk["code"].str[0].isin(("2", "3", "4", "8")))].copy()
    rk["ch"] = rk["cust"].map(channel_of)
    exp = rk.loc[rk["ch"] == "export"]
    if exp.empty:
        return {}, {**empty_meta, "enabled": True, "from_date": cutoff.isoformat(), "to_date": as_of.isoformat()}

    by_sku = exp.groupby("code")["qty"].sum().clip(lower=0.0)
    by_sku = by_sku.loc[by_sku > 0.0]
    exp12_map = {str(code): round(float(val), 2) for code, val in by_sku.items()}
    tot_12m = round(sum(exp12_map.values()), 1)
    tot_4m = round(0.5 * tot_12m, 1)
    meta = {
        "enabled": True,
        "factor_4m": 0.5,
        "window_days": 365,
        "from_date": cutoff.isoformat(),
        "to_date": as_of.isoformat(),
        "skus": len(exp12_map),
        "export_12m_total": tot_12m,
        "export_4m_total": tot_4m,
    }
    return exp12_map, meta


def publish_plan(model, source, root, closed_month, inventory_at, *, model_at=None, sales_source=None, export_source=None):
    model = pd.read_csv(model, dtype={"code": str}, index_col="code")
    if not model.index.is_unique:
        raise ValueError("Duplicate product codes in the forecast")
    months = sorted(key.removeprefix("hybrid_") for key in model if key.startswith("hybrid_") and "/" in key)
    if len(months) < 3 or not all(f"b2b_{month}" in model for month in months):
        raise ValueError("Incomplete production forecast horizon")
    goods = load_goods(source)
    factory, branches = inventory(source)
    factories = factory.groupby("code").qty.sum()
    branch_stock = branches.groupby("code").qty.sum()
    keep = [f"{ch}_{field}" for ch in CHANNELS for field in ("class", "model", "rmse", "3m", *months)]
    plan = model[keep].copy()
    is_semantic_v2 = (
        ("safety_method" in model.columns and (model["safety_method"] == "semantic_v2_p85_capped").any())
        or model["hybrid_model"].astype(str).str.startswith("Semantic_V2").any()
    )
    seasonality, annual_base, guardrail_ref = _horizon_context(sales_source or source, closed_month, forecast_months=months)
    if is_semantic_v2:
        plan["pace_capped"] = False
        plan["pace_capped_units"] = 0.0
        guardrail_stats = {
            "applied": False,
            "capped_skus": 0,
            "removed_units": 0.0,
            "note": "Semantic V2 active — legacy MEAN4 pace guardrail bypassed",
        }
    else:
        plan, guardrail_stats = _apply_pace_guardrail(plan, months, guardrail_ref)
    calibration_path = root / "safety_calibration.json"
    calibration = json.loads(calibration_path.read_text(encoding="utf-8")) if calibration_path.is_file() else None
    if is_semantic_v2 and "safety_calibrated_3m" in model:
        for key in ("safety_calibrated_3m", "safety_calibration_samples", "safety_method"):
            plan[key] = model[key]
    elif calibration:
        plan = apply_safety(plan, calibration, CHANNELS)
    elif "safety_calibrated_3m" in model:
        for key in ("safety_calibrated_3m", "safety_calibration_samples", "safety_method"):
            plan[key] = model[key]
    exp12_map, export_meta = _export_last_12m(export_source or sales_source or source)
    # Keep stock-only codes in inventory, and include export SKUs even if not in domestic model.
    plan = plan.reindex(
        plan.index.union(factories.index).union(branch_stock.index).union(pd.Index(exp12_map.keys()))
    ).rename_axis("code")
    plan["pace_capped"] = plan["pace_capped"].fillna(False).astype(bool)
    plan["pace_capped_units"] = plan["pace_capped_units"].fillna(0.0)
    is_forecast = plan.index.isin(model.index)
    safety_class = plan[[f"{ch}_class" for ch in CHANNELS]].isin(("A", "B")).any(axis=1)
    plan["missing_safety_history"] = safety_class & np.logical_or.reduce([
        plan[f"{ch}_class"].notna() & plan[f"{ch}_rmse"].isna() for ch in CHANNELS
    ])
    plan = production_quantities(plan, CHANNELS, goods, factories, branch_stock)
    plan["export_12m_actual"] = plan.index.map(lambda c: float(exp12_map.get(str(c), 0.0)))
    plan["export_3m"] = (plan["export_12m_actual"] * 0.5).round(2)
    for month in months:
        plan[f"export_{month}"] = (plan["export_3m"] / len(months)).round(4)
    plan["demand_3m"] = plan["hybrid_3m"] + plan["b2b_3m"] + plan["export_3m"]
    plan["has_forecast"] = plan.index.isin(model.index) | (plan["export_3m"] > 0)
    need = (plan["demand_3m"] + plan["safety"] - plan["factory_stock_1_4"] - plan["branch_stock"]).clip(lower=0).where(~plan["inactive"], 0).round()
    plan["production_need"] = need
    plan.loc[~plan.has_forecast, "production_need"] = 0
    plan = plan.sort_values("production_need", ascending=False)
    plan["missing_inventory_record"] = ~plan.index.isin(factories.index.union(branch_stock.index))
    plan["missing_product_status"] = goods.active.reindex(plan.index).isna()
    for ch in CHANNELS:
        for month in months:
            plan[f"{ch}_{month}"] = plan[f"{ch}_{month}"].fillna(0)
    for horizon in HORIZONS:
        plan[f"safety_{horizon}"] = plan.safety * np.sqrt(horizon / len(months))
    missing_names = plan.name.eq("")
    plan.loc[missing_names, "name"] = model.name.reindex(plan.index).loc[missing_names].fillna("")
    plan["category"] = goods.category.reindex(plan.index).fillna("")
    plan["annual_base"] = plan.index.map(lambda code: float(annual_base.get(code, 0.0)) + float(exp12_map.get(str(code), 0.0)))
    last_pm_map, since_map = _production_recency(sales_source or source, closed_month)
    has_prod_hist = bool(last_pm_map)
    plan["last_prod_month"] = plan.index.map(lambda code: last_pm_map.get(str(code)))
    plan["months_since_prod"] = plan.index.map(lambda code: int(since_map.get(str(code), 999 if has_prod_hist else 0)))
    plan["produced_12m"] = (plan["months_since_prod"] <= 12) if has_prod_hist else True
    plan["produced_18m"] = (plan["months_since_prod"] <= 18) if has_prod_hist else True
    plan["review"] = plan[list(FLAGS)].any(axis=1)
    plan, health = _inventory_and_data_health(plan, sales_source or source, goods, closed_month)
    published = datetime.now(TEHRAN).isoformat(timespec="seconds")
    totals = {key: float(plan[key].sum()) for key in [
        "hybrid_3m", "b2b_3m", "export_3m", "demand_3m", "production_need", "factory_stock_1_4", "branch_stock",
        *(f"safety_{h}" for h in HORIZONS),
    ]}
    assert np.isfinite(list(totals.values())).all()
    stock_factory = factory.groupby(["code", "store"], as_index=False).qty.sum()
    stock_branch = branches.groupby(["code", "branch"], as_index=False).qty.sum()
    factory_details = {k: records(v[["store", "qty"]]) for k, v in stock_factory.groupby("code")}
    branch_details = {k: records(v[["branch", "qty"]]) for k, v in stock_branch.groupby("code")}
    write_json(root / "plan.json", {
        "overview": {
            "closed_month": closed_month, "months": months, "model_at": model_at or published, "seasonality": seasonality,
            "model_engine": "Semantic V2 (V2D_Reconciled)" if is_semantic_v2 else "Legacy MEAN4",
            "health": health,
            "guardrail": guardrail_stats,
            "safety": (
                {
                    "method": "semantic_v2_p85_capped",
                    "validation": [],
                    "note": "مدل ماهانه هوشمند Semantic V2 با ذخیره ایمنی P85 (سقف ABC: A≤۳۰٪، B≤۲۵٪، C≤۱۵٪)",
                }
                if is_semantic_v2
                else {
                    "method": "joint_empirical_3m" if calibration or "safety_calibrated_3m" in model else "rmse_capped_by_class",
                    "validation": calibration.get("validation", []) if calibration else [],
                    "note": "RMSE safety capped by ABC class (A≤30%, B≤25%, C≤15% of horizon demand); pace/peak guardrail applied.",
                }
            ),
            "model_file": model_file_name(closed_month), "inventory_at": inventory_at, "published_at": published,
            "export_rule": export_meta,
            "totals": totals, "sku_count": int(plan["has_forecast"].sum()), "inventory_skus": len(factories.index.union(branch_stock.index)),
            "production_skus": int(plan.production_need.gt(0).sum()),
            "review_skus": int((plan.production_need.gt(0) & plan.review).sum()),
            "monthly": [{"month": month, **{ch: float(plan[f"{ch}_{month}"].sum()) for ch in (*CHANNELS, "export")}} for month in months],
        },
        "products": records(plan.reset_index()),
        "factory_details": factory_details,
        "branch_details": branch_details,
    })


def model_file_name(closed_month):
    return "model_" + closed_month.replace("/", "-") + ".csv"


def historical_prices(directory):
    tables = [pd.read_csv(directory / name, dtype={"product_id": str})
              for name in ("torob_expanded_rival_price_history.csv", "torob_price_history.csv")]
    hist = pd.concat(tables, ignore_index=True).drop_duplicates(["product_id", "date"]).sort_values("date")
    hist = hist.loc[hist.seller_median_toman.gt(0)].copy()
    latest = hist.drop_duplicates("product_id", keep="last").rename(columns={"seller_median_toman": "price"})
    latest = latest.assign(source="Torob", channel="retail")
    comparable = hist.loc[hist.pack_size.gt(0) & hist.size_unit.eq(np.where(hist.category.eq("bleach powder"), "g", "ml"))].copy()
    comparable = comparable.loc[comparable.category.ne("hair color") | comparable.pack_size.eq(100)]
    comparable["per100"] = 100 * comparable.seller_median_toman / comparable.pack_size
    per_product = comparable.groupby(["pmonth", "category", "company", "product_id"], as_index=False).per100.median()
    trend = per_product.groupby(["pmonth", "category", "company"], as_index=False).per100.agg(
        per100="median", samples="size")
    wholesale = pd.read_csv(directory / "wholesale_marketplace_offers.csv")
    wholesale = wholesale.rename(columns={"snapshot_date": "date", "unit_price_toman": "price", "unit_size_ml_or_g": "pack_size"})
    wholesale = wholesale.loc[wholesale.price.gt(0)].assign(channel="wholesale", size_unit=None)
    columns = ["company", "brand", "category", "title", "source", "source_url", "date", "pmonth", "price", "pack_size", "size_unit", "channel"]
    return {
        "retail_history": records(trend),
        "products": records(pd.concat([latest[columns], wholesale[columns]], ignore_index=True)),
        "torob_observations": len(hist),
        "torob_last_date": str(hist.date.max()),
    }


def live_listings(path, sources):
    raw = pd.read_csv(path, encoding="utf-8-sig")
    catalog = pd.read_csv(sources, encoding="utf-8-sig").set_index("source").url
    raw = raw.loc[raw.unit_price.gt(0) & raw.date.eq(raw.date.max())].copy()
    if raw.empty:
        raise ValueError("No current offers received")
    raw["source_url"] = raw.source.map(catalog)
    raw = raw.drop(columns=["price"], errors="ignore").rename(columns={"unit_price": "price", "size_ml": "pack_size"})
    raw["size_unit"] = np.where(raw.category.eq("bleach powder"), "g", "ml")
    columns = ["company", "brand", "category", "title", "source", "source_url", "date", "pmonth", "price", "pack_size", "size_unit", "channel"]
    return records(raw[columns].drop_duplicates())


def external(usd_path, promo_path=None):
    usd = pd.read_csv(usd_path, encoding="utf-8-sig").sort_values("date")
    usd = usd.loc[usd.close.gt(0)].copy()
    usd["month"] = usd.pdate.str[:7].str.replace("-", "/", regex=False)
    trend = usd.groupby("month", as_index=False).close.mean().tail(12)
    last = usd.iloc[-1]
    campaign = []
    if promo_path and promo_path.is_file():
        rules = pd.read_csv(promo_path, encoding="utf-8-sig", dtype=str)
        campaign = records(rules.loc[rules.campaign_month.notna()].groupby("campaign_month", as_index=False).size())
    return {"usd": {"rial": float(last.close), "date": str(last.date), "trend": records(trend),
                    "source": "https://www.tgju.org/profile/price_dollar_rl"}, "campaign_months": campaign}
