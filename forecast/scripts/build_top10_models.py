"""Evaluate and publish Top 10 best forecast models with per-product 4-month predictions."""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parents[1]
PLAN_PATH = ROOT_DIR / "backend" / "data" / "production_forecast" / "plan.json"
OUT_PATH = ROOT_DIR / "backend" / "data" / "production_forecast" / "top10_models.json"

if PLAN_PATH.is_file() and not os.environ.get("EXIR_FORECAST_LAST_CLOSED_MONTH"):
    _plan_meta = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    os.environ["EXIR_FORECAST_LAST_CLOSED_MONTH"] = str(_plan_meta["overview"]["closed_month"])

sys.path.insert(0, str(SCRIPT_DIR))
import forecast_lab2 as L  # noqa: E402
import channels as C  # noqa: E402
from production_dashboard_data import TEHRAN, load_goods, write_json  # noqa: E402

F = L.F

MODEL_SPECS = [
    {
        "id": "champion_v2",
        "name_fa": "مدل منتخب فعلی (Hybrid v2 + B2B v2)",
        "short_label": "منتخب فعلی",
        "description": "مسیریابی هوشمند برترین مدل برای هر کلاس ABC در دو کانال هیبرید و B2B",
        "hyb_key": "CHAMPION",
        "b2b_variant": "base",
        "b2b_key": "CHAMPION",
        "is_live_champion": True,
    },
    {
        "id": "champion_b2b_9m",
        "name_fa": "قهرمان رژیم جدید B2B (بازآموزی ۹ماهه)",
        "short_label": "قهرمان B2B ۹ماهه",
        "description": "همان ترکیب منتخب فعلی با وزن‌دهی سریع‌تر ۹ماهه به تغییرات بازار B2B",
        "hyb_key": "CHAMPION",
        "b2b_variant": "recency_9m",
        "b2b_key": "CHAMPION",
        "is_live_champion": False,
    },
    {
        "id": "champion_b2b_fxscrub",
        "name_fa": "قهرمان تعدیل‌شدهٔ شوک ارزی B2B (FX-Scrub)",
        "short_label": "تعدیل شوک ارز",
        "description": "حذف جهش‌های تاریخی احتکار ارزی (>۸٪ جهش دلار) در آموزش مدل B2B",
        "hyb_key": "CHAMPION",
        "b2b_variant": "fx_scrub",
        "b2b_key": "CHAMPION",
        "is_live_champion": False,
    },
    {
        "id": "ml_ensemble",
        "name_fa": "ترکیب یادگیری ماشین (LGBM Tweedie + L1 + Ridge)",
        "short_label": "یادگیری ماشین",
        "description": "ترکیب مستقیم مدل‌های گرادیان بوستینگ و رگرسیون Ridge بدون میانگین‌گیری آماری",
        "hyb_key": "ML",
        "b2b_variant": "base",
        "b2b_key": "ML",
        "is_live_champion": False,
    },
    {
        "id": "mean4",
        "name_fa": "میانگین ترکیبی (MEAN4: ML + WMA + SES)",
        "short_label": "MEAN4",
        "description": "میانگین حسابی سه مدل یادگیری ماشین، میانگین متحرک وزن‌دار و هموارسازی نمایی",
        "hyb_key": "MEAN4",
        "b2b_variant": "base",
        "b2b_key": "MEAN4",
        "is_live_champion": False,
    },
    {
        "id": "med4",
        "name_fa": "میانهٔ ترکیبی (MED4: ML + WMA + SES)",
        "short_label": "MED4",
        "description": "میانهٔ مقاوم سه مدل یادگیری ماشین، WMA و SES برای مهار پرش‌های غیرعادی",
        "hyb_key": "MED4",
        "b2b_variant": "base",
        "b2b_key": "MED4",
        "is_live_champion": False,
    },
    {
        "id": "med_all",
        "name_fa": "اجماع میانهٔ کل مدل‌ها (MED_ALL)",
        "short_label": "اجماع کل",
        "description": "میانهٔ ۸ الگوریتم آماری و یادگیری ماشین برای ثبات حداکثری در کالاهای پرنوسان",
        "hyb_key": "MED_ALL",
        "b2b_variant": "base",
        "b2b_key": "MED_ALL",
        "is_live_champion": False,
    },
    {
        "id": "td_brand",
        "name_fa": "تخصیص از بالا به پایین برند (TD_BRAND)",
        "short_label": "تخصیص برند",
        "description": "پیش‌بینی کل فروش هر برند و تقسیم بین کالاها بر اساس سهم ۱۲ماههٔ اخیر",
        "hyb_key": "TD_BRAND",
        "b2b_variant": "base",
        "b2b_key": "TD_BRAND",
        "is_live_champion": False,
    },
    {
        "id": "wma",
        "name_fa": "میانگین متحرک وزن‌دار فصلی (WMA)",
        "short_label": "WMA فصلی",
        "description": "مدل کلاسیک میانگین متحرک وزن‌دار با تعدیل فصلی ماه‌های شمسی",
        "hyb_key": "WMA",
        "b2b_variant": "base",
        "b2b_key": "WMA",
        "is_live_champion": False,
    },
    {
        "id": "ses",
        "name_fa": "هموارسازی نمایی فصلی (SES)",
        "short_label": "SES فصلی",
        "description": "هموارسازی نمایی کلاسیک با نرخ یادگیری تطبیقی و تعدیل فصلی",
        "hyb_key": "SES",
        "b2b_variant": "base",
        "b2b_key": "SES",
        "is_live_champion": False,
    },
]


def _fx_shock_mask() -> np.ndarray:
    usd_path = F.data_path("usd_daily.csv")
    if not usd_path.is_file():
        return np.zeros(F.T, dtype=bool)
    usd = pd.read_csv(usd_path)
    usd["close"] = pd.to_numeric(usd["close"], errors="coerce")
    usd = usd.dropna(subset=["close"])
    usd["mi"] = C._pm_index(usd["date"])
    usd_m = usd.groupby("mi")["close"].mean().reindex(F.idx).ffill().bfill()
    return ((usd_m / usd_m.shift(1) - 1.0) > 0.08).fillna(False).to_numpy()


def _fit_channel_final(ch: L.Channel, cfg: dict, targets: list[int], last: int, *, chosen: dict, raw_preds_for_bias: dict | None):
    stat = L.Stat(ch, ch.history(cfg))
    feats = L.Feats(ch, stat.D, cfg)
    learner = L.Learn(feats, last)
    p = F.R(last)
    fc = stat.forecast(p, targets)
    fc.update(learner.forecast(p, targets))
    fc = L.ensembles(fc)
    rec = cfg.get("reconcile")
    if rec:
        fc = L.reconcile_origin(ch, cfg, fc, p, targets, rec[0], rec[1])

    classes = ch.CLS[p]
    fc["CHAMPION"] = np.stack(
        [np.choose(classes, [fc[chosen[cl]][j] for cl in F.CLASSES]) for j in range(len(targets))]
    ).astype(np.float32)

    damp = float(cfg.get("bias_damp") or 0.0)
    if damp > 0 and raw_preds_for_bias is not None:
        _, all_factors = L.compute_causal_bias(ch, raw_preds_for_bias, damp=damp)
        cls_now = np.array(F.CLASSES)[classes]
        champ_factors = {cl: all_factors[chosen[cl]][cl] for cl in F.CLASSES}
        for m in list(fc.keys()):
            if m == "NAIVE":
                continue
            fmap = champ_factors if m == "CHAMPION" else all_factors.get(m, champ_factors)
            mult = np.array([float(fmap.get(cl, 1.0)) for cl in cls_now], dtype=np.float32)
            fc[m] = np.clip(fc[m] * mult[None, :], 0, None)
    return {k: np.clip(np.nan_to_num(v, nan=0.0, posinf=0.0, neginf=0.0), 0.0, None) for k, v in fc.items()}


def _late_3m_by_origin(ch: L.Channel, pred: np.ndarray):
    P3, A3, _, L3 = L.three_month(ch, pred)
    orig_ids = []
    for o in sorted(set(ch.ORIG)):
        rows = np.where(ch.ORIG == o)[0]
        crosses = F.plabel(o) <= F.SPLIT and max(t for orig, t in ch.PAIRS if orig == o) > F.mon(F.SPLIT)
        if len(rows) == 3 and not crosses:
            orig_ids.append(int(o))
    orig_arr = np.array(orig_ids)
    return orig_arr[L3], P3[L3], A3[L3]


def _combined_metrics(ch_h: L.Channel, pred_h: np.ndarray, ch_b: L.Channel, pred_b: np.ndarray, all_codes: list[str]):
    h_idx = pd.Index(ch_h.codes).get_indexer(all_codes)
    b_idx = pd.Index(ch_b.codes).get_indexer(all_codes)

    def map_cols(arr, idx):
        out = np.zeros((arr.shape[0], len(all_codes)), dtype=np.float64)
        valid = idx >= 0
        out[:, valid] = arr[:, idx[valid]]
        return out

    # 3m SKU-total combined metric on shared late origins
    oh, ph3, ah3 = _late_3m_by_origin(ch_h, pred_h)
    ob, pb3, ab3 = _late_3m_by_origin(ch_b, pred_b)
    common_o = sorted(set(oh.tolist()) & set(ob.tolist()))
    ih = [oh.tolist().index(o) for o in common_o]
    ib = [ob.tolist().index(o) for o in common_o]
    p3_tot = map_cols(ph3[ih], h_idx) + map_cols(pb3[ib], b_idx)
    a3_tot = map_cols(ah3[ih], h_idx) + map_cols(ab3[ib], b_idx)
    m3 = L.metrics(p3_tot, a3_tot, np.ones_like(a3_tot, dtype=bool))

    # 1m SKU-total combined metric on shared late pairs
    h_pairs = {pair: row for row, pair in enumerate(ch_h.PAIRS) if ch_h.LATE[row]}
    b_pairs = {pair: row for row, pair in enumerate(ch_b.PAIRS) if ch_b.LATE[row]}
    common_p = sorted(set(h_pairs.keys()) & set(b_pairs.keys()))
    rh = [h_pairs[p] for p in common_p]
    rb = [b_pairs[p] for p in common_p]
    p1_tot = map_cols(pred_h[rh], h_idx) + map_cols(pred_b[rb], b_idx)
    a1_tot = map_cols(ch_h.ACT[rh], h_idx) + map_cols(ch_b.ACT[rb], b_idx)
    m1 = L.metrics(p1_tot, a1_tot, np.ones_like(a1_tot, dtype=bool))

    mh3 = L.metrics(ph3, ah3, np.ones_like(ah3, dtype=bool))
    mb3 = L.metrics(pb3, ab3, np.ones_like(ab3, dtype=bool))
    return {
        "hybrid_3m_wape": round(float(mh3["WAPE"]), 4),
        "b2b_3m_wape": round(float(mb3["WAPE"]), 4),
        "combined_3m_wape": round(float(m3["WAPE"]), 4),
        "combined_3m_tol_wape": round(float(m3["tolWAPE"]), 4),
        "combined_1m_wape": round(float(m1["WAPE"]), 4),
        "combined_bias": round(float(m3["bias"]), 4),
    }


def _finite_list(arr) -> list[float]:
    return [round(float(x) if np.isfinite(x) and x >= 0 else 0.0, 1) for x in arr]


def main():
    F.LGB_PARAMS.update(n_jobs=4, n_estimators=160)
    last = F.mon(F.LAST_FULL)
    targets = [last + h for h in (1, 2, 3, 4)]
    target_labels = [F.plabel(t) for t in targets]
    closed_label = F.plabel(last)
    F.log(f"Building Top 10 models snapshot for closed_month={closed_label}, targets={target_labels}")

    ch_hyb = L.Channel("hybrid", F.Y, F.codes)
    cfg_hyb = dict(L.CFGS["hybrid_v2"])
    preds_h, _, _ = L.backtest(ch_hyb, cfg_hyb)
    _, chosen_h, comb_h = L.evaluate(ch_hyb, preds_h, "hybrid_v2", c_route=True)
    preds_h["CHAMPION"] = comb_h
    final_h = _fit_channel_final(ch_hyb, cfg_hyb, targets, last, chosen=chosen_h, raw_preds_for_bias=None)

    b2b_Y, b2b_codes = C.RK["b2b"]
    ch_b2b = L.Channel("b2b", b2b_Y, b2b_codes)
    cfg_b2b_base = dict(L.CFGS["b2b_v2"])

    b2b_runs = {}
    # Variant 1: base b2b_v2 (18m half-life)
    raw_cfg_base = {k: v for k, v in cfg_b2b_base.items() if k != "bias_damp"}
    raw_b_base, _, _ = L.backtest(ch_b2b, raw_cfg_base)
    preds_b_base, _, _ = L.backtest(ch_b2b, cfg_b2b_base)
    _, chosen_b_base, comb_b_base = L.evaluate(ch_b2b, preds_b_base, "b2b_v2", c_route=True)
    preds_b_base["CHAMPION"] = comb_b_base
    final_b_base = _fit_channel_final(
        ch_b2b, cfg_b2b_base, targets, last, chosen=chosen_b_base, raw_preds_for_bias=raw_b_base
    )
    b2b_runs["base"] = (preds_b_base, final_b_base)

    # Variant 2: b2b_v2 with 9m recency half-life
    cfg_b2b_9m = {**cfg_b2b_base, "recency_half_life": 9.0}
    raw_cfg_9m = {k: v for k, v in cfg_b2b_9m.items() if k != "bias_damp"}
    raw_b_9m, _, _ = L.backtest(ch_b2b, raw_cfg_9m)
    preds_b_9m, _, _ = L.backtest(ch_b2b, cfg_b2b_9m)
    _, chosen_b_9m, comb_b_9m = L.evaluate(ch_b2b, preds_b_9m, "b2b_9m", c_route=True)
    preds_b_9m["CHAMPION"] = comb_b_9m
    final_b_9m = _fit_channel_final(
        ch_b2b, cfg_b2b_9m, targets, last, chosen=chosen_b_9m, raw_preds_for_bias=raw_b_9m
    )
    b2b_runs["recency_9m"] = (preds_b_9m, final_b_9m)

    # Variant 3: b2b_v2 with ex-post FX-shock scrubbing (/1.30 on >8% USD jump months)
    fx_mask = _fx_shock_mask()
    orig_hist = L.Channel.history

    def _hist_fx(self, cfg):
        yh = orig_hist(self, cfg)
        if self.name == "b2b" and cfg.get("fx_scrub"):
            yh = yh.copy()
            yh[fx_mask] = yh[fx_mask] / 1.30
        return yh

    L.Channel.history = _hist_fx
    try:
        cfg_b2b_fx = {**cfg_b2b_base, "fx_scrub": True}
        raw_cfg_fx = {k: v for k, v in cfg_b2b_fx.items() if k != "bias_damp"}
        raw_b_fx, _, _ = L.backtest(ch_b2b, raw_cfg_fx)
        preds_b_fx, _, _ = L.backtest(ch_b2b, cfg_b2b_fx)
        _, chosen_b_fx, comb_b_fx = L.evaluate(ch_b2b, preds_b_fx, "b2b_fx", c_route=True)
        preds_b_fx["CHAMPION"] = comb_b_fx
        final_b_fx = _fit_channel_final(
            ch_b2b, cfg_b2b_fx, targets, last, chosen=chosen_b_fx, raw_preds_for_bias=raw_b_fx
        )
        b2b_runs["fx_scrub"] = (preds_b_fx, final_b_fx)
    finally:
        L.Channel.history = orig_hist

    all_codes = sorted(set(ch_hyb.codes) | set(ch_b2b.codes))
    hyb_pos = {c: i for i, c in enumerate(ch_hyb.codes)}
    b2b_pos = {c: i for i, c in enumerate(ch_b2b.codes)}

    models_meta = []
    for spec in MODEL_SPECS:
        pb, fb = b2b_runs[spec["b2b_variant"]]
        ph_arr = preds_h[spec["hyb_key"]]
        pb_arr = pb[spec["b2b_key"]]
        sc = _combined_metrics(ch_hyb, ph_arr, ch_b2b, pb_arr, all_codes)

        fh_arr = final_h[spec["hyb_key"]]
        fb_arr = fb[spec["b2b_key"]]
        tot_h = float(fh_arr.sum())
        tot_b = float(fb_arr.sum())
        models_meta.append({
            "id": spec["id"],
            "name_fa": spec["name_fa"],
            "short_label": spec["short_label"],
            "description": spec["description"],
            "is_live_champion": spec["is_live_champion"],
            **sc,
            "total_4m_hybrid": round(tot_h, 0),
            "total_4m_b2b": round(tot_b, 0),
            "total_4m_demand": round(tot_h + tot_b, 0),
        })

    models_meta.sort(key=lambda m: (m["combined_3m_wape"], m["combined_3m_tol_wape"]))
    for rank, m in enumerate(models_meta, start=1):
        m["rank"] = rank

    # Enrich SKU metadata from live plan.json (plus goods fallback)
    plan_rows = {}
    if PLAN_PATH.is_file():
        plan_doc = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
        plan_rows = {str(r["code"]): r for r in plan_doc.get("products", [])}
    goods = load_goods(ROOT_DIR / "forecast" / "data")

    products_out = []
    zeros_4 = [0.0, 0.0, 0.0, 0.0]
    for code in all_codes:
        hi = hyb_pos.get(code)
        bi = b2b_pos.get(code)
        preds_sku = {}
        any_positive = False
        champ_4m = 0.0
        for spec in MODEL_SPECS:
            _, fb = b2b_runs[spec["b2b_variant"]]
            fh_arr = final_h[spec["hyb_key"]]
            fb_arr = fb[spec["b2b_key"]]
            h_vec = _finite_list(fh_arr[:, hi]) if hi is not None else list(zeros_4)
            b_vec = _finite_list(fb_arr[:, bi]) if bi is not None else list(zeros_4)
            tot_vec = round(sum(h_vec) + sum(b_vec), 1)
            if tot_vec > 0:
                any_positive = True
            if spec["id"] == "champion_v2":
                champ_4m = tot_vec
            preds_sku[spec["id"]] = {"h": h_vec, "b": b_vec}

        pr = plan_rows.get(code, {})
        if not any_positive and not pr.get("has_forecast"):
            continue
        g_row = goods.loc[code] if code in goods.index else None
        name = str(pr.get("name") or (g_row["name"] if g_row is not None and pd.notna(g_row["name"]) else "") or "")
        brand = str(pr.get("brand") or (g_row["brand"] if g_row is not None and pd.notna(g_row["brand"]) else "") or "")
        category = str(pr.get("category") or (g_row["category"] if g_row is not None and pd.notna(g_row["category"]) else "") or "")
        stock = float(pr.get("total_stock") or ((pr.get("factory_stock_1_4") or 0.0) + (pr.get("branch_stock") or 0.0)) or 0.0)
        annual_base = float(pr.get("annual_base") or 0.0)
        products_out.append({
            "code": code,
            "name": name,
            "brand": brand,
            "category": category,
            "hybrid_class": str(pr.get("hybrid_class") or "—"),
            "b2b_class": str(pr.get("b2b_class") or "—"),
            "stock": round(stock, 1),
            "annual_base": round(annual_base, 1),
            "preds": preds_sku,
            "_sort": champ_4m,
        })

    products_out.sort(key=lambda r: (r["_sort"], r["annual_base"]), reverse=True)
    for row in products_out:
        row.pop("_sort", None)

    payload = {
        "closed_month": closed_label,
        "months": target_labels,
        "generated_at": datetime.now(TEHRAN).isoformat(timespec="seconds"),
        "sku_count": len(products_out),
        "models": models_meta,
        "products": products_out,
    }
    write_json(OUT_PATH, payload)
    size_mb = OUT_PATH.stat().st_size / (1024 * 1024)
    F.log(f"Wrote {OUT_PATH} ({size_mb:.2f} MB, {len(products_out)} products, {len(models_meta)} models)")
    for m in models_meta:
        F.log(
            f"  #{m['rank']:2d} {m['id']:22s} | comb3m={m['combined_3m_wape']*100:5.2f}% "
            f"(tol={m['combined_3m_tol_wape']*100:5.2f}%) | hyb3m={m['hybrid_3m_wape']*100:5.2f}% "
            f"| b2b3m={m['b2b_3m_wape']*100:5.2f}% | 1m={m['combined_1m_wape']*100:5.2f}% "
            f"| bias={m['combined_bias']*100:+5.2f}% | 4m_tot={m['total_4m_demand']:,.0f}"
        )


if __name__ == "__main__":
    main()
