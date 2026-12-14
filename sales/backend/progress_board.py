"""گزارش روند پیشرفت فروش (چند ساله، ماه به ماه، به تفکیک واحد/برند/شهر-شعبه) و داده‌های تابلوی نمای کلی TV.

نکته امنیتی: در خروجی تابلوی TV هیچ مقدار حقوق، پورسانت یا نرخ پورسانت برگردانده نمی‌شود.
"""
from __future__ import annotations

import json
import math
import os
import pickle
import re
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import commission as K
import rahkaran_export as RE
import rahkaran_sales as RS
import rk_commission as RKC
import sql_source

TOMAN_M = 1e7  # ریال ← میلیون تومان
WHOLESALE_INVOICE = K.WHOLESALE_INVOICE  # ۷۰۰ میلیون تومان (۷۰۰۰ میلیون ریال)

UNIT_ORDER = ["hybrid", "b2b", "chain", "online", "export"]
UNIT_LABELS = {
    "hybrid": "هیبرید",
    "b2b": "نمایندگان B2B",
    "chain": "فروش زنجیره‌ای",
    "online": "فروش آنلاین",
    "export": "فروش صادراتی",
}
MONTH_NAMES = [
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
]


def _norm_text(s: Any) -> str:
    s = str(s or "").replace("ي", "ی").replace("ك", "ک").replace("\xa0", " ").replace("‌", " ")
    return re.sub(r"\s+", " ", s).strip()


def _unit_of_karamad_branch(branch: Any) -> str:
    b = _norm_text(branch)
    if "زنجیر" in b:
        return "chain"
    if "اینترنت" in b or "آنلاین" in b:
        return "online"
    return "hybrid"


def _status(ach: float | None, pace: float | None) -> str:
    if ach is None:
        return "none"
    if ach >= 1:
        return "landed"
    if pace is not None and pace >= 1:
        return "ontrack"
    if pace is not None and pace >= 0.9:
        return "behind"
    return "late"


def _div(a: float, b: float) -> float | None:
    return float(a) / float(b) if b and b > 0 else None


def _clean_num(v: Any) -> float:
    if v is None:
        return 0.0
    try:
        f = float(v)
        return 0.0 if (np.isnan(f) or np.isinf(f)) else f
    except (TypeError, ValueError):
        return 0.0


# ---------------------------------------------------------------- نمودارهای پیشرفت فروش
CACHE_FILE = Path(__file__).resolve().parent.parent / "data" / "cache" / "sales_progress_agg.pkl"
DISK_CACHE_VERSION = 2
AGG_COLS = ["net", "net_vat", "gross", "qty"]
_PROGRESS_LOCK = threading.Lock()
_PROGRESS_CACHE: dict[str, Any] = {"key": None, "df": None, "avail_years": []}


def _load_disk_cache() -> dict[str, pd.DataFrame]:
    try:
        if CACHE_FILE.is_file():
            with CACHE_FILE.open("rb") as f:
                obj = pickle.load(f)
            if isinstance(obj, dict) and obj.get("version") == DISK_CACHE_VERSION:
                parts = obj.get("parts") or {}
                return {k: v for k, v in parts.items() if isinstance(v, pd.DataFrame)}
    except Exception:  # noqa: BLE001
        pass
    return {}


def _save_disk_cache(parts: dict[str, pd.DataFrame]):
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_FILE.with_suffix(".tmp")
        with tmp.open("wb") as f:
            pickle.dump({"version": DISK_CACHE_VERSION, "parts": parts}, f)
        tmp.replace(CACHE_FILE)
    except Exception:  # noqa: BLE001
        pass


def _finalize_part(df: pd.DataFrame) -> pd.DataFrame:
    if not len(df):
        return pd.DataFrame(columns=["unit", "year", "mm", "brand", "branch", *AGG_COLS])
    df = df[df["month"].str.match(r"^\d{4}/\d{2}$", na=False)].copy()
    df["year"] = df["month"].str[:4]
    df["mm"] = df["month"].str[5:7]
    return df.groupby(["unit", "year", "mm", "brand", "branch"], observed=True)[AGG_COLS].sum().reset_index()


def _map_unique(series: pd.Series, fn) -> pd.Series:
    uniq = series.dropna().unique().tolist()
    mp = {v: fn(v) for v in uniq}
    return series.map(mp)


def _unique_product_brands(df: pd.DataFrame) -> pd.Series:
    pairs = df[["product_code", "product"]].drop_duplicates("product_code")
    b = RE.brands_for(pairs["product_code"], pairs["product"]).fillna("")
    mp = dict(zip(pairs["product_code"], b))
    return df["product_code"].map(mp).fillna("")


def _build_unified_agg(data: dict | None, rk_b2b: dict | None, rk_export: dict | None) -> tuple[pd.DataFrame, list[str]]:
    """تجمیع سریع سطرهای کارآمد و راهکاران در سطح (unit, year, mm, brand, branch) همراه با کش دیسک برای شروع سرد."""
    fresh: dict[str, pd.DataFrame] = {}

    if data is not None and data.get("sales") is not None and len(data["sales"]):
        s = data["sales"]
        # تجمیع اولیه روی ستون‌های خام، سپس نرمال‌سازی روی کلیدهای یکتا (ده‌ها برابر سریع‌تر)
        src = s.assign(_m=s["date"].astype(str).str[:7], net_vat=s["payable"] if "payable" in s.columns else s["net"])
        raw_g = (
            src.groupby(["_m", "branch", "brand"], observed=True)[AGG_COLS]
            .sum()
            .reset_index()
        )
        raw_g["unit"] = _map_unique(raw_g["branch"], _unit_of_karamad_branch)
        raw_g["branch"] = _map_unique(raw_g["branch"], K.bkey)
        raw_g["brand"] = _map_unique(raw_g["brand"].astype(str), _norm_text)
        raw_g["brand"] = raw_g["brand"].where(raw_g["brand"].ne("") & raw_g["brand"].ne("نامشخص"), "سایر")
        fresh["karamad"] = _finalize_part(raw_g.rename(columns={"_m": "month"})[["unit", "month", "brand", "branch", *AGG_COLS]])

    if rk_b2b is not None and rk_b2b.get("lines") is not None and len(rk_b2b["lines"]):
        ln = rk_b2b["lines"]
        # مطابق rahkaran_sales.py: برگشتی‌ها از فروش خالص و تعداد B2B کسر نمی‌شوند (فقط kind == "S")
        ln = ln[ln["kind"].eq("S")]
        if len(ln):
            cust = rk_b2b["customers"].drop_duplicates("code").set_index("code")
            net_v = ln["net"].astype(float).values
            tmp = pd.DataFrame({
                "_m": ln["date"].astype(str).str[:7].values,
                "code": ln["code"].values,
                "product_code": ln["product_code"].values,
                "net": net_v,
                "net_vat": net_v,
                "gross": ln["gross"].astype(float).values,
                "qty": ln["qty"].astype(float).values,
            })
            prod_names = ln[["product_code", "product"]].drop_duplicates("product_code").set_index("product_code")["product"]
            g = tmp.groupby(["_m", "code", "product_code"], observed=True)[AGG_COLS].sum().reset_index()
            g["product"] = g["product_code"].map(prod_names).fillna("")
            p_brand = _unique_product_brands(g)
            c_brand = g["code"].map(cust["brand"]).fillna("")
            brand_v = p_brand.where(p_brand.ne("") & p_brand.ne(RS.OTHER), c_brand)
            brand_v = _map_unique(brand_v, _norm_text)
            brand_v = brand_v.where(brand_v.ne(""), "سایر")
            prov = _map_unique(g["code"].map(cust["province"]).fillna(""), _norm_text)
            city = _map_unique(g["code"].map(cust["city"]).fillna(""), _norm_text)
            branch_v = prov.where(prov.ne(""), city)
            branch_v = branch_v.where(branch_v.ne(""), "نمایندگان B2B")
            fresh["b2b"] = _finalize_part(pd.DataFrame({
                "unit": "b2b",
                "month": g["_m"].values,
                "brand": brand_v.values,
                "branch": branch_v.values,
                "net": g["net"].values,
                "net_vat": g["net_vat"].values,
                "gross": g["gross"].values,
                "qty": g["qty"].values,
            }))

    if rk_export is not None and rk_export.get("lines") is not None and len(rk_export["lines"]):
        ln = rk_export["lines"]
        ln = ln[ln["kind"].eq("S")]
        if len(ln):
            cust = rk_export["customers"].drop_duplicates("code").set_index("code")
            rate = (
                pd.to_numeric(ln["rial_rate"], errors="coerce").fillna(1.0)
                if "rial_rate" in ln.columns
                else pd.Series(1.0, index=ln.index)
            )
            net_v = ln["net"].astype(float).values * rate.values
            tmp = pd.DataFrame({
                "_m": ln["date"].astype(str).str[:7].values,
                "code": ln["code"].values,
                "product_code": ln["product_code"].values,
                "net": net_v,
                "net_vat": net_v,
                "gross": ln["gross"].astype(float).values * rate.values,
                "qty": ln["qty"].astype(float).values,
            })
            prod_names = ln[["product_code", "product"]].drop_duplicates("product_code").set_index("product_code")["product"]
            g = tmp.groupby(["_m", "code", "product_code"], observed=True)[AGG_COLS].sum().reset_index()
            g["product"] = g["product_code"].map(prod_names).fillna("")
            p_brand = _unique_product_brands(g)
            c_brand = g["code"].map(cust["account"]).fillna("")
            brand_v = p_brand.where(p_brand.ne("") & p_brand.ne(RS.OTHER), c_brand)
            brand_v = _map_unique(brand_v, _norm_text)
            brand_v = brand_v.where(brand_v.ne(""), "سایر")
            country = _map_unique(g["code"].map(cust["country"]).fillna(""), _norm_text)
            country = country.where(country.ne(""), "صادرات")
            fresh["export"] = _finalize_part(pd.DataFrame({
                "unit": "export",
                "month": g["_m"].values,
                "brand": brand_v.values,
                "branch": country.values,
                "net": g["net"].values,
                "net_vat": g["net_vat"].values,
                "gross": g["gross"].values,
                "qty": g["qty"].values,
            }))

    disk = _load_disk_cache()
    merged = {**disk, **fresh}
    if fresh and any(k in fresh for k in ("karamad", "b2b", "export")):
        _save_disk_cache(merged)

    frames = [v for v in merged.values() if v is not None and len(v)]
    if not frames:
        empty = pd.DataFrame(columns=["unit", "year", "mm", "brand", "branch", *AGG_COLS])
        return empty, []

    agg = pd.concat(frames, ignore_index=True)
    agg = agg.groupby(["unit", "year", "mm", "brand", "branch"], observed=True)[AGG_COLS].sum().reset_index()
    avail_years = sorted(agg["year"].unique().tolist()) if len(agg) else []
    return agg, avail_years


def warm_progress_cache(data: dict | None, rk_b2b: dict | None, rk_export: dict | None, cache_key: tuple | None):
    """پیش‌گرمایش کش رم و دیسک هنگام شروع سرور تا اولین بازدید بدون مکث باشد."""
    _get_unified_agg(data, rk_b2b, rk_export, cache_key)


def _get_unified_agg(data: dict | None, rk_b2b: dict | None, rk_export: dict | None, cache_key: tuple | None) -> tuple[pd.DataFrame, list[str]]:
    if cache_key is not None:
        with _PROGRESS_LOCK:
            if _PROGRESS_CACHE["key"] == cache_key and _PROGRESS_CACHE["df"] is not None:
                return _PROGRESS_CACHE["df"], _PROGRESS_CACHE["avail_years"]
    agg, avail_years = _build_unified_agg(data, rk_b2b, rk_export)
    if cache_key is not None:
        with _PROGRESS_LOCK:
            _PROGRESS_CACHE.update({"key": cache_key, "df": agg, "avail_years": avail_years})
    return agg, avail_years


def _breakdown(df: pd.DataFrame, col: str, years: list[str], metric_col: str, comp_mms: set[str], label_map: dict[str, str] | None = None) -> list[dict]:
    if not len(df) or not years:
        return []
    cur_y = years[-1]
    prev_y = years[-2] if len(years) >= 2 else None
    g = df[df["year"].isin(years)].groupby([col, "year"], observed=True)[metric_col].sum().unstack(fill_value=0.0)
    comp = (
        df[df["year"].isin(years) & df["mm"].isin(comp_mms)].groupby([col, "year"], observed=True)[metric_col].sum().unstack(fill_value=0.0)
        if comp_mms else g
    )
    cur_total = float(g[cur_y].sum()) if cur_y in g.columns else 0.0
    rows = []
    for k, row in g.iterrows():
        vals = {y: _clean_num(row[y]) if y in g.columns else 0.0 for y in years}
        c_cur = _clean_num(comp.at[k, cur_y]) if (k in comp.index and cur_y in comp.columns) else 0.0
        c_prev = _clean_num(comp.at[k, prev_y]) if (prev_y and k in comp.index and prev_y in comp.columns) else 0.0
        yoy = (c_cur - c_prev) / c_prev if (prev_y and c_prev > 0) else None
        rows.append({
            "key": str(k),
            "label": label_map.get(str(k), str(k)) if label_map else str(k),
            "values": vals,
            "cur": vals.get(cur_y, 0.0),
            "prev": vals.get(prev_y, 0.0) if prev_y else None,
            "yoy": yoy,
            "share": (vals.get(cur_y, 0.0) / cur_total) if cur_total > 0 else None,
        })
    rows.sort(key=lambda r: -r["cur"])
    return rows


def sales_progress(
    data: dict | None,
    rk_b2b: dict | None,
    rk_export: dict | None,
    years: list[str] | None = None,
    months: list[str] | None = None,
    metric: str = "rial",
    vat: bool = True,
    units: list[str] | None = None,
    brands: list[str] | None = None,
    branches: list[str] | None = None,
    cache_key: tuple | None = None,
    warming_rahkaran: bool = False,
) -> dict:
    """پیشرفت فروش با فیلترهای سال، ماه‌به‌ماه، ریالی/تعدادی، برند، شهر/شعبه و واحد."""
    df, avail_years = _get_unified_agg(data, rk_b2b, rk_export, cache_key)
    net_col = "net_vat" if (vat and "net_vat" in df.columns) else "net"
    metric_col = "qty" if metric == "qty" else ("gross" if metric == "gross" else net_col)

    sel_years = [y for y in (years or []) if y in avail_years]
    if not sel_years:
        sel_years = avail_years[-2:] if len(avail_years) >= 2 else avail_years
    sel_years = sorted(set(sel_years))

    # فهرست گزینه‌های فیلتر بر اساس همه داده‌ها (مرتب‌شده بر حسب فروش سال اخیر)
    latest_y = sel_years[-1] if sel_years else (avail_years[-1] if avail_years else None)
    rank_df = df[df["year"] == latest_y] if (latest_y and len(df)) else df

    unit_opts = [{"value": u, "label": UNIT_LABELS[u]} for u in UNIT_ORDER if u in set(df["unit"])]
    brand_totals = rank_df.groupby("brand", observed=True)[metric_col].sum().sort_values(ascending=False) if len(rank_df) else pd.Series(dtype=float)
    all_brands = list(brand_totals.index) + sorted(set(df["brand"].unique()) - set(brand_totals.index))
    brand_opts = [{"value": str(b), "label": str(b)} for b in all_brands if str(b)]

    br_meta = df.groupby(["branch", "unit"], observed=True)[metric_col].sum().reset_index().sort_values(metric_col, ascending=False) if len(df) else pd.DataFrame(columns=["branch", "unit", metric_col])
    br_seen: set[str] = set()
    branch_opts = []
    for r in br_meta.itertuples():
        b = str(r.branch)
        if b and b not in br_seen:
            br_seen.add(b)
            branch_opts.append({"value": b, "label": b, "group": UNIT_LABELS.get(r.unit, r.unit), "unit": r.unit})

    # اعمال فیلترها
    f = df
    if units:
        f = f[f["unit"].isin(units)]
    if brands:
        f = f[f["brand"].isin(brands)]
    if branches:
        f = f[f["branch"].isin(branches)]

    sel_months = [f"{int(m):02d}" for m in (months or []) if str(m).isdigit() and 1 <= int(m) <= 12]
    sel_months = sorted(set(sel_months))
    if sel_months:
        f = f[f["mm"].isin(sel_months)]

    # سری ۱۲ ماهه برای نمودار
    active_mms = sel_months if sel_months else [f"{i:02d}" for i in range(1, 13)]
    pivot = f[f["year"].isin(sel_years)].groupby(["mm", "year"], observed=True)[metric_col].sum().unstack(fill_value=0.0) if (len(f) and sel_years) else pd.DataFrame()

    cur_y = sel_years[-1] if sel_years else None
    prev_y = sel_years[-2] if len(sel_years) >= 2 else None

    # ماه‌هایی که در سال آخر واقعاً داده دارند (برای مقایسه هم‌وزن سالانه)
    comp_mms: set[str] = set()
    if cur_y and len(f):
        cur_f = f[f["year"] == cur_y]
        comp_mms = set(cur_f.groupby("mm")[metric_col].apply(lambda s: (s != 0).any()).loc[lambda x: x].index)

    present_pairs = set(zip(f["mm"], f["year"])) if len(f) else set()
    months_out = []
    for mm in active_mms:
        idx = int(mm) - 1
        vals = {y: _clean_num(pivot.at[mm, y]) if (mm in pivot.index and y in pivot.columns) else 0.0 for y in sel_years}
        has_data = {y: (mm, y) in present_pairs for y in sel_years}
        c_val = vals.get(cur_y, 0.0) if cur_y else None
        p_val = vals.get(prev_y, 0.0) if prev_y else None
        yoy = (c_val - p_val) / p_val if (cur_y and prev_y and p_val and p_val > 0 and has_data.get(cur_y)) else None
        months_out.append({
            "mm": mm,
            "name": MONTH_NAMES[idx],
            "values": vals,
            "has_data": has_data,
            "yoy": yoy,
        })

    totals = {y: _clean_num(f[f["year"] == y][metric_col].sum()) if len(f) else 0.0 for y in sel_years}
    comp_totals = {
        y: _clean_num(f[(f["year"] == y) & (f["mm"].isin(comp_mms))][metric_col].sum()) if (len(f) and comp_mms) else 0.0
        for y in sel_years
    }
    yoy_comp = (
        (comp_totals[cur_y] - comp_totals[prev_y]) / comp_totals[prev_y]
        if (cur_y and prev_y and comp_totals.get(prev_y, 0.0) > 0) else None
    )
    yoy_full = (
        (totals[cur_y] - totals[prev_y]) / totals[prev_y]
        if (cur_y and prev_y and totals.get(prev_y, 0.0) > 0) else None
    )

    return {
        "metric": metric,
        "vat": vat,
        "warming_rahkaran": warming_rahkaran,
        "available_years": avail_years,
        "selected_years": sel_years,
        "selected_months": sel_months,
        "comparable_months": sorted(comp_mms),
        "options": {"units": unit_opts, "brands": brand_opts, "branches": branch_opts},
        "months": months_out,
        "totals": totals,
        "comparable_totals": comp_totals,
        "yoy_growth": yoy_comp,
        "full_yoy_growth": yoy_full,
        "breakdowns": {
            "by_unit": _breakdown(f, "unit", sel_years, metric_col, comp_mms, UNIT_LABELS),
            "by_brand": _breakdown(f, "brand", sel_years, metric_col, comp_mms)[:40],
            "by_branch": _breakdown(f, "branch", sel_years, metric_col, comp_mms)[:50],
        },
    }


# ---------------------------------------------------------------- تابلوی نمای کلی TV
def _nominal_discount_rates(
    gross: float, promo: float, cash: float, mgmt: float,
) -> tuple[float | None, float | None, float | None]:
    """نرخ اسمی (پلکانی) تخفیف‌ها: پروموشن روی ناخالص، نقدی روی مانده پس از پروموشن، مدیریتی روی مانده پس از نقدی."""
    after_promo = max(gross - promo, 0.0)
    after_cash = max(after_promo - cash, 0.0)
    return _div(promo, gross), _div(cash, after_promo), _div(mgmt, after_cash)


def _karamad_quality_metrics(df: pd.DataFrame) -> dict:
    """۷ شاخص کیفیت فروش کارآمد بدون هرگونه پورسانت یا حقوق."""
    if df is None or not len(df):
        return {
            "gross": 0.0, "net": 0.0, "promo_pct": None, "cash_pct": None,
            "mgmt_pct": None, "wholesale_n": 0, "wholesale_gross": 0.0,
            "wholesale_pct": None, "return_pct": None, "qty": 0.0, "invoices": 0,
        }
    sales_only = df[~df["is_return"]]
    rets = df[df["is_return"]]
    sales_gross = float(sales_only["gross"].sum())
    sales_net = float(sales_only["net"].sum())
    returns_net = float(-rets["net"].sum())
    gross = float(df["gross"].sum())
    net = float(df["net"].sum())
    promo_disc = float(sales_only["vol_disc"].sum()) if "vol_disc" in sales_only else 0.0
    cash_disc = float(sales_only["cash_disc"].sum()) if "cash_disc" in sales_only else 0.0
    mgmt_disc = float(sales_only["mgmt_disc"].sum()) if "mgmt_disc" in sales_only else 0.0

    if len(sales_only):
        inv = sales_only.groupby("inv_id")["gross"].sum()
        big = inv[inv > WHOLESALE_INVOICE]
        ws_n = int(len(big))
        ws_gross = float(big.sum())
        inv_n = int(len(inv))
    else:
        ws_n, ws_gross, inv_n = 0, 0.0, 0

    promo_pct, cash_pct, mgmt_pct = _nominal_discount_rates(sales_gross, promo_disc, cash_disc, mgmt_disc)
    return {
        "gross": gross / TOMAN_M,
        "net": net / TOMAN_M,
        "promo_pct": promo_pct,
        "cash_pct": cash_pct,
        "mgmt_pct": mgmt_pct,
        "wholesale_n": ws_n,
        "wholesale_gross": ws_gross / TOMAN_M,
        "wholesale_pct": _div(ws_gross, sales_gross),
        "return_pct": _div(returns_net, sales_net),
        "qty": float(df["qty"].sum()),
        "invoices": inv_n,
    }


PENALTIES_FILE = Path(__file__).resolve().parent.parent / "data" / "tv_penalties.json"
UNIT_TARGETS_FILE = Path(__file__).resolve().parent.parent / "data" / "tv_unit_targets.json"
TV_TARGET_UNITS = ("hybrid", "b2b", "chain", "online", "export")
_UNIT_TARGETS_LOCK = threading.Lock()


def _load_month_json(path: Path, month: str) -> dict:
    """خواندن بخش ماه جاری از فایل JSON اختیاری (پشتیبانی از 1405/09 و 1405-09)."""
    try:
        if not path.is_file():
            return {}
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            return {}
        node = raw.get(month) or raw.get(month.replace("/", "-")) or {}
        return node if isinstance(node, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _load_channel_penalties(month: str) -> dict:
    """خواندن جریمه‌های ماهانه زنجیره‌ای و آنلاین از sales/data/tv_penalties.json در صورت وجود."""
    return _load_month_json(PENALTIES_FILE, month)


def _load_unit_targets(month: str) -> dict:
    """خواندن تارگت ناخالص ماهانه ۵ واحد فروش (hybrid، b2b، chain، online، export به میلیون تومان)."""
    with _UNIT_TARGETS_LOCK:
        return _load_month_json(UNIT_TARGETS_FILE, month)


def save_unit_targets(month: str, targets: dict[str, Any]) -> dict[str, float]:
    """ذخیره اتمیک تارگت ماهانه ۵ واحد فروش در sales/data/tv_unit_targets.json (میلیون تومان)."""
    month = str(month or "").strip().replace("-", "/")[:7]
    if not re.fullmatch(r"\d{4}/\d{2}", month):
        raise ValueError("فرمت ماه نامعتبر است (نمونه معتبر: 1405/09).")
    if not isinstance(targets, dict):
        raise ValueError("ساختار تارگت‌ها نامعتبر است.")

    with _UNIT_TARGETS_LOCK:
        all_data: dict[str, Any] = {}
        if UNIT_TARGETS_FILE.is_file():
            try:
                loaded = json.loads(UNIT_TARGETS_FILE.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    all_data = loaded
            except Exception:  # noqa: BLE001
                all_data = {}

        alt_key = month.replace("/", "-")
        raw_cur = all_data.get(month) or all_data.get(alt_key) or {}
        cur_map: dict[str, float] = {}
        if isinstance(raw_cur, dict):
            for k in TV_TARGET_UNITS:
                v = raw_cur.get(k)
                if v not in (None, "", 0):
                    try:
                        fv = float(v)
                        if math.isfinite(fv) and fv > 0:
                            cur_map[k] = round(fv, 1)
                    except (TypeError, ValueError):
                        pass

        for k in TV_TARGET_UNITS:
            if k not in targets:
                continue
            val = targets[k]
            if val is None or (isinstance(val, str) and not val.strip()):
                cur_map.pop(k, None)
                continue
            try:
                fv = float(val)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"مقدار تارگت واحد «{k}» معتبر نیست.") from exc
            if not math.isfinite(fv) or fv < 0:
                raise ValueError(f"مقدار تارگت واحد «{k}» باید مثبت باشد.")
            if fv == 0:
                cur_map.pop(k, None)
            else:
                cur_map[k] = round(fv, 1)

        all_data.pop(alt_key, None)
        if cur_map:
            all_data[month] = cur_map
        else:
            all_data.pop(month, None)

        UNIT_TARGETS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = UNIT_TARGETS_FILE.with_name(f"{UNIT_TARGETS_FILE.name}.{os.getpid()}.tmp")
        tmp_path.write_text(json.dumps(all_data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, UNIT_TARGETS_FILE)
        return dict(cur_map)


_CHAIN_SHORT_BY_CODE = {
    "14900123": "هایپر می",
    "14900002": "سپه",
    "14900005": "هایپر استار",
    "14900158": "شهروند",
    "14200017": "نجم",
    "14900143": "مایا",
    "14900146": "هایپر فامیلی",
    "14900144": "بهشتی",
    "14900159": "افق آریا",
}
_CHAIN_SHORT_PATTERNS = (
    ("امرتات", "هایپر می"),
    ("سپه", "سپه"),
    ("ماف", "هایپر استار"),
    ("شهروند", "شهروند"),
    ("نجم", "نجم"),
    ("بعلاوه یک", "مایا"),
    ("فامیلی", "هایپر فامیلی"),
    ("بهشتی", "بهشتی"),
    ("افق آریا", "افق آریا"),
    ("اسپار", "اسپار"),
    ("جانبو", "جانبو"),
)


def _chain_short_name(name: str, cust_code: str = "") -> str | None:
    """نام کوتاه یا برند معروف زنجیره‌ای برای نمایش داخل پرانتز."""
    clean = _norm_text(name)
    if "(" in clean:
        return None
    if cust_code and cust_code in _CHAIN_SHORT_BY_CODE:
        return _CHAIN_SHORT_BY_CODE[cust_code]
    for pat, short in _CHAIN_SHORT_PATTERNS:
        if pat in clean:
            return short
    return None


def _karamad_channel_page(
    sales: pd.DataFrame,
    month: str,
    today: str | None,
    keyword_re: str,
    label: str,
    penalties: dict | None = None,
) -> dict:
    """صفحه زنجیره‌ای یا آنلاین برای تابلوی TV (گروه‌بندی بر اساس مشتری و فروشنده)."""
    ms = (
        sales[sales["date"].str.startswith(month) & sales["branch"].map(lambda b: bool(re.search(keyword_re, _norm_text(b))))]
        if len(sales) else sales
    )
    summary = _karamad_quality_metrics(ms)

    raw_by_cust = (penalties or {}).get("by_customer") if isinstance(penalties, dict) else None
    by_cust = {
        _norm_text(k): float(v)
        for k, v in (raw_by_cust or {}).items()
        if v is not None
    }
    raw_tot = (penalties or {}).get("total") if isinstance(penalties, dict) else None
    if raw_tot is not None:
        summary["penalty"] = float(raw_tot)
    elif by_cust:
        summary["penalty"] = sum(by_cust.values())
    else:
        summary["penalty"] = None

    # رشد نسبت به مدت مشابه سال قبل
    ly_m = f"{int(month[:4]) - 1}{month[4:]}"
    ly = (
        sales[sales["date"].str.startswith(ly_m) & sales["branch"].map(lambda b: bool(re.search(keyword_re, _norm_text(b))))]
        if len(sales) else sales
    )
    if today and month == today[:7]:
        ly = ly[ly["date"].str[8:] <= today[8:]]
    ly_net = float(ly["net"].sum()) / TOMAN_M if len(ly) else 0.0
    summary["yoy_growth"] = ((summary["net"] - ly_net) / ly_net) if ly_net > 0 else None
    summary["label"] = label

    is_chain = "زنجیر" in keyword_re
    rows = []
    seen_names: set[str] = set()
    if len(ms):
        group_col = "customer" if ms["customer"].nunique() >= ms["seller"].nunique() else "seller"
        for name, grp in ms.groupby(group_col, observed=True):
            m = _karamad_quality_metrics(grp)
            branch_name = _norm_text(grp["branch"].iloc[0])
            clean_name = _norm_text(name)
            seen_names.add(clean_name)
            cust_code = str(grp["customer_code"].iloc[0] or "").strip() if ("customer_code" in grp.columns and group_col == "customer") else ""
            short = _chain_short_name(clean_name, cust_code) if is_chain else None
            ly_g = ly[ly[group_col] == name] if len(ly) else pd.DataFrame()
            ly_g_net = float(ly_g["net"].sum()) / TOMAN_M if len(ly_g) else 0.0
            rows.append({
                "name": clean_name,
                **({"short": short} if short else {}),
                "sub": branch_name,
                "yoy_growth": ((m["net"] - ly_g_net) / ly_g_net) if ly_g_net > 0 else None,
                "penalty": by_cust.get(clean_name),
                "inactive": False,
                **m,
            })
        rows.sort(key=lambda r: -r["gross"])

    if is_chain and len(sales):
        all_ch = sales[sales["branch"].map(lambda b: bool(re.search(keyword_re, _norm_text(b))))]
        if "is_sample" in all_ch.columns:
            all_ch = all_ch[~all_ch["is_sample"]]
        idle_rows = []
        if len(all_ch) and "customer" in all_ch.columns:
            for name, grp in all_ch.groupby("customer", observed=True):
                clean_name = _norm_text(name)
                if not clean_name or "نمونه کالا" in clean_name or clean_name in seen_names:
                    continue
                seen_names.add(clean_name)
                branch_name = _norm_text(grp["branch"].iloc[0])
                cust_code = str(grp["customer_code"].iloc[0] or "").strip() if "customer_code" in grp.columns else ""
                short = _chain_short_name(clean_name, cust_code)
                ly_g = ly[ly["customer"] == name] if (len(ly) and "customer" in ly.columns) else pd.DataFrame()
                ly_g_net = float(ly_g["net"].sum()) / TOMAN_M if len(ly_g) else 0.0
                idle_rows.append({
                    "name": clean_name,
                    **({"short": short} if short else {}),
                    "sub": branch_name,
                    "yoy_growth": -1.0 if ly_g_net > 0 else None,
                    "penalty": by_cust.get(clean_name),
                    "inactive": True,
                    "_hist": float(grp["gross"].sum()),
                    "gross": 0.0,
                    "net": 0.0,
                    "promo_pct": None,
                    "cash_pct": None,
                    "mgmt_pct": None,
                    "wholesale_n": 0,
                    "wholesale_gross": 0.0,
                    "wholesale_pct": None,
                    "return_pct": None,
                    "qty": 0.0,
                    "invoices": 0,
                })
            idle_rows.sort(key=lambda r: (-r["_hist"], r["name"]))
            for r in idle_rows:
                r.pop("_hist", None)
        rows.extend(idle_rows)

    return {"summary": summary, "rows": rows[:50] if is_chain else rows[:30]}


def _export_idle_rows(cust_df: pd.DataFrame | None, active_names: set[str], hist_gross: dict[str, float], ly: Any) -> list[dict]:
    """فهرست یکتای مشتریان صادراتی بدون فعالیت در ماه جاری (یک سطر به ازای هر مشتری)."""
    if cust_df is None or not len(cust_df):
        return []
    grouped: dict[tuple[str, str], dict] = {}
    for info in cust_df.itertuples():
        code = str(getattr(info, "code", "") or "").strip()
        short_raw = str(getattr(info, "short", "") or getattr(info, "name", "") or code)
        short = _norm_text(short_raw)
        if not short or short in active_names:
            continue
        country = _norm_text(getattr(info, "country", "") or "")
        entry = grouped.setdefault((short, country), {"hist": 0.0, "ly": 0.0})
        entry["hist"] += float(hist_gross.get(code, 0.0))
        if ly is not None and len(ly):
            entry["ly"] += float(ly.get(code, 0.0))

    idle = []
    for (short, country), stats in grouped.items():
        idle.append({
            "name": short,
            "sub": country,
            "gross": 0.0,
            "net": 0.0,
            "gross_usd": 0.0,
            "net_usd": 0.0,
            "promo_pct": None,
            "cash_pct": None,
            "mgmt_pct": None,
            "wholesale_n": 0,
            "wholesale_gross": 0.0,
            "wholesale_pct": None,
            "return_pct": None,
            "qty": 0.0,
            "invoices": 0,
            "yoy_growth": -1.0 if stats["ly"] > 0 else None,
            "inactive": True,
            "_hist": stats["hist"],
        })
    idle.sort(key=lambda r: (-r["_hist"], r["name"]))
    for r in idle:
        r.pop("_hist", None)
    return idle


def _rahkaran_board_page(snap: dict | None, channel: str, month: str, label: str) -> dict:
    """صفحه B2B یا صادرات برای تابلوی TV، فقط با فیلدهای مجاز (بدون پورسانت و نرخ)."""
    empty_sum = {
        "label": label, "gross": 0.0, "net": 0.0, "promo_pct": None, "cash_pct": None,
        "mgmt_pct": None, "wholesale_n": 0, "wholesale_gross": 0.0, "wholesale_pct": None,
        "return_pct": None, "qty": 0.0, "invoices": 0, "yoy_growth": None,
    }
    if channel == "export":
        empty_sum.update({"gross_usd": 0.0, "net_usd": 0.0})
    if snap is None or snap.get("lines") is None or not len(snap["lines"]):
        if channel == "export":
            try:
                cust_df = snap.get("customers") if (snap and snap.get("customers") is not None and len(snap["customers"])) else RE.customers()
            except Exception:  # noqa: BLE001
                cust_df = None
            return {"summary": empty_sum, "rows": _export_idle_rows(cust_df, set(), {}, {})[:80]}
        return {"summary": empty_sum, "rows": []}

    rial = channel == "export"
    df, today = snap["lines"], snap["today"]
    ms = RKC.months(df, today)
    target_month = month if month in ms else (month if df["date"].str[:7].eq(month).any() else today[:7])
    g = RKC._aggregate(df, target_month, rial)
    ly = RKC._ly(df, target_month, today, rial)
    cust_df = snap["customers"]
    if (cust_df is None or not len(cust_df)) and rial:
        try:
            cust_df = RE.customers()
        except Exception:  # noqa: BLE001
            cust_df = pd.DataFrame(columns=["code", "name", "short", "country"])
    cust = cust_df.drop_duplicates("code").set_index("code")

    rows = []
    tot_gross = tot_inv_net = tot_net = tot_cash = tot_mgmt = tot_tax = tot_returns = 0.0
    tot_ws_gross = tot_qty = tot_gross_usd = tot_net_usd = tot_ly_net = 0.0
    tot_ws_n = tot_inv = 0

    for code, a in g.iterrows():
        info = cust.loc[code] if code in cust.index else {}
        gross = float(a.get("gross", 0.0))
        inv_net = float(a.get("net", 0.0))
        cash = float(a.get("cash", 0.0))
        mgmt = float(a.get("mgmt", 0.0))
        tax = float(a.get("tax", 0.0))
        returns = float(a.get("returns", 0.0))
        net = inv_net - returns
        promo = max(gross + tax - inv_net - cash - mgmt, 0.0) if gross > 0 else 0.0
        ws_n = int(a.get("wholesale_n", 0))
        ws_gross = float(a.get("wholesale_gross", 0.0))
        ly_net = float(ly.get(code, 0.0))

        tot_gross += gross
        tot_inv_net += inv_net
        tot_net += net
        tot_cash += cash
        tot_mgmt += mgmt
        tot_tax += tax
        tot_returns += returns
        tot_ws_gross += ws_gross
        tot_ws_n += ws_n
        tot_qty += float(a.get("qty", 0.0))
        tot_inv += int(a.get("invoices", 0))
        tot_ly_net += ly_net
        if rial:
            tot_gross_usd += float(a.get("gross_usd", 0.0))
            tot_net_usd += float(a.get("net_usd", 0.0))

        if gross == 0 and net == 0 and returns == 0:
            continue

        short = str(info.get("short", "") or info.get("name", code))
        sub = (
            f"{info.get('country', '')} · {info.get('account', '')}".strip(" ·")
            if rial else
            f"{info.get('province', '')} · {info.get('brand', '')}".strip(" ·")
        )
        promo_pct, cash_pct, mgmt_pct = _nominal_discount_rates(gross, promo, cash, mgmt)
        row = {
            "name": _norm_text(short),
            "sub": _norm_text(sub),
            "inactive": False,
            "gross": gross / TOMAN_M,
            "net": net / TOMAN_M,
            "promo_pct": promo_pct,
            "cash_pct": cash_pct,
            "mgmt_pct": mgmt_pct,
            "wholesale_n": ws_n,
            "wholesale_gross": ws_gross / TOMAN_M,
            "wholesale_pct": _div(ws_gross, gross),
            "return_pct": _div(returns, inv_net),
            "qty": float(a.get("qty", 0.0)),
            "invoices": int(a.get("invoices", 0)),
            "yoy_growth": (net - ly_net) / ly_net if ly_net > 0 else None,
        }
        if rial:
            row["gross_usd"] = float(a.get("gross_usd", 0.0))
            row["net_usd"] = float(a.get("net_usd", 0.0))
        rows.append(row)

    rows.sort(key=lambda r: -r["gross"])
    if rial:
        hist_df = df[df["kind"].eq("S")] if ("kind" in df.columns and len(df)) else df
        hist_gross = hist_df.groupby("code")["gross"].sum().to_dict() if len(hist_df) else {}
        active_names = {r["name"] for r in rows}
        rows.extend(_export_idle_rows(cust_df, active_names, hist_gross, ly))

    tot_promo = max(tot_gross + tot_tax - tot_inv_net - tot_cash - tot_mgmt, 0.0) if tot_gross > 0 else 0.0
    tot_promo_pct, tot_cash_pct, tot_mgmt_pct = _nominal_discount_rates(tot_gross, tot_promo, tot_cash, tot_mgmt)
    summary = {
        "label": label,
        "month_used": target_month,
        "gross": tot_gross / TOMAN_M,
        "net": tot_net / TOMAN_M,
        "promo_pct": tot_promo_pct,
        "cash_pct": tot_cash_pct,
        "mgmt_pct": tot_mgmt_pct,
        "wholesale_n": tot_ws_n,
        "wholesale_gross": tot_ws_gross / TOMAN_M,
        "wholesale_pct": _div(tot_ws_gross, tot_gross),
        "return_pct": _div(tot_returns, tot_inv_net),
        "qty": tot_qty,
        "invoices": tot_inv,
        "yoy_growth": (tot_net - tot_ly_net) / tot_ly_net if tot_ly_net > 0 else None,
    }
    if rial:
        summary["gross_usd"] = tot_gross_usd
        summary["net_usd"] = tot_net_usd
    return {"summary": summary, "rows": rows[:80] if rial else rows[:35]}


_REGIONAL_BAL_CACHE: dict[str, tuple[float, dict]] = {}
_REGIONAL_BAL_LOCK = threading.Lock()
_REGIONAL_BAL_TTL = 300.0

_REGIONAL_BAL_SQL = """
SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED;
WITH target_fy AS (
    SELECT TOP (1) [ID] AS FiscalYearRef
    FROM dbo.[tblFiscalYear]
    WHERE [Code] = ? OR CAST(GETDATE() AS date) BETWEEN [DateStart] AND [DateEnd]
    ORDER BY CASE WHEN [Code] = ? THEN 0 ELSE 1 END, [DateStart] DESC
),
m_bounds AS (
    SELECT MIN([GregorianDate]) AS m_start, MAX([GregorianDate]) AS m_end
    FROM dbo.[tblCalendar]
    WHERE LEFT([PersianDate], 7) = ?
),
mgr_branches AS (
    SELECT u.[ID] AS UserID, u.[Name] AS ManagerName, ub.[BranchRef]
    FROM dbo.[tblUserBranch] ub
    JOIN dbo.[tblUser] u ON u.[ID] = ub.[UserRef]
    WHERE u.[Name] LIKE N'%داغستانی%' OR u.[Name] LIKE N'%زارعی%'
),
ledger AS (
    SELECT vl.[SLRef], vl.[DLRef], vl.[DL2Ref], vl.[DL3Ref], vl.[Debtor], vl.[Creditor], v.[DateE]
    FROM dbo.[tblVoucherLines] vl
    JOIN dbo.[tblVoucher] v ON v.[ID] = vl.[VoucherRef]
    CROSS JOIN target_fy fy
    WHERE v.[FiscalYear] = fy.[FiscalYearRef] AND (vl.[isDeleted] = 0 OR vl.[isDeleted] IS NULL)
    UNION ALL
    SELECT t.[SLRef], t.[DLRef], t.[DL2Ref], t.[DL3Ref], t.[Debtor], t.[Creditor], t.[DateE]
    FROM dbo.[tblVoucherLinesTemp] t
    CROSS JOIN target_fy fy
    WHERE t.[FiscalYear] = fy.[FiscalYearRef] AND (t.[isDeleted] = 0 OR t.[isDeleted] IS NULL)
),
receivable_sl AS (
    SELECT [ID] FROM dbo.[tblSL] WHERE [Code] IN (N'1313', N'1319', N'1320')
),
dls AS (
    SELECT l.[DLRef] AS DL, l.[Debtor], l.[Creditor], l.[DateE]
    FROM ledger l JOIN receivable_sl sl ON sl.[ID] = l.[SLRef]
    WHERE l.[DLRef] IS NOT NULL
    UNION ALL
    SELECT l.[DL2Ref] AS DL, l.[Debtor], l.[Creditor], l.[DateE]
    FROM ledger l JOIN receivable_sl sl ON sl.[ID] = l.[SLRef]
    WHERE l.[DL2Ref] IS NOT NULL AND l.[DL2Ref] <> ISNULL(l.[DLRef], -1)
    UNION ALL
    SELECT l.[DL3Ref] AS DL, l.[Debtor], l.[Creditor], l.[DateE]
    FROM ledger l JOIN receivable_sl sl ON sl.[ID] = l.[SLRef]
    WHERE l.[DL3Ref] IS NOT NULL
      AND l.[DL3Ref] <> ISNULL(l.[DLRef], -1)
      AND l.[DL3Ref] <> ISNULL(l.[DL2Ref], -1)
),
dl_agg AS (
    SELECT
        d.[DL],
        SUM(CAST(ISNULL(d.[Debtor], 0) - ISNULL(d.[Creditor], 0) AS decimal(20, 2))) AS ytd_net,
        SUM(CASE WHEN d.[DateE] BETWEEN b.[m_start] AND b.[m_end]
                 THEN CAST(ISNULL(d.[Debtor], 0) - ISNULL(d.[Creditor], 0) AS decimal(20, 2))
                 ELSE 0 END) AS m_net
    FROM dls d
    CROSS JOIN m_bounds b
    GROUP BY d.[DL]
),
cust_uniq AS (
    SELECT DISTINCT c.[DLRef], mb.[UserID], mb.[ManagerName]
    FROM dbo.[tblCustomer] c
    JOIN mgr_branches mb ON mb.[BranchRef] = c.[BranchRef]
    WHERE c.[DLRef] IS NOT NULL
),
mgr_bal AS (
    SELECT
        cu.[UserID],
        SUM(CASE WHEN ISNULL(a.[ytd_net], 0) > 0 THEN a.[ytd_net] ELSE 0 END) AS ytd_rial,
        SUM(ISNULL(a.[m_net], 0)) AS month_rial
    FROM cust_uniq cu
    JOIN dl_agg a ON a.[DL] = cu.[DLRef]
    GROUP BY cu.[UserID]
),
sf AS (
    SELECT f.[BranchRef], SUM(CAST(ISNULL(f.[FactorPriceP], 0) AS decimal(20, 2))) AS payable
    FROM dbo.[tblFactorF] f
    CROSS JOIN m_bounds b
    WHERE f.[DateE] BETWEEN b.[m_start] AND b.[m_end]
    GROUP BY f.[BranchRef]
),
sb AS (
    SELECT rb.[BranchRef], SUM(CAST(ISNULL(rb.[FactorPriceP], 0) AS decimal(20, 2))) AS ret_payable
    FROM dbo.[tblFactorB] rb
    CROSS JOIN m_bounds b
    WHERE rb.[DateE] BETWEEN b.[m_start] AND b.[m_end]
    GROUP BY rb.[BranchRef]
),
mgr_sales AS (
    SELECT
        mb.[UserID],
        MAX(mb.[ManagerName]) AS ManagerName,
        COUNT(DISTINCT mb.[BranchRef]) AS branch_count,
        SUM(ISNULL(sf.[payable], 0) - ISNULL(sb.[ret_payable], 0)) AS month_sales_rial
    FROM mgr_branches mb
    LEFT JOIN sf ON sf.[BranchRef] = mb.[BranchRef]
    LEFT JOIN sb ON sb.[BranchRef] = mb.[BranchRef]
    GROUP BY mb.[UserID]
)
SELECT
    ms.[UserID],
    ms.[ManagerName],
    ms.[branch_count],
    ISNULL(mb.[ytd_rial], 0) AS ytd_rial,
    ISNULL(mb.[month_rial], 0) AS month_rial,
    ISNULL(ms.[month_sales_rial], 0) AS month_sales_rial
FROM mgr_sales ms
LEFT JOIN mgr_bal mb ON mb.[UserID] = ms.[UserID]
ORDER BY ms.[UserID];
"""


def regional_manager_balances(month: str, env_file: Path | None = None) -> dict:
    """مانده‌حساب مشتریان به تفکیک مدیر منطقه (دفتر کل کارآمد، میلیون تومان) با کش ۵ دقیقه‌ای."""
    month = str(month or "")[:7]
    now = time.monotonic()
    with _REGIONAL_BAL_LOCK:
        hit = _REGIONAL_BAL_CACHE.get(month)
        if hit and now - hit[0] < _REGIONAL_BAL_TTL:
            return hit[1]

    try:
        fy_code = int(month[:4])
        cfg_env = sql_source.read_env(env_file or (sql_source.ROOT / ".env"))
        with sql_source.connect(sql_source.settings(cfg_env)) as cn:
            cur = cn.cursor()
            cur.execute(_REGIONAL_BAL_SQL, (fy_code, fy_code, month))
            rows = cur.fetchall()
    except Exception as e:  # noqa: BLE001 — در خطای موقت SQL داده قبلی برگردد
        if hit:
            return hit[1]
        return {"month": month, "items": [], "total": None, "error": str(e)}

    items = []
    tot_branches = 0
    tot_ytd = 0.0
    tot_month = 0.0
    tot_sales = 0.0
    for r in rows:
        name = _norm_text(re.sub(r"\s*-\s*.*$", "", str(r[1] or "")))
        bcnt = int(r[2] or 0)
        ytd_mt = float(r[3] or 0.0) / TOMAN_M
        m_mt = float(r[4] or 0.0) / TOMAN_M
        sales_mt = float(r[5] or 0.0) / TOMAN_M
        tot_branches += bcnt
        tot_ytd += ytd_mt
        tot_month += m_mt
        tot_sales += sales_mt
        items.append({
            "name": name,
            "branch_count": bcnt,
            "ytd_balance": round(ytd_mt, 1),
            "month_balance": round(m_mt, 1),
            "month_sales": round(sales_mt, 1),
            "balance_to_sales_pct": _div(m_mt, sales_mt),
        })

    items.sort(key=lambda it: (0 if "داغستانی" in it["name"] else 1, -it["ytd_balance"]))
    total = {
        "branch_count": tot_branches,
        "ytd_balance": round(tot_ytd, 1),
        "month_balance": round(tot_month, 1),
        "month_sales": round(tot_sales, 1),
        "balance_to_sales_pct": _div(tot_month, tot_sales),
    } if items else None

    result = {"month": month, "items": items, "total": total, "error": None}
    with _REGIONAL_BAL_LOCK:
        _REGIONAL_BAL_CACHE[month] = (time.monotonic(), result)
    return result


def _tv_sales_progress(
    data: dict | None,
    rk_b2b: dict | None,
    rk_export: dict | None,
    cache_key: tuple | None = None,
) -> dict | None:
    """خلاصه نمودار روند پیشرفت فروش ۵ واحد فروش برای صفحه جمع‌بندی TV (میلیون تومان)."""
    try:
        sp = sales_progress(
            data, rk_b2b, rk_export,
            metric="rial", vat=True,
            units=["hybrid", "b2b", "chain", "online", "export"],
            cache_key=cache_key,
        )
        return {
            "years": sp.get("selected_years") or [],
            "comparable_months": sp.get("comparable_months") or [],
            "yoy_growth": sp.get("yoy_growth"),
            "totals": {y: round(float(v) / TOMAN_M, 1) for y, v in (sp.get("totals") or {}).items()},
            "comparable_totals": {y: round(float(v) / TOMAN_M, 1) for y, v in (sp.get("comparable_totals") or {}).items()},
            "months": [
                {
                    "mm": m["mm"],
                    "name": m["name"],
                    "values": {y: round(float(v) / TOMAN_M, 1) for y, v in (m.get("values") or {}).items()},
                    "has_data": m.get("has_data") or {},
                    "yoy": m.get("yoy"),
                }
                for m in (sp.get("months") or [])
            ],
        }
    except Exception:  # noqa: BLE001 — خطای کش نباید سایر اسلایدهای TV را از کار بیندازد
        return None


def tv_board(
    data: dict | None,
    comm_plan: dict,
    rk_b2b: dict | None,
    rk_export: dict | None,
    month: str | None = None,
    env_file: Path | None = None,
    cache_key: tuple | None = None,
) -> dict:
    """داده ۷ صفحه تابلوی نمای کلی TV — کاملاً بدون پورسانت و حقوق."""
    if data is None or data.get("sales") is None:
        raise ValueError("داده فروش هنوز بارگذاری نشده است.")

    sales = data["sales"]
    cur = data["meta"]["month"]
    today = data["meta"].get("today")
    month = (month or cur)[:7]
    wd_e, wd_t = K.workdays(month, today)
    pace = (wd_t / wd_e) if month == cur and wd_e else None
    day_share = wd_e / wd_t if wd_t else 1.0

    res = K.compute(comm_plan, sales, data.get("requests"), month, wd_e, wd_t, pace)
    ms = sales[sales["date"].str.startswith(month)]
    ms_hyb = ms[ms["branch"].map(lambda b: "هیبرید" in K.bkey(b))] if len(ms) else ms
    hyb_q = _karamad_quality_metrics(ms_hyb)

    # رشد سالانه کل هیبریدها
    ly_m = f"{int(month[:4]) - 1}{month[4:]}"
    ly_hyb = sales[sales["date"].str.startswith(ly_m) & sales["branch"].map(lambda b: "هیبرید" in K.bkey(b))] if len(sales) else sales
    if today and month == today[:7]:
        ly_hyb = ly_hyb[ly_hyb["date"].str[8:] <= today[8:]]
    ly_hyb_net = float(ly_hyb["net"].sum()) / TOMAN_M if len(ly_hyb) else 0.0

    # متریک‌های کیفیت برای هر هیبرید (شهر)
    visitors_by_b: dict[str, list[dict]] = {}
    for v in res.get("visitors", []):
        if v.get("type") != "channel":
            visitors_by_b.setdefault(K.bkey(v.get("branch")), []).append(v)
    sups_by_b: dict[str, list[str]] = {}
    for s in res.get("supervisors", []):
        if s.get("name"):
            sups_by_b.setdefault(K.bkey(s.get("branch")), []).append(re.sub(r"\s*-\s*.*$", "", s["name"]).strip())

    hyb_branches = []
    counts = {"landed": 0, "ontrack": 0, "behind": 0, "late": 0, "none": 0}
    target_sum = 0.0
    gross_targeted_sum = 0.0

    for b in res.get("branches", []):
        name = K.bkey(b["branch"])
        b_df = ms_hyb[ms_hyb["branch"].map(K.bkey) == name]
        qm = _karamad_quality_metrics(b_df)
        t_rial = b.get("target_rial")
        t_mt = t_rial / TOMAN_M if t_rial else None
        gross_mt = float(b.get("gross") or 0.0) / TOMAN_M
        ach_m = gross_mt / t_mt if t_mt else None
        pace_b = b.get("ach")
        st = _status(ach_m, pace_b)
        counts[st] += 1
        if t_mt:
            target_sum += t_mt
            gross_targeted_sum += gross_mt

        vs = visitors_by_b.get(name, [])
        top = sorted((v for v in vs if (v.get("gross") or 0) > 0), key=lambda v: -v["gross"])[:3]
        groups = []
        for g in b.get("groups") or []:
            if g.get("target"):
                q = max(0.0, float(g.get("qty") or 0))
                groups.append({"key": g["key"], "target": g["target"], "qty": q, "ach": q / g["target"]})

        ly_b = ly_hyb[ly_hyb["branch"].map(K.bkey) == name]
        ly_b_net = float(ly_b["net"].sum()) / TOMAN_M if len(ly_b) else 0.0

        hyb_branches.append({
            "name": name,
            "short": name.replace("هیبرید ", "", 1),
            "supervisors": sups_by_b.get(name, []),
            "visitors": len(vs),
            "customers": b.get("customers") or 0,
            "target": t_mt,
            "target_day": (b.get("target_day") or 0) / TOMAN_M if b.get("target_day") else None,
            "ach": ach_m,
            "pace": pace_b,
            "status": st,
            "groups": groups,
            "top": [{"name": v["name"], "gross": v["gross"] / TOMAN_M, "ach": (v["gross"] / v["target_rial"]) if v.get("target_rial") else None} for v in top],
            "yoy_growth": ((qm["net"] - ly_b_net) / ly_b_net) if ly_b_net > 0 else None,
            **qm,
            "gross": gross_mt,
        })

    hyb_branches.sort(key=lambda x: (x["ach"] is None, -(x["ach"] or 0), -x["gross"]))
    for i, x in enumerate(hyb_branches):
        x["rank"] = i + 1

    unit_targets = _load_unit_targets(month)
    hyb_override = float(unit_targets["hybrid"]) if unit_targets.get("hybrid") not in (None, "", 0) else None
    branch_target_sum = target_sum if target_sum > 0 else None
    if hyb_override and hyb_override > 0:
        eff_hyb_target = hyb_override
        hyb_ach = _div(hyb_q["gross"], eff_hyb_target)
        hyb_pace = _div(hyb_q["gross"], eff_hyb_target * day_share) if day_share > 0 else None
    else:
        eff_hyb_target = branch_target_sum
        hyb_ach = gross_targeted_sum / target_sum if target_sum > 0 else None
        hyb_pace = gross_targeted_sum / (target_sum * day_share) if (target_sum > 0 and day_share > 0) else None
    hybrid_summary = {
        "label": "هیبریدها",
        "branch_count": len(hyb_branches),
        "branch_target_sum": branch_target_sum,
        "target": eff_hyb_target,
        "ach": hyb_ach,
        "pace": hyb_pace,
        "status": _status(hyb_ach, hyb_pace),
        "counts": counts,
        "yoy_growth": ((hyb_q["net"] - ly_hyb_net) / ly_hyb_net) if ly_hyb_net > 0 else None,
        **hyb_q,
    }

    pen_month = _load_channel_penalties(month)
    b2b_page = _rahkaran_board_page(rk_b2b, "b2b", month, "نمایندگان B2B")
    chain_page = _karamad_channel_page(sales, month, today, r"زنجیر", "فروش زنجیره‌ای", penalties=pen_month.get("chain"))
    online_page = _karamad_channel_page(sales, month, today, r"اینترنت|آنلاین", "فروش آنلاین", penalties=pen_month.get("online"))
    export_page = _rahkaran_board_page(rk_export, "export", month, "فروش صادراتی")
    units_summary = [
        {
            "key": "hybrid",
            "label": "هیبریدها",
            "progress_label": "تحقق تارگت ماه",
            "target": hybrid_summary["target"],
            "progress_pct": hybrid_summary["ach"],
            "pace_pct": hybrid_summary["pace"],
            "yoy_growth": hybrid_summary["yoy_growth"],
            "status": hybrid_summary["status"],
            "gross": hybrid_summary["gross"],
            "net": hybrid_summary["net"],
            "promo_pct": hybrid_summary["promo_pct"],
            "cash_pct": hybrid_summary["cash_pct"],
            "mgmt_pct": hybrid_summary["mgmt_pct"],
            "wholesale_n": hybrid_summary["wholesale_n"],
            "wholesale_pct": hybrid_summary["wholesale_pct"],
            "return_pct": hybrid_summary["return_pct"],
        },
        *[
            {
                "key": key,
                "label": page["summary"]["label"],
                "progress_label": "تحقق تارگت ماه",
                "target": u_target,
                "progress_pct": u_ach,
                "pace_pct": u_pace,
                "yoy_growth": page["summary"].get("yoy_growth"),
                "status": _status(u_ach, u_pace),
                "gross": page["summary"]["gross"],
                "net": page["summary"]["net"],
                "gross_usd": page["summary"].get("gross_usd"),
                "net_usd": page["summary"].get("net_usd"),
                "promo_pct": page["summary"]["promo_pct"],
                "cash_pct": page["summary"]["cash_pct"],
                "mgmt_pct": page["summary"]["mgmt_pct"],
                "wholesale_n": page["summary"]["wholesale_n"],
                "wholesale_pct": page["summary"]["wholesale_pct"],
                "return_pct": page["summary"]["return_pct"],
                **({"penalty": page["summary"].get("penalty")} if key in ("chain", "online") else {}),
            }
            for key, page in (
                ("b2b", b2b_page),
                ("chain", chain_page),
                ("online", online_page),
                ("export", export_page),
            )
            for u_target in (
                float(unit_targets[key]) if unit_targets.get(key) not in (None, "", 0) else None,
            )
            for u_ach in (_div(page["summary"]["gross"], u_target) if u_target else None,)
            for u_pace in (
                _div(page["summary"]["gross"], u_target * day_share) if (u_target and day_share > 0) else None,
            )
        ],
    ]

    return {
        "month": month,
        "current": cur,
        "today": today,
        "wd_elapsed": wd_e,
        "wd_total": wd_t,
        "fetched_at": time.strftime("%H:%M"),
        "hybrid_summary": hybrid_summary,
        "branches": hyb_branches,
        "b2b": b2b_page,
        "chain": chain_page,
        "online": online_page,
        "export": export_page,
        "units_summary": units_summary,
        "unit_targets": unit_targets,
        "regional_balances": regional_manager_balances(month, env_file=env_file),
        "sales_progress": _tv_sales_progress(data, rk_b2b, rk_export, cache_key),
    }
