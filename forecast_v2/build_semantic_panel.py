"""Phase 1 (Isolated Lab): Build a semantic monthly demand panel with reconstructed daily stockouts,
unfulfilled order requests, rebound spillover detection, gross-vs-return split, price hikes, and promos.

Writes ONLY inside forecast_v2/data/ — never touches production files.
"""
import json
import os
import sys
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import jdatetime
import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[1]
SNAPSHOT_DIR = Path(os.environ["EXIR_FORECAST_SNAPSHOT"]) if os.environ.get("EXIR_FORECAST_SNAPSHOT") else None
FORECAST_DATA = SNAPSHOT_DIR or (ROOT_DIR / "forecast" / "data")
FALLBACK_DATA = ROOT_DIR / "forecast" / "data"
OUT_DIR = ROOT_DIR / "forecast_v2" / "data"
OUT_DIR.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(ROOT_DIR / "forecast" / "scripts"))
import pull_data as PD  # noqa: E402
from channel_rules import channel_of, normalize  # noqa: E402

TEHRAN = ZoneInfo("Asia/Tehran")
START_PM = "1402/01"
CLOSED_PM = os.environ.get("EXIR_FORECAST_LAST_CLOSED_MONTH") or "1405/08"


def _src(name: str) -> Path:
    p = FORECAST_DATA / name
    return p if p.is_file() else (FALLBACK_DATA / name)

FACTORY_LEDGER_SQL = """
SELECT CAST(pt.Code AS nvarchar(50)) AS code,
       iv.FiscalYearRef AS fy,
       CONVERT(char(10), iv.Date, 23) AS d,
       CAST(SUM(CASE sp.Direction WHEN 1 THEN 1 ELSE -1 END * vi.MajorUnitQuantity) AS float) AS net_qty
FROM LGS3.InventoryVoucherItem vi
JOIN LGS3.InventoryVoucher iv ON iv.InventoryVoucherID = vi.InventoryVoucherRef
JOIN LGS3.InventoryVoucherSpecification sp ON sp.InventoryVoucherSpecificationID = iv.InventoryVoucherSpecificationRef
JOIN LGS3.Part pt ON pt.PartID = vi.PartRef
JOIN LGS3.Store st ON st.StoreID = iv.StoreRef
WHERE sp.TypeOfEffectOnStock = 1
  AND iv.State IN (1, 2)
  AND st.Code IN ('1', '2', '3', '4')
  AND iv.FiscalYearRef >= 4
  AND iv.Date >= '2023-03-21'
  AND iv.Date <= CAST(GETDATE() AS date)
GROUP BY pt.Code, iv.FiscalYearRef, CONVERT(char(10), iv.Date, 23)
"""

ORDERS_SQL = """
SELECT CAST(pt.Code AS nvarchar(50)) AS code,
       CONVERT(char(10), o.Date, 23) AS d,
       CAST(SUM(ISNULL(oi.MajorUnitInitialQuantity, oi.MajorUnitQuantity)) AS float) AS init_qty,
       CAST(SUM(oi.MajorUnitQuantity) AS float) AS alloc_qty,
       COUNT(DISTINCT o.OrderID) AS order_cnt,
       COUNT(DISTINCT o.CustomerRef) AS cust_cnt
FROM SLS3.[Order] o
JOIN SLS3.OrderItem oi ON oi.OrderRef = o.OrderID
JOIN SLS3.Product pr ON pr.ProductID = oi.ProductRef
JOIN LGS3.Part pt ON pt.PartID = pr.PartRef
WHERE o.State IN (2, 3, 4)
  AND o.Date >= '2023-03-21'
  AND o.Date <= CAST(GETDATE() AS date)
GROUP BY pt.Code, CONVERT(char(10), o.Date, 23)
"""


def _build_calendar_days(start_d: date, end_d: date) -> pd.DataFrame:
    """Build daily Gregorian -> Jalali month calendar table."""
    days = []
    cur = start_d
    while cur <= end_d:
        jd = jdatetime.date.fromgregorian(date=cur)
        pm = f"{jd.year:04d}/{jd.month:02d}"
        # Approximate active working days (exclude Fridays; Farvardin 1-4 official holiday)
        is_fri = cur.weekday() == 4
        is_nowruz = (jd.month == 1 and jd.day <= 4)
        days.append((cur.isoformat(), pm, jd.year, jd.month, 0 if (is_fri or is_nowruz) else 1))
        cur += timedelta(days=1)
    return pd.DataFrame(days, columns=["d", "pm", "jy", "jm", "is_workday"])


def _reconstruct_factory_monthly(
    ledger_df: pd.DataFrame,
    cal_df: pd.DataFrame,
    target_codes: set[str],
    sku_pace_map: dict[str, float],
) -> pd.DataFrame:
    """Reconstruct exact daily factory stock-on-hand within each FiscalYearRef and aggregate to monthly."""
    sub = ledger_df.loc[ledger_df["code"].isin(target_codes)].copy()
    if sub.empty:
        return pd.DataFrame()

    # Map Jalali year -> FiscalYearRef (4=1402, 5=1403, 6=1404, 7=1405)
    cal = cal_df.copy()
    cal["fy"] = cal["jy"] - 1398  # 1402->4, 1403->5, 1404->6, 1405->7
    cal = cal.loc[cal["pm"].between(START_PM, CLOSED_PM)].copy()
    cal_by_fy = {fy: grp.sort_values("d") for fy, grp in cal.groupby("fy")}

    out_rows = []
    for (code, fy), grp in sub.groupby(["code", "fy"]):
        c_fy = cal_by_fy.get(int(fy))
        if c_fy is None or c_fy.empty:
            continue
        c_str = str(code)
        eff_thresh = max(24.0, 0.05 * float(sku_pace_map.get(c_str, 0.0)))
        day_moves = grp.groupby("d")["net_qty"].sum()
        # Cumulative stock on each calendar day of this fiscal year
        aligned = c_fy["d"].map(day_moves).fillna(0.0).to_numpy(dtype=float)
        soh = np.cumsum(aligned)
        pms = c_fy["pm"].to_numpy()
        # Aggregate per month
        df_tmp = pd.DataFrame({"pm": pms, "soh": soh})
        for pm, mg in df_tmp.groupby("pm", sort=False):
            arr = mg["soh"].to_numpy(dtype=float)
            n_days = len(arr)
            in_days = int(np.sum(arr > 0.5))
            eff_days = int(np.sum(arr >= eff_thresh))
            out_rows.append({
                "code": c_str,
                "pm": str(pm),
                "fac_days": n_days,
                "fac_in_stock_days": in_days,
                "fac_eff_stock_days": eff_days,
                "fac_zero_days": n_days - in_days,
                "fac_in_stock_pct": round(in_days / max(1, n_days), 4),
                "fac_eff_stock_pct": round(eff_days / max(1, n_days), 4),
                "fac_avg_stock": round(float(np.mean(np.clip(arr, 0.0, None))), 1),
                "fac_min_stock": round(float(np.min(arr)), 1),
                "fac_end_stock": round(float(arr[-1]), 1),
            })
    return pd.DataFrame(out_rows)


def _reconstruct_branch_stock_monthly(target_codes: set[str]) -> pd.DataFrame:
    """Reconstruct monthly branch end-of-month stock and branch stockout ratio from kdb_stock_moves_monthly.csv."""
    p = _src("kdb_stock_moves_monthly.csv")
    if not p.is_file():
        return pd.DataFrame()
    df = pd.read_csv(p, dtype={"code": str})
    df = df.loc[df["code"].isin(target_codes) & (df["pm"] >= "1401/01") & (df["pm"] <= CLOSED_PM)].copy()
    if df.empty:
        return pd.DataFrame()
    df["jy"] = df["pm"].str[:4].astype(int)
    df = df.sort_values(["bid", "code", "jy", "pm"])
    df["delta"] = df["opening"].fillna(0.0) + df["net_move"].fillna(0.0) - df["sales_out"].fillna(0.0)
    df["end_stk"] = df.groupby(["bid", "code", "jy"])["delta"].cumsum()
    df = df.loc[df["pm"].between(START_PM, CLOSED_PM)].copy()
    df["in_stk"] = (df["end_stk"] > 0.5).astype(int)
    agg = df.groupby(["code", "pm"], as_index=False).agg(
        branch_end_stock=("end_stk", lambda s: round(float(np.clip(s, 0.0, None).sum()), 1)),
        branch_tracked=("bid", "nunique"),
        branches_in_stock=("in_stk", "sum"),
    )
    agg["branch_in_stock_pct"] = (agg["branches_in_stock"] / agg["branch_tracked"].clip(lower=1)).round(4)
    return agg


def main():
    print("Phase 1: Pulling Rahkaran daily finished-goods stock ledger & SLS3 orders (read-only)...", flush=True)
    with closing(PD.rahkaran()) as cn:
        ledger_df = PD.df(cn, FACTORY_LEDGER_SQL)
        orders_df = PD.df(cn, ORDERS_SQL)
    print(f"  Factory ledger rows: {len(ledger_df):,} | Sales order day-SKU rows: {len(orders_df):,}", flush=True)

    # Identify active finished-good SKU universe from kdb_sales_monthly + rk_invoices_daily + rk_production_daily
    kdb = pd.read_csv(_src("kdb_sales_monthly.csv"), dtype={"code": str})
    kdb = kdb.loc[kdb["pm"].between(START_PM, CLOSED_PM)].copy()
    goods = pd.read_csv(_src("kdb_goods.csv"), dtype={"code": str}).drop_duplicates("code").set_index("code")

    prod = pd.read_csv(_src("rk_production_daily.csv"), dtype={"code": str})
    today_ir = pd.Timestamp.now(tz=TEHRAN).date()
    prod = prod.loc[pd.to_datetime(prod["d"], errors="coerce").dt.date <= today_ir].copy()

    inv = pd.read_csv(_src("rk_invoices_daily.csv"), dtype={"code": str}, low_memory=False)
    ret = pd.read_csv(_src("rk_returns_daily.csv"), dtype={"code": str}, low_memory=False)
    ret = ret.loc[ret["status"] == 11].copy()

    finished_codes = set(goods.index) | set(prod["code"].unique())
    inv = inv.loc[inv["code"].isin(finished_codes)].copy()
    inv = inv.loc[inv["cust"].map(normalize).map(channel_of) == "b2b"].copy()
    ret = ret.loc[ret["code"].isin(finished_codes)].copy()
    ret = ret.loc[ret["cust"].map(normalize).map(channel_of) == "b2b"].copy()

    # Daily calendar map (2023-03-21 -> today)
    cal_df = _build_calendar_days(date(2023, 3, 21), today_ir)
    d_to_pm = dict(zip(cal_df["d"], cal_df["pm"]))
    month_cal = cal_df.loc[cal_df["pm"].between(START_PM, CLOSED_PM)].groupby("pm", as_index=False).agg(
        cal_days=("d", "count"),
        work_days=("is_workday", "sum"),
        jy=("jy", "first"),
        jm=("jm", "first"),
    )
    all_pms = sorted(month_cal["pm"].unique())

    # Active SKUs: sold or produced at least once in START_PM..CLOSED_PM
    prod["pm"] = prod["d"].map(d_to_pm)
    prod = prod.loc[prod["pm"].between(START_PM, CLOSED_PM)].copy()
    inv["pm"] = inv["d"].map(d_to_pm)
    inv = inv.loc[inv["pm"].between(START_PM, CLOSED_PM)].copy()
    ret["pm"] = ret["d"].map(d_to_pm)
    ret = ret.loc[ret["pm"].between(START_PM, CLOSED_PM)].copy()
    orders_df["pm"] = orders_df["d"].map(d_to_pm)
    orders_df = orders_df.loc[orders_df["pm"].between(START_PM, CLOSED_PM)].copy()

    active_codes = (
        set(kdb.loc[kdb["sales_qty"] > 0, "code"].unique())
        | set(inv.loc[inv["qty"] > 0, "code"].unique())
        | set(prod.loc[prod["qty"] > 0, "code"].unique())
    )
    print(f"  Active finished SKUs ({START_PM}..{CLOSED_PM}): {len(active_codes):,}", flush=True)

    # Monthly aggregations (compute gross demand pace before factory stock reconstruction)
    hyb_m = kdb.groupby(["code", "pm"], as_index=False).agg(
        hyb_gross=("sales_qty", "sum"),
        hyb_return=("return_qty", "sum"),
        hyb_net=("net_qty", "sum"),
        hyb_branches=("branches", "max"),
        hyb_customers=("customers", "max"),
    )
    b2b_inv_m = inv.groupby(["code", "pm"], as_index=False).agg(
        b2b_gross=("qty", "sum"),
        b2b_customers=("cust", "nunique"),
    )
    gross_m = hyb_m[["code", "pm", "hyb_gross"]].merge(b2b_inv_m[["code", "pm", "b2b_gross"]], on=["code", "pm"], how="outer").fillna(0.0)
    gross_m["tot_g"] = gross_m["hyb_gross"] + gross_m["b2b_gross"]
    sku_pace_map = {
        str(c): float(v)
        for c, v in gross_m.loc[gross_m["tot_g"] > 0].groupby("code")["tot_g"].median().items()
    }

    # Reconstruct daily factory stock-on-hand -> monthly metrics
    fac_m = _reconstruct_factory_monthly(ledger_df, cal_df, active_codes, sku_pace_map)
    br_m = _reconstruct_branch_stock_monthly(active_codes)
    b2b_ret_m = ret.groupby(["code", "pm"], as_index=False).agg(b2b_return=("qty", "sum"))
    prod_m = prod.groupby(["code", "pm"], as_index=False).agg(
        prod_qty=("qty", "sum"),
        prod_batches=("d", "nunique"),
    )
    ord_m = orders_df.loc[orders_df["code"].isin(active_codes)].groupby(["code", "pm"], as_index=False).agg(
        rk_ord_init=("init_qty", "sum"),
        rk_ord_alloc=("alloc_qty", "sum"),
        rk_ord_cnt=("order_cnt", "sum"),
    )

    # Realized price & promo
    disc = pd.read_csv(_src("kdb_discount_monthly.csv"), dtype={"code": str})
    disc = disc.loc[disc["pm"].between(START_PM, CLOSED_PM) & (disc["qty"] > 0)].copy()
    disc["unit_price"] = (disc["gross"] - disc["discount"]).clip(lower=0.0) / disc["qty"] / 10.0  # Toman
    disc["discount_rate"] = (disc["discount"] / disc["gross"].clip(lower=1.0)).clip(0.0, 1.0)
    disc_m = disc.groupby(["code", "pm"], as_index=False).agg(
        unit_price=("unit_price", "mean"),
        discount_rate=("discount_rate", "mean"),
    )

    promo = pd.read_csv(_src("kdb_promotions_monthly.csv"), dtype={"code": str})
    promo = promo.loc[promo["pm"].between(START_PM, CLOSED_PM)].copy()
    promo["promo_share"] = (promo["promo_invoices"] / promo["invoices"].clip(lower=1.0)).clip(0.0, 1.0)
    promo_m = promo.groupby(["code", "pm"], as_index=False).agg(promo_share=("promo_share", "mean"))

    usd = pd.read_csv(_src("usd_daily.csv"))
    dcol = next(c for c in usd.columns if "date" in c.lower() or c == "d")
    vcol = next(c for c in usd.columns if any(k in c.lower() for k in ("usd", "price", "rate", "close")))
    usd["pm"] = usd[dcol].astype(str).str[:10].map(d_to_pm)
    usd_m = usd.dropna(subset=["pm"]).groupby("pm", as_index=False)[vcol].mean().rename(columns={vcol: "usd_rate"})
    usd_m = usd_m.sort_values("pm")
    usd_m["usd_chg_pct"] = usd_m["usd_rate"].pct_change().fillna(0.0).round(4)

    # Build full (code x pm) panel ONLY between each SKU's first and last active month
    all_obs = pd.concat([
        hyb_m[["code", "pm"]],
        b2b_inv_m[["code", "pm"]],
        prod_m[["code", "pm"]],
    ], ignore_index=True).drop_duplicates()
    pm_to_idx = {m: i for i, m in enumerate(all_pms)}
    all_obs["mi"] = all_obs["pm"].map(pm_to_idx)
    span = all_obs.groupby("code")["mi"].agg(["min", "max"])

    grid_rows = []
    for code, row in span.iterrows():
        for i in range(int(row["min"]), int(row["max"]) + 1):
            grid_rows.append((code, all_pms[i]))
    panel = pd.DataFrame(grid_rows, columns=["code", "pm"])

    for df_part in (hyb_m, b2b_inv_m, b2b_ret_m, prod_m, ord_m, fac_m, br_m, disc_m, promo_m):
        if not df_part.empty:
            panel = panel.merge(df_part, on=["code", "pm"], how="left")
    panel = panel.merge(month_cal, on="pm", how="left")
    panel = panel.merge(usd_m, on="pm", how="left")

    zero_cols = [
        "hyb_gross", "hyb_return", "hyb_net", "hyb_branches", "hyb_customers",
        "b2b_gross", "b2b_return", "b2b_customers", "prod_qty", "prod_batches",
        "rk_ord_init", "rk_ord_alloc", "rk_ord_cnt",
        "fac_avg_stock", "fac_min_stock", "fac_end_stock", "branch_end_stock",
        "promo_share", "discount_rate",
    ]
    for c in zero_cols:
        if c in panel.columns:
            panel[c] = panel[c].fillna(0.0)
    panel["b2b_net"] = panel["b2b_gross"] - panel["b2b_return"]
    panel["total_gross"] = panel["hyb_gross"] + panel["b2b_gross"]
    panel["total_return"] = panel["hyb_return"] + panel["b2b_return"]
    panel["total_net"] = panel["hyb_net"] + panel["b2b_net"]
    panel["fac_in_stock_pct"] = panel["fac_in_stock_pct"].fillna(0.0)
    panel["fac_in_stock_days"] = panel["fac_in_stock_days"].fillna(0).astype(int)
    panel["fac_eff_stock_pct"] = panel["fac_eff_stock_pct"].fillna(0.0)
    panel["fac_eff_stock_days"] = panel["fac_eff_stock_days"].fillna(0).astype(int)
    panel["branch_in_stock_pct"] = panel["branch_in_stock_pct"].fillna(0.0)
    panel["return_rate"] = (panel["total_return"] / panel["total_gross"].clip(lower=1.0)).clip(0.0, 2.0).round(4)
    panel["order_excess"] = np.maximum(0.0, panel["rk_ord_init"] - panel["total_gross"]).round(1)
    panel["order_backlog_ratio"] = (panel["rk_ord_init"] / panel["total_gross"].clip(lower=1.0)).clip(0.0, 10.0).round(3)

    # Forward-fill SKU unit price within each SKU and compute MoM price jump
    panel = panel.sort_values(["code", "pm"]).reset_index(drop=True)
    panel["unit_price"] = panel.groupby("code")["unit_price"].ffill().bfill().fillna(0.0)
    panel["price_chg_pct"] = panel.groupby("code")["unit_price"].pct_change().replace([np.inf, -np.inf], 0.0).fillna(0.0).clip(-0.5, 2.0).round(4)
    panel["next_price_chg_pct"] = panel.groupby("code")["price_chg_pct"].shift(-1).fillna(0.0)

    # Rolling 6m median of in-stock gross demand per SKU (trailing, causal)
    panel["gross_if_instock"] = np.where(panel["fac_eff_stock_pct"] >= 0.80, panel["total_gross"], np.nan)
    panel["trailing_pace"] = (
        panel.groupby("code")["gross_if_instock"]
        .transform(lambda s: s.shift(1).rolling(6, min_periods=1).median())
        .fillna(panel.groupby("code")["total_gross"].transform(lambda s: s.shift(1).rolling(6, min_periods=1).median()))
        .fillna(0.0)
    )

    # Semantic distortion flags
    # 1) Stockout-censored month: effective factory stock below threshold, dust stock at EOM, or order backlog > 1.25x invoiced
    eff_eom_thresh = np.maximum(24.0, 0.05 * panel["trailing_pace"])
    panel["stockout_flag"] = (
        ((panel["fac_eff_stock_pct"] < 0.70) & (panel["trailing_pace"] > 0) & (panel["total_gross"] < 0.85 * panel["trailing_pace"]))
        | ((panel["fac_eff_stock_pct"] < 0.30) & (panel["branch_end_stock"] <= 0.25 * panel["trailing_pace"]) & (panel["trailing_pace"] > 0))
        | ((panel["fac_end_stock"] < eff_eom_thresh) & (panel["trailing_pace"] > 0) & (panel["total_gross"] < 0.85 * panel["trailing_pace"]))
        | ((panel["rk_ord_init"] > 1.25 * panel["total_gross"].clip(lower=1.0)) & (panel["fac_eff_stock_pct"] < 0.85))
    )
    panel["prev_stockout"] = panel.groupby("code")["stockout_flag"].shift(1).fillna(False).astype(bool)

    # 2) Rebound / pent-up spillover month: follows a stockout month + new production arrived + sales jumped >20% above pace
    panel["rebound_flag"] = (
        panel["prev_stockout"]
        & (panel["prod_qty"] > 0)
        & (panel["trailing_pace"] > 0)
        & (panel["total_gross"] > 1.20 * panel["trailing_pace"])
    )

    # 3) Return-distorted month (negative net sales or >25% return rate)
    panel["return_distorted_flag"] = (
        (panel["hyb_net"] < 0) | (panel["b2b_net"] < 0) | ((panel["total_gross"] > 0) & (panel["return_rate"] >= 0.25))
    )

    # 4) Price-hike / pull-forward month (price jumped >=8% this month or next month)
    panel["price_hike_flag"] = (panel["price_chg_pct"] >= 0.08) | (panel["next_price_chg_pct"] >= 0.08)

    # Unconstrained True Demand Estimate (conservative reconstruction)
    # - Start from total_gross (removes negative credit-note distortion)
    # - For stockout months: lift toward max(total_gross, rk_ord_init, scaled_by_in_stock_days capped at trailing_pace)
    # - For rebound months: dampen the excess spillover above 1.20x trailing_pace by 50% (pent-up demand belonged to prev month)
    scaled_rate = np.where(
        panel["fac_eff_stock_pct"] >= 0.20,
        panel["total_gross"] / panel["fac_eff_stock_pct"].clip(lower=0.20),
        panel["trailing_pace"],
    )
    censored_est = np.maximum(
        panel["total_gross"],
        np.maximum(
            panel["rk_ord_init"],
            np.minimum(scaled_rate, 1.15 * panel["trailing_pace"]),
        ),
    )
    rebound_est = 1.20 * panel["trailing_pace"] + 0.50 * (panel["total_gross"] - 1.20 * panel["trailing_pace"])
    panel["true_demand_est"] = np.where(
        panel["stockout_flag"],
        censored_est,
        np.where(panel["rebound_flag"], rebound_est, panel["total_gross"]),
    ).round(1)
    panel["lost_demand_est"] = np.where(panel["stockout_flag"], (panel["true_demand_est"] - panel["total_gross"]).clip(lower=0.0), 0.0).round(1)
    panel["rebound_excess_est"] = np.where(panel["rebound_flag"], (panel["total_gross"] - panel["true_demand_est"]).clip(lower=0.0), 0.0).round(1)

    # Attach metadata
    panel["name"] = panel["code"].map(goods["name"]).fillna("")
    panel["brand"] = panel["code"].map(goods["brand"]).fillna("")
    panel["category"] = panel["code"].map(goods["category"]).fillna("")

    # Save panel
    out_csv = OUT_DIR / "semantic_monthly_panel.csv.gz"
    panel.to_csv(out_csv, index=False, compression="gzip")

    # Audit stats (focus on meaningful active SKU-months: trailing_pace >= 10 or total_gross >= 10)
    act = panel.loc[(panel["trailing_pace"] >= 10.0) | (panel["total_gross"] >= 10.0)].copy()
    recent = act.loc[act["pm"] >= "1404/01"].copy()
    audit = {
        "generated_at": datetime.now(TEHRAN).isoformat(timespec="seconds"),
        "period": f"{START_PM}..{CLOSED_PM}",
        "total_panel_rows": int(len(panel)),
        "active_skus": int(panel["code"].nunique()),
        "meaningful_sku_months": int(len(act)),
        "stockout_months": int(act["stockout_flag"].sum()),
        "stockout_pct": round(100.0 * float(act["stockout_flag"].mean()), 2),
        "rebound_months": int(act["rebound_flag"].sum()),
        "rebound_pct": round(100.0 * float(act["rebound_flag"].mean()), 2),
        "return_distorted_months": int(act["return_distorted_flag"].sum()),
        "return_distorted_pct": round(100.0 * float(act["return_distorted_flag"].mean()), 2),
        "price_hike_months": int(act["price_hike_flag"].sum()),
        "price_hike_pct": round(100.0 * float(act["price_hike_flag"].mean()), 2),
        "recent_1404_1405": {
            "sku_months": int(len(recent)),
            "stockout_pct": round(100.0 * float(recent["stockout_flag"].mean()), 2),
            "rebound_pct": round(100.0 * float(recent["rebound_flag"].mean()), 2),
            "return_distorted_pct": round(100.0 * float(recent["return_distorted_flag"].mean()), 2),
            "total_gross_units": round(float(recent["total_gross"].sum()), 0),
            "estimated_lost_demand_units": round(float(recent["lost_demand_est"].sum()), 0),
            "estimated_rebound_excess_units": round(float(recent["rebound_excess_est"].sum()), 0),
        },
    }
    (OUT_DIR / "phase1_audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== PHASE 1 SEMANTIC AUDIT (1402/01 .. 1405/08) ===")
    print(f"  Panel rows: {len(panel):,} | Active SKUs: {panel['code'].nunique():,} | Meaningful SKU-months: {len(act):,}")
    print(f"  1) Stockout-censored months : {audit['stockout_months']:,} ({audit['stockout_pct']:.1f}%)")
    print(f"  2) Rebound spillover months : {audit['rebound_months']:,} ({audit['rebound_pct']:.1f}%)")
    print(f"  3) Return-distorted months  : {audit['return_distorted_months']:,} ({audit['return_distorted_pct']:.1f}%)")
    print(f"  4) Price-hike / load months : {audit['price_hike_months']:,} ({audit['price_hike_pct']:.1f}%)")
    r14 = audit["recent_1404_1405"]
    print(f"\n=== Recent 20 months (1404/01 .. 1405/08) ===")
    print(f"  Stockout rate: {r14['stockout_pct']:.1f}% | Rebound rate: {r14['rebound_pct']:.1f}% | Return-distorted: {r14['return_distorted_pct']:.1f}%")
    print(f"  Total gross sold: {r14['total_gross_units']:,.0f} | Est. stockout lost/deferred demand: {r14['estimated_lost_demand_units']:,.0f} | Est. rebound spillover: {r14['estimated_rebound_excess_units']:,.0f}")

    # Spot-check 1100305001
    ex = panel.loc[(panel["code"] == "1100305001") & (panel["pm"] >= "1404/01")][
        ["pm", "hyb_gross", "hyb_return", "b2b_gross", "prod_qty", "fac_in_stock_days", "fac_end_stock", "rk_ord_init", "stockout_flag", "rebound_flag", "true_demand_est"]
    ]
    print("\n=== Semantic Trace: 1100305001 (چسب مو 400 میل پادینا) 1404/01..1405/08 ===")
    print(ex.to_string(index=False))


if __name__ == "__main__":
    main()
