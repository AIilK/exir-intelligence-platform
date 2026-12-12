"""Phase 2C (Isolated Lab): Branch-Stockout Hybrid Fix + B2B Distributor Reorder-Cycle Features.

Strictly causal 12-origin rolling backtest (1404/05 .. 1405/04, h=1..4) comparing:
  - Baseline_MEAN4_Seas
  - V2C_Split_BranchImputed   (Hybrid imputed ONLY on branch stockouts + B2B imputed + dist cycles)
  - V2C_Split_CleanWeighted   (Zero target upward imputation; clean-weighted gross targets + dist cycles)
  - V2C_Split_Ensemble        (0.50 * CleanWeighted Tweedie + 0.50 * CleanWeighted WeightedL1)
  - V2C_P85                   (Direct quantile alpha=0.85 on clean-weighted total gross)
plus live forward forecasts for 1405/09 .. 1405/12. Never modifies production files.
"""
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import jdatetime
import lightgbm as lgb
import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[1]
FORECAST_DATA = ROOT_DIR / "forecast" / "data"
DATA_DIR = ROOT_DIR / "forecast_v2" / "data"
PANEL_PATH = DATA_DIR / "semantic_monthly_panel.csv.gz"
PLAN_PATH = ROOT_DIR / "backend" / "data" / "production_forecast" / "plan.json"
TEHRAN = ZoneInfo("Asia/Tehran")

sys.path.insert(0, str(ROOT_DIR / "forecast" / "scripts"))
from channel_rules import channel_of, normalize  # noqa: E402

ORIGINS = [
    "1404/05", "1404/06", "1404/07", "1404/08",
    "1404/09", "1404/10", "1404/11", "1404/12",
    "1405/01", "1405/02", "1405/03", "1405/04",
]
LIVE_ORIGIN = "1405/08"
HORIZONS = (1, 2, 3, 4)

HYB_FEATURES = [
    "horizon_h", "target_jm", "target_work_days", "is_farvardin", "is_esfand",
    "hyb_rate_lag0", "hyb_rate_lag1", "hyb_rate_lag2", "hyb_rate_lag3", "hyb_rate_lag6", "hyb_rate_lag12",
    "hyb_rate_mean3", "hyb_rate_mean6", "hyb_rate_mean12", "hyb_rate_med6", "hyb_rate_std6", "hyb_rate_max12",
    "hyb_trend_3v6", "hyb_same_jm_1y", "hyb_same_jm_2y", "hyb_zero_6m",
    "fac_eff_stock_pct", "fac_cover_m", "branch_in_stock_pct", "branch_cover_m",
    "hyb_stockout_flag", "rebound_flag", "hyb_branches", "hyb_customers", "return_rate",
    "price_chg_pct", "discount_rate", "promo_share", "usd_chg_pct",
    "cat_hyb_mean3", "cat_hyb_mean12", "cat_seas_hyb", "brand_hyb_mean3", "brand_id", "cat_id",
]

B2B_FEATURES = [
    "horizon_h", "target_jm", "target_work_days", "is_farvardin", "is_esfand",
    "b2b_rate_lag0", "b2b_rate_lag1", "b2b_rate_lag2", "b2b_rate_lag3", "b2b_rate_lag6", "b2b_rate_lag12",
    "b2b_rate_mean3", "b2b_rate_mean6", "b2b_rate_mean12", "b2b_rate_med6", "b2b_rate_std6", "b2b_rate_max12",
    "b2b_same_jm_1y", "b2b_same_jm_2y", "b2b_zero_6m", "b2b_months_since_order", "b2b_customers",
    "b2b_dist_due_h", "b2b_dist_due_h_rate", "b2b_overdue_qty", "b2b_overdue_rate",
    "rk_ord_init", "ord_ratio_6m", "order_excess", "order_backlog_ratio",
    "fac_eff_stock_pct", "fac_cover_m", "b2b_stockout_flag", "b2b_stk_cnt_3m", "rebound_flag", "prod_ratio_6m",
    "price_chg_pct", "usd_chg_pct",
    "cat_b2b_mean3", "cat_b2b_mean12", "cat_seas_b2b", "brand_b2b_mean3", "brand_id", "cat_id",
]

TOT_FEATURES = [
    "horizon_h", "target_jm", "target_work_days", "is_farvardin", "is_esfand",
    "tot_rate_lag0", "tot_rate_lag1", "tot_rate_lag2", "tot_rate_lag3", "tot_rate_lag6", "tot_rate_lag12",
    "tot_rate_mean3", "tot_rate_mean6", "tot_rate_mean12", "tot_rate_med6", "tot_rate_std6", "tot_rate_max12",
    "trend_3v6", "same_jm_1y_rate", "same_jm_2y_rate", "zero_6m", "b2b_months_since_order",
    "b2b_dist_due_h", "b2b_overdue_qty",
    "fac_eff_stock_pct", "fac_cover_m", "branch_in_stock_pct", "branch_cover_m",
    "hyb_stockout_flag", "b2b_stockout_flag", "rebound_flag", "prod_ratio_6m",
    "ord_ratio_6m", "order_excess", "order_backlog_ratio",
    "hyb_share", "return_rate", "price_chg_pct", "discount_rate", "promo_share", "usd_chg_pct",
    "cat_mean3", "cat_mean12", "cat_seas_target", "brand_mean3", "brand_mean12", "brand_id", "cat_id",
]


def _work_days_for_pm(pm: str) -> int:
    jy, jm = int(pm[:4]), int(pm[5:])
    if jm <= 6:
        n_days = 31
    elif jm <= 11:
        n_days = 30
    else:
        n_days = 30 if jdatetime.date(jy, 1, 1).isleap() else 29
    cnt = 0
    for day in range(1, n_days + 1):
        if jm == 1 and day <= 4:
            continue
        gd = jdatetime.date(jy, jm, day).togregorian()
        if gd.weekday() != 4:
            cnt += 1
    return max(1, cnt)


def _add_pm(pm: str, k: int) -> str:
    idx = int(pm[:4]) * 12 + (int(pm[5:]) - 1) + k
    yy, mm = divmod(idx, 12)
    return f"{yy:04d}/{mm + 1:02d}"


def _causal_seasonality(df_hist: pd.DataFrame, value_col: str) -> dict[int, float]:
    tot = df_hist.groupby(["jy", "jm"])[value_col].sum().unstack("jm")
    if tot.empty:
        return {m: 1.0 for m in range(1, 13)}
    row_means = tot.mean(axis=1)
    valid = row_means[row_means > 0]
    if valid.empty:
        return {m: 1.0 for m in range(1, 13)}
    normed = tot.loc[valid.index].div(valid, axis=0)
    raw = {m: float(normed[m].mean()) if m in normed.columns and pd.notna(normed[m].mean()) else 1.0 for m in range(1, 13)}
    avg = sum(raw.values()) / 12.0
    if avg <= 0:
        return {m: 1.0 for m in range(1, 13)}
    return {m: max(0.05, raw[m] / avg) for m in range(1, 13)}


def _add_channel_flags_and_targets(panel: pd.DataFrame) -> pd.DataFrame:
    """Separate Hybrid branch stockouts from B2B factory stockouts cleanly."""
    p = panel.sort_values(["code", "mi"]).copy()

    # Hybrid pace on months where branch inventory is healthy (>= 75% branches stocked)
    hyb_in = np.where(p["branch_in_stock_pct"] >= 0.75, p["hyb_gross"], np.nan)
    p["_hyb_in"] = hyb_in
    hyb_pace = (
        p.groupby("code")["_hyb_in"]
        .transform(lambda s: s.shift(1).rolling(6, min_periods=1).median())
        .fillna(p.groupby("code")["hyb_gross"].transform(lambda s: s.shift(1).rolling(6, min_periods=1).median()))
        .fillna(0.0)
    )
    p["hyb_stockout_flag"] = (
        (p["branch_in_stock_pct"] < 0.70)
        & (p["branch_end_stock"] < 0.35 * hyb_pace)
        & (hyb_pace > 0)
        & (p["hyb_gross"] < 0.85 * hyb_pace)
    )
    hyb_scaled = np.minimum(p["hyb_gross"] / p["branch_in_stock_pct"].clip(lower=0.30), 1.10 * hyb_pace)
    p["hyb_true_branch"] = np.clip(
        np.where(p["hyb_stockout_flag"], np.maximum(p["hyb_gross"], hyb_scaled), p["hyb_gross"]),
        0.0,
        None,
    ).round(1)

    # B2B stockout = factory-level stockout
    b2b_in = np.where(p["fac_eff_stock_pct"] >= 0.80, p["b2b_gross"], np.nan)
    p["_b2b_in"] = b2b_in
    b2b_pace = (
        p.groupby("code")["_b2b_in"]
        .transform(lambda s: s.shift(1).rolling(6, min_periods=1).median())
        .fillna(p.groupby("code")["b2b_gross"].transform(lambda s: s.shift(1).rolling(6, min_periods=1).median()))
        .fillna(0.0)
    )
    p["b2b_stockout_flag"] = p["stockout_flag"].astype(bool)
    b2b_ord_cap = np.minimum(p["rk_ord_init"], 1.15 * b2b_pace)
    b2b_censored = np.maximum(p["b2b_gross"], b2b_ord_cap)
    b2b_reb = np.where(p["b2b_gross"] > 1.20 * b2b_pace, 1.20 * b2b_pace + 0.50 * (p["b2b_gross"] - 1.20 * b2b_pace), p["b2b_gross"])
    p["b2b_true"] = np.clip(
        np.where(p["b2b_stockout_flag"], b2b_censored, np.where(p["rebound_flag"], b2b_reb, p["b2b_gross"])),
        0.0,
        None,
    ).round(1)

    return p.drop(columns=["_hyb_in", "_b2b_in"])


def _load_b2b_dist_monthly(all_pms: list[str], target_codes: set[str]) -> pd.DataFrame:
    """Aggregate rk_invoices_daily.csv into B2B (cust, code, mi, qty) pairs (read-only)."""
    inv = pd.read_csv(FORECAST_DATA / "rk_invoices_daily.csv", dtype={"code": str}, low_memory=False)
    inv = inv.loc[inv["code"].isin(target_codes) & (inv["qty"] > 0)].copy()
    inv = inv.loc[inv["cust"].map(normalize).map(channel_of) == "b2b"].copy()
    uniq_d = {d: jdatetime.date.fromgregorian(date=pd.Timestamp(d).date()) for d in pd.unique(inv["d"])}
    inv["pm"] = inv["d"].map(lambda d: f"{uniq_d[d].year:04d}/{uniq_d[d].month:02d}")
    pm_to_idx = {m: i for i, m in enumerate(all_pms)}
    inv = inv.loc[inv["pm"].isin(pm_to_idx)].copy()
    inv["mi"] = inv["pm"].map(pm_to_idx)
    agg = inv.groupby(["cust", "code", "mi"], as_index=False)["qty"].sum()
    return agg.sort_values(["cust", "code", "mi"]).reset_index(drop=True)


def _compute_dist_cycle_lookup(dist_df: pd.DataFrame, max_mi: int) -> tuple[dict[tuple[str, int], float], dict[tuple[str, int, int], float]]:
    """Compute strictly causal distributor reorder-cycle signals across all t in [6..max_mi].

    Returns:
      overdue_map[(code, t)]     = total med_qty of overdue B2B distributors at t
      due_h_map[(code, t, h)]    = total med_qty of distributors due in month t + h (h in 1..4)
    """
    overdue_map: dict[tuple[str, int], float] = {}
    due_h_map: dict[tuple[str, int, int], float] = {}

    # Build lightweight per-(cust, code) numpy arrays once for blazing speed
    pairs = []
    for (cust, code), g in dist_df.groupby(["cust", "code"], sort=False):
        if len(g) < 2:
            continue
        pairs.append((str(code), g["mi"].to_numpy(dtype=int), g["qty"].to_numpy(dtype=float)))

    for t in range(6, max_mi + 1):
        od_acc: dict[str, float] = {}
        dh_acc: dict[tuple[str, int], float] = {}
        for code, mis, qtys in pairs:
            # Slice strictly <= t
            if mis[0] > t or mis[1] > t:
                continue
            k = int(np.searchsorted(mis, t, side="right"))
            if k < 2:
                continue
            m_sub = mis[:k]
            q_sub = qtys[:k]
            last_mi = int(m_sub[-1])
            if t - last_mi > 12:
                continue
            gaps = np.diff(m_sub)
            avg_gap = float(np.clip(np.median(gaps), 1.0, 9.0))
            step = max(1, int(round(avg_gap)))
            med_q = float(np.median(q_sub[-3:]))
            if med_q <= 0:
                continue
            next_due = last_mi + step
            if next_due <= t:
                od_acc[code] = od_acc.get(code, 0.0) + med_q
                # Overdue customer may also reorder in t+1
                dh_acc[(code, 1)] = dh_acc.get((code, 1), 0.0) + 0.5 * med_q
            for h in HORIZONS:
                tgt = t + h
                if tgt == next_due or tgt == next_due + step:
                    dh_acc[(code, h)] = dh_acc.get((code, h), 0.0) + med_q
        for c, v in od_acc.items():
            overdue_map[(c, t)] = v
        for (c, h), v in dh_acc.items():
            due_h_map[(c, t, h)] = v

    return overdue_map, due_h_map


def _build_training_samples(
    panel: pd.DataFrame,
    origin_pm: str,
    cat_codes: dict[str, int],
    brand_codes: dict[str, int],
    overdue_map: dict[tuple[str, int], float],
    due_h_map: dict[tuple[str, int, int], float],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    all_pms = sorted(panel["pm"].unique())
    pm_idx = {m: i for i, m in enumerate(all_pms)}
    orig_mi = pm_idx[origin_pm]

    hist = panel.loc[panel["mi"] <= orig_mi].copy()
    comp_seas = _causal_seasonality(hist, "total_gross")
    hyb_comp_seas = _causal_seasonality(hist, "hyb_gross")
    b2b_comp_seas = _causal_seasonality(hist, "b2b_gross")
    cat_seas_tot: dict[str, dict[int, float]] = {}
    cat_seas_hyb: dict[str, dict[int, float]] = {}
    cat_seas_b2b: dict[str, dict[int, float]] = {}
    for cat, cg in hist.groupby("category"):
        cs = str(cat).strip()
        if cs:
            cat_seas_tot[cs] = _causal_seasonality(cg, "total_gross")
            cat_seas_hyb[cs] = _causal_seasonality(cg, "hyb_gross")
            cat_seas_b2b[cs] = _causal_seasonality(cg, "b2b_gross")

    codes = sorted(hist["code"].unique())
    pms_slice = all_pms[:orig_mi + 1]
    n_t = len(pms_slice)
    n_s = len(codes)

    def mat_of(col: str, fill: float = 0.0) -> np.ndarray:
        piv = hist.pivot(index="mi", columns="code", values=col).reindex(index=range(n_t), columns=codes).fillna(fill)
        return piv.to_numpy(dtype=float)

    M_net = mat_of("total_net", 0.0)
    M_gross = mat_of("total_gross", 0.0)
    M_hyb_g = mat_of("hyb_gross", 0.0)
    M_hyb_tb = mat_of("hyb_true_branch", 0.0)
    M_b2b_g = mat_of("b2b_gross", 0.0)
    M_b2b_t = mat_of("b2b_true", 0.0)

    M_wd = np.array([_work_days_for_pm(m) for m in pms_slice], dtype=float)[:, None]
    M_tot_rate = M_gross / np.maximum(1.0, M_wd)
    M_hyb_rate = M_hyb_g / np.maximum(1.0, M_wd)
    M_hyb_tb_rate = M_hyb_tb / np.maximum(1.0, M_wd)
    M_b2b_rate = M_b2b_g / np.maximum(1.0, M_wd)
    M_b2b_t_rate = M_b2b_t / np.maximum(1.0, M_wd)

    M_fac_pct = mat_of("fac_eff_stock_pct", 0.0)
    M_fac_end = mat_of("fac_end_stock", 0.0)
    M_br_pct = mat_of("branch_in_stock_pct", 0.0)
    M_br_end = mat_of("branch_end_stock", 0.0)
    M_hyb_stk = mat_of("hyb_stockout_flag", 0.0)
    M_b2b_stk = mat_of("b2b_stockout_flag", 0.0)
    M_reb = mat_of("rebound_flag", 0.0)
    M_ret_dist = mat_of("return_distorted_flag", 0.0)
    M_prod = mat_of("prod_qty", 0.0)
    M_ord = mat_of("rk_ord_init", 0.0)
    M_ord_exc = mat_of("order_excess", 0.0)
    M_ord_rat = mat_of("order_backlog_ratio", 0.0)
    M_hyb_br = mat_of("hyb_branches", 0.0)
    M_hyb_cu = mat_of("hyb_customers", 0.0)
    M_b2b_cu = mat_of("b2b_customers", 0.0)
    M_ret_rate = mat_of("return_rate", 0.0)
    M_pchg = mat_of("price_chg_pct", 0.0)
    M_disc = mat_of("discount_rate", 0.0)
    M_promo = mat_of("promo_share", 0.0)
    M_usd = mat_of("usd_chg_pct", 0.0)
    M_active = ~hist.pivot(index="mi", columns="code", values="total_gross").reindex(index=range(n_t), columns=codes).isna().to_numpy()

    M_since_b2b = np.zeros((n_t, n_s), dtype=float)
    last_ord = np.full(n_s, -999, dtype=int)
    for ti in range(n_t):
        last_ord = np.where(M_b2b_g[ti] > 0.5, ti, last_ord)
        M_since_b2b[ti] = np.clip(np.where(last_ord >= 0, (ti - last_ord).astype(float), 24.0), 0.0, 24.0)

    meta_last = hist.sort_values("mi").groupby("code").last()
    sku_cat = [str(meta_last.at[c, "category"] if c in meta_last.index else "") for c in codes]
    sku_brand = [str(meta_last.at[c, "brand"] if c in meta_last.index else "") for c in codes]
    sku_cat_id = np.array([cat_codes.get(c, 0) for c in sku_cat], dtype=int)
    sku_brand_id = np.array([brand_codes.get(b, 0) for b in sku_brand], dtype=int)

    def roll_mean(M: np.ndarray, t: int, w: int) -> np.ndarray:
        return M[max(0, t - w + 1):t + 1].mean(axis=0)

    def roll_sum(M: np.ndarray, t: int, w: int) -> np.ndarray:
        return M[max(0, t - w + 1):t + 1].sum(axis=0)

    def roll_med(M: np.ndarray, t: int, w: int) -> np.ndarray:
        return np.median(M[max(0, t - w + 1):t + 1], axis=0)

    def roll_std(M: np.ndarray, t: int, w: int) -> np.ndarray:
        return np.std(M[max(0, t - w + 1):t + 1], axis=0)

    def roll_max(M: np.ndarray, t: int, w: int) -> np.ndarray:
        return np.max(M[max(0, t - w + 1):t + 1], axis=0)

    def lag_at(M: np.ndarray, t: int, k: int) -> np.ndarray:
        return M[t - k] if t >= k else np.zeros(n_s, dtype=float)

    def make_origin_features(t: int, h: int, target_pm: str) -> pd.DataFrame:
        t_jm = int(target_pm[5:])
        t_wd = float(_work_days_for_pm(target_pm))
        act_t = M_active[t]

        tr_m3, tr_m6, tr_m12 = roll_mean(M_tot_rate, t, 3), roll_mean(M_tot_rate, t, 6), roll_mean(M_tot_rate, t, 12)
        t_m3, t_m6, t_m12 = roll_mean(M_gross, t, 3), roll_mean(M_gross, t, 6), roll_mean(M_gross, t, 12)
        denom_t6 = np.maximum(1.0, t_m6)

        hr_m3, hr_m6, hr_m12 = roll_mean(M_hyb_rate, t, 3), roll_mean(M_hyb_rate, t, 6), roll_mean(M_hyb_rate, t, 12)
        h_m3, h_m12 = roll_mean(M_hyb_g, t, 3), roll_mean(M_hyb_g, t, 12)

        br_m3, br_m6, br_m12 = roll_mean(M_b2b_rate, t, 3), roll_mean(M_b2b_rate, t, 6), roll_mean(M_b2b_rate, t, 12)
        b_m3, b_m12 = roll_mean(M_b2b_g, t, 3), roll_mean(M_b2b_g, t, 12)

        target_mi_virtual = t + h
        lag_1y = target_mi_virtual - 12
        lag_2y = target_mi_virtual - 24
        same_1y_rate = M_tot_rate[lag_1y] if 0 <= lag_1y <= t else tr_m6
        same_2y_rate = M_tot_rate[lag_2y] if 0 <= lag_2y <= t else same_1y_rate
        hyb_1y = M_hyb_rate[lag_1y] if 0 <= lag_1y <= t else hr_m6
        hyb_2y = M_hyb_rate[lag_2y] if 0 <= lag_2y <= t else hyb_1y
        b2b_1y = M_b2b_rate[lag_1y] if 0 <= lag_1y <= t else br_m6
        b2b_2y = M_b2b_rate[lag_2y] if 0 <= lag_2y <= t else b2b_1y

        df_cb = pd.DataFrame({
            "t3": t_m3, "t12": t_m12,
            "h3": h_m3, "h12": h_m12,
            "b3": b_m3, "b12": b_m12,
            "cat": sku_cat, "brand": sku_brand,
        })
        c_grp = df_cb.groupby("cat")
        b_grp = df_cb.groupby("brand")
        c3, c12 = c_grp["t3"].transform("sum").to_numpy(), c_grp["t12"].transform("sum").to_numpy()
        ch3, ch12 = c_grp["h3"].transform("sum").to_numpy(), c_grp["h12"].transform("sum").to_numpy()
        cb3, cb12 = c_grp["b3"].transform("sum").to_numpy(), c_grp["b12"].transform("sum").to_numpy()
        br3, br12 = b_grp["t3"].transform("sum").to_numpy(), b_grp["t12"].transform("sum").to_numpy()
        bh3 = b_grp["h3"].transform("sum").to_numpy()
        bb3 = b_grp["b3"].transform("sum").to_numpy()

        comp_s_val = float(comp_seas.get(t_jm, 1.0))
        cat_s_tot = np.array([cat_seas_tot.get(c, comp_seas).get(t_jm, comp_s_val) for c in sku_cat], dtype=float)
        cat_s_hyb = np.array([cat_seas_hyb.get(c, hyb_comp_seas).get(t_jm, 1.0) for c in sku_cat], dtype=float)
        cat_s_b2b = np.array([cat_seas_b2b.get(c, b2b_comp_seas).get(t_jm, 1.0) for c in sku_cat], dtype=float)

        # Baseline MEAN4 deseasonalized causal anchor
        s4_factors = np.array([comp_seas.get(int(pms_slice[max(0, t - k)][5:]), 1.0) for k in range(4)], dtype=float)
        s4_slice = M_net[max(0, t - 3):t + 1]
        if len(s4_slice) < 4:
            mean4_deseas = np.mean(s4_slice, axis=0) / max(0.2, comp_seas.get(int(pms_slice[t][5:]), 1.0))
        else:
            mean4_deseas = np.mean(s4_slice / s4_factors[::-1, None], axis=0)
        baseline_mean4 = np.clip(mean4_deseas * comp_s_val, 0.0, None)

        dist_due = np.array([due_h_map.get((c, t, h), 0.0) for c in codes], dtype=float)
        dist_od = np.array([overdue_map.get((c, t), 0.0) for c in codes], dtype=float)

        df = pd.DataFrame({
            "origin_mi": t,
            "origin_pm": pms_slice[t],
            "target_pm": target_pm,
            "code": codes,
            "active_at_t": act_t,
            "trail12_gross": roll_sum(M_gross, t, 12),
            "baseline_mean4": baseline_mean4,
            "horizon_h": float(h),
            "target_jm": float(t_jm),
            "target_work_days": t_wd,
            "is_farvardin": 1.0 if t_jm == 1 else 0.0,
            "is_esfand": 1.0 if t_jm == 12 else 0.0,
            # Total clean rate features
            "tot_rate_lag0": lag_at(M_tot_rate, t, 0),
            "tot_rate_lag1": lag_at(M_tot_rate, t, 1),
            "tot_rate_lag2": lag_at(M_tot_rate, t, 2),
            "tot_rate_lag3": lag_at(M_tot_rate, t, 3),
            "tot_rate_lag6": lag_at(M_tot_rate, t, 6),
            "tot_rate_lag12": lag_at(M_tot_rate, t, 12),
            "tot_rate_mean3": tr_m3,
            "tot_rate_mean6": tr_m6,
            "tot_rate_mean12": tr_m12,
            "tot_rate_med6": roll_med(M_tot_rate, t, 6),
            "tot_rate_std6": roll_std(M_tot_rate, t, 6),
            "tot_rate_max12": roll_max(M_tot_rate, t, 12),
            "trend_3v6": np.clip(t_m3 / denom_t6, 0.0, 4.0),
            "same_jm_1y_rate": same_1y_rate,
            "same_jm_2y_rate": same_2y_rate,
            "zero_6m": (M_gross[max(0, t - 5):t + 1] <= 0.5).sum(axis=0).astype(float),
            # Hybrid channel features
            "hyb_rate_lag0": lag_at(M_hyb_rate, t, 0),
            "hyb_rate_lag1": lag_at(M_hyb_rate, t, 1),
            "hyb_rate_lag2": lag_at(M_hyb_rate, t, 2),
            "hyb_rate_lag3": lag_at(M_hyb_rate, t, 3),
            "hyb_rate_lag6": lag_at(M_hyb_rate, t, 6),
            "hyb_rate_lag12": lag_at(M_hyb_rate, t, 12),
            "hyb_rate_mean3": hr_m3,
            "hyb_rate_mean6": hr_m6,
            "hyb_rate_mean12": hr_m12,
            "hyb_rate_med6": roll_med(M_hyb_rate, t, 6),
            "hyb_rate_std6": roll_std(M_hyb_rate, t, 6),
            "hyb_rate_max12": roll_max(M_hyb_rate, t, 12),
            "hyb_trend_3v6": np.clip(hr_m3 / np.maximum(0.1, hr_m6), 0.0, 4.0),
            "hyb_same_jm_1y": hyb_1y,
            "hyb_same_jm_2y": hyb_2y,
            "hyb_zero_6m": (M_hyb_g[max(0, t - 5):t + 1] <= 0.5).sum(axis=0).astype(float),
            "hyb_mean12_u": h_m12,
            # B2B channel features + Distributor Reorder Cycle
            "b2b_rate_lag0": lag_at(M_b2b_rate, t, 0),
            "b2b_rate_lag1": lag_at(M_b2b_rate, t, 1),
            "b2b_rate_lag2": lag_at(M_b2b_rate, t, 2),
            "b2b_rate_lag3": lag_at(M_b2b_rate, t, 3),
            "b2b_rate_lag6": lag_at(M_b2b_rate, t, 6),
            "b2b_rate_lag12": lag_at(M_b2b_rate, t, 12),
            "b2b_rate_mean3": br_m3,
            "b2b_rate_mean6": br_m6,
            "b2b_rate_mean12": br_m12,
            "b2b_rate_med6": roll_med(M_b2b_rate, t, 6),
            "b2b_rate_std6": roll_std(M_b2b_rate, t, 6),
            "b2b_rate_max12": roll_max(M_b2b_rate, t, 12),
            "b2b_same_jm_1y": b2b_1y,
            "b2b_same_jm_2y": b2b_2y,
            "b2b_zero_6m": (M_b2b_g[max(0, t - 5):t + 1] <= 0.5).sum(axis=0).astype(float),
            "b2b_months_since_order": M_since_b2b[t],
            "b2b_mean12_u": b_m12,
            "b2b_dist_due_h": dist_due,
            "b2b_dist_due_h_rate": dist_due / t_wd,
            "b2b_overdue_qty": dist_od,
            "b2b_overdue_rate": dist_od / t_wd,
            # Supply / stockout / order-backlog / macro / hierarchy
            "fac_eff_stock_pct": M_fac_pct[t],
            "fac_cover_m": np.clip(M_fac_end[t] / denom_t6, 0.0, 24.0),
            "branch_in_stock_pct": M_br_pct[t],
            "branch_cover_m": np.clip(M_br_end[t] / denom_t6, 0.0, 24.0),
            "hyb_stockout_flag": M_hyb_stk[t],
            "b2b_stockout_flag": M_b2b_stk[t],
            "b2b_stk_cnt_3m": roll_sum(M_b2b_stk, t, 3),
            "rebound_flag": M_reb[t],
            "hyb_branches": M_hyb_br[t],
            "hyb_customers": M_hyb_cu[t],
            "b2b_customers": M_b2b_cu[t],
            "prod_ratio_6m": np.clip(M_prod[t] / denom_t6, 0.0, 10.0),
            "rk_ord_init": M_ord[t],
            "ord_ratio_6m": np.clip(M_ord[t] / denom_t6, 0.0, 10.0),
            "order_excess": M_ord_exc[t],
            "order_backlog_ratio": M_ord_rat[t],
            "hyb_share": np.clip(M_hyb_g[t] / np.maximum(1.0, M_gross[t]), 0.0, 1.0),
            "return_rate": M_ret_rate[t],
            "price_chg_pct": M_pchg[t],
            "discount_rate": M_disc[t],
            "promo_share": M_promo[t],
            "usd_chg_pct": M_usd[t],
            "cat_mean3": c3,
            "cat_mean12": c12,
            "cat_seas_target": cat_s_tot,
            "brand_mean3": br3,
            "brand_mean12": br12,
            "cat_hyb_mean3": ch3,
            "cat_hyb_mean12": ch12,
            "cat_seas_hyb": cat_s_hyb,
            "brand_hyb_mean3": bh3,
            "cat_b2b_mean3": cb3,
            "cat_b2b_mean12": cb12,
            "cat_seas_b2b": cat_s_b2b,
            "brand_b2b_mean3": bb3,
            "brand_id": sku_brand_id,
            "cat_id": sku_cat_id,
        })
        return df

    train_chunks = []
    min_t = 6
    for t in range(min_t, orig_mi):
        for h in HORIZONS:
            tgt = t + h
            if tgt > orig_mi:
                continue
            f_df = make_origin_features(t, h, pms_slice[tgt])
            f_df["y_tot_rate"] = np.clip(M_tot_rate[tgt], 0.0, None)
            f_df["y_hyb_gross_rate"] = np.clip(M_hyb_rate[tgt], 0.0, None)
            f_df["y_hyb_tb_rate"] = np.clip(M_hyb_tb_rate[tgt], 0.0, None)
            f_df["y_b2b_gross_rate"] = np.clip(M_b2b_rate[tgt], 0.0, None)
            f_df["y_b2b_t_rate"] = np.clip(M_b2b_t_rate[tgt], 0.0, None)
            f_df["tgt_hyb_stk"] = M_hyb_stk[tgt]
            f_df["tgt_b2b_stk"] = M_b2b_stk[tgt]
            f_df["tgt_ret_dist"] = M_ret_dist[tgt]
            mask = f_df["active_at_t"] & (f_df["trail12_gross"] >= 20.0)
            train_chunks.append(f_df.loc[mask].copy())

    pred_chunks = []
    for h in HORIZONS:
        f_df = make_origin_features(orig_mi, h, _add_pm(origin_pm, h))
        mask = f_df["active_at_t"] & (f_df["trail12_gross"] >= 20.0)
        pred_chunks.append(f_df.loc[mask].copy())

    train_df = pd.concat(train_chunks, ignore_index=True) if train_chunks else pd.DataFrame()
    pred_df = pd.concat(pred_chunks, ignore_index=True) if pred_chunks else pd.DataFrame()
    return train_df, pred_df


def _fit_and_predict_origin(train_df: pd.DataFrame, pred_df: pd.DataFrame, collect_b2b_imp: bool = False):
    out = pred_df[["origin_pm", "target_pm", "horizon_h", "code", "target_work_days", "baseline_mean4"]].copy()
    p_hyb_imp = np.zeros(len(pred_df), dtype=float)
    p_b2b_imp = np.zeros(len(pred_df), dtype=float)
    p_hyb_cln = np.zeros(len(pred_df), dtype=float)
    p_b2b_cln = np.zeros(len(pred_df), dtype=float)
    p_hyb_wl1 = np.zeros(len(pred_df), dtype=float)
    p_b2b_wl1 = np.zeros(len(pred_df), dtype=float)
    p_p85 = np.zeros(len(pred_df), dtype=float)
    b2b_imp_pairs = []

    base_params = dict(
        n_estimators=220,
        learning_rate=0.045,
        num_leaves=31,
        min_child_samples=40,
        subsample=0.85,
        colsample_bytree=0.85,
        random_state=42,
        n_jobs=-1,
        verbose=-1,
    )

    for h in HORIZONS:
        tr = train_df.loc[train_df["horizon_h"] == h]
        pr_mask = (pred_df["horizon_h"] == h).to_numpy()
        pr = pred_df.loc[pr_mask]
        if tr.empty or pr.empty:
            continue

        wd = pr["target_work_days"].to_numpy(dtype=float)
        hyb_w = np.where((tr["tgt_hyb_stk"] > 0.5) | (tr["tgt_ret_dist"] > 0.5), 0.50, 1.0)
        b2b_w = np.where((tr["tgt_b2b_stk"] > 0.5) | (tr["tgt_ret_dist"] > 0.5), 0.50, 1.0)
        tot_w = np.where((tr["tgt_b2b_stk"] > 0.5) | (tr["tgt_ret_dist"] > 0.5), 0.55, 1.0)

        # 1) Branch-imputed Hybrid Tweedie + B2B-imputed Tweedie
        m_hi = lgb.LGBMRegressor(objective="tweedie", tweedie_variance_power=1.35, **base_params)
        m_hi.fit(tr[HYB_FEATURES], tr["y_hyb_tb_rate"], sample_weight=hyb_w, categorical_feature=["brand_id", "cat_id"])
        p_hyb_imp[pr_mask] = np.clip(m_hi.predict(pr[HYB_FEATURES]) * wd, 0.0, None)

        m_bi = lgb.LGBMRegressor(objective="tweedie", tweedie_variance_power=1.35, **base_params)
        m_bi.fit(tr[B2B_FEATURES], tr["y_b2b_t_rate"], sample_weight=b2b_w, categorical_feature=["brand_id", "cat_id"])
        p_b2b_imp[pr_mask] = np.clip(m_bi.predict(pr[B2B_FEATURES]) * wd, 0.0, None)

        # 2) Clean-weighted ZERO-imputation Tweedie
        m_hc = lgb.LGBMRegressor(objective="tweedie", tweedie_variance_power=1.35, **base_params)
        m_hc.fit(tr[HYB_FEATURES], tr["y_hyb_gross_rate"], sample_weight=hyb_w, categorical_feature=["brand_id", "cat_id"])
        p_hyb_cln[pr_mask] = np.clip(m_hc.predict(pr[HYB_FEATURES]) * wd, 0.0, None)

        m_bc = lgb.LGBMRegressor(objective="tweedie", tweedie_variance_power=1.35, **base_params)
        m_bc.fit(tr[B2B_FEATURES], tr["y_b2b_gross_rate"], sample_weight=b2b_w, categorical_feature=["brand_id", "cat_id"])
        p_b2b_cln[pr_mask] = np.clip(m_bc.predict(pr[B2B_FEATURES]) * wd, 0.0, None)

        if collect_b2b_imp and h == 1:
            b2b_imp_pairs = sorted(zip(B2B_FEATURES, m_bc.feature_importances_), key=lambda kv: -kv[1])

        # 3) Clean-weighted Volume-Weighted L1
        vw_h = hyb_w * np.sqrt(np.clip(tr["hyb_mean12_u"].to_numpy(dtype=float), 1.0, 50000.0))
        m_hw = lgb.LGBMRegressor(objective="regression_l1", **base_params)
        m_hw.fit(tr[HYB_FEATURES], tr["y_hyb_gross_rate"], sample_weight=vw_h, categorical_feature=["brand_id", "cat_id"])
        p_hyb_wl1[pr_mask] = np.clip(m_hw.predict(pr[HYB_FEATURES]) * wd, 0.0, None)

        vw_b = b2b_w * np.sqrt(np.clip(tr["b2b_mean12_u"].to_numpy(dtype=float), 1.0, 50000.0))
        m_bw = lgb.LGBMRegressor(objective="regression_l1", **base_params)
        m_bw.fit(tr[B2B_FEATURES], tr["y_b2b_gross_rate"], sample_weight=vw_b, categorical_feature=["brand_id", "cat_id"])
        p_b2b_wl1[pr_mask] = np.clip(m_bw.predict(pr[B2B_FEATURES]) * wd, 0.0, None)

        # 4) Direct-unit Quantile P85 on clean-weighted total gross rate
        m_p85 = lgb.LGBMRegressor(objective="quantile", alpha=0.85, **base_params)
        m_p85.fit(tr[TOT_FEATURES], tr["y_tot_rate"], sample_weight=tot_w, categorical_feature=["brand_id", "cat_id"])
        p_p85[pr_mask] = np.clip(m_p85.predict(pr[TOT_FEATURES]) * wd, 0.0, None)

    out["pred_branch_imputed"] = p_hyb_imp + p_b2b_imp
    out["pred_clean_tweedie"] = p_hyb_cln + p_b2b_cln
    out["hyb_clean_tw"] = p_hyb_cln
    out["b2b_clean_tw"] = p_b2b_cln
    out["hyb_clean_wl1"] = p_hyb_wl1
    out["b2b_clean_wl1"] = p_b2b_wl1
    out["hyb_ens"] = 0.50 * p_hyb_cln + 0.50 * p_hyb_wl1
    out["b2b_ens"] = 0.50 * p_b2b_cln + 0.50 * p_b2b_wl1
    out["pred_clean_ens"] = out["hyb_ens"] + out["b2b_ens"]
    out["pred_hyb_imp"] = p_hyb_imp
    out["pred_b2b_imp"] = p_b2b_imp
    out["pred_p85"] = np.maximum(out["pred_clean_tweedie"].to_numpy(dtype=float), p_p85)
    return out, b2b_imp_pairs


def _score_table(df: pd.DataFrame, models: dict[str, str], actual_col: str = "y_gross") -> list[dict]:
    rows = []
    for label, col in models.items():
        res = {"model": label}
        for h in HORIZONS:
            sub = df.loc[df["horizon_h"] == h]
            act = sub[actual_col].to_numpy(dtype=float)
            pred = sub[col].to_numpy(dtype=float)
            res[f"wape_m{h}"] = round(100.0 * float(np.abs(pred - act).sum()) / max(1.0, float(act.sum())), 2)
        act_all = df[actual_col].to_numpy(dtype=float)
        pred_all = df[col].to_numpy(dtype=float)
        res["wape_monthly_avg"] = round(100.0 * float(np.abs(pred_all - act_all).sum()) / max(1.0, float(act_all.sum())), 2)
        res["bias_pct"] = round(100.0 * float(pred_all.sum() - act_all.sum()) / max(1.0, float(act_all.sum())), 2)
        g4 = df.groupby(["origin_pm", "code"], as_index=False)[[actual_col, col]].sum()
        res["wape_4m_sum"] = round(100.0 * float(np.abs(g4[col] - g4[actual_col]).sum()) / max(1.0, float(g4[actual_col].sum())), 2)
        clean = df.loc[(df["tgt_stockout"] < 0.5) & (df["tgt_ret_dist"] < 0.5)]
        act_c = clean[actual_col].to_numpy(dtype=float)
        pred_c = clean[col].to_numpy(dtype=float)
        res["wape_unconstrained"] = round(100.0 * float(np.abs(pred_c - act_c).sum()) / max(1.0, float(act_c.sum())), 2)
        rows.append(res)
    return rows


def main():
    print("Phase 2C: Loading panel + precomputing causal B2B distributor reorder cycles...", flush=True)
    panel = pd.read_csv(PANEL_PATH, dtype={"code": str})
    all_pms = sorted(panel["pm"].unique())
    pm_to_idx = {m: i for i, m in enumerate(all_pms)}
    panel["mi"] = panel["pm"].map(pm_to_idx)
    panel["jy"] = panel["pm"].str[:4].astype(int)
    panel["jm"] = panel["pm"].str[5:].astype(int)
    panel = _add_channel_flags_and_targets(panel)

    active_set = set(panel["code"].unique())
    dist_df = _load_b2b_dist_monthly(all_pms, active_set)
    overdue_map, due_h_map = _compute_dist_cycle_lookup(dist_df, len(all_pms) - 1)
    print(f"  Distributor monthly rows: {len(dist_df):,} | Due-cycle signals: {len(due_h_map):,}", flush=True)

    cats = sorted({str(c) for c in panel["category"].dropna().unique()})
    brands = sorted({str(b) for b in panel["brand"].dropna().unique()})
    cat_codes = {c: i for i, c in enumerate(cats)}
    brand_codes = {b: i for i, b in enumerate(brands)}

    actual_lookup = panel.set_index(["code", "pm"])[
        ["total_gross", "hyb_gross", "b2b_gross", "stockout_flag", "hyb_stockout_flag", "return_distorted_flag"]
    ].copy()

    bt_frames = []
    for orig in ORIGINS:
        print(f"  Backtesting origin {orig}...", flush=True)
        tr_df, pr_df = _build_training_samples(panel, orig, cat_codes, brand_codes, overdue_map, due_h_map)
        pred, _ = _fit_and_predict_origin(tr_df, pr_df)
        bt_frames.append(pred)

    bt = pd.concat(bt_frames, ignore_index=True)
    bt = bt.join(actual_lookup, on=["code", "target_pm"], how="inner").rename(columns={
        "total_gross": "y_gross",
        "hyb_gross": "y_hyb",
        "b2b_gross": "y_b2b",
        "stockout_flag": "tgt_stockout",
        "hyb_stockout_flag": "tgt_hyb_stk",
        "return_distorted_flag": "tgt_ret_dist",
    })
    for c in ("tgt_stockout", "tgt_hyb_stk", "tgt_ret_dist"):
        bt[c] = bt[c].astype(float)

    tot_models = {
        "Baseline_MEAN4_Seas": "baseline_mean4",
        "V2C_Split_BranchImputed": "pred_branch_imputed",
        "V2C_Split_CleanTweedie": "pred_clean_tweedie",
        "V2C_Split_CleanEnsemble": "pred_clean_ens",
    }
    score_tot = _score_table(bt, tot_models, actual_col="y_gross")
    score_hyb = _score_table(bt, {
        "Hyb_BranchImputed": "pred_hyb_imp",
        "Hyb_CleanTweedie": "hyb_clean_tw",
        "Hyb_CleanWeightedL1": "hyb_clean_wl1",
        "Hyb_CleanEnsemble": "hyb_ens",
    }, actual_col="y_hyb")
    score_b2b = _score_table(bt, {
        "B2B_Imputed_Dist": "pred_b2b_imp",
        "B2B_CleanTweedie_Dist": "b2b_clean_tw",
        "B2B_CleanWL1_Dist": "b2b_clean_wl1",
        "B2B_CleanEnsemble": "b2b_ens",
    }, actual_col="y_b2b")

    p85_cov_all = round(100.0 * float((bt["y_gross"] <= bt["pred_p85"]).mean()), 2)
    clean_bt = bt.loc[(bt["tgt_stockout"] < 0.5) & (bt["tgt_ret_dist"] < 0.5)]
    p85_cov_clean = round(100.0 * float((clean_bt["y_gross"] <= clean_bt["pred_p85"]).mean()), 2)
    avg_safety_pct = round(100.0 * float((bt["pred_p85"] - bt["pred_clean_tweedie"]).clip(lower=0).sum()) / max(1.0, float(bt["pred_clean_tweedie"].sum())), 2)

    print("\n=== PHASE 2C SCOREBOARD (Combined Gross Demand, 12 Origins 1404/05..1405/04) ===")
    print(f"{'Model':25s} | {'m+1':>6s} | {'m+2':>6s} | {'m+3':>6s} | {'m+4':>6s} | {'AvgMo':>6s} | {'4mSum':>6s} | {'Clean':>6s} | {'Bias':>7s}")
    print("-" * 95)
    for r in score_tot:
        print(
            f"{r['model']:25s} | {r['wape_m1']:5.2f}% | {r['wape_m2']:5.2f}% | {r['wape_m3']:5.2f}% | "
            f"{r['wape_m4']:5.2f}% | {r['wape_monthly_avg']:5.2f}% | {r['wape_4m_sum']:5.2f}% | "
            f"{r['wape_unconstrained']:5.2f}% | {r['bias_pct']:+6.2f}%"
        )

    print("\n=== PER-CHANNEL BREAKDOWN (Phase 2C) ===")
    for r in score_hyb + score_b2b:
        print(
            f"  {r['model']:23s}: AvgMo={r['wape_monthly_avg']:5.2f}% | Clean={r['wape_unconstrained']:5.2f}% | "
            f"4mSum={r['wape_4m_sum']:5.2f}% | Bias={r['bias_pct']:+6.2f}%"
        )
    print(f"\nDirect P85 Quantile Calibration: Coverage All={p85_cov_all:.2f}% | Clean={p85_cov_clean:.2f}% | Avg Implied Safety={avg_safety_pct:.1f}% of forecast")

    # Live forward forecast at LIVE_ORIGIN = 1405/08
    print(f"\nTraining live V2C models up to {LIVE_ORIGIN}...", flush=True)
    tr_live, pr_live = _build_training_samples(panel, LIVE_ORIGIN, cat_codes, brand_codes, overdue_map, due_h_map)
    live_pred, b2b_imp_pairs = _fit_and_predict_origin(tr_live, pr_live, collect_b2b_imp=True)

    print("\n=== Top 12 B2B Features (h=1, checking Distributor Cycle contribution) ===")
    for f, v in b2b_imp_pairs[:12]:
        print(f"  {f:25s}: {v}")

    meta = panel.sort_values("mi").groupby("code").last()[["name", "brand", "category"]]
    rows_out = []
    for code, g in live_pred.groupby("code"):
        g = g.sort_values("horizon_h")
        rec = {
            "code": code,
            "name": str(meta.at[code, "name"]) if code in meta.index else "",
            "brand": str(meta.at[code, "brand"]) if code in meta.index else "",
            "category": str(meta.at[code, "category"]) if code in meta.index else "",
        }
        sh = sb = st = s85 = sens = 0.0
        for row in g.itertuples(index=False):
            h = int(row.horizon_h)
            rec[f"hyb_m{h}"] = round(float(row.hyb_clean_tw), 1)
            rec[f"b2b_m{h}"] = round(float(row.b2b_clean_tw), 1)
            rec[f"tot_m{h}"] = round(float(row.pred_clean_tweedie), 1)
            rec[f"ens_m{h}"] = round(float(row.pred_clean_ens), 1)
            rec[f"p85_m{h}"] = round(float(row.pred_p85), 1)
            sh += float(row.hyb_clean_tw)
            sb += float(row.b2b_clean_tw)
            st += float(row.pred_clean_tweedie)
            sens += float(row.pred_clean_ens)
            s85 += float(row.pred_p85)
        rec["hyb_4m"] = round(sh, 1)
        rec["b2b_4m"] = round(sb, 1)
        rec["tot_4m"] = round(st, 1)
        rec["ens_4m"] = round(sens, 1)
        rec["p85_4m"] = round(s85, 1)
        rec["safety_4m"] = round(max(0.0, s85 - st), 1)
        rows_out.append(rec)
    live_df = pd.DataFrame(rows_out).sort_values("tot_4m", ascending=False)
    live_df.to_csv(DATA_DIR / "monthly_forecast_v2c.csv", index=False, encoding="utf-8-sig")

    scoreboard = {
        "generated_at": datetime.now(TEHRAN).isoformat(timespec="seconds"),
        "origins": ORIGINS,
        "live_origin": LIVE_ORIGIN,
        "score_combined": score_tot,
        "score_hybrid": score_hyb,
        "score_b2b": score_b2b,
        "p85_coverage_all_pct": p85_cov_all,
        "p85_coverage_clean_pct": p85_cov_clean,
        "avg_implied_safety_pct": avg_safety_pct,
        "top_b2b_features_h1": [{"feature": f, "importance": int(v)} for f, v in b2b_imp_pairs[:15]],
    }
    (DATA_DIR / "arena_scoreboard_v2c.json").write_text(json.dumps(scoreboard, ensure_ascii=False, indent=2), encoding="utf-8")

    # Spot-check 1100305001
    if PLAN_PATH.is_file():
        plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
        p_old = next((p for p in plan["products"] if str(p["code"]) == "1100305001"), None)
        p_new = live_df.loc[live_df["code"] == "1100305001"]
        if p_old and not p_new.empty:
            r = p_new.iloc[0]
            print("\n=== Spot-Check 1100305001 (1405/09 .. 1405/12): Current System vs V2C Clean Tweedie ===")
            ms = ["1405/09", "1405/10", "1405/11", "1405/12"]
            for i, m in enumerate(ms, start=1):
                cur_m = float(p_old.get(f"hybrid_{m}", 0) or 0) + float(p_old.get(f"b2b_{m}", 0) or 0)
                print(
                    f"  {m}: Current={cur_m:7,.0f} | V2C_Clean={r[f'tot_m{i}']:7,.0f} "
                    f"(Hyb={r[f'hyb_m{i}']:6,.0f} + B2B={r[f'b2b_m{i}']:5,.0f}) | V2C_Ens={r[f'ens_m{i}']:7,.0f} | P85={r[f'p85_m{i}']:7,.0f}"
                )
            print(
                f"  4m Sum: Current={float(p_old.get('demand_3m', 0)):7,.0f} (saf={float(p_old.get('safety', 0)):6,.0f}) | "
                f"V2C_Clean={r['tot_4m']:7,.0f} (Hyb={r['hyb_4m']:6,.0f} + B2B={r['b2b_4m']:5,.0f}) | "
                f"P85_4m={r['p85_4m']:7,.0f} (saf={r['safety_4m']:6,.0f})"
            )


if __name__ == "__main__":
    main()
