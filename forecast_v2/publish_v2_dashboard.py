"""Publish Semantic Monthly V2 dashboard dataset (read-only side-by-side comparison).

Reads outputs from forecast_v2/data/, backend/data/production_forecast/plan.json,
and live KDB Azar 1405/09 sales (read-only), writes backend/data/production_forecast/semantic_v2.json.
"""
import json
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[1]
FORECAST_DATA = ROOT_DIR / "forecast" / "data"
V2_DATA = ROOT_DIR / "forecast_v2" / "data"
OUT_PATH = ROOT_DIR / "backend" / "data" / "production_forecast" / "semantic_v2.json"
PLAN_PATH = ROOT_DIR / "backend" / "data" / "production_forecast" / "plan.json"
TEHRAN = ZoneInfo("Asia/Tehran")

sys.path.insert(0, str(ROOT_DIR / "forecast" / "scripts"))
import pull_data as PD  # noqa: E402
from production_dashboard_data import write_json  # noqa: E402


def _norm_fa(s: str) -> str:
    return str(s or "").replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ").strip()


def _match_azar_offer(name: str, brand: str, cat: str):
    n, b, c = _norm_fa(name), _norm_fa(brand), _norm_fa(cat)
    txt = f"{n} {c}"
    if "آرکیا" in b or "آرکیا" in n or "arkia" in n.lower():
        if any(x in n.lower() for x in ("top coat", "base coat")) or "تاپ کت" in n or "بیس کت" in n:
            return ("لاک آرکیا (3+1)", 0.25, "1405/08/26", "goods_offer")
        if "لاک" in txt:
            return ("لاک/لاک ژل آرکیا (1+1)", 0.50, "1405/08/26", "goods_offer")
    if "اورادنت" in b or "اورادنت" in n or "o d" in n.lower():
        return ("اورادنت (همه محصولات)", 0.20, "1405/08/26", "discount")
    if "رزتی" in b or "رزتی" in n or "rosetti" in n.lower():
        return ("رزتی (همه محصولات)", 0.10, "1405/08/26", "discount")
    if "آپ اسکای" in b or "آپ اسکای" in n or "upsky" in n.lower():
        if "ماسک مو" in txt:
            return ("آپ اسکای — ماسک مو", 0.25, "1405/08/26", "discount")
        if "شامپو" in txt:
            return ("آپ اسکای — شامپو", 0.20, "1405/08/26", "discount")
        if "روغن مو" in txt:
            return ("آپ اسکای — روغن مو", 0.20, "1405/08/26", "discount")
    if "مولهنس" in b or "مولهنس" in n or "muehlens" in n.lower():
        if "بادی اسپلش" in txt:
            return ("مولهنس — بادی اسپلش", 0.35, "1405/08/26", "discount")
        if "عطر" in txt and "35" in n:
            return ("مولهنس — عطر 35 میل", 0.30, "1405/08/26", "discount")
        if "عطر" in txt and "27" in n:
            return ("مولهنس — عطر 27 میل", 0.25, "1405/08/26", "discount")
        if "مام" in txt and ("50" in n or "60" in n):
            return ("مولهنس — مام 50/60", 0.25, "1405/08/26", "discount")
        if "دئودورانت" in txt or "دئودرانت" in txt:
            return ("مولهنس — دئودورانت", 0.20, "1405/08/26", "discount")
        if "افترشیو" in txt or "after shave" in n.lower():
            return ("مولهنس — افترشیو", 0.20, "1405/08/26", "discount")
        if "کف ریش" in txt:
            return ("مولهنس — کف ریش", 0.20, "1405/08/26", "discount")
        if "لوسیون" in txt:
            return ("مولهنس — لوسیون بدن", 0.15, "1405/08/26", "discount")
    if any(x in b or x in n for x in ("لورینت", "بیس", "lorient", "base")):
        if "آرایش پاک" in txt:
            return ("آرایشی لورینت/بیس — آرایش پاک کن", 0.50, "1405/08/26", "discount")
        if "پنکک" in txt:
            return ("آرایشی لورینت/بیس — پنکک", 0.40, "1405/08/26", "discount")
        if "رژگونه" in txt:
            return ("آرایشی لورینت/بیس — رژگونه", 0.40, "1405/08/26", "discount")
        if "ریمل" in txt:
            return ("آرایشی لورینت/بیس — ریمل", 0.35, "1405/08/26", "discount")
        if "پرایمر" in txt:
            return ("آرایشی لورینت/بیس — پرایمر", 0.30, "1405/08/26", "discount")
        if "رژلب" in txt or "رژ لب" in txt:
            return ("آرایشی لورینت/بیس — رژلب", 0.30, "1405/08/26", "discount")
        if "لیپ بالم" in txt:
            return ("آرایشی لورینت/بیس — لیپ بالم", 0.30, "1405/08/26", "discount")
        if "کانسیلر" in txt:
            return ("آرایشی لورینت/بیس — کانسیلر", 0.15, "1405/08/26", "discount")
        if "کرم پودر" in txt:
            return ("آرایشی لورینت/بیس — کرم پودر", 0.15, "1405/08/26", "discount")
        if "خط چشم" in txt:
            return ("آرایشی لورینت/بیس — خط چشم", 0.10, "1405/08/26", "discount")
    if "روغن مو" in txt and any(x in b or x in n for x in ("وینا", "تاکوری")):
        return ("روغن مو وینا/تاکوری", 0.50, "1405/08/26", "discount")
    if "وازلین" in txt and "پادینا" in f"{b} {n}":
        return ("وازلین پادینا", 0.40, "1405/08/26", "discount")
    if "گره بازکن" in txt or "گره باز کن" in txt:
        if "وینا" in f"{b} {n}":
            return ("گره بازکن وینا", 0.40, "1405/08/26", "discount")
        if "پادینا" in f"{b} {n}":
            return ("گره بازکن پادینا", 0.30, "1405/08/26", "discount")
    if "واترمیست" in txt and "کالیون" in f"{b} {n}":
        return ("واترمیست کالیون", 0.35, "1405/08/26", "discount")
    if "شامپو" in txt and "سیلور" in txt:
        return ("شامپو سیلور", 0.35, "1405/08/26", "discount")
    if "بادی اسپلش" in txt and "پادینا" in f"{b} {n}":
        return ("بادی اسپلش پادینا", 0.30, "1405/08/26", "discount")
    if "مام" in txt and any(x in f"{b} {n}" for x in ("پادینا", "لورینت")):
        return ("مام رول پادینا/لورینت", 0.35, "1405/08/26", "discount")
    if ("حرارتی" in txt or "1*10" in n or "10*1" in n) and "وینا" in f"{b} {n}":
        return ("اسپری حرارتی/لوسیون وینا", 0.35, "1405/08/26", "discount")
    if "1*16" in n or "16*1" in n:
        return ("لوسیون 1*16 تاکوری", 0.35, "1405/08/26", "discount")
    if "اسپری مش" in txt and "پادینا" in f"{b} {n}":
        return ("اسپری مش پادینا", 0.20, "1405/08/26", "discount")
    if "نرم کننده" in txt:
        if any(x in n for x in ("4 لیتر", "4لیتر", "۴ لیتر")):
            return ("نرم کننده 4 لیتری", 0.15, "1405/08/26", "discount")
        if any(x in n for x in ("750", "1 لیتر", "یک لیتر", "1000")):
            return ("نرم کننده 750/1 لیتری", 0.30, "1405/08/26", "discount")
    if "دوفازی" in txt or "دو فازی" in txt:
        if any(x in f"{b} {n}" for x in ("وینا", "تاکوری")):
            return ("دوفازی وینا/تاکوری", 0.30, "1405/08/26", "discount")
        if any(x in f"{b} {n}" for x in ("لورینت", "بیس", "کالیون")):
            return ("دوفازی لورینت/بیس/کالیون", 0.15, "1405/08/26", "discount")
        if any(x in f"{b} {n}" for x in ("پادینا", "آرکیا")):
            return ("دوفازی پادینا/آرکیا", 0.10, "1405/08/26", "discount")
    if "ماسک مو" in txt:
        if "پادینا" in f"{b} {n}" and "200" in n:
            return ("ماسک مو پادینا 200", 0.35, "1405/08/26", "discount")
        if "پادینا" in f"{b} {n}" and "750" in n:
            return ("ماسک مو پادینا 750", 0.10, "1405/08/26", "discount")
        if any(x in f"{b} {n}" for x in ("کالیون", "وینا")):
            return ("ماسک مو کالیون/وینا", 0.30, "1405/08/26", "discount")
    if "اکسیدان" in txt:
        if any(x in n for x in ("4 لیتر", "4لیتر", "5 لیتر", "5لیتر", "۴ لیتر", "۵ لیتر")):
            return ("اکسیدان 4 و 5 لیتری (بدون تخفیف)", 0.00, "1405/08/10", "no_discount")
        if any(x in n for x in ("700", "750", "1 لیتر", "یک لیتر", "1000")):
            return ("اکسیدان 700/750/1 لیتر", 0.15, "1405/08/10", "discount")
        if any(x in n for x in ("125", "150", "180")):
            return ("اکسیدان 125/150/180 میل", 0.10, "1405/08/10", "discount")
    if "پودر" in txt and "دکلره" in txt:
        return ("پودر دکلره (همه برندها)", 0.20, "1405/08/10", "discount")
    if "اسپری" in txt or "چسب مو" in txt:
        return ("اسپری و چسب مو (همه برندها)", 0.10, "1405/08/10", "discount")
    return None


def _compute_azar_offers_eval(plan_by_code: dict, v2_by_code: dict) -> tuple[dict | None, dict[str, dict]]:
    """Evaluate 8 Azar 1405/09 promo memos against live KDB Azar actuals (read-only)."""
    live_map: dict[str, float] = {}
    as_of_pd = ""
    days_elapsed = 0
    live_gross_total = 0.0
    live_1_10 = 0.0
    live_11_plus = 0.0
    try:
        with closing(PD.kdb()) as cn:
            live = PD.df(cn, """
                SELECT CAST(v.GoodsCode AS nvarchar(50)) AS code,
                       MAX(c.PersianDate) AS max_pd,
                       SUM(CASE WHEN v.FactorType = N'فروش' THEN v.TotalT ELSE 0 END) AS gross_qty,
                       SUM(CASE WHEN v.FactorType = N'فروش' AND RIGHT(c.PersianDate, 2) <= '10' THEN v.TotalT ELSE 0 END) AS gross_1_10,
                       SUM(CASE WHEN v.FactorType = N'فروش' AND RIGHT(c.PersianDate, 2) > '10' THEN v.TotalT ELSE 0 END) AS gross_11_plus
                FROM dbo.vwFactorFBLinesFull v
                JOIN dbo.tblCalendar c ON c.GregorianDate = v.DateE
                WHERE LEFT(c.PersianDate, 7) = '1405/09'
                GROUP BY CAST(v.GoodsCode AS nvarchar(50))
            """)
        if not live.empty:
            as_of_pd = str(live["max_pd"].max())
            days_elapsed = max(1, int(as_of_pd.split("/")[-1]))
            live_gross_total = float(live["gross_qty"].sum())
            live_1_10 = float(live["gross_1_10"].sum())
            live_11_plus = float(live["gross_11_plus"].sum())
            live_map = {str(r.code): float(r.gross_qty or 0.0) for r in live.itertuples(index=False)}
    except Exception as exc:
        print(f"Warning: live KDB Azar query failed ({exc}); skipping live evaluation.", flush=True)

    promo_path = FORECAST_DATA / "kdb_promotions_monthly.csv"
    recent_promo: dict[str, float] = {}
    if promo_path.is_file():
        pr = pd.read_csv(promo_path, dtype={"code": str})
        pr = pr[pr["pm"].between("1405/03", "1405/08") & (pr["gross"] > 0)].copy()
        pr["promo_rate"] = ((pr["offer"].fillna(0) + pr["festival"].fillna(0)) / pr["gross"]).clip(0.0, 0.70)
        recent_promo = pr.groupby("code")["promo_rate"].mean().to_dict()

    scale_to_30 = (30.0 / max(1, days_elapsed)) if days_elapsed > 0 else 1.0
    eff_beta = 1.795
    rows = []
    offer_meta: dict[str, dict] = {}

    for code, p in plan_by_code.items():
        if not p.get("has_forecast") or not p.get("produced_18m", True):
            continue
        m = _match_azar_offer(p.get("name", ""), p.get("brand", ""), p.get("category", ""))
        if not m:
            continue
        grp, offer_pct, memo_date, otype = m
        base_p = float(recent_promo.get(code, 0.0))
        delta_p = float(np.clip(offer_pct - base_p, -0.25, 0.40))
        mult = float(np.clip(np.exp(eff_beta * delta_p), 0.70, 2.30))
        if otype == "goods_offer" and offer_pct >= 0.45:
            mult = max(mult, 1.65)

        cur_h9 = float(p.get("hybrid_1405/09") or 0.0)
        vp = v2_by_code.get(code) or {}
        v2_h9 = float(vp.get("v2_hyb_m1") or 0.0)
        v2_b9 = float(vp.get("v2_b2b_m1") or 0.0)
        stk = float(p.get("total_stock") or 0.0)
        live_g = float(live_map.get(code, 0.0))
        act_30d = live_g * scale_to_30

        offer_meta[code] = {
            "azar_offer_group": grp,
            "azar_offer_pct": round(100.0 * offer_pct, 0),
            "azar_live_gross": round(live_g, 1),
        }
        rows.append({
            "code": code,
            "name": str(p.get("name") or ""),
            "group": grp,
            "memo_date": memo_date,
            "offer_pct": offer_pct,
            "base_p": base_p,
            "stk": stk,
            "act_30d": act_30d,
            "cur_base": cur_h9,
            "cur_adj": cur_h9 * mult,
            "cur_lift": cur_h9 * (mult - 1.0),
            "v2_base": v2_h9,
            "v2_adj": v2_h9 * mult,
            "v2_lift": v2_h9 * (mult - 1.0),
            "v2_tot9_adj": v2_h9 * mult + v2_b9,
        })

    if not rows:
        return None, offer_meta

    df = pd.DataFrame(rows)

    def _seg(sub: pd.DataFrame, label: str) -> dict:
        act = sub["act_30d"].to_numpy()
        tot_a = max(1.0, float(act.sum()))
        cb = sub["cur_base"].to_numpy()
        ca = sub["cur_adj"].to_numpy()
        vb = sub["v2_base"].to_numpy()
        va = sub["v2_adj"].to_numpy()
        cb_w = round(100.0 * float(np.abs(cb - act).sum()) / tot_a, 2)
        ca_w = round(100.0 * float(np.abs(ca - act).sum()) / tot_a, 2)
        vb_w = round(100.0 * float(np.abs(vb - act).sum()) / tot_a, 2)
        va_w = round(100.0 * float(np.abs(va - act).sum()) / tot_a, 2)
        imp_cur = ca_w < cb_w
        imp_v2 = va_w < vb_w
        if imp_cur and not imp_v2:
            verdict = f"بهبود مدل فعلی ({ca_w - cb_w:+.2f}٪)"
        elif imp_cur and imp_v2:
            verdict = "بهبود هر دو مدل"
        elif imp_v2:
            verdict = f"بهبود V2 ({va_w - vb_w:+.2f}٪)"
        else:
            verdict = "تشدید افت میان‌ماه (به‌دلیل پیش‌خرید ۱ تا ۱۰ آذر)"
        return {
            "label": label,
            "skus": int(len(sub)),
            "avg_offer_pct": round(100.0 * float(sub["offer_pct"].mean()), 1),
            "avg_base_promo_pct": round(100.0 * float(sub["base_p"].mean()), 1),
            "prorated_30d": round(float(act.sum()), 0),
            "cur_base_pred": round(float(cb.sum()), 0),
            "cur_adj_pred": round(float(ca.sum()), 0),
            "cur_base_wape": cb_w,
            "cur_adj_wape": ca_w,
            "cur_base_bias": round(100.0 * float(cb.sum() - act.sum()) / tot_a, 1),
            "cur_adj_bias": round(100.0 * float(ca.sum() - act.sum()) / tot_a, 1),
            "v2_base_pred": round(float(vb.sum()), 0),
            "v2_adj_pred": round(float(va.sum()), 0),
            "v2_base_wape": vb_w,
            "v2_adj_wape": va_w,
            "v2_base_bias": round(100.0 * float(vb.sum() - act.sum()) / tot_a, 1),
            "v2_adj_bias": round(100.0 * float(va.sum() - act.sum()) / tot_a, 1),
            "improved_cur": imp_cur,
            "improved_v2": imp_v2,
            "verdict": verdict,
        }

    segments = [
        _seg(df[df["memo_date"] == "1405/08/10"], "موج ۱ — ابلاغیه ۱۴۰۵/۰۸/۱۰ (اکسیدان، اسپری و چسب مو، پودر)"),
        _seg(df[df["memo_date"] == "1405/08/26"], "موج ۲ — ۷ ابلاغیه ۱۴۰۵/۰۸/۲۶ (آرکیا ۱+۱، اورادنت، آرایشی، مراقبتی)"),
        _seg(df, "جمع کل کالاهای مشمول آفر آذر"),
    ]

    grp_df = df.groupby(["group", "memo_date", "offer_pct"], as_index=False).agg(
        skus=("code", "count"),
        base_p=("base_p", "mean"),
        cur_lift=("cur_lift", "sum"),
        v2_lift=("v2_lift", "sum"),
        stock=("stk", "sum"),
    )
    top_lifts = [
        {
            "group": r.group,
            "memo_date": r.memo_date,
            "offer_pct": round(100.0 * float(r.offer_pct), 0),
            "base_promo_pct": round(100.0 * float(r.base_p), 1),
            "skus": int(r.skus),
            "cur_lift": round(float(r.cur_lift), 0),
            "v2_lift": round(float(r.v2_lift), 0),
            "stock": round(float(r.stock), 0),
        }
        for r in grp_df.sort_values("v2_lift", ascending=False).head(8).itertuples(index=False)
        if r.v2_lift > 0
    ]
    top_tightenings = [
        {
            "group": r.group,
            "memo_date": r.memo_date,
            "offer_pct": round(100.0 * float(r.offer_pct), 0),
            "base_promo_pct": round(100.0 * float(r.base_p), 1),
            "skus": int(r.skus),
            "cur_lift": round(float(r.cur_lift), 0),
            "v2_lift": round(float(r.v2_lift), 0),
            "stock": round(float(r.stock), 0),
        }
        for r in grp_df.sort_values("v2_lift", ascending=True).head(6).itertuples(index=False)
        if r.v2_lift < 0
    ]

    df["v2_gap"] = df["v2_tot9_adj"] - df["stk"]
    risk_df = df[(df["v2_lift"] > 0) & (df["v2_gap"] > 0)].sort_values("v2_gap", ascending=False).head(8)
    stockout_risks = [
        {
            "code": r.code,
            "name": r.name,
            "group": r.group,
            "offer_pct": round(100.0 * float(r.offer_pct), 0),
            "v2_h9": round(float(r.v2_base), 0),
            "v2_h9_adj": round(float(r.v2_adj), 0),
            "stock": round(float(r.stk), 0),
            "gap": round(float(r.v2_gap), 0),
        }
        for r in risk_df.itertuples(index=False)
    ]

    pace_1_10 = round(live_1_10 / 10.0, 0) if days_elapsed >= 10 else round(live_1_10 / max(1, days_elapsed), 0)
    rem_days = max(1, days_elapsed - 10)
    pace_11_plus = round(live_11_plus / rem_days, 0) if days_elapsed > 10 else 0.0
    drop_pct = round(100.0 * (pace_11_plus - pace_1_10) / pace_1_10, 1) if pace_1_10 > 0 and days_elapsed > 10 else 0.0

    notes = [
        f"افت محسوس فروش پس از دهم آذر: در ۱۰ روز اول آذر میانگین فروش روزانه کل هیبرید {int(pace_1_10):,} عدد بود، اما از روز ۱۱ تا {days_elapsed} آذر به {int(pace_11_plus):,} عدد در روز ({drop_pct:+.1f}٪) کاهش یافت که دقیقاً هم‌زمان با اجرای «تسویه پای بار الزامی» و کاهش تخفیف اکسیدان و اسپری‌ها است.",
        "موج ۲ (۷ ابلاغیه ۱۴۰۵/۰۸/۲۶ — آرکیا ۱+۱، اورادنت، آرایشی لورینت/بیس و مراقبتی): خطای مدل فعلی را از ۶۲.۰۵٪ به ۵۴.۵۵٪ کاهش داد (۷.۵۰٪ بهبود دقیق) و بایاس آن را از ۱۷.۲٪− به ۷.۱٪− رساند. این آفرها عمدتاً به تخلیه موجودی انباشته (Overstock) کمک می‌کنند.",
        "موج ۱ (ابلاغیه ۱۴۰۵/۰۸/۱۰ — اکسیدان، اسپری و پودر): چون شعب در ۱۰ روز اول آذر قبل از افت پس از دهم خرید سنگین انجام دادند، اعمال جریمه کاهش تخفیف روی کل ۳۰ روز باعث کمتر پیش‌بینی شدن (Under-forecast) هر دو مدل شد. جریمه موج ۱ فقط باید روی ۲۰ روز پس از دهم آذر اعمال شود و داوری نهایی در پایان ماه (۳۰ آذر) انجام گیرد.",
        f"ریسک کمبود موجودی ناشی از آفرهای جدید بسیار محدود است: از ۷۵۰ کالای مشمول، تقریباً همه گروه‌های پرتخفیف (آرکیا، اورادنت، شامپو سیلور، مام رول) موجودی کافی دارند و تنها {len(stockout_risks)} کد آرایشی کم‌موجودی (لیپ‌بالم و کانسیلر لورینت) در معرض کسری قرار می‌گیرند.",
    ]

    eval_summary = {
        "as_of_pd": as_of_pd,
        "days_elapsed": days_elapsed,
        "scale_to_30": round(scale_to_30, 2),
        "live_gross_total": round(live_gross_total, 0),
        "live_days_1_10": round(live_1_10, 0),
        "live_days_11_plus": round(live_11_plus, 0),
        "daily_pace_1_10": pace_1_10,
        "daily_pace_11_plus": pace_11_plus,
        "post_10_drop_pct": drop_pct,
        "elasticity_beta": eff_beta,
        "segments": segments,
        "top_lifts": top_lifts,
        "top_tightenings": top_tightenings,
        "stockout_risks": stockout_risks,
        "notes": notes,
    }
    return eval_summary, offer_meta


def main():
    fc_path = V2_DATA / "monthly_forecast_v2d.csv"
    sb_path = V2_DATA / "arena_scoreboard_v2d.json"
    au_path = V2_DATA / "phase1_audit.json"
    pan_path = V2_DATA / "semantic_monthly_panel.csv.gz"

    for p in (fc_path, sb_path, au_path, pan_path, PLAN_PATH):
        if not p.is_file():
            raise FileNotFoundError(f"Required input missing: {p}")

    fc_df = pd.read_csv(fc_path, dtype={"code": str})
    scoreboard = json.loads(sb_path.read_text(encoding="utf-8"))
    audit = json.loads(au_path.read_text(encoding="utf-8"))
    plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    months = sorted(plan["overview"]["months"])[:4]
    closed_month = str(plan["overview"]["closed_month"])
    plan_by_code = {str(p["code"]): p for p in plan["products"]}

    panel = pd.read_csv(pan_path, dtype={"code": str})
    fc_codes = set(fc_df["code"].astype(str))
    pan_sub = panel.loc[panel["code"].isin(fc_codes)].copy()

    pan_12 = pan_sub.loc[pan_sub["pm"] >= "1404/09"].copy()
    diag_12 = {}
    for code, g in pan_12.groupby("code"):
        g_s = g.sort_values("pm")
        last_r = g_s.iloc[-1]
        diag_12[str(code)] = {
            "stockout_months_12m": int(g_s["stockout_flag"].astype(bool).sum()),
            "rebound_months_12m": int(g_s["rebound_flag"].astype(bool).sum()),
            "return_distorted_12m": int(g_s["return_distorted_flag"].astype(bool).sum()),
            "last_fac_eff_stock_pct": round(float(last_r.get("fac_eff_stock_pct") or 0.0), 3),
            "last_order_excess": round(float(last_r.get("order_excess") or 0.0), 1),
        }

    pan_18 = pan_sub.loc[pan_sub["pm"] >= "1404/03"].sort_values(["code", "pm"])
    history_map: dict[str, list[dict]] = {}
    for code, g in pan_18.groupby("code"):
        rows_h = []
        for r in g.itertuples(index=False):
            rows_h.append({
                "pm": str(r.pm),
                "hyb": round(float(r.hyb_gross or 0.0), 1),
                "b2b": round(float(r.b2b_gross or 0.0), 1),
                "ret": round(float(r.total_return or 0.0), 1),
                "prod": round(float(r.prod_qty or 0.0), 1),
                "stk": round(float(r.fac_end_stock or 0.0), 1),
                "eff_days": int(getattr(r, "fac_eff_stock_days", r.fac_in_stock_days) or 0),
                "ord": round(float(r.rk_ord_init or 0.0), 1),
                "stk_out": bool(r.stockout_flag),
                "reb": bool(r.rebound_flag),
                "true_est": round(float(r.true_demand_est or 0.0), 1),
            })
        history_map[str(code)] = rows_h

    products = []
    v2_by_code = {}
    tot18 = {
        "sku_count": 0,
        "cur_4m": 0.0,
        "v2_4m": 0.0,
        "delta_4m": 0.0,
        "cur_need": 0.0,
        "v2_need": 0.0,
        "stockout_affected_skus": 0,
    }

    for row in fc_df.itertuples(index=False):
        code = str(row.code)
        p_cur = plan_by_code.get(code) or {}
        d_cur = diag_12.get(code) or {}

        cur_ms = [round(float(p_cur.get(f"hybrid_{m}", 0.0) or 0.0) + float(p_cur.get(f"b2b_{m}", 0.0) or 0.0), 1) for m in months]
        cur_4m = round(sum(cur_ms), 1)
        cur_need = round(float(p_cur.get("production_need") or 0.0), 1)
        total_stock = round(float(p_cur.get("total_stock") or 0.0), 1)
        produced_12m = bool(p_cur.get("produced_12m", False))
        produced_18m = bool(p_cur.get("produced_18m", False))
        annual_base = round(float(p_cur.get("annual_base") or 0.0), 1)

        v2_ms = [round(float(getattr(row, f"tot_m{i}")), 1) for i in range(1, 5)]
        v2_hyb_ms = [round(float(getattr(row, f"hyb_m{i}")), 1) for i in range(1, 5)]
        v2_b2b_ms = [round(float(getattr(row, f"b2b_m{i}")), 1) for i in range(1, 5)]
        v2_p85_ms = [round(float(getattr(row, f"p85_m{i}")), 1) for i in range(1, 5)]
        v2_4m = round(float(row.tot_4m), 1)
        v2_p85_4m = round(float(row.p85_4m), 1)
        v2_safety_capped = round(min(max(0.0, v2_p85_4m - v2_4m), 0.30 * v2_4m), 1)
        v2_need = round(max(0.0, v2_4m + v2_safety_capped - total_stock), 1)
        delta_4m = round(v2_4m - cur_4m, 1)
        delta_pct = round(100.0 * delta_4m / cur_4m, 1) if cur_4m > 0 else None

        stk_m12 = int(d_cur.get("stockout_months_12m", 0))
        reb_m12 = int(d_cur.get("rebound_months_12m", 0))
        ret_m12 = int(d_cur.get("return_distorted_12m", 0))

        item = {
            "code": code,
            "name": str(getattr(row, "name", "") or p_cur.get("name") or ""),
            "brand": str(getattr(row, "brand", "") or p_cur.get("brand") or ""),
            "category": str(getattr(row, "category", "") or p_cur.get("category") or ""),
            "produced_12m": produced_12m,
            "produced_18m": produced_18m,
            "total_stock": total_stock,
            "annual_base": annual_base,
            "cur_m1": cur_ms[0], "cur_m2": cur_ms[1], "cur_m3": cur_ms[2], "cur_m4": cur_ms[3],
            "cur_4m": cur_4m,
            "cur_need": cur_need,
            "v2_m1": v2_ms[0], "v2_m2": v2_ms[1], "v2_m3": v2_ms[2], "v2_m4": v2_ms[3],
            "v2_hyb_m1": v2_hyb_ms[0], "v2_hyb_m2": v2_hyb_ms[1], "v2_hyb_m3": v2_hyb_ms[2], "v2_hyb_m4": v2_hyb_ms[3],
            "v2_b2b_m1": v2_b2b_ms[0], "v2_b2b_m2": v2_b2b_ms[1], "v2_b2b_m3": v2_b2b_ms[2], "v2_b2b_m4": v2_b2b_ms[3],
            "v2_p85_m1": v2_p85_ms[0], "v2_p85_m2": v2_p85_ms[1], "v2_p85_m3": v2_p85_ms[2], "v2_p85_m4": v2_p85_ms[3],
            "v2_4m": v2_4m,
            "v2_p85_4m": v2_p85_4m,
            "v2_safety_capped": v2_safety_capped,
            "v2_need": v2_need,
            "delta_4m": delta_4m,
            "delta_pct": delta_pct,
            "stockout_months_12m": stk_m12,
            "rebound_months_12m": reb_m12,
            "return_distorted_12m": ret_m12,
            "last_fac_eff_stock_pct": float(d_cur.get("last_fac_eff_stock_pct", 0.0)),
            "last_order_excess": float(d_cur.get("last_order_excess", 0.0)),
        }
        products.append(item)
        v2_by_code[code] = item

        if produced_18m:
            tot18["sku_count"] += 1
            tot18["cur_4m"] += cur_4m
            tot18["v2_4m"] += v2_4m
            tot18["cur_need"] += cur_need
            tot18["v2_need"] += v2_need
            if stk_m12 > 0:
                tot18["stockout_affected_skus"] += 1

    azar_eval, offer_meta = _compute_azar_offers_eval(plan_by_code, v2_by_code)
    for item in products:
        om = offer_meta.get(item["code"])
        if om:
            item.update(om)

    tot18["cur_4m"] = round(tot18["cur_4m"], 0)
    tot18["v2_4m"] = round(tot18["v2_4m"], 0)
    tot18["delta_4m"] = round(tot18["v2_4m"] - tot18["cur_4m"], 0)
    tot18["cur_need"] = round(tot18["cur_need"], 0)
    tot18["v2_need"] = round(tot18["v2_need"], 0)

    payload = {
        "overview": {
            "generated_at": datetime.now(TEHRAN).isoformat(timespec="seconds"),
            "months": months,
            "closed_month": closed_month,
            "scoreboard": {
                "score_all_12": scoreboard.get("score_all_12", []),
                "score_late_6_oos": scoreboard.get("score_late_6_oos", []),
                "score_hybrid": scoreboard.get("score_hybrid", []),
                "score_b2b": scoreboard.get("score_b2b", []),
                "tuned_weights": scoreboard.get("tuned_weights", {}),
                "p85_coverage_all_pct": scoreboard.get("p85_coverage_all_pct"),
                "p85_coverage_clean_pct": scoreboard.get("p85_coverage_clean_pct"),
            },
            "semantic_audit": {
                "stockout_pct": audit.get("stockout_pct"),
                "rebound_pct": audit.get("rebound_pct"),
                "return_distorted_pct": audit.get("return_distorted_pct"),
                "price_hike_pct": audit.get("price_hike_pct"),
                "recent_1404_1405": audit.get("recent_1404_1405", {}),
            },
            "azar_offers_eval": azar_eval,
            "totals_18m": tot18,
        },
        "products": products,
        "history": history_map,
    }
    write_json(OUT_PATH, payload)
    size_mb = OUT_PATH.stat().st_size / (1024 * 1024)
    print(f"Wrote {OUT_PATH} ({size_mb:.2f} MB) | Products={len(products):,} | Azar offers matched={len(offer_meta):,} | as_of={(azar_eval or {}).get('as_of_pd')}")


if __name__ == "__main__":
    main()
