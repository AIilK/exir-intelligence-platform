"""Phase 2D (Isolated Lab): Exact-WAPE Scale-Invariant Multiplier Models + Category Top-Down Reconciliation.

Strictly causal 12-origin rolling backtest (Early 6: 1404/05..1404/10 for weight tuning,
Late 6: 1404/11..1405/04 strictly out-of-sample, plus All 12 combined) comparing:
  - Baseline_MEAN4_Seas
  - M1_ExactWAPE_MultL1   (predicts y_rate / base_rate weighted by base_rate * recency_w -> exact WAPE loss)
  - M2_Mult_Tweedie       (Tweedie p=1.25 on multiplier weighted by base_rate * recency_w)
  - M3_Direct_Tweedie     (Tweedie p=1.35 directly on y_rate weighted by recency_w)
  - M4_Mult_Huber         (Huber alpha=0.8 on multiplier weighted by base_rate * recency_w)
  - V2D_Ensemble          (Early-6 validated simplex blend per channel)
  - V2D_Reconciled        (0.75 * V2D_Ensemble + 0.25 * Category-level Tweedie reconciliation)
  - V2D_P85               (Scale-invariant quantile alpha=0.85 ceiling)
plus live forward forecasts for 1405/09 .. 1405/12. Never modifies production files.
"""
import json
import os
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

def _shift_pm(pm: str, delta: int) -> str:
    y, m = int(pm[:4]), int(pm[5:]) - 1
    yy, mm = divmod(y * 12 + m + delta, 12)
    return f"{yy:04d}/{mm + 1:02d}"


LIVE_ORIGIN = os.environ.get("EXIR_FORECAST_LAST_CLOSED_MONTH") or "1405/08"
EARLY_ORIGINS = [_shift_pm(LIVE_ORIGIN, -15 + i) for i in range(6)]
LATE_ORIGINS = [_shift_pm(LIVE_ORIGIN, -9 + i) for i in range(6)]
ORIGINS = EARLY_ORIGINS + LATE_ORIGINS
HORIZONS = (1, 2, 3, 4)

HYB_FEATURES = [
    "horizon_h", "target_jm", "target_work_days", "is_farvardin", "is_ordibehesht", "is_pre_nowruz", "is_summer", "is_esfand",
    "hyb_base_rate", "hyb_rate_lag0", "hyb_rate_lag1", "hyb_rate_lag2", "hyb_rate_lag3", "hyb_rate_lag6", "hyb_rate_lag12",
    "hyb_rate_mean3", "hyb_rate_mean6", "hyb_rate_mean12", "hyb_rate_med6", "hyb_rate_std6", "hyb_rate_max12",
    "hyb_lag0_vs_base", "hyb_lag1_vs_base", "hyb_same1y_vs_base", "hyb_same2y_vs_base", "hyb_std_vs_base",
    "hyb_trend_3v6", "hyb_same_jm_1y", "hyb_same_jm_2y", "hyb_zero_6m",
    "b2b_rate_mean3", "rk_ord_init", "order_excess", "ord_vs_hyb_base", "prod_vs_hyb_base",
    "fac_eff_stock_pct", "fac_cover_m", "branch_in_stock_pct", "branch_cover_m",
    "hyb_stockout_flag", "rebound_flag", "hyb_branches", "hyb_customers", "return_rate",
    "price_chg_pct", "discount_rate", "promo_share", "usd_chg_pct",
    "cat_hyb_mean3", "cat_hyb_mean12", "cat_seas_hyb", "brand_hyb_mean3", "brand_id", "cat_id",
]

B2B_FEATURES = [
    "horizon_h", "target_jm", "target_work_days", "is_farvardin", "is_ordibehesht", "is_pre_nowruz", "is_summer", "is_esfand",
    "b2b_base_rate", "b2b_rate_lag0", "b2b_rate_lag1", "b2b_rate_lag2", "b2b_rate_lag3", "b2b_rate_lag6", "b2b_rate_lag12",
    "b2b_rate_mean3", "b2b_rate_mean6", "b2b_rate_mean12", "b2b_rate_med6", "b2b_rate_std6", "b2b_rate_max12",
    "b2b_lag0_vs_base", "b2b_lag1_vs_base", "b2b_same1y_vs_base", "b2b_same2y_vs_base", "b2b_std_vs_base",
    "b2b_same_jm_1y", "b2b_same_jm_2y", "b2b_zero_6m", "b2b_months_since_order", "b2b_customers",
    "b2b_dist_due_h", "b2b_dist_due_h_rate", "b2b_dist_due_vs_base", "b2b_overdue_qty", "b2b_overdue_rate",
    "hyb_rate_mean3", "hyb_trend_3v6", "branch_cover_m",
    "rk_ord_init", "ord_ratio_6m", "order_excess", "order_backlog_ratio", "ord_vs_b2b_base", "prod_vs_b2b_base",
    "fac_eff_stock_pct", "fac_cover_m", "b2b_stockout_flag", "b2b_stk_cnt_3m", "rebound_flag", "prod_ratio_6m",
    "price_chg_pct", "usd_chg_pct",
    "cat_b2b_mean3", "cat_b2b_mean12", "cat_seas_b2b", "brand_b2b_mean3", "brand_id", "cat_id",
]

TOT_FEATURES = [
    "horizon_h", "target_jm", "target_work_days", "is_farvardin", "is_ordibehesht", "is_pre_nowruz", "is_summer", "is_esfand",
    "tot_base_rate", "tot_rate_lag0", "tot_rate_lag1", "tot_rate_lag2", "tot_rate_lag3", "tot_rate_lag6", "tot_rate_lag12",
    "tot_rate_mean3", "tot_rate_mean6", "tot_rate_mean12", "tot_rate_med6", "tot_rate_std6", "tot_rate_max12",
    "tot_lag0_vs_base", "tot_same1y_vs_base", "tot_std_vs_base", "trend_3v6",
    "same_jm_1y_rate", "same_jm_2y_rate", "zero_6m", "b2b_months_since_order",
    "b2b_dist_due_h", "b2b_overdue_qty",
    "fac_eff_stock_pct", "fac_cover_m", "branch_in_stock_pct", "branch_cover_m",
    "hyb_stockout_flag", "b2b_stockout_flag", "rebound_flag", "prod_ratio_6m",
    "ord_ratio_6m", "order_excess", "order_backlog_ratio",
    "hyb_share", "return_rate", "price_chg_pct", "discount_rate", "promo_share", "usd_chg_pct",
    "cat_mean3", "cat_mean12", "cat_seas_target", "brand_mean3", "brand_mean12", "brand_id", "cat_id",
]

CAT_FEATURES = [
    "horizon_h", "target_jm", "target_work_days", "is_farvardin", "is_ordibehesht", "is_pre_nowruz", "is_esfand",
    "cat_id", "cat_rate_lag0", "cat_rate_lag1", "cat_rate_mean3", "cat_rate_mean6", "cat_rate_mean12",
    "cat_same_jm_1y", "cat_seas_val", "cat_fac_pct", "cat_br_pct", "cat_price_chg", "usd_chg_pct",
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


def _add_channel_flags(panel: pd.DataFrame) -> pd.DataFrame:
    p = panel.sort_values(["code", "mi"]).copy()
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
    p["b2b_stockout_flag"] = p["stockout_flag"].astype(bool)
    return p.drop(columns=["_hyb_in"])


def _load_b2b_dist_monthly(all_pms: list[str], target_codes: set[str]) -> pd.DataFrame:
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
    overdue_map: dict[tuple[str, int], float] = {}
    due_h_map: dict[tuple[str, int, int], float] = {}
    pairs = []
    for (_, code), g in dist_df.groupby(["cust", "code"], sort=False):
        if len(g) < 2:
            continue
        pairs.append((str(code), g["mi"].to_numpy(dtype=int), g["qty"].to_numpy(dtype=float)))

    for t in range(6, max_mi + 1):
        od_acc: dict[str, float] = {}
        dh_acc: dict[tuple[str, int], float] = {}
        for code, mis, qtys in pairs:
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
            avg_gap = float(np.clip(np.median(np.diff(m_sub)), 1.0, 9.0))
            step = max(1, int(round(avg_gap)))
            med_q = float(np.median(q_sub[-3:]))
            if med_q <= 0:
                continue
            next_due = last_mi + step
            if next_due <= t:
                od_acc[code] = od_acc.get(code, 0.0) + med_q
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
):
    all_pms = sorted(panel["pm"].unique())
    pm_idx = {m: i for i, m in enumerate(all_pms)}
    orig_mi = pm_idx[origin_pm]

    hist = panel.loc[panel["mi"] <= orig_mi].copy()
    comp_seas = _causal_seasonality(hist, "total_gross")
    hyb_comp_seas = _causal_seasonality(hist, "hyb_gross")
    b2b_comp_seas = _causal_seasonality(hist, "b2b_gross")
    cat_seas_tot, cat_seas_hyb, cat_seas_b2b = {}, {}, {}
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
    M_b2b_g = mat_of("b2b_gross", 0.0)

    M_wd = np.array([_work_days_for_pm(m) for m in pms_slice], dtype=float)[:, None]
    M_tot_rate = M_gross / np.maximum(1.0, M_wd)
    M_hyb_rate = M_hyb_g / np.maximum(1.0, M_wd)
    M_b2b_rate = M_b2b_g / np.maximum(1.0, M_wd)

    M_fac_pct = mat_of("fac_eff_stock_pct", 0.0)
    M_fac_end = mat_of("fac_end_stock", 0.0)
    M_br_pct = mat_of("branch_in_stock_pct", 0.0)
    M_br_end = mat_of("branch_end_stock", 0.0)
    M_hyb_stk = mat_of("hyb_stockout_flag", 0.0)
    M_b2b_stk = mat_of("b2b_stockout_flag", 0.0)
    M_reb = mat_of("rebound_flag", 0.0)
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

    # Category-level aggregated matrices for top-down reconciliation
    cat_list = sorted(cat_codes.keys())
    n_c = len(cat_list)
    cat_mask_idx = [np.where(sku_cat_id == cid)[0] for cid in range(n_c)]
    C_hyb_rate = np.zeros((n_t, n_c), dtype=float)
    C_b2b_rate = np.zeros((n_t, n_c), dtype=float)
    C_fac_pct = np.zeros((n_t, n_c), dtype=float)
    C_br_pct = np.zeros((n_t, n_c), dtype=float)
    C_pchg = np.zeros((n_t, n_c), dtype=float)
    for cid, idxs in enumerate(cat_mask_idx):
        if len(idxs) == 0:
            continue
        C_hyb_rate[:, cid] = M_hyb_rate[:, idxs].sum(axis=1)
        C_b2b_rate[:, cid] = M_b2b_rate[:, idxs].sum(axis=1)
        C_fac_pct[:, cid] = M_fac_pct[:, idxs].mean(axis=1)
        C_br_pct[:, cid] = M_br_pct[:, idxs].mean(axis=1)
        C_pchg[:, cid] = M_pchg[:, idxs].mean(axis=1)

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
        return M[t - k] if t >= k else np.zeros(M.shape[1], dtype=float)

    def make_origin_features(t: int, h: int, target_pm: str) -> pd.DataFrame:
        t_jm = int(target_pm[5:])
        t_wd = float(_work_days_for_pm(target_pm))
        act_t = M_active[t]

        tr_m3, tr_m6, tr_m12 = roll_mean(M_tot_rate, t, 3), roll_mean(M_tot_rate, t, 6), roll_mean(M_tot_rate, t, 12)
        tot_base = np.maximum(0.25, 0.40 * tr_m3 + 0.35 * tr_m6 + 0.25 * tr_m12)
        t_m3, t_m6, t_m12 = roll_mean(M_gross, t, 3), roll_mean(M_gross, t, 6), roll_mean(M_gross, t, 12)
        denom_t6 = np.maximum(1.0, t_m6)

        hr_m3, hr_m6, hr_m12 = roll_mean(M_hyb_rate, t, 3), roll_mean(M_hyb_rate, t, 6), roll_mean(M_hyb_rate, t, 12)
        hyb_base = np.maximum(0.25, 0.45 * hr_m3 + 0.35 * hr_m6 + 0.20 * hr_m12)
        h_m3, h_m12 = roll_mean(M_hyb_g, t, 3), roll_mean(M_hyb_g, t, 12)

        br_m3, br_m6, br_m12 = roll_mean(M_b2b_rate, t, 3), roll_mean(M_b2b_rate, t, 6), roll_mean(M_b2b_rate, t, 12)
        b2b_base = np.maximum(0.25, 0.35 * br_m3 + 0.35 * br_m6 + 0.30 * br_m12)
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

        s4_factors = np.array([comp_seas.get(int(pms_slice[max(0, t - k)][5:]), 1.0) for k in range(4)], dtype=float)
        s4_slice = M_net[max(0, t - 3):t + 1]
        if len(s4_slice) < 4:
            mean4_deseas = np.mean(s4_slice, axis=0) / max(0.2, comp_seas.get(int(pms_slice[t][5:]), 1.0))
        else:
            mean4_deseas = np.mean(s4_slice / s4_factors[::-1, None], axis=0)
        baseline_mean4 = np.clip(mean4_deseas * comp_s_val, 0.0, None)

        dist_due = np.array([due_h_map.get((c, t, h), 0.0) for c in codes], dtype=float)
        dist_od = np.array([overdue_map.get((c, t), 0.0) for c in codes], dtype=float)

        hyb_l0, hyb_l1 = lag_at(M_hyb_rate, t, 0), lag_at(M_hyb_rate, t, 1)
        hyb_s6 = roll_std(M_hyb_rate, t, 6)
        b2b_l0, b2b_l1 = lag_at(M_b2b_rate, t, 0), lag_at(M_b2b_rate, t, 1)
        b2b_s6 = roll_std(M_b2b_rate, t, 6)
        tot_l0 = lag_at(M_tot_rate, t, 0)
        tot_s6 = roll_std(M_tot_rate, t, 6)

        ord_rate_t = M_ord[t] / t_wd
        prod_rate_t = M_prod[t] / t_wd

        return pd.DataFrame({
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
            "is_ordibehesht": 1.0 if t_jm == 2 else 0.0,
            "is_pre_nowruz": 1.0 if t_jm in (11, 12) else 0.0,
            "is_summer": 1.0 if t_jm in (4, 5, 6) else 0.0,
            "is_esfand": 1.0 if t_jm == 12 else 0.0,
            # Total features
            "tot_base_rate": tot_base,
            "tot_rate_lag0": tot_l0,
            "tot_rate_lag1": lag_at(M_tot_rate, t, 1),
            "tot_rate_lag2": lag_at(M_tot_rate, t, 2),
            "tot_rate_lag3": lag_at(M_tot_rate, t, 3),
            "tot_rate_lag6": lag_at(M_tot_rate, t, 6),
            "tot_rate_lag12": lag_at(M_tot_rate, t, 12),
            "tot_rate_mean3": tr_m3,
            "tot_rate_mean6": tr_m6,
            "tot_rate_mean12": tr_m12,
            "tot_rate_med6": roll_med(M_tot_rate, t, 6),
            "tot_rate_std6": tot_s6,
            "tot_rate_max12": roll_max(M_tot_rate, t, 12),
            "tot_lag0_vs_base": np.clip(tot_l0 / tot_base, 0.0, 5.0),
            "tot_same1y_vs_base": np.clip(same_1y_rate / tot_base, 0.0, 5.0),
            "tot_std_vs_base": np.clip(tot_s6 / tot_base, 0.0, 4.0),
            "trend_3v6": np.clip(t_m3 / denom_t6, 0.0, 4.0),
            "same_jm_1y_rate": same_1y_rate,
            "same_jm_2y_rate": same_2y_rate,
            "zero_6m": (M_gross[max(0, t - 5):t + 1] <= 0.5).sum(axis=0).astype(float),
            # Hybrid features
            "hyb_base_rate": hyb_base,
            "hyb_rate_lag0": hyb_l0,
            "hyb_rate_lag1": hyb_l1,
            "hyb_rate_lag2": lag_at(M_hyb_rate, t, 2),
            "hyb_rate_lag3": lag_at(M_hyb_rate, t, 3),
            "hyb_rate_lag6": lag_at(M_hyb_rate, t, 6),
            "hyb_rate_lag12": lag_at(M_hyb_rate, t, 12),
            "hyb_rate_mean3": hr_m3,
            "hyb_rate_mean6": hr_m6,
            "hyb_rate_mean12": hr_m12,
            "hyb_rate_med6": roll_med(M_hyb_rate, t, 6),
            "hyb_rate_std6": hyb_s6,
            "hyb_rate_max12": roll_max(M_hyb_rate, t, 12),
            "hyb_lag0_vs_base": np.clip(hyb_l0 / hyb_base, 0.0, 5.0),
            "hyb_lag1_vs_base": np.clip(hyb_l1 / hyb_base, 0.0, 5.0),
            "hyb_same1y_vs_base": np.clip(hyb_1y / hyb_base, 0.0, 5.0),
            "hyb_same2y_vs_base": np.clip(hyb_2y / hyb_base, 0.0, 5.0),
            "hyb_std_vs_base": np.clip(hyb_s6 / hyb_base, 0.0, 4.0),
            "ord_vs_hyb_base": np.clip(ord_rate_t / hyb_base, 0.0, 8.0),
            "prod_vs_hyb_base": np.clip(prod_rate_t / hyb_base, 0.0, 8.0),
            "hyb_trend_3v6": np.clip(hr_m3 / np.maximum(0.1, hr_m6), 0.0, 4.0),
            "hyb_same_jm_1y": hyb_1y,
            "hyb_same_jm_2y": hyb_2y,
            "hyb_zero_6m": (M_hyb_g[max(0, t - 5):t + 1] <= 0.5).sum(axis=0).astype(float),
            # B2B features
            "b2b_base_rate": b2b_base,
            "b2b_rate_lag0": b2b_l0,
            "b2b_rate_lag1": b2b_l1,
            "b2b_rate_lag2": lag_at(M_b2b_rate, t, 2),
            "b2b_rate_lag3": lag_at(M_b2b_rate, t, 3),
            "b2b_rate_lag6": lag_at(M_b2b_rate, t, 6),
            "b2b_rate_lag12": lag_at(M_b2b_rate, t, 12),
            "b2b_rate_mean3": br_m3,
            "b2b_rate_mean6": br_m6,
            "b2b_rate_mean12": br_m12,
            "b2b_rate_med6": roll_med(M_b2b_rate, t, 6),
            "b2b_rate_std6": b2b_s6,
            "b2b_rate_max12": roll_max(M_b2b_rate, t, 12),
            "b2b_lag0_vs_base": np.clip(b2b_l0 / b2b_base, 0.0, 5.0),
            "b2b_lag1_vs_base": np.clip(b2b_l1 / b2b_base, 0.0, 5.0),
            "b2b_same1y_vs_base": np.clip(b2b_1y / b2b_base, 0.0, 5.0),
            "b2b_same2y_vs_base": np.clip(b2b_2y / b2b_base, 0.0, 5.0),
            "b2b_std_vs_base": np.clip(b2b_s6 / b2b_base, 0.0, 4.0),
            "ord_vs_b2b_base": np.clip(ord_rate_t / b2b_base, 0.0, 8.0),
            "prod_vs_b2b_base": np.clip(prod_rate_t / b2b_base, 0.0, 8.0),
            "b2b_same_jm_1y": b2b_1y,
            "b2b_same_jm_2y": b2b_2y,
            "b2b_zero_6m": (M_b2b_g[max(0, t - 5):t + 1] <= 0.5).sum(axis=0).astype(float),
            "b2b_months_since_order": M_since_b2b[t],
            "b2b_dist_due_h": dist_due,
            "b2b_dist_due_h_rate": dist_due / t_wd,
            "b2b_dist_due_vs_base": np.clip((dist_due / t_wd) / b2b_base, 0.0, 5.0),
            "b2b_overdue_qty": dist_od,
            "b2b_overdue_rate": dist_od / t_wd,
            # Supply / macro / hierarchy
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

    def make_cat_features(t: int, h: int, target_pm: str) -> pd.DataFrame:
        t_jm = int(target_pm[5:])
        t_wd = float(_work_days_for_pm(target_pm))
        lag_1y = t + h - 12
        ch_1y = C_hyb_rate[lag_1y] if 0 <= lag_1y <= t else roll_mean(C_hyb_rate, t, 6)
        cb_1y = C_b2b_rate[lag_1y] if 0 <= lag_1y <= t else roll_mean(C_b2b_rate, t, 6)
        cs_h = np.array([cat_seas_hyb.get(c, hyb_comp_seas).get(t_jm, 1.0) for c in cat_list], dtype=float)
        cs_b = np.array([cat_seas_b2b.get(c, b2b_comp_seas).get(t_jm, 1.0) for c in cat_list], dtype=float)
        base = {
            "origin_mi": t, "horizon_h": float(h), "target_jm": float(t_jm), "target_work_days": t_wd,
            "is_farvardin": 1.0 if t_jm == 1 else 0.0,
            "is_ordibehesht": 1.0 if t_jm == 2 else 0.0,
            "is_pre_nowruz": 1.0 if t_jm in (11, 12) else 0.0,
            "is_esfand": 1.0 if t_jm == 12 else 0.0,
            "cat_id": np.arange(n_c, dtype=int),
            "cat_fac_pct": C_fac_pct[t], "cat_br_pct": C_br_pct[t],
            "cat_price_chg": C_pchg[t], "usd_chg_pct": float(M_usd[t, 0]) if n_s else 0.0,
        }
        hyb_cat = pd.DataFrame({
            **base,
            "cat_rate_lag0": C_hyb_rate[t],
            "cat_rate_lag1": lag_at(C_hyb_rate, t, 1),
            "cat_rate_mean3": roll_mean(C_hyb_rate, t, 3),
            "cat_rate_mean6": roll_mean(C_hyb_rate, t, 6),
            "cat_rate_mean12": roll_mean(C_hyb_rate, t, 12),
            "cat_same_jm_1y": ch_1y,
            "cat_seas_val": cs_h,
        })
        b2b_cat = pd.DataFrame({
            **base,
            "cat_rate_lag0": C_b2b_rate[t],
            "cat_rate_lag1": lag_at(C_b2b_rate, t, 1),
            "cat_rate_mean3": roll_mean(C_b2b_rate, t, 3),
            "cat_rate_mean6": roll_mean(C_b2b_rate, t, 6),
            "cat_rate_mean12": roll_mean(C_b2b_rate, t, 12),
            "cat_same_jm_1y": cb_1y,
            "cat_seas_val": cs_b,
        })
        return hyb_cat, b2b_cat

    train_chunks, cat_hyb_tr, cat_b2b_tr = [], [], []
    min_t = 6
    for t in range(min_t, orig_mi):
        recency_w = float(np.exp(-0.035 * (orig_mi - t)))
        for h in HORIZONS:
            tgt = t + h
            if tgt > orig_mi:
                continue
            f_df = make_origin_features(t, h, pms_slice[tgt])
            f_df["recency_w"] = recency_w
            f_df["y_tot_rate"] = np.clip(M_tot_rate[tgt], 0.0, None)
            f_df["y_hyb_rate"] = np.clip(M_hyb_rate[tgt], 0.0, None)
            f_df["y_b2b_rate"] = np.clip(M_b2b_rate[tgt], 0.0, None)
            mask = f_df["active_at_t"] & (f_df["trail12_gross"] >= 20.0)
            train_chunks.append(f_df.loc[mask].copy())

            ch_df, cb_df = make_cat_features(t, h, pms_slice[tgt])
            ch_df["recency_w"] = recency_w
            cb_df["recency_w"] = recency_w
            ch_df["y_cat_rate"] = np.clip(C_hyb_rate[tgt], 0.0, None)
            cb_df["y_cat_rate"] = np.clip(C_b2b_rate[tgt], 0.0, None)
            cat_hyb_tr.append(ch_df.loc[ch_df["cat_rate_mean12"] > 0.1].copy())
            cat_b2b_tr.append(cb_df.loc[cb_df["cat_rate_mean12"] > 0.1].copy())

    pred_chunks, cat_hyb_pr, cat_b2b_pr = [], [], []
    for h in HORIZONS:
        t_pm = _add_pm(origin_pm, h)
        f_df = make_origin_features(orig_mi, h, t_pm)
        mask = f_df["active_at_t"] & (f_df["trail12_gross"] >= 20.0)
        pred_chunks.append(f_df.loc[mask].copy())
        ch_df, cb_df = make_cat_features(orig_mi, h, t_pm)
        cat_hyb_pr.append(ch_df)
        cat_b2b_pr.append(cb_df)

    return (
        pd.concat(train_chunks, ignore_index=True),
        pd.concat(pred_chunks, ignore_index=True),
        pd.concat(cat_hyb_tr, ignore_index=True),
        pd.concat(cat_b2b_tr, ignore_index=True),
        pd.concat(cat_hyb_pr, ignore_index=True),
        pd.concat(cat_b2b_pr, ignore_index=True),
    )


def _fit_channel_models(tr: pd.DataFrame, pr: pd.DataFrame, feat_cols: list[str], y_col: str, base_col: str) -> dict[str, np.ndarray]:
    """Fit M1..M4 for a single channel across h=1..4."""
    base_params = dict(
        n_estimators=200,
        learning_rate=0.045,
        num_leaves=31,
        min_child_samples=40,
        subsample=0.85,
        colsample_bytree=0.85,
        random_state=42,
        n_jobs=-1,
        verbose=-1,
    )
    preds = {k: np.zeros(len(pr), dtype=float) for k in ("m1", "m2", "m3", "m4")}

    for h in HORIZONS:
        tr_h = tr.loc[tr["horizon_h"] == h]
        pr_mask = (pr["horizon_h"] == h).to_numpy()
        pr_h = pr.loc[pr_mask]
        if tr_h.empty or pr_h.empty:
            continue

        rw = tr_h["recency_w"].to_numpy(dtype=float)
        tr_base = np.maximum(0.25, tr_h[base_col].to_numpy(dtype=float))
        pr_base = np.maximum(0.25, pr_h[base_col].to_numpy(dtype=float))
        wd = pr_h["target_work_days"].to_numpy(dtype=float)
        y_rate = np.clip(tr_h[y_col].to_numpy(dtype=float), 0.0, None)
        y_mult = np.clip(y_rate / tr_base, 0.0, 5.0)
        mult_w = tr_base * rw

        X_tr, X_pr = tr_h[feat_cols], pr_h[feat_cols]

        # M1: Exact-WAPE Multiplier L1
        m1 = lgb.LGBMRegressor(objective="regression_l1", **base_params)
        m1.fit(X_tr, y_mult, sample_weight=mult_w, categorical_feature=["brand_id", "cat_id"])
        preds["m1"][pr_mask] = np.clip(m1.predict(X_pr), 0.0, 5.0) * pr_base * wd

        # M2: Multiplier Tweedie p=1.25
        m2 = lgb.LGBMRegressor(objective="tweedie", tweedie_variance_power=1.25, **base_params)
        m2.fit(X_tr, y_mult, sample_weight=mult_w, categorical_feature=["brand_id", "cat_id"])
        preds["m2"][pr_mask] = np.clip(m2.predict(X_pr), 0.0, 5.0) * pr_base * wd

        # M3: Direct Tweedie p=1.35 (unbiased recency weights)
        m3 = lgb.LGBMRegressor(objective="tweedie", tweedie_variance_power=1.35, **base_params)
        m3.fit(X_tr, y_rate, sample_weight=rw, categorical_feature=["brand_id", "cat_id"])
        preds["m3"][pr_mask] = np.clip(m3.predict(X_pr) * wd, 0.0, None)

        # M4: Multiplier Huber alpha=0.8
        m4 = lgb.LGBMRegressor(objective="huber", alpha=0.8, **base_params)
        m4.fit(X_tr, y_mult, sample_weight=mult_w, categorical_feature=["brand_id", "cat_id"])
        preds["m4"][pr_mask] = np.clip(m4.predict(X_pr), 0.0, 5.0) * pr_base * wd

    return preds


def _fit_category_and_p85(tr: pd.DataFrame, pr: pd.DataFrame, cat_hyb_tr: pd.DataFrame, cat_b2b_tr: pd.DataFrame,
                          cat_hyb_pr: pd.DataFrame, cat_b2b_pr: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, np.ndarray]:
    cat_params = dict(n_estimators=140, learning_rate=0.05, num_leaves=15, min_child_samples=10,
                      subsample=0.85, colsample_bytree=0.85, random_state=42, n_jobs=-1, verbose=-1)
    p_ch = np.zeros(len(cat_hyb_pr), dtype=float)
    p_cb = np.zeros(len(cat_b2b_pr), dtype=float)
    for h in HORIZONS:
        # Category Hybrid
        tr_ch = cat_hyb_tr.loc[cat_hyb_tr["horizon_h"] == h]
        mk_ch = (cat_hyb_pr["horizon_h"] == h).to_numpy()
        if not tr_ch.empty and mk_ch.any():
            mc = lgb.LGBMRegressor(objective="tweedie", tweedie_variance_power=1.25, **cat_params)
            mc.fit(tr_ch[CAT_FEATURES], tr_ch["y_cat_rate"], sample_weight=tr_ch["recency_w"], categorical_feature=["cat_id"])
            p_ch[mk_ch] = np.clip(mc.predict(cat_hyb_pr.loc[mk_ch, CAT_FEATURES]) * cat_hyb_pr.loc[mk_ch, "target_work_days"].to_numpy(), 0.0, None)
        # Category B2B
        tr_cb = cat_b2b_tr.loc[cat_b2b_tr["horizon_h"] == h]
        mk_cb = (cat_b2b_pr["horizon_h"] == h).to_numpy()
        if not tr_cb.empty and mk_cb.any():
            mb = lgb.LGBMRegressor(objective="tweedie", tweedie_variance_power=1.25, **cat_params)
            mb.fit(tr_cb[CAT_FEATURES], tr_cb["y_cat_rate"], sample_weight=tr_cb["recency_w"], categorical_feature=["cat_id"])
            p_cb[mk_cb] = np.clip(mb.predict(cat_b2b_pr.loc[mk_cb, CAT_FEATURES]) * cat_b2b_pr.loc[mk_cb, "target_work_days"].to_numpy(), 0.0, None)

    cat_hyb_out = cat_hyb_pr[["horizon_h", "cat_id"]].copy()
    cat_hyb_out["cat_pred"] = p_ch
    cat_b2b_out = cat_b2b_pr[["horizon_h", "cat_id"]].copy()
    cat_b2b_out["cat_pred"] = p_cb

    # Scale-invariant Quantile P85
    q_params = dict(n_estimators=200, learning_rate=0.045, num_leaves=31, min_child_samples=40,
                    subsample=0.85, colsample_bytree=0.85, random_state=42, n_jobs=-1, verbose=-1)
    p_p85 = np.zeros(len(pr), dtype=float)
    for h in HORIZONS:
        tr_h = tr.loc[tr["horizon_h"] == h]
        mk = (pr["horizon_h"] == h).to_numpy()
        pr_h = pr.loc[mk]
        if tr_h.empty or pr_h.empty:
            continue
        tb = np.maximum(0.25, tr_h["tot_base_rate"].to_numpy(dtype=float))
        pb = np.maximum(0.25, pr_h["tot_base_rate"].to_numpy(dtype=float))
        wd = pr_h["target_work_days"].to_numpy(dtype=float)
        y_m85 = np.clip(tr_h["y_tot_rate"].to_numpy(dtype=float) / tb, 0.0, 5.0)
        mq = lgb.LGBMRegressor(objective="quantile", alpha=0.85, **q_params)
        mq.fit(tr_h[TOT_FEATURES], y_m85, sample_weight=tr_h["recency_w"], categorical_feature=["brand_id", "cat_id"])
        p_p85[mk] = np.clip(mq.predict(pr_h[TOT_FEATURES]), 0.1, 5.0) * pb * wd

    return cat_hyb_out, cat_b2b_out, p_p85


def _reconcile_series(sku_preds: np.ndarray, cat_ids: np.ndarray, horizons: np.ndarray,
                      cat_df: pd.DataFrame, alpha: float = 0.25) -> np.ndarray:
    """Reconcile bottom-up SKU predictions gently toward Category-level Tweedie totals."""
    cat_map = {(int(r.horizon_h), int(r.cat_id)): float(r.cat_pred) for r in cat_df.itertuples(index=False)}
    df = pd.DataFrame({"p": sku_preds, "c": cat_ids, "h": horizons})
    sums = df.groupby(["h", "c"])["p"].transform("sum").to_numpy(dtype=float)
    cat_targets = np.array([cat_map.get((int(h), int(c)), s) for h, c, s in zip(horizons, cat_ids, sums)], dtype=float)
    # Only adjust when SKU sum > 0 and ratio is reasonable [0.4, 2.2]
    ratio = np.where(sums > 1.0, np.clip(cat_targets / np.maximum(1.0, sums), 0.4, 2.2), 1.0)
    blended_factor = (1.0 - alpha) + alpha * ratio
    return np.clip(sku_preds * blended_factor, 0.0, None)


def _fit_and_predict_origin(tr, pr, cat_hyb_tr, cat_b2b_tr, cat_hyb_pr, cat_b2b_pr) -> pd.DataFrame:
    out = pr[["origin_pm", "target_pm", "horizon_h", "code", "cat_id", "target_work_days", "baseline_mean4"]].copy()
    hyb_p = _fit_channel_models(tr, pr, HYB_FEATURES, "y_hyb_rate", "hyb_base_rate")
    b2b_p = _fit_channel_models(tr, pr, B2B_FEATURES, "y_b2b_rate", "b2b_base_rate")
    cat_h_df, cat_b_df, p_p85 = _fit_category_and_p85(tr, pr, cat_hyb_tr, cat_b2b_tr, cat_hyb_pr, cat_b2b_pr)

    for k in ("m1", "m2", "m3", "m4"):
        out[f"hyb_{k}"] = hyb_p[k]
        out[f"b2b_{k}"] = b2b_p[k]
        out[f"tot_{k}"] = hyb_p[k] + b2b_p[k]

    cat_ids = pr["cat_id"].to_numpy(dtype=int)
    hs = pr["horizon_h"].to_numpy(dtype=float)
    for k in ("m1", "m2", "m3", "m4"):
        out[f"hyb_{k}_rec"] = _reconcile_series(hyb_p[k], cat_ids, hs, cat_h_df, alpha=0.25)
        out[f"b2b_{k}_rec"] = _reconcile_series(b2b_p[k], cat_ids, hs, cat_b_df, alpha=0.25)

    out["cat_h_df_len"] = len(cat_h_df)
    out["pred_p85_raw"] = p_p85
    return out


def _tune_simplex_weights(early_df: pd.DataFrame, prefix: str, y_col: str) -> tuple[float, float, float, float]:
    """Grid-search optimal bias-safe non-negative weights (w1, w2, w3, w4) on Early 6 origins."""
    y = early_df[y_col].to_numpy(dtype=float)
    denom = max(1.0, float(y.sum()))
    p1 = early_df[f"{prefix}_m1"].to_numpy(dtype=float)
    p2 = early_df[f"{prefix}_m2"].to_numpy(dtype=float)
    p3 = early_df[f"{prefix}_m3"].to_numpy(dtype=float)
    p4 = early_df[f"{prefix}_m4"].to_numpy(dtype=float)

    best_safe_obj, best_safe_w = 1e18, None
    best_any_obj, best_any_w = 1e18, (0.25, 0.25, 0.25, 0.25)
    grid = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 1.0]
    for w1 in grid:
        for w2 in grid:
            if w1 + w2 > 1.001:
                continue
            for w3 in grid:
                w4 = round(1.0 - w1 - w2 - w3, 4)
                if w4 < -1e-6:
                    continue
                w4 = max(0.0, w4)
                p = w1 * p1 + w2 * p2 + w3 * p3 + w4 * p4
                wape = 100.0 * float(np.abs(p - y).sum()) / denom
                bias = 100.0 * float(p.sum() - y.sum()) / denom
                obj = wape + 0.65 * abs(bias)
                cand = (round(w1, 2), round(w2, 2), round(w3, 2), round(w4, 2))
                if abs(bias) <= 12.0 and obj < best_safe_obj:
                    best_safe_obj, best_safe_w = obj, cand
                if obj < best_any_obj:
                    best_any_obj, best_any_w = obj, cand
    return best_safe_w if best_safe_w is not None else best_any_w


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
    print("Phase 2D: Loading panel + B2B distributor cycles...", flush=True)
    panel = pd.read_csv(PANEL_PATH, dtype={"code": str})
    all_pms = sorted(panel["pm"].unique())
    pm_to_idx = {m: i for i, m in enumerate(all_pms)}
    panel["mi"] = panel["pm"].map(pm_to_idx)
    panel["jy"] = panel["pm"].str[:4].astype(int)
    panel["jm"] = panel["pm"].str[5:].astype(int)
    panel = _add_channel_flags(panel)

    active_set = set(panel["code"].unique())
    dist_df = _load_b2b_dist_monthly(all_pms, active_set)
    overdue_map, due_h_map = _compute_dist_cycle_lookup(dist_df, len(all_pms) - 1)

    cats = sorted({str(c) for c in panel["category"].dropna().unique()})
    brands = sorted({str(b) for b in panel["brand"].dropna().unique()})
    cat_codes = {c: i for i, c in enumerate(cats)}
    brand_codes = {b: i for i, b in enumerate(brands)}

    actual_lookup = panel.set_index(["code", "pm"])[
        ["total_gross", "hyb_gross", "b2b_gross", "stockout_flag", "return_distorted_flag"]
    ].copy()

    bt_frames = []
    for orig in ORIGINS:
        print(f"  Backtesting origin {orig}...", flush=True)
        args = _build_training_samples(panel, orig, cat_codes, brand_codes, overdue_map, due_h_map)
        pred = _fit_and_predict_origin(*args)
        bt_frames.append(pred)

    bt = pd.concat(bt_frames, ignore_index=True)
    bt = bt.join(actual_lookup, on=["code", "target_pm"], how="inner").rename(columns={
        "total_gross": "y_gross",
        "hyb_gross": "y_hyb",
        "b2b_gross": "y_b2b",
        "stockout_flag": "tgt_stockout",
        "return_distorted_flag": "tgt_ret_dist",
    })
    bt["tgt_stockout"] = bt["tgt_stockout"].astype(float)
    bt["tgt_ret_dist"] = bt["tgt_ret_dist"].astype(float)

    # Tune weights STRICTLY on Early 6 origins!
    early_bt = bt.loc[bt["origin_pm"].isin(EARLY_ORIGINS)]
    w_hyb = _tune_simplex_weights(early_bt, "hyb", "y_hyb")
    w_b2b = _tune_simplex_weights(early_bt, "b2b", "y_b2b")
    print(f"\nTuned Early-6 Weights -> Hybrid (M1..M4): {w_hyb} | B2B (M1..M4): {w_b2b}")

    def apply_w(df: pd.DataFrame, prefix: str, w: tuple[float, float, float, float], rec: bool = False) -> np.ndarray:
        sfx = "_rec" if rec else ""
        return (
            w[0] * df[f"{prefix}_m1{sfx}"]
            + w[1] * df[f"{prefix}_m2{sfx}"]
            + w[2] * df[f"{prefix}_m3{sfx}"]
            + w[3] * df[f"{prefix}_m4{sfx}"]
        ).to_numpy(dtype=float)

    bt["hyb_ens"] = apply_w(bt, "hyb", w_hyb, False)
    bt["b2b_ens"] = apply_w(bt, "b2b", w_b2b, False)
    bt["v2d_ens"] = bt["hyb_ens"] + bt["b2b_ens"]

    bt["hyb_rec"] = apply_w(bt, "hyb", w_hyb, True)
    bt["b2b_rec"] = apply_w(bt, "b2b", w_b2b, True)
    bt["v2d_rec"] = bt["hyb_rec"] + bt["b2b_rec"]
    bt["pred_p85"] = np.maximum(bt["v2d_ens"].to_numpy(dtype=float), bt["pred_p85_raw"].to_numpy(dtype=float))

    tot_models = {
        "Baseline_MEAN4_Seas": "baseline_mean4",
        "M1_ExactWAPE_MultL1": "tot_m1",
        "M2_Mult_Tweedie": "tot_m2",
        "M3_Direct_Tweedie": "tot_m3",
        "M4_Mult_Huber": "tot_m4",
        "V2D_Ensemble": "v2d_ens",
        "V2D_Reconciled": "v2d_rec",
    }

    score_all = _score_table(bt, tot_models, actual_col="y_gross")
    late_bt = bt.loc[bt["origin_pm"].isin(LATE_ORIGINS)]
    score_late = _score_table(late_bt, tot_models, actual_col="y_gross")
    score_hyb = _score_table(bt, {
        "Hyb_M1_MultL1": "hyb_m1",
        "Hyb_M2_MultTw": "hyb_m2",
        "Hyb_M3_DirTw": "hyb_m3",
        "Hyb_M4_Huber": "hyb_m4",
        "Hyb_Ensemble": "hyb_ens",
        "Hyb_Reconciled": "hyb_rec",
    }, actual_col="y_hyb")
    score_b2b = _score_table(bt, {
        "B2B_M1_MultL1": "b2b_m1",
        "B2B_M2_MultTw": "b2b_m2",
        "B2B_M3_DirTw": "b2b_m3",
        "B2B_M4_Huber": "b2b_m4",
        "B2B_Ensemble": "b2b_ens",
        "B2B_Reconciled": "b2b_rec",
    }, actual_col="y_b2b")

    # Decide strictly on Late-6 out-of-sample whether reconciliation improves over plain Ensemble
    late_ens = next(r for r in score_late if r["model"] == "V2D_Ensemble")
    late_rec = next(r for r in score_late if r["model"] == "V2D_Reconciled")
    use_reconciled = late_rec["wape_monthly_avg"] < late_ens["wape_monthly_avg"]

    p85_cov_all = round(100.0 * float((bt["y_gross"] <= bt["pred_p85"]).mean()), 2)
    clean_bt = bt.loc[(bt["tgt_stockout"] < 0.5) & (bt["tgt_ret_dist"] < 0.5)]
    p85_cov_clean = round(100.0 * float((clean_bt["y_gross"] <= clean_bt["pred_p85"]).mean()), 2)
    avg_safety_pct = round(100.0 * float((bt["pred_p85"] - bt["v2d_ens"]).clip(lower=0).sum()) / max(1.0, float(bt["v2d_ens"].sum())), 2)

    print("\n=== PHASE 2D SCOREBOARD — ALL 12 ORIGINS (1404/05..1405/04) ===")
    print(f"{'Model':22s} | {'m+1':>6s} | {'m+2':>6s} | {'m+3':>6s} | {'m+4':>6s} | {'AvgMo':>6s} | {'4mSum':>6s} | {'Clean':>6s} | {'Bias':>7s}")
    print("-" * 92)
    for r in score_all:
        print(
            f"{r['model']:22s} | {r['wape_m1']:5.2f}% | {r['wape_m2']:5.2f}% | {r['wape_m3']:5.2f}% | "
            f"{r['wape_m4']:5.2f}% | {r['wape_monthly_avg']:5.2f}% | {r['wape_4m_sum']:5.2f}% | "
            f"{r['wape_unconstrained']:5.2f}% | {r['bias_pct']:+6.2f}%"
        )

    print("\n=== STRICTLY OUT-OF-SAMPLE LATE 6 ORIGINS (1404/11..1405/04) ===")
    for r in score_late:
        print(f"  {r['model']:22s}: AvgMo={r['wape_monthly_avg']:5.2f}% | m+1={r['wape_m1']:5.2f}% .. m+4={r['wape_m4']:5.2f}% | 4mSum={r['wape_4m_sum']:5.2f}% | Bias={r['bias_pct']:+6.2f}%")

    print("\n=== PER-CHANNEL BREAKDOWN (All 12 Origins) ===")
    for r in score_hyb + score_b2b:
        print(f"  {r['model']:18s}: AvgMo={r['wape_monthly_avg']:5.2f}% | Clean={r['wape_unconstrained']:5.2f}% | 4mSum={r['wape_4m_sum']:5.2f}% | Bias={r['bias_pct']:+6.2f}%")
    print(f"\nScale-Invariant P85 Coverage: All={p85_cov_all:.2f}% | Clean={p85_cov_clean:.2f}% | Avg Implied Safety={avg_safety_pct:.1f}% | Reconciliation winner on Late6: {use_reconciled}")

    # Live forward forecast at LIVE_ORIGIN = 1405/08
    print(f"\nTraining live Phase 2D models up to {LIVE_ORIGIN}...", flush=True)
    args_live = _build_training_samples(panel, LIVE_ORIGIN, cat_codes, brand_codes, overdue_map, due_h_map)
    live_pred = _fit_and_predict_origin(*args_live)
    live_pred["hyb_win"] = apply_w(live_pred, "hyb", w_hyb, use_reconciled)
    live_pred["b2b_win"] = apply_w(live_pred, "b2b", w_b2b, use_reconciled)
    live_pred["tot_win"] = live_pred["hyb_win"] + live_pred["b2b_win"]
    live_pred["p85_win"] = np.maximum(live_pred["tot_win"].to_numpy(dtype=float), live_pred["pred_p85_raw"].to_numpy(dtype=float))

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
        sh = sb = st = s85 = 0.0
        for row in g.itertuples(index=False):
            h = int(row.horizon_h)
            rec[f"hyb_m{h}"] = round(float(row.hyb_win), 1)
            rec[f"b2b_m{h}"] = round(float(row.b2b_win), 1)
            rec[f"tot_m{h}"] = round(float(row.tot_win), 1)
            rec[f"p85_m{h}"] = round(float(row.p85_win), 1)
            sh += float(row.hyb_win)
            sb += float(row.b2b_win)
            st += float(row.tot_win)
            s85 += float(row.p85_win)
        rec["hyb_4m"] = round(sh, 1)
        rec["b2b_4m"] = round(sb, 1)
        rec["tot_4m"] = round(st, 1)
        rec["p85_4m"] = round(s85, 1)
        rec["safety_4m"] = round(max(0.0, s85 - st), 1)
        rows_out.append(rec)
    live_df = pd.DataFrame(rows_out).sort_values("tot_4m", ascending=False)
    live_df.to_csv(DATA_DIR / "monthly_forecast_v2d.csv", index=False, encoding="utf-8-sig")

    scoreboard = {
        "generated_at": datetime.now(TEHRAN).isoformat(timespec="seconds"),
        "origins": ORIGINS,
        "live_origin": LIVE_ORIGIN,
        "tuned_weights": {"hybrid": list(w_hyb), "b2b": list(w_b2b), "use_reconciled": bool(use_reconciled)},
        "score_all_12": score_all,
        "score_late_6_oos": score_late,
        "score_hybrid": score_hyb,
        "score_b2b": score_b2b,
        "p85_coverage_all_pct": p85_cov_all,
        "p85_coverage_clean_pct": p85_cov_clean,
        "avg_implied_safety_pct": avg_safety_pct,
    }
    (DATA_DIR / "arena_scoreboard_v2d.json").write_text(json.dumps(scoreboard, ensure_ascii=False, indent=2), encoding="utf-8")

    # Spot-check 1100305001
    if PLAN_PATH.is_file():
        plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
        p_old = next((p for p in plan["products"] if str(p["code"]) == "1100305001"), None)
        p_new = live_df.loc[live_df["code"] == "1100305001"]
        if p_old and not p_new.empty:
            r = p_new.iloc[0]
            print("\n=== Spot-Check 1100305001 (1405/09 .. 1405/12): Current System vs V2D Winner ===")
            ms = ["1405/09", "1405/10", "1405/11", "1405/12"]
            for i, m in enumerate(ms, start=1):
                cur_m = float(p_old.get(f"hybrid_{m}", 0) or 0) + float(p_old.get(f"b2b_{m}", 0) or 0)
                print(
                    f"  {m}: Current={cur_m:7,.0f} | V2D_Win={r[f'tot_m{i}']:7,.0f} "
                    f"(Hyb={r[f'hyb_m{i}']:6,.0f} + B2B={r[f'b2b_m{i}']:5,.0f}) | P85={r[f'p85_m{i}']:7,.0f}"
                )
            print(
                f"  4m Sum: Current={float(p_old.get('demand_3m', 0)):7,.0f} (saf={float(p_old.get('safety', 0)):6,.0f}) | "
                f"V2D_Win={r['tot_4m']:7,.0f} (Hyb={r['hyb_4m']:6,.0f} + B2B={r['b2b_4m']:5,.0f}) | "
                f"P85_4m={r['p85_4m']:7,.0f} (saf={r['safety_4m']:6,.0f})"
            )


if __name__ == "__main__":
    main()
