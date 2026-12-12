"""Phase 2 (Isolated Lab): Per-Month Demand Forecasting Arena & Rolling Backtest.

Compares standard/raw vs semantic models strictly month-by-month (m+1, m+2, m+3, m+4)
across 12 consecutive historical origins (1404/05 .. 1405/04), plus live forward
forecasts for 1405/09 .. 1405/12. Never modifies production files.
"""
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import jdatetime
import lightgbm as lgb
import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "forecast_v2" / "data"
PANEL_PATH = DATA_DIR / "semantic_monthly_panel.csv.gz"
PLAN_PATH = ROOT_DIR / "backend" / "data" / "production_forecast" / "plan.json"
TEHRAN = ZoneInfo("Asia/Tehran")

ORIGINS = [
    "1404/05", "1404/06", "1404/07", "1404/08",
    "1404/09", "1404/10", "1404/11", "1404/12",
    "1405/01", "1405/02", "1405/03", "1405/04",
]
LIVE_ORIGIN = "1405/08"
HORIZONS = (1, 2, 3, 4)

RAW_FEATURES = [
    "horizon_h", "target_jm", "target_work_days", "is_farvardin", "is_esfand",
    "net_lag0", "net_lag1", "net_lag2", "net_lag3", "net_lag6", "net_lag12",
    "net_mean3", "net_mean6", "net_mean12", "net_med6", "net_std6", "net_max12",
    "same_jm_1y_net", "zero_6m",
]

SEMANTIC_FEATURES = [
    "horizon_h", "target_jm", "target_work_days", "is_farvardin", "is_esfand",
    "rate_lag0", "rate_lag1", "rate_lag2", "rate_lag3", "rate_lag6", "rate_lag12",
    "rate_mean3", "rate_mean6", "rate_mean12", "rate_med6", "rate_std6", "rate_max12",
    "true_mean3", "true_mean6", "true_mean12", "true_med6", "trend_3v6",
    "same_jm_1y_rate", "same_jm_2y_rate", "zero_6m",
    "fac_eff_stock_pct", "fac_cover_m", "branch_in_stock_pct", "branch_cover_m",
    "stockout_flag", "stockout_cnt_3m", "rebound_flag", "prod_ratio_6m",
    "ord_ratio_6m", "order_excess", "order_backlog_ratio",
    "hyb_share", "return_rate", "price_chg_pct", "discount_rate", "promo_share", "usd_chg_pct",
    "cat_mean3", "cat_mean12", "cat_seas_target", "brand_mean3", "brand_mean12", "sku_share_in_cat",
    "brand_id", "cat_id",
]


def _work_days_for_pm(pm: str) -> int:
    """Count approximate active working days (exclude Fridays & Farvardin 1..4) in a Jalali month."""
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
    """Compute normalized 12-month seasonal curve strictly from df_hist."""
    tot = df_hist.groupby(["jy", "jm"])[value_col].sum().unstack("jm")
    if tot.empty:
        return {m: 1.0 for m in range(1, 13)}
    # Year average across available months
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


def _build_training_samples(
    panel: pd.DataFrame,
    origin_pm: str,
    cat_codes: dict[str, int],
    brand_codes: dict[str, int],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build strictly causal supervised dataset (origins <= origin_pm) and prediction rows at origin_pm."""
    all_pms = sorted(panel["pm"].unique())
    pm_idx = {m: i for i, m in enumerate(all_pms)}
    orig_mi = pm_idx[origin_pm]

    hist = panel.loc[panel["mi"] <= orig_mi].copy()
    # Causal company & category seasonal curves strictly from history <= origin_pm
    comp_seas = _causal_seasonality(hist, "total_net")
    cat_seas_map: dict[str, dict[int, float]] = {}
    for cat, cg in hist.groupby("category"):
        if str(cat).strip():
            cat_seas_map[str(cat)] = _causal_seasonality(cg, "true_demand_est")

    # Sort panel by (code, mi) and align dense lags using reindex within each SKU
    codes = sorted(hist["code"].unique())
    pms_slice = all_pms[:orig_mi + 1]
    n_t = len(pms_slice)
    n_s = len(codes)

    def mat_of(col: str, fill: float = 0.0) -> np.ndarray:
        piv = hist.pivot(index="mi", columns="code", values=col).reindex(index=range(n_t), columns=codes).fillna(fill)
        return piv.to_numpy(dtype=float)

    M_net = mat_of("total_net", 0.0)
    M_gross = mat_of("total_gross", 0.0)
    M_true = mat_of("true_demand_est", 0.0)
    M_wd = np.array([_work_days_for_pm(m) for m in pms_slice], dtype=float)[:, None]
    M_rate = M_true / np.maximum(1.0, M_wd)
    M_fac_pct = mat_of("fac_eff_stock_pct", 0.0)
    M_fac_end = mat_of("fac_end_stock", 0.0)
    M_br_pct = mat_of("branch_in_stock_pct", 0.0)
    M_br_end = mat_of("branch_end_stock", 0.0)
    M_stk_out = mat_of("stockout_flag", 0.0)
    M_reb = mat_of("rebound_flag", 0.0)
    M_ret_dist = mat_of("return_distorted_flag", 0.0)
    M_prod = mat_of("prod_qty", 0.0)
    M_ord = mat_of("rk_ord_init", 0.0)
    M_ord_exc = mat_of("order_excess", 0.0)
    M_ord_rat = mat_of("order_backlog_ratio", 0.0)
    M_hyb = mat_of("hyb_gross", 0.0)
    M_ret_rate = mat_of("return_rate", 0.0)
    M_pchg = mat_of("price_chg_pct", 0.0)
    M_disc = mat_of("discount_rate", 0.0)
    M_promo = mat_of("promo_share", 0.0)
    M_usd = mat_of("usd_chg_pct", 0.0)

    # Active mask per SKU-month (exists in panel span)
    M_active = ~hist.pivot(index="mi", columns="code", values="total_gross").reindex(index=range(n_t), columns=codes).isna().to_numpy()

    meta_last = hist.sort_values("mi").groupby("code").last()
    sku_cat = [str(meta_last.at[c, "category"] if c in meta_last.index else "") for c in codes]
    sku_brand = [str(meta_last.at[c, "brand"] if c in meta_last.index else "") for c in codes]
    sku_cat_id = np.array([cat_codes.get(c, 0) for c in sku_cat], dtype=int)
    sku_brand_id = np.array([brand_codes.get(b, 0) for b in sku_brand], dtype=int)

    # Category and Brand aggregated trailing sums over t
    cat_series = pd.Series(sku_cat)
    brand_series = pd.Series(sku_brand)

    def roll_mean(M: np.ndarray, t: int, w: int) -> np.ndarray:
        s = max(0, t - w + 1)
        return M[s:t + 1].mean(axis=0)

    def roll_sum(M: np.ndarray, t: int, w: int) -> np.ndarray:
        s = max(0, t - w + 1)
        return M[s:t + 1].sum(axis=0)

    def roll_med(M: np.ndarray, t: int, w: int) -> np.ndarray:
        s = max(0, t - w + 1)
        return np.median(M[s:t + 1], axis=0)

    def roll_std(M: np.ndarray, t: int, w: int) -> np.ndarray:
        s = max(0, t - w + 1)
        return np.std(M[s:t + 1], axis=0)

    def roll_max(M: np.ndarray, t: int, w: int) -> np.ndarray:
        s = max(0, t - w + 1)
        return np.max(M[s:t + 1], axis=0)

    def make_origin_features(t: int, h: int, target_pm: str) -> pd.DataFrame:
        t_jm = int(target_pm[5:])
        t_wd = float(_work_days_for_pm(target_pm))
        act_t = M_active[t]
        r_m3 = roll_mean(M_rate, t, 3)
        r_m6 = roll_mean(M_rate, t, 6)
        r_m12 = roll_mean(M_rate, t, 12)
        t_m3 = roll_mean(M_true, t, 3)
        t_m6 = roll_mean(M_true, t, 6)
        t_m12 = roll_mean(M_true, t, 12)
        n_m3 = roll_mean(M_net, t, 3)
        n_m6 = roll_mean(M_net, t, 6)
        n_m12 = roll_mean(M_net, t, 12)

        denom_t6 = np.maximum(1.0, t_m6)
        # Same calendar month 1y and 2y before target_pm, STRICTLY <= t
        target_mi_virtual = t + h
        lag_1y_idx = target_mi_virtual - 12
        lag_2y_idx = target_mi_virtual - 24
        same_1y_net = M_net[lag_1y_idx] if 0 <= lag_1y_idx <= t else n_m6
        same_1y_rate = M_rate[lag_1y_idx] if 0 <= lag_1y_idx <= t else r_m6
        same_2y_rate = M_rate[lag_2y_idx] if 0 <= lag_2y_idx <= t else same_1y_rate

        # Causal Cat & Brand totals at origin t
        df_cb = pd.DataFrame({"t3": t_m3, "t12": t_m12, "cat": sku_cat, "brand": sku_brand})
        c3 = df_cb.groupby("cat")["t3"].transform("sum").to_numpy()
        c12 = df_cb.groupby("cat")["t12"].transform("sum").to_numpy()
        b3 = df_cb.groupby("brand")["t3"].transform("sum").to_numpy()
        b12 = df_cb.groupby("brand")["t12"].transform("sum").to_numpy()
        cat_s_arr = np.array([
            (cat_seas_map.get(c, comp_seas)).get(t_jm, comp_seas.get(t_jm, 1.0))
            for c in sku_cat
        ], dtype=float)
        comp_s_val = float(comp_seas.get(t_jm, 1.0))

        # Baseline MEAN4 deseasonalized causal anchor
        s4_factors = np.array([comp_seas.get(int(pms_slice[max(0, t - k)][5:]), 1.0) for k in range(4)], dtype=float)
        s4_slice = M_net[max(0, t - 3):t + 1]
        if len(s4_slice) < 4:
            mean4_deseas = np.mean(s4_slice, axis=0) / max(0.2, comp_seas.get(int(pms_slice[t][5:]), 1.0))
        else:
            mean4_deseas = np.mean(s4_slice / s4_factors[::-1, None], axis=0)
        baseline_mean4 = np.clip(mean4_deseas * comp_s_val, 0.0, None)

        # Damped SKU × Category seasonal anchor (shrunk toward 12m pace & 24m monthly peak)
        sku_max12 = roll_max(M_true, t, 12)
        shrunk_cat_s = 0.50 * cat_s_arr + 0.50 * 1.0
        base_pace = 0.55 * t_m6 + 0.45 * t_m12
        anchor_seas = np.minimum(base_pace * shrunk_cat_s, np.maximum(1.25 * sku_max12, 1.35 * t_m12))
        anchor_seas = np.clip(anchor_seas, 0.0, None)

        df = pd.DataFrame({
            "origin_mi": t,
            "origin_pm": pms_slice[t],
            "target_pm": target_pm,
            "code": codes,
            "active_at_t": act_t,
            "trail12_gross": roll_sum(M_gross, t, 12),
            "baseline_mean4": baseline_mean4,
            "anchor_seas": anchor_seas,
            "horizon_h": float(h),
            "target_jm": float(t_jm),
            "target_work_days": t_wd,
            "is_farvardin": 1.0 if t_jm == 1 else 0.0,
            "is_esfand": 1.0 if t_jm == 12 else 0.0,
            # Raw net features
            "net_lag0": M_net[t],
            "net_lag1": M_net[t - 1] if t >= 1 else 0.0,
            "net_lag2": M_net[t - 2] if t >= 2 else 0.0,
            "net_lag3": M_net[t - 3] if t >= 3 else 0.0,
            "net_lag6": M_net[t - 6] if t >= 6 else 0.0,
            "net_lag12": M_net[t - 12] if t >= 12 else 0.0,
            "net_mean3": n_m3,
            "net_mean6": n_m6,
            "net_mean12": n_m12,
            "net_med6": roll_med(M_net, t, 6),
            "net_std6": roll_std(M_net, t, 6),
            "net_max12": roll_max(M_net, t, 12),
            "same_jm_1y_net": same_1y_net,
            "zero_6m": (M_gross[max(0, t - 5):t + 1] <= 0.5).sum(axis=0).astype(float),
            # Semantic rate & true demand features
            "rate_lag0": M_rate[t],
            "rate_lag1": M_rate[t - 1] if t >= 1 else 0.0,
            "rate_lag2": M_rate[t - 2] if t >= 2 else 0.0,
            "rate_lag3": M_rate[t - 3] if t >= 3 else 0.0,
            "rate_lag6": M_rate[t - 6] if t >= 6 else 0.0,
            "rate_lag12": M_rate[t - 12] if t >= 12 else 0.0,
            "rate_mean3": r_m3,
            "rate_mean6": r_m6,
            "rate_mean12": r_m12,
            "rate_med6": roll_med(M_rate, t, 6),
            "rate_std6": roll_std(M_rate, t, 6),
            "rate_max12": roll_max(M_rate, t, 12),
            "true_mean3": t_m3,
            "true_mean6": t_m6,
            "true_mean12": t_m12,
            "true_med6": roll_med(M_true, t, 6),
            "trend_3v6": np.clip(t_m3 / denom_t6, 0.0, 4.0),
            "same_jm_1y_rate": same_1y_rate,
            "same_jm_2y_rate": same_2y_rate,
            # Supply / stockout / order-backlog / rebound signals
            "fac_eff_stock_pct": M_fac_pct[t],
            "fac_cover_m": np.clip(M_fac_end[t] / denom_t6, 0.0, 24.0),
            "branch_in_stock_pct": M_br_pct[t],
            "branch_cover_m": np.clip(M_br_end[t] / denom_t6, 0.0, 24.0),
            "stockout_flag": M_stk_out[t],
            "stockout_cnt_3m": roll_sum(M_stk_out, t, 3),
            "rebound_flag": M_reb[t],
            "prod_ratio_6m": np.clip(M_prod[t] / denom_t6, 0.0, 10.0),
            "ord_ratio_6m": np.clip(M_ord[t] / denom_t6, 0.0, 10.0),
            "order_excess": M_ord_exc[t],
            "order_backlog_ratio": M_ord_rat[t],
            "hyb_share": np.clip(M_hyb[t] / np.maximum(1.0, M_gross[t]), 0.0, 1.0),
            "return_rate": M_ret_rate[t],
            "price_chg_pct": M_pchg[t],
            "discount_rate": M_disc[t],
            "promo_share": M_promo[t],
            "usd_chg_pct": M_usd[t],
            "cat_mean3": c3,
            "cat_mean12": c12,
            "cat_seas_target": cat_s_arr,
            "brand_mean3": b3,
            "brand_mean12": b12,
            "sku_share_in_cat": np.clip(t_m3 / np.maximum(1.0, c3), 0.0, 1.0),
            "brand_id": sku_brand_id,
            "cat_id": sku_cat_id,
        })
        return df

    train_chunks = []
    min_t = 6  # Require at least 6 months of panel history for lags
    for t in range(min_t, orig_mi):
        for h in HORIZONS:
            tgt = t + h
            if tgt > orig_mi:
                continue
            f_df = make_origin_features(t, h, pms_slice[tgt])
            f_df["y_gross"] = M_gross[tgt]
            f_df["y_net"] = M_net[tgt]
            f_df["y_true_rate"] = M_rate[tgt]
            f_df["y_true"] = M_true[tgt]
            f_df["tgt_stockout"] = M_stk_out[tgt]
            f_df["tgt_ret_dist"] = M_ret_dist[tgt]
            # Train only on SKUs active at origin t with >=20 units in trailing 12m
            mask = f_df["active_at_t"] & (f_df["trail12_gross"] >= 20.0)
            train_chunks.append(f_df.loc[mask].copy())

    pred_chunks = []
    for h in HORIZONS:
        t_pm = _add_pm(origin_pm, h)
        f_df = make_origin_features(orig_mi, h, t_pm)
        mask = f_df["active_at_t"] & (f_df["trail12_gross"] >= 20.0)
        pred_chunks.append(f_df.loc[mask].copy())

    train_df = pd.concat(train_chunks, ignore_index=True) if train_chunks else pd.DataFrame()
    pred_df = pd.concat(pred_chunks, ignore_index=True) if pred_chunks else pd.DataFrame()
    return train_df, pred_df


def _fit_and_predict_origin(train_df: pd.DataFrame, pred_df: pd.DataFrame) -> pd.DataFrame:
    out = pred_df[["origin_pm", "target_pm", "horizon_h", "code", "target_work_days", "baseline_mean4", "anchor_seas"]].copy()
    p_raw = np.zeros(len(pred_df), dtype=float)
    p_sem_50 = np.zeros(len(pred_df), dtype=float)
    p_sem_85 = np.zeros(len(pred_df), dtype=float)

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

        # 1) Raw baseline LGBM trained on net_sales (with standard lag features only)
        m_raw = lgb.LGBMRegressor(objective="regression_l1", **base_params)
        m_raw.fit(tr[RAW_FEATURES], tr["y_net"])
        p_raw[pr_mask] = np.clip(m_raw.predict(pr[RAW_FEATURES]), 0.0, None)

        # Sample weights: give clean unconstrained observations full weight (1.0), down-weight distorted ones (0.55)
        sw = np.where((tr["tgt_stockout"] > 0.5) | (tr["tgt_ret_dist"] > 0.5), 0.55, 1.0)
        wd = pr["target_work_days"].to_numpy(dtype=float)

        # 2) Semantic LGBM P50 (trained on rate = true_demand / work_days, log1p stabilized -> multiplied by target work_days)
        y_log = np.log1p(np.clip(tr["y_true_rate"].to_numpy(dtype=float), 0.0, None))
        m_50 = lgb.LGBMRegressor(objective="regression_l1", **base_params)
        m_50.fit(tr[SEMANTIC_FEATURES], y_log, sample_weight=sw, categorical_feature=["brand_id", "cat_id"])
        pred_rate_50 = np.expm1(np.clip(m_50.predict(pr[SEMANTIC_FEATURES]), 0.0, 12.0))
        p_sem_50[pr_mask] = np.clip(pred_rate_50 * wd, 0.0, None)

        # 3) Semantic Quantile LGBM P85 (direct safety upper bound)
        m_85 = lgb.LGBMRegressor(objective="quantile", alpha=0.85, **base_params)
        m_85.fit(tr[SEMANTIC_FEATURES], y_log, sample_weight=sw, categorical_feature=["brand_id", "cat_id"])
        pred_rate_85 = np.expm1(np.clip(m_85.predict(pr[SEMANTIC_FEATURES]), 0.0, 12.0))
        p_sem_85[pr_mask] = np.maximum(p_sem_50[pr_mask], np.clip(pred_rate_85 * wd, 0.0, None))

    out["pred_lgbm_raw"] = p_raw
    out["pred_semantic_p50"] = p_sem_50
    out["pred_semantic_p85"] = p_sem_85
    out["pred_semantic_blend"] = 0.70 * p_sem_50 + 0.30 * out["anchor_seas"].to_numpy(dtype=float)
    return out


def _score_table(df: pd.DataFrame, models: dict[str, str], actual_col: str = "y_gross") -> list[dict]:
    rows = []
    for label, col in models.items():
        res = {"model": label}
        for h in HORIZONS:
            sub = df.loc[df["horizon_h"] == h]
            act = sub[actual_col].to_numpy(dtype=float)
            pred = sub[col].to_numpy(dtype=float)
            denom = max(1.0, float(act.sum()))
            res[f"wape_m{h}"] = round(100.0 * float(np.abs(pred - act).sum()) / denom, 2)
        # All months combined
        act_all = df[actual_col].to_numpy(dtype=float)
        pred_all = df[col].to_numpy(dtype=float)
        res["wape_monthly_avg"] = round(100.0 * float(np.abs(pred_all - act_all).sum()) / max(1.0, float(act_all.sum())), 2)
        res["bias_pct"] = round(100.0 * float(pred_all.sum() - act_all.sum()) / max(1.0, float(act_all.sum())), 2)
        # 4m cumulative sum per (origin, code)
        g4 = df.groupby(["origin_pm", "code"], as_index=False)[[actual_col, col]].sum()
        res["wape_4m_sum"] = round(100.0 * float(np.abs(g4[col] - g4[actual_col]).sum()) / max(1.0, float(g4[actual_col].sum())), 2)
        # Clean unconstrained in-stock months only
        clean = df.loc[(df["tgt_stockout"] < 0.5) & (df["tgt_ret_dist"] < 0.5)]
        act_c = clean[actual_col].to_numpy(dtype=float)
        pred_c = clean[col].to_numpy(dtype=float)
        res["wape_unconstrained"] = round(100.0 * float(np.abs(pred_c - act_c).sum()) / max(1.0, float(act_c.sum())), 2)
        rows.append(res)
    return rows


def main():
    print("Phase 2: Loading semantic monthly panel...", flush=True)
    panel = pd.read_csv(PANEL_PATH, dtype={"code": str})
    all_pms = sorted(panel["pm"].unique())
    pm_to_idx = {m: i for i, m in enumerate(all_pms)}
    panel["mi"] = panel["pm"].map(pm_to_idx)
    panel["jy"] = panel["pm"].str[:4].astype(int)
    panel["jm"] = panel["pm"].str[5:].astype(int)

    cats = sorted({str(c) for c in panel["category"].dropna().unique()})
    brands = sorted({str(b) for b in panel["brand"].dropna().unique()})
    cat_codes = {c: i for i, c in enumerate(cats)}
    brand_codes = {b: i for i, b in enumerate(brands)}

    actual_lookup = panel.set_index(["code", "pm"])[["total_gross", "total_net", "stockout_flag", "return_distorted_flag"]].copy()

    bt_frames = []
    for orig in ORIGINS:
        print(f"  Backtesting origin {orig}...", flush=True)
        tr_df, pr_df = _build_training_samples(panel, orig, cat_codes, brand_codes)
        pred = _fit_and_predict_origin(tr_df, pr_df)
        bt_frames.append(pred)

    bt = pd.concat(bt_frames, ignore_index=True)
    bt = bt.join(actual_lookup, on=["code", "target_pm"], how="inner")
    bt = bt.rename(columns={
        "total_gross": "y_gross",
        "total_net": "y_net",
        "stockout_flag": "tgt_stockout",
        "return_distorted_flag": "tgt_ret_dist",
    })
    bt["tgt_stockout"] = bt["tgt_stockout"].astype(float)
    bt["tgt_ret_dist"] = bt["tgt_ret_dist"].astype(float)

    model_cols = {
        "Baseline_MEAN4_Seas": "baseline_mean4",
        "LGBM_Raw_Net": "pred_lgbm_raw",
        "LGBM_Semantic_P50": "pred_semantic_p50",
        "Semantic_Blend": "pred_semantic_blend",
    }
    score_gross = _score_table(bt, model_cols, actual_col="y_gross")
    score_net = _score_table(bt, model_cols, actual_col="y_net")

    # Check P85 empirical coverage
    p85_cov_all = round(100.0 * float((bt["y_gross"] <= bt["pred_semantic_p85"]).mean()), 2)
    clean_bt = bt.loc[(bt["tgt_stockout"] < 0.5) & (bt["tgt_ret_dist"] < 0.5)]
    p85_cov_clean = round(100.0 * float((clean_bt["y_gross"] <= clean_bt["pred_semantic_p85"]).mean()), 2)

    print("\n=== 12-ORIGIN PER-MONTH BACKTEST SCOREBOARD (Actual = Gross Demand) ===")
    print(f"{'Model':22s} | {'m+1':>6s} | {'m+2':>6s} | {'m+3':>6s} | {'m+4':>6s} | {'AvgMo':>6s} | {'4mSum':>6s} | {'Clean':>6s} | {'Bias':>7s}")
    print("-" * 92)
    for r in score_gross:
        print(
            f"{r['model']:22s} | {r['wape_m1']:5.2f}% | {r['wape_m2']:5.2f}% | {r['wape_m3']:5.2f}% | "
            f"{r['wape_m4']:5.2f}% | {r['wape_monthly_avg']:5.2f}% | {r['wape_4m_sum']:5.2f}% | "
            f"{r['wape_unconstrained']:5.2f}% | {r['bias_pct']:+6.2f}%"
        )
    print(f"\nP85 Quantile Empirical Coverage: {p85_cov_all:.2f}% (all months) | {p85_cov_clean:.2f}% (clean in-stock months)")

    print("\n=== SAME BACKTEST SCORED AGAINST NET SALES (Actual = Net after Returns) ===")
    for r in score_net:
        print(f"  {r['model']:22s}: AvgMo={r['wape_monthly_avg']:5.2f}% | m+1={r['wape_m1']:5.2f}% .. m+4={r['wape_m4']:5.2f}% | Bias={r['bias_pct']:+6.2f}%")

    # Live forward prediction from LIVE_ORIGIN = 1405/08 -> 1405/09..1405/12 + feature importance
    print(f"\nTraining live semantic models on full history up to {LIVE_ORIGIN}...", flush=True)
    tr_live, pr_live = _build_training_samples(panel, LIVE_ORIGIN, cat_codes, brand_codes)
    live_pred = _fit_and_predict_origin(tr_live, pr_live)

    # Extract feature importances on h=1 live LGBM_Semantic_P50
    tr_h1 = tr_live.loc[tr_live["horizon_h"] == 1]
    sw_h1 = np.where((tr_h1["tgt_stockout"] > 0.5) | (tr_h1["tgt_ret_dist"] > 0.5), 0.55, 1.0)
    m_imp = lgb.LGBMRegressor(
        objective="regression_l1", n_estimators=220, learning_rate=0.045, num_leaves=31,
        min_child_samples=40, subsample=0.85, colsample_bytree=0.85, random_state=42, n_jobs=-1, verbose=-1,
    )
    m_imp.fit(tr_h1[SEMANTIC_FEATURES], np.log1p(np.clip(tr_h1["y_true_rate"].to_numpy(), 0.0, None)), sample_weight=sw_h1, categorical_feature=["brand_id", "cat_id"])
    imp_pairs = sorted(zip(SEMANTIC_FEATURES, m_imp.feature_importances_), key=lambda kv: -kv[1])

    # Pivot live predictions into clean per-SKU CSV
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
        s50 = s85 = sblend = sbase = 0.0
        for row in g.itertuples(index=False):
            h = int(row.horizon_h)
            rec[f"p50_m{h}"] = round(float(row.pred_semantic_p50), 1)
            rec[f"blend_m{h}"] = round(float(row.pred_semantic_blend), 1)
            rec[f"p85_m{h}"] = round(float(row.pred_semantic_p85), 1)
            s50 += float(row.pred_semantic_p50)
            s85 += float(row.pred_semantic_p85)
            sblend += float(row.pred_semantic_blend)
            sbase += float(row.baseline_mean4)
        rec["p50_4m"] = round(s50, 1)
        rec["blend_4m"] = round(sblend, 1)
        rec["p85_4m"] = round(s85, 1)
        rec["safety_4m_p85"] = round(max(0.0, s85 - s50), 1)
        rec["baseline_mean4_4m"] = round(sbase, 1)
        rows_out.append(rec)
    live_df = pd.DataFrame(rows_out).sort_values("p50_4m", ascending=False)
    live_df.to_csv(DATA_DIR / "monthly_forecast_v2.csv", index=False, encoding="utf-8-sig")

    scoreboard = {
        "generated_at": datetime.now(TEHRAN).isoformat(timespec="seconds"),
        "origins": ORIGINS,
        "live_origin": LIVE_ORIGIN,
        "backtest_rows": int(len(bt)),
        "backtest_skus": int(bt["code"].nunique()),
        "score_vs_gross": score_gross,
        "score_vs_net": score_net,
        "p85_coverage_all_pct": p85_cov_all,
        "p85_coverage_clean_pct": p85_cov_clean,
        "top_features_h1": [{"feature": f, "importance": int(v)} for f, v in imp_pairs[:15]],
    }
    (DATA_DIR / "arena_scoreboard.json").write_text(json.dumps(scoreboard, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== Top 12 Features (LGBM_Semantic_P50, h=1) ===")
    for f, v in imp_pairs[:12]:
        print(f"  {f:24s}: {v}")

    # Spot-check 1100305001: Current plan.json vs Semantic V2
    if PLAN_PATH.is_file():
        plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
        p_old = next((p for p in plan["products"] if str(p["code"]) == "1100305001"), None)
        p_new = live_df.loc[live_df["code"] == "1100305001"]
        if p_old and not p_new.empty:
            r = p_new.iloc[0]
            print("\n=== Spot-Check 1100305001 (1405/09 .. 1405/12): Current System vs Semantic V2 ===")
            ms = ["1405/09", "1405/10", "1405/11", "1405/12"]
            for i, m in enumerate(ms, start=1):
                cur_m = float(p_old.get(f"hybrid_{m}", 0) or 0) + float(p_old.get(f"b2b_{m}", 0) or 0)
                print(f"  {m}: Current={cur_m:8,.0f} | Semantic_P50={r[f'p50_m{i}']:8,.0f} | Blend={r[f'blend_m{i}']:8,.0f} | P85_Ceil={r[f'p85_m{i}']:8,.0f}")
            print(f"  4m Sum: Current={float(p_old.get('demand_3m', 0)):8,.0f} | Semantic_P50={r['p50_4m']:8,.0f} | Blend={r['blend_4m']:8,.0f} | P85_4m={r['p85_4m']:8,.0f} (implied safety={r['safety_4m_p85']:,.0f})")


if __name__ == "__main__":
    main()
