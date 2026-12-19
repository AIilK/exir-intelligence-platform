"""API داشبورد فروش. اجرا: python backend/app.py

داده فقط از دیتابیس کارآمد (SQL Server) خوانده می‌شود؛ جزئیات در sql_source.py.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import analytics as A
import b2b_reorder as BR
import chain_store as CS
import commission as K
import contest as CT
import payroll as PAY
import inventory as INV
import loader
import planning as PL
import progress_board as PB
import rahkaran as RK
import rahkaran_export as RE
import rahkaran_sales as RS
import remittance as RM
import rk_commission as RKC
import sql_source
from p02_source import router as p02_source_router

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config.json"
ENV_FILE = ROOT / ".env"
DIST = ROOT / "frontend" / "dist"
DEFAULT_SQL = {"branch_like": "هیبرید", "refresh_minutes": 120, "history_months": 12, "history_from": "1404/01",
               "history_refresh_hours": 24, "live_seconds": 30}
DEFAULT_CONFIG = {"wd_elapsed": None, "wd_total": None, "sql": DEFAULT_SQL, "host": "127.0.0.1", "port": 8000}

app = FastAPI(title="Sales Dashboard")
# پاسخ‌های JSON بزرگ (جدول‌های فروش، ماتریس‌ها) فشرده روی شبکه می‌روند
app.add_middleware(GZipMiddleware, minimum_size=1024)

# ورود و سطح دسترسی ماژول‌ها: همان کاربران بک‌اند مالی (exir_auth.py)
import exir_auth  # noqa: E402

app.middleware("http")(exir_auth.middleware)
STORE = sql_source.SqlStore(ENV_FILE)
# stamp با هر تغییر داده زیاد می‌شود تا فرانت‌اند داده تازه را بگیرد
STATE: dict = {"data": None, "error": "در حال دریافت داده از SQL…", "sql_error": None, "stamp": 0,
               "busy": False, "meta_cache": None, "planner": None}
PLANS = PL.PlanStore(ROOT / "data" / "plans")
PAYROLL = PAY.Cache(lambda: sql_source.connect(sql_source.settings(sql_source.read_env(ENV_FILE))))  # حقوق ثابت استخدامی‌ها
COMM = K.Store(ROOT / "data" / "commission")  # فهرست ویزیتورها و تارگت‌های پورسانت، هر ماه یک فایل
RK_COMM = RKC.Store(ROOT / "data" / "rk_commission")  # تنظیمات پورسانت نمایندگان راهکاران و صادرات، هر ماه یک فایل
INV_SRC = INV.InventorySource(ENV_FILE, lambda: read_config())
FACTORY = RK.FactorySource(ENV_FILE, lambda: read_config())
RK_SALES = RK.FactorySource(ENV_FILE, lambda: read_config(), load=RS.load, sig_sql=RS.SIG_SQL)  # فروش B2B از راهکاران
RK_EXPORT = RK.FactorySource(ENV_FILE, lambda: read_config(), load=RE.load, sig_sql=RS.SIG_SQL)  # فروش صادراتی از راهکاران
RK_REORDER = RK.FactorySource(ENV_FILE, lambda: read_config(), load=BR.load, sig_sql=RS.SIG_SQL)  # پیشنهاد سفارش B2B (روزانه از ۱۴۰۰/۱۰)
RK_REMIT = RK.FactorySource(ENV_FILE, lambda: read_config(), load=RM.load)  # حواله‌های فروش زنجیره‌ای و اینترنتی


# ---------------------------------------------------------------- config
def read_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG.exists():
        cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    return cfg


def sql_cfg(cfg: dict) -> dict:
    return {**DEFAULT_SQL, **(cfg.get("sql") or {})}


def write_config(cfg: dict):
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- بارگذاری از SQL
PUBLISH_LOCK = threading.Lock()  # sql_worker و live_worker هر دو منتشر می‌کنند


def publish():
    with PUBLISH_LOCK:
        data = STORE.build()
        if data is not None:
            STATE["data"], STATE["error"] = data, None
            STATE["stamp"] += 1


def sql_worker():
    """در پس‌زمینه: ابتدا ماه جاری، سپس مشتریان و ماه‌های قبل؛ هر گام یک ماه."""
    while True:
        cfg = sql_cfg(read_config())
        STATE["busy"] = True
        try:
            done = STORE.refresh_step(cfg)
            STATE["sql_error"] = None
        except Exception as e:  # قطع اتصال یا خطای کوئری؛ داده قبلی می‌ماند
            STATE["sql_error"] = str(e)
            if STATE["data"] is None:
                STATE["error"] = f"اتصال به SQL برقرار نشد: {e}"
            STATE["busy"] = False
            time.sleep(60)
            continue
        STATE["busy"] = False
        if done:
            # تا داده تازه منتشر نشده، ماه «در حال دریافت» نمایش داده شود
            STATE["publishing"] = done
            try:
                publish()
            finally:
                STATE["publishing"] = None
        else:
            time.sleep(15)


# لایو فقط وقتی کسی داشبورد را باز دارد: هر صفحه باز هر چند ثانیه /api/stamp را می‌خواند. اگر ۲ دقیقه هیچ
# مرورگری نخواند (شب، تعطیلی)، بررسی‌های لایو SQL متوقف می‌شوند؛ با اولین بازدید دوباره، اولین بررسی امضا
# همه تغییرات این فاصله را می‌گیرد. بروزرسانی دوره‌ای (sql_worker) سر جایش است.
VIEWER_IDLE_SECONDS = 120
_last_viewer = [time.time()]


def viewers_idle() -> bool:
    return time.time() - _last_viewer[0] > VIEWER_IDLE_SECONDS


def live_worker():
    """لایو: هر live_seconds ثانیه روزهای تغییرکرده را پیدا و فقط همان‌ها را دوباره می‌خواند (sql_source.live_step).
    جدا از sql_worker، تا خواندن چنددقیقه‌ای یک ماه کامل، داده لحظه‌ای را معطل نکند. live_seconds = 0 یعنی خاموش."""
    while True:
        cfg = sql_cfg(read_config())
        wait = float(cfg.get("live_seconds") or 0)
        if wait <= 0:
            time.sleep(30)
            continue
        if viewers_idle():
            time.sleep(2)
            continue
        try:
            changed = STORE.live_step(cfg)
            if changed:
                publish()
            STATE["live_error"] = None
            live_stock(changed)
        except Exception as e:  # قطع اتصال؛ sql_worker هم همین خطا را نشان می‌دهد
            STATE["live_error"] = str(e)
            wait = max(wait, 30)
        time.sleep(wait)


# موجودی شعب در لایو: با هر تغییر فروش (حداکثر هر دقیقه) یا دست‌کم هر ۵ دقیقه، فقط موجودی دوباره خوانده می‌شود
LIVE_STOCK_MIN, LIVE_STOCK_MAX = 60, 300


def live_stock(changed: bool):
    age = time.time() - INV_SRC.stock_at()
    if INV_SRC.snap is None or age < LIVE_STOCK_MIN or (not changed and age < LIVE_STOCK_MAX):
        return
    try:
        INV_SRC.refresh_stock()
    except Exception as e:  # noqa: BLE001 — خطای خواندن موجودی نباید لایو فروش را متوقف کند
        print("live stock:", e)


def rk_live_worker():
    """لایو راهکاران (انبار کارخانه): امضای تغییر هر live_seconds ثانیه؛ با تغییر، داده دوباره خوانده می‌شود."""
    while True:
        wait = float(RK.settings(read_config())["live_seconds"] or 0)
        if wait <= 0 or not RK.configured(ENV_FILE):
            time.sleep(30)
            continue
        if viewers_idle():
            time.sleep(2)
            continue
        for src in (FACTORY, RK_SALES, RK_EXPORT, RK_REMIT, RK_REORDER):
            try:
                src.live_step()
                src.live_error = None
            except Exception as e:  # قطع اتصال راهکاران؛ داده قبلی می‌ماند
                src.live_error = str(e)
                wait = max(wait, 30)
        time.sleep(wait)


def start():
    STORE.load_cache(sql_cfg(read_config()))
    publish()
    threading.Thread(target=_startup_warm_progress, daemon=True).start()
    threading.Thread(target=sql_worker, daemon=True).start()
    threading.Thread(target=live_worker, daemon=True).start()
    threading.Thread(target=rk_live_worker, daemon=True).start()


def ctx() -> dict:
    d = STATE["data"]
    if d is None:
        raise HTTPException(409, STATE["error"] or "داده‌ای بارگذاری نشده است.")
    cfg = read_config()
    m = d["meta"]
    return {
        "wd_elapsed": cfg.get("wd_elapsed") or m.get("wd_elapsed_file") or 1,
        "wd_total": cfg.get("wd_total") or m.get("wd_total_file") or 26,
        "today": m.get("today"),  # میانگین و پیش‌بینی ماه جاری فقط از روزهای کامل‌شده (قبل از امروز)
        "workdays": workdays(d),  # مخرج میانگین روزانه برای بازه‌های دلخواه
    }


def workdays(d: dict):
    """روزهای کاری تقویم کارآمد (همه به‌جز جمعه)، مرتب؛ None اگر تقویم هنوز خوانده نشده."""
    p = d.get("plan_inputs")
    if not p or p.get("calendar") is None:
        return None
    cal = p["calendar"]
    c = STATE.get("workdays")
    if not c or c[0] is not cal:
        c = (cal, np.sort(cal.loc[cal["workday"], "date"].to_numpy(dtype=object)))
        STATE["workdays"] = c
    return c[1]


def filters(req: Request) -> dict:
    q = req.query_params
    f = {"date_from": q.get("date_from") or None, "date_to": q.get("date_to") or None, "vat": q.get("vat") == "1"}
    for k in list(A.FILTER_FIELDS) + ["inv_type"]:
        vals = q.getlist(k)
        if vals:
            f[k] = vals
    days = sorted({x for x in q.getlist("days") if re.fullmatch(r"\d{4}/\d{2}/\d{2}", x)})
    if days:
        # فیلتر روزانه: فقط همین روزها؛ بازه تاریخ = اولین تا آخرین روز (برای ماه تحقق و محاسبات بازه‌ای)
        f.update(days=days, date_from=days[0], date_to=days[-1])
    if not f["date_from"] and not f["date_to"] and STATE["data"] is not None:
        # بدون فیلتر تاریخ = ماه جاری (با پیش‌بینی پایان ماه)
        m = STATE["data"]["meta"]
        f.update(date_from=m["month_from"], date_to=m["month_to"], default_period=True)
    return f


def with_vat(df: pd.DataFrame | None, f: dict) -> pd.DataFrame | None:
    """حالت «با ارزش افزوده»: مبلغ خالص هر سطر = قابل پرداخت کارآمد (PriceP، پس از همه تخفیف‌ها + ارزش افزوده)،
    تا فروش، برگشتی و درخواست با «مبلغ کل» گزارش‌های کارآمد یکی شوند. ناخالص و تخفیف‌ها تغییر نمی‌کنند."""
    if df is None or not f.get("vat"):
        return df
    return df.assign(net=df["payable"])


def open_requests(rq: pd.DataFrame | None) -> pd.DataFrame | None:
    """درخواست‌های باز: فقط «وضعیت درخواست = ۰» (هنوز فاکتور نشده)؛ فاکتورشده‌ها (۱) و باطل‌ها (۲) کنار می‌روند.
    مبلغ و تعداد درخواست در داشبورد فقط از همین‌هاست؛ بررسی فعالیت ویزیتور (ثبت درخواست، غیرفعال‌ها، مسابقه، پورسانت)
    همه درخواست‌های غیرباطل را می‌بیند، چون درخواست فاکتورشده هم یعنی ویزیتور فعال بوده."""
    return rq[rq["status"] == 0] if rq is not None else None


def frames(req: Request):
    d = STATE["data"]
    c = ctx()
    f = filters(req)
    tx = with_vat(A.apply_filters(d["sales"], f, True), f)
    rq = open_requests(with_vat(A.apply_filters(d["requests"], f, False), f))
    if f.get("inv_type") and rq is not None and "فروش" not in f["inv_type"]:
        rq = rq.iloc[0:0]
    return tx, rq, c, f


def top(g: pd.DataFrame, n: int, cols: list[str]) -> list[dict]:
    return A.records(g.head(n)[[c for c in cols if c in g.columns]])


# ---------------------------------------------------------------- دسته شعب (A / B)
DEFAULT_TIERS = {"A": ["هیبرید تهران", "هیبرید آذربایجان غربی", "هیبرید خراسان", "هیبرید کرمان", "هیبرید اصفهان"]}


def branch_tiers() -> dict:
    return read_config().get("branch_tiers") or DEFAULT_TIERS


def tier_of(branch: str, tiers: dict | None = None) -> str:
    """A: شعب فهرست‌شده در config؛ B: بقیه هیبریدها؛ «سایر»: شعب غیرهیبرید (زنجیره‌ای، اینترنتی، ...)."""
    tiers = tiers or branch_tiers()
    for t, names in tiers.items():
        if branch in names:
            return t
    return "B" if "هیبرید" in str(branch) else "سایر"


def top_by_tier(g: pd.DataFrame, n: int, cols: list[str]) -> dict:
    """n مورد برتر کل و هر دسته شعبه؛ g باید ستون branch داشته باشد."""
    tiers = branch_tiers()
    g = g.assign(tier=g["branch"].map(lambda b: tier_of(b, tiers)))
    out = {"all": top(g, n, cols + ["tier"])}
    for t in sorted(set(g["tier"])):
        out[t] = top(g[g["tier"] == t], n, cols + ["tier"])
    return out


BASE_COLS = ["key", "label", "net", "gross", "qty", "sales_net", "returns_net", "return_rate", "disc_rate",
             "invoices", "customers", "sku", "share", "avg_invoice", "daily_avg", "forecast",
             "req_net", "req_docs", "req_forecast", "last_date"]


# ---------------------------------------------------------------- data source endpoints
def _ts(t: float) -> str | None:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) if t else None


@app.get("/api/sources")
def sources():
    cfg = read_config()
    d = STATE["data"]
    try:
        s = sql_source.settings(sql_source.read_env(ENV_FILE))
        conn = {"server": s["server"], "database": s["database"], "username": s["username"]}
    except loader.DataError as e:
        conn = {"conn_error": str(e)}
    return {"meta": d["meta"] if d else None, "error": STATE["error"],
            "wd_elapsed": cfg.get("wd_elapsed"), "wd_total": cfg.get("wd_total"),
            "sql": {**sql_cfg(cfg), **conn, "error": STATE["sql_error"], "busy": STATE["busy"],
                    "fetching": STORE.fetching or STATE.get("publishing"),
                    "queued": sorted(STORE.force_months | ({STORE.months[0]["month"]} if STORE.force_current and STORE.months else set())),
                    "live_checked": _ts(STORE.live_checked), "live_changed": _ts(STORE.live_changed),
                    "live_error": STATE.get("live_error")},
            "stamp": STATE["stamp"]}


@app.get("/api/stamp")
def stamp():
    _last_viewer[0] = time.time()
    # live: آخرین بررسی لایو تازه و بدون خطا (حداکثر ۳ برابر فاصله بررسی، دست‌کم ۳۰ ثانیه)
    wait = float(sql_cfg(read_config()).get("live_seconds") or 0)
    live = wait > 0 and not STATE.get("live_error") and time.time() - STORE.live_checked <= max(30.0, 3 * wait)
    return {"stamp": STATE["stamp"], "live": live, "rk_stamp": FACTORY.stamp, "rk_live": FACTORY.is_live(),
            "rks_stamp": RK_SALES.stamp, "rks_live": RK_SALES.is_live(), "rke_stamp": RK_EXPORT.stamp, "rkr_stamp": RK_REMIT.stamp, "inv_stamp": INV_SRC.stock_at()}


class SqlReq(BaseModel):
    branch_like: str | None = None
    refresh_minutes: float | None = None
    history_months: int | None = None
    history_from: str | None = None


@app.post("/api/sources/sql")
def save_sql(body: SqlReq):
    cfg = read_config()
    sc = sql_cfg(cfg)
    if body.branch_like is not None:
        sc["branch_like"] = body.branch_like.strip()
    if body.refresh_minutes is not None:
        sc["refresh_minutes"] = max(0.0, body.refresh_minutes)
    if body.history_months is not None:
        sc["history_months"] = min(max(1, body.history_months), 60)
    if body.history_from is not None:
        sc["history_from"] = body.history_from.strip()
    cfg["sql"] = sc
    write_config(cfg)
    STORE.request_refresh()
    return sources()


@app.post("/api/sources/refresh")
def refresh_now():
    """ماه جاری در اولین فرصت دوباره خوانده می‌شود (اگر ماه دیگری در حال دریافت باشد، بعد از آن)."""
    STORE.request_refresh()
    return sources()


class MonthsReq(BaseModel):
    months: list[str] | None = None   # خالی = همه ماه‌های تاریخچه


@app.post("/api/sources/refresh_months")
def refresh_months(body: MonthsReq):
    """ماه‌های انتخاب‌شده (مثلاً ماه قبل که هنوز تسویه و اصلاح می‌شود) به صف خواندن دوباره اضافه می‌شوند."""
    known = [m["month"] for m in STORE.months]
    months = body.months or known
    bad = [m for m in months if m not in known]
    if bad:
        raise HTTPException(400, f"ماه نامعتبر: {', '.join(bad)}")
    STORE.request_months(months)
    return sources()


class Settings(BaseModel):
    wd_elapsed: float | None = None
    wd_total: float | None = None


@app.put("/api/settings")
def settings(body: Settings):
    cfg = read_config()
    cfg["wd_elapsed"] = body.wd_elapsed or None
    cfg["wd_total"] = body.wd_total or None
    write_config(cfg)
    return sources()


# ---------------------------------------------------------------- dashboard endpoints
def _meta_payload(d: dict) -> dict:
    s, r = d["sales"], d["requests"]
    both = pd.concat([s, r]) if r is not None else s

    def opts(col, key=None):
        key = key or col
        g = both.groupby(key)[col].agg(lambda x: x.value_counts().index[0]).sort_values()
        return [{"value": k, "label": v} for k, v in g.items()]

    mode = lambda x: x.value_counts().index[0]
    sellers = both.groupby("seller_key").agg(label=("seller", mode), branch=("branch", mode),
                                             code=("seller_code", "first"),
                                             supervisors=("supervisor", lambda x: sorted(set(x))))
    sup_branch = both.groupby("supervisor")["branch"].agg(mode)
    return {
        "file": d["meta"],
        "dates": sorted(both["date"].unique().tolist()),
        "sales_dates": sorted(s["date"].unique().tolist()),
        "options": {
            "branch": opts("branch"),
            # سرپرست با شعبه‌اش و فروشنده با شعبه و سرپرست‌هایش، تا فهرست‌ها با فیلتر والد محدود شوند
            "supervisor": [{"value": k, "label": k, "group": v} for k, v in sup_branch.sort_index().items()],
            "seller": [{"value": k, "label": f"{v.label} ({v.code})", "group": v.branch, "supervisors": v.supervisors}
                       for k, v in sellers.sort_values("label").iterrows()],
            "brand": opts("brand"),
            "category": opts("category"),
            # زیرگروه‌ها با گروه کلی‌شان، تا فهرست با فیلتر گروه کالا محدود شود
            "group": [{"value": k, "label": k, "group": v} for k, v in
                      both.groupby("product_group")["category"].agg(lambda x: x.value_counts().index[0]).sort_index().items()],
            "city": opts("city"),
            "payment": opts("payment"),
            "inv_type": [{"value": v, "label": v} for v in sorted(s["inv_type"].unique())],
        },
    }


@app.get("/api/meta")
def meta():
    d = STATE["data"]
    c = ctx()
    # گزینه‌های فیلتر روی کل تاریخچه محاسبه و تا تغییر بعدی داده کش می‌شوند
    mc = STATE["meta_cache"]
    if not mc or mc[0] != STATE["stamp"]:
        mc = (STATE["stamp"], _meta_payload(d))
        STATE["meta_cache"] = mc
    tiers = branch_tiers()
    return {**mc[1], "ctx": {k: v for k, v in c.items() if k != "workdays"},
            "branch_tier": {o["value"]: tier_of(o["value"], tiers) for o in mc[1]["options"]["branch"]}}


@app.get("/api/monthly")
def monthly(req: Request):
    """روند ماهانه کل تاریخچه با همه فیلترها به‌جز تاریخ."""
    d = STATE["data"]
    ctx()
    f = {k: v for k, v in filters(req).items() if k not in ("date_from", "date_to", "default_period")}
    return {"months": A.monthly(with_vat(A.apply_filters(d["sales"], f, True), f),
                                open_requests(with_vat(A.apply_filters(d["requests"], f, False), f))),
            "current": d["meta"]["month"]}


@app.get("/api/overview")
def overview(req: Request):
    tx, rq, c, f = frames(req)
    cols = ["key", "label", "net", "share", "req_net"]
    return {
        "kpis": A.kpis(tx, rq, c, f),
        "trend": A.trend(tx, rq),
        "branches": top(A.group_metrics(tx, rq, "branch", c, f), 40, cols),
        "brands": top(A.group_metrics(tx, None, "brand", c, f), 40, cols),
        # همه گروه‌ها با تعداد؛ فرانت‌اند ۱۲ گروه برتر را بر اساس تعداد یا مبلغ جدا می‌کند
        "categories": top(A.group_metrics(tx, None, "category", c, f), 200, cols + ["qty"]),
        # برترین‌ها: کل و جدا برای هر دسته شعبه (A / B / سایر)
        "sellers": top_by_tier(A.group_metrics(tx, None, "seller", c, f, ["branch"]), 10, cols + ["branch"]),
        "customers": top_by_tier(A.group_metrics(tx, None, "customer", c, f, ["branch", "city"]), 10, cols + ["branch"]),
        "discounts": {k: A.discount_by(tx, col) for k, col in
                      (("branch", "branch"), ("category", "category"), ("group", "product_group"))},
    }


@app.get("/api/request-days")
def request_days(req: Request):
    """هشدار ویزیتورهای فهرست پورسانت ماه جاری که در کمتر از ۸۰٪ روز کاری سپری‌شده درخواست ثبت کرده‌اند.
    فیلتر تاریخ اعمال نمی‌شود (همیشه ماه جاری)؛ فیلتر شعبه، سرپرست و فروشنده اعمال می‌شود."""
    d = STATE["data"]
    ctx()
    month = d["meta"]["month"]
    res = K.request_days(COMM.get(month), d["sales"], d["requests"], month, d["meta"].get("today"))
    f = filters(req)
    keep = lambda r: ((not f.get("branch") or r["data_branch"] in f["branch"] or r["branch"] in f["branch"])
                      and (not f.get("supervisor") or r["supervisor"] in f["supervisor"])
                      and (not f.get("seller") or r["seller_key"] in f["seller"]))
    res["visitors"] = [r for r in res["visitors"] if keep(r)]
    return res


@app.get("/api/hybrid")
def hybrid(req: Request):
    tx, rq, c, f = frames(req)
    g = A.group_metrics(tx, rq, "branch", c, f, ["supervisor"])
    heat = tx.groupby(["branch", "date"])[["net", "qty"]].sum().reset_index()
    # درخواست خالص (بدون باطل‌شده‌ها) هر شعبه در هر روز
    heat_req = rq.groupby(["branch", "date"])[["net", "qty"]].sum().reset_index() if rq is not None and len(rq) else heat.iloc[0:0]
    sup = A.group_metrics(tx, rq, "supervisor", c, f, ["branch"])
    ach_month, ach = _hybrid_achievement(f)
    g["target_rial"] = g["key"].map(lambda b: (ach.get(K.bkey(b)) or {}).get("target_rial"))
    g["target_day"] = g["key"].map(lambda b: (ach.get(K.bkey(b)) or {}).get("target_day"))
    g["ach"] = g["key"].map(lambda b: (ach.get(K.bkey(b)) or {}).get("ach"))
    extra = ["mgmt_disc_rate", "target_rial", "target_day", "ach"]
    return {"kpis": A.kpis(tx, rq, c, f), "branches": A.records(g[[x for x in BASE_COLS + extra + ["supervisor"] if x in g]]),
            "supervisors": A.records(sup[[x for x in BASE_COLS + extra + ["branch"] if x in sup]]),
            "heat": A.records(heat), "heat_req": A.records(heat_req), "ach_month": ach_month}


def _hybrid_achievement(f: dict) -> tuple[str, dict]:
    """درصد تحقق هر شعبه هیبرید، عیناً مثل جدول شعبه‌های صفحه «تحقق و پورسانت»:
    ریال ناخالص فاکتور ماه ÷ (تارگت شعبه از فایل «تارگت ناخالص» × روز کاری سپری‌شده ÷ کل روز کاری).
    ماه = ماه بازه تاریخ اگر بازه در یک ماه است، وگرنه ماه جاری؛ فیلترهای دیگر اثر ندارند (تارگت کل شعبه است)."""
    d = STATE["data"]
    lo, hi = f.get("date_from") or "", f.get("date_to") or ""
    month = lo[:7] if lo and lo[:7] == hi[:7] else d["meta"]["month"]
    plan = COMM.get(month)
    wd_e, wd_t = K.workdays(month, d["meta"].get("today"))
    ms = d["sales"][d["sales"]["date"].str.startswith(month)]
    excl = {K.bkey(b) for b in plan.get("excluded_branches") or []}
    if excl:
        ms = ms[~ms["branch"].map(K.bkey).isin(excl)]
    rows = K._branches(ms, None, [], plan, wd_e / wd_t if wd_t else 1.0)
    return month, {r["branch"]: r for r in rows}


@app.get("/api/team")
def team(req: Request):
    tx, rq, c, f = frames(req)
    g = A.group_metrics(tx, rq, "seller", c, f, ["branch", "supervisor", "seller_code"])
    g["rank"] = g["net"].rank(ascending=False, method="min")
    sup = A.group_metrics(tx, rq, "supervisor", c, f)
    roster = _roster_keys(tx, rq)
    if roster is not None:
        g["in_roster"] = g["key"].isin(roster)
    return {"kpis": A.kpis(tx, rq, c, f), "roster_filter": roster is not None,
            "sellers": A.records(g[[x for x in BASE_COLS + ["branch", "supervisor", "seller_code", "rank", "in_roster"] if x in g]]),
            "supervisors": A.records(sup[[x for x in BASE_COLS if x in sup]])}


ROSTER_FROM = "1405/07"  # از مهر ۱۴۰۵ فهرست ویزیتورهای پورسانت مبنای «فروشندگان بدون فروش خالص» است


def _roster_keys(tx: pd.DataFrame, rq: pd.DataFrame | None) -> set | None:
    """seller_keyهای ویزیتورهای «لیست ویزیتور» صفحه پورسانت برای ماه‌های بازه از مهر ۱۴۰۵ به بعد؛
    None یعنی بازه هیچ ماهی از مهر به بعد ندارد (فیلتری اعمال نمی‌شود)."""
    frames_ = [x for x in (tx, rq) if x is not None and len(x)]
    if not frames_:
        return None
    months = sorted({m for x in frames_ for m in x["date"].str[:7].unique() if m >= ROSTER_FROM})
    if not months:
        return None
    d = STATE["data"]
    cols = ["seller_key", "seller", "seller_code", "branch"]
    both = pd.concat([d["sales"][cols]] + ([d["requests"][cols]] if d["requests"] is not None else []), ignore_index=True)
    keys = set()
    for m in months:
        plan = COMM.get(m)
        excl = {K.bkey(b) for b in plan.get("excluded_branches") or []}
        vis = [v for v in plan.get("visitors") or [] if K.bkey(v.get("branch")) not in excl]
        keys |= {x["key"] for x in K.match_sellers(vis, both).values()}
    return keys


def _roster_supervisors(month: str, sales: pd.DataFrame) -> dict[str, str]:
    """seller_key ← سرپرست از «لیست ویزیتور و سرپرست» همان ماه در صفحه پورسانت (ماه بی‌فهرست = فهرست آخرین ماه قبل).
    ویزیتور با شعبه + کد فروشنده پیدا می‌شود؛ نام سرپرست فهرست به نام همان سرپرست در فاکتورهای شعبه برگردانده می‌شود
    (مثلاً «سعید عاشورپور» ← «عاشورپور») تا جمع سرپرست یکی شود. ویزیتور بیرون از فهرست یا بی‌سرپرست = سرپرست فاکتور."""
    listed = {(K.bkey(v.get("branch")), K.norm(v.get("code"))): K.clean_name(v.get("supervisor"))
              for v in COMM.get(month).get("visitors") or [] if v.get("code") and K.clean_name(v.get("supervisor"))}
    if not listed or not len(sales):
        return {}
    pairs = sales[["seller_key", "branch", "seller_code", "supervisor"]].drop_duplicates()
    known: dict[str, set[str]] = {}
    for b, s in zip(pairs["branch"], pairs["supervisor"]):
        if isinstance(s, str) and s.strip():
            known.setdefault(K.bkey(b), set()).add(s)

    def to_db(branch: str, name: str) -> str:
        names = known.get(branch, set())
        hit = [s for s in names if K.norm(s) == name] or [s for s in names if K.norm(s) in name or name in K.norm(s)]
        return hit[0] if len(hit) == 1 else name

    out = {}
    for key, b, code in zip(pairs["seller_key"], pairs["branch"], pairs["seller_code"]):
        sup = listed.get((K.bkey(b), K.norm(code)))
        if sup:
            out[str(key)] = to_db(K.bkey(b), sup)
    return out


def _with_supervisors(df: pd.DataFrame | None, sups: dict[str, str]) -> pd.DataFrame | None:
    if df is None or not len(df) or not sups or "seller_key" not in df or "supervisor" not in df:
        return df
    df = df.copy()
    listed = df["seller_key"].astype(str).map(sups)
    df["supervisor"] = listed.where(listed.notna(), df["supervisor"].astype(object))
    return df


@app.get("/api/report/people")
def report_people(req: Request):
    """ماژول «گزارش اکسل» (بک‌اند مالی): عملکرد ویزیتور، سرپرست و شعبه در بازه با همه فیلترهای داشبورد.
    تخفیف حجمی/نقدی/مدیریتی به نسبت ناخالص فروش؛ تحقق هر شعبه همان «تحقق و پورسانت»؛ ویزیت ثبت‌شده = اسناد درخواست.
    سرپرست هر ویزیتور = سرپرستش در «لیست ویزیتور و سرپرست» ماه پایان بازه (صفحه پورسانت)، وگرنه سرپرست فاکتور."""
    tx, rq, c, f = frames(req)
    end = f.get("date_to") or STATE["data"]["meta"].get("today") or ""
    allx = STATE["data"]["sales"]
    sup_of = _roster_supervisors(end[:7], allx) if len(end) >= 7 else {}
    tx, rq = _with_supervisors(tx, sup_of), _with_supervisors(rq, sup_of)
    sale = tx[~tx["is_return"]]
    cols = BASE_COLS + ["qty", "req_docs", "city", "branch", "supervisor", "seller_code"]

    def disc(key: str) -> pd.DataFrame:
        # تخفیف مدیریتی را خود group_metrics (mgmt_disc_rate) دارد
        d = sale.groupby(key)[["gross", "vol_disc", "cash_disc"]].sum()
        out = pd.DataFrame(index=d.index)
        for k in ("vol_disc", "cash_disc"):
            out[f"{k}_rate"] = d[k] / d["gross"].replace(0, np.nan)
        return out.reset_index().rename(columns={key: "key"})

    def table(dim: str, extra: list[str]) -> pd.DataFrame:
        key = A.DIMS[dim][0]
        g = A.group_metrics(tx, rq, dim, c, f, extra)
        return g.merge(disc(key), on="key", how="left")

    sellers = table("seller", ["branch", "supervisor", "seller_code", "city"])
    sups = table("supervisor", ["branch", "city"])
    branches = table("branch", ["city"])
    # تعداد گروه کالای فروخته‌شده (به‌جای تعداد SKU در اکسل‌ها)
    grp = tx.assign(group=tx["category"].astype(str).replace({"nan": "بدون گروه", "": "بدون گروه"}))
    grp = grp[grp["qty"] > 0]
    for g, dim in ((sellers, "seller"), (sups, "supervisor"), (branches, "branch")):
        g["groups_n"] = g["key"].map(grp.groupby(A.DIMS[dim][0], observed=True)["group"].nunique()).fillna(0).astype(int)
    ach_month, ach = _hybrid_achievement(f)
    for g, col in ((branches, "key"), (sups, "branch"), (sellers, "branch")):
        g["branch_ach"] = g[col].map(lambda b: (ach.get(K.bkey(b)) or {}).get("ach") if isinstance(b, str) else None)
        g["branch_target_rial"] = g[col].map(lambda b: (ach.get(K.bkey(b)) or {}).get("target_rial") if isinstance(b, str) else None)
        g["branch_target_day"] = g[col].map(lambda b: (ach.get(K.bkey(b)) or {}).get("target_day") if isinstance(b, str) else None)
        g["branch_gross"] = g[col].map(lambda b: (ach.get(K.bkey(b)) or {}).get("gross") if isinstance(b, str) else None)
    branches["ach_rank"] = branches["branch_ach"].rank(ascending=False, method="min")
    rates = ["vol_disc_rate", "cash_disc_rate", "mgmt_disc_rate", "branch_ach", "branch_target_rial",
             "branch_target_day", "branch_gross", "ach_rank", "groups_n"]
    pick = lambda g: A.records(g[[x for x in dict.fromkeys(cols + rates) if x in g]])  # noqa: E731
    # فروش هر ویزیتور به تفکیک گروه کالا (نه SKU): تعداد، فروش خالص و تعداد کالای متمایز هر گروه
    sg = sale.assign(group=sale["category"].astype(str).replace({"nan": "بدون گروه", "": "بدون گروه"}))
    sku = (sg.groupby(["seller_key", "group"], observed=True)
           .agg(qty=("qty", "sum"), net=("net", "sum"), items=("product_code", "nunique")).reset_index()
           .sort_values(["seller_key", "net"], ascending=[True, False]))
    # فروش هر ویزیتور به تفکیک برند (پادینا، بیس، ...)
    sb = sale.assign(brand=sale["brand"].astype(str).replace({"nan": "بدون برند", "": "بدون برند", "None": "بدون برند"}))
    brd = (sb.groupby(["seller_key", "brand"], observed=True)
           .agg(qty=("qty", "sum"), net=("net", "sum"), items=("product_code", "nunique")).reset_index()
           .sort_values(["seller_key", "net"], ascending=[True, False]))
    # ریز کامل کالا (SKU) به تفکیک برند و گروه کالا برای هر ویزیتور
    ssku = sale.assign(
        brand=sale["brand"].astype(str).replace({"nan": "بدون برند", "": "بدون برند", "None": "بدون برند"}),
        group=sale["category"].astype(str).replace({"nan": "بدون گروه", "": "بدون گروه", "None": "بدون گروه"}),
        product_code=sale["product_code"].astype(str).replace({"nan": "", "None": ""}),
        product=sale["product"].astype(str).replace({"nan": "بدون نام", "": "بدون نام", "None": "بدون نام"}),
    )
    skus = (ssku.groupby(["seller_key", "brand", "group", "product_code", "product"], observed=True)
            .agg(qty=("qty", "sum"), net=("net", "sum")).reset_index()
            .sort_values(["seller_key", "net"], ascending=[True, False]))
    branch_target_groups = {k: v.get("groups") or [] for k, v in ach.items() if v.get("groups")}
    # فهرست ویزیتورهای هر سرپرست در ۳ ماه منتهی به پایان بازه (آخرین سرپرست و شعبه هر ویزیتور)، تا ویزیتور بدون فروش
    # در همین بازه هم در اکسل سرپرست بیاید
    y, m = (int(end[:4]), int(end[5:7])) if len(end) >= 7 else (0, 0)
    y0, m0 = (y, m - 2) if m > 2 else (y - 1, m + 10)
    since = f"{y0}/{m0:02d}/01"
    recent = _with_supervisors(allx[(allx["date"] >= since) & (allx["date"] <= end)], sup_of).sort_values("date")
    roster = recent.groupby("seller_key", observed=True).agg(label=("seller", "last"), supervisor=("supervisor", "last"),
                                                            branch=("branch", "last"), seller_code=("seller_code", "last"),
                                                            last_date=("date", "max")).reset_index().rename(columns={"seller_key": "key"})
    # آخرین فعالیت هر ویزیتور و سرپرست در کارآمد (فاکتور یا درخواست، تا پایان بازه): مبنای فعال/غیرفعال در اکسل‌ها
    reqs = STATE["data"].get("requests")
    act = pd.concat([x[["date", "seller_key", "supervisor"]] for x in (allx, reqs) if x is not None], ignore_index=True)
    act = _with_supervisors(act[act["date"] <= end], sup_of)
    last_act = {str(k): v for k, v in act.groupby("seller_key", observed=True)["date"].max().items() if isinstance(v, str)}
    sup_last = {str(k): v for k, v in act.groupby("supervisor", observed=True)["date"].max().items() if isinstance(v, str)}
    return {"last_activity": last_act, "supervisor_last_activity": sup_last,"date_from": f.get("date_from"), "date_to": f.get("date_to"), "ach_month": ach_month, "kpis": A.kpis(tx, rq, c, f),
            "sellers": pick(sellers), "supervisors": pick(sups), "branches": pick(branches),
            "branch_target_groups": branch_target_groups,
            "seller_products": A.records(sku.rename(columns={"seller_key": "key"})),
            "seller_brands": A.records(brd.rename(columns={"seller_key": "key"})),
            "seller_skus": A.records(skus.rename(columns={"seller_key": "key"})),
            "roster_since": since, "roster": A.records(roster), **_report_roster_targets(end[:7], allx, sup_of)}


def _roster_base(month: str, rv: list[dict]) -> str:
    """ماهی که همین فهرست ویزیتورها برایش بارگذاری شده: از ماه‌های ذخیره‌شده تا وقتی فهرست ماه قبل همین است عقب می‌رود
    (ماه بعد که فقط تارگتش ذخیره شده و فهرستش از ماه قبل آمده، مبنای فهرست را عوض نمی‌کند)."""
    sig = lambda vs: sorted((K.bkey(v.get("branch")), K.clean_name(v.get("name"))) for v in vs or [])  # noqa: E731
    mine, base = sig(rv), month
    for m in reversed([m for m in COMM.months() if m <= month]):
        if sig(COMM.get(m).get("visitors")) != mine:
            break
        base = m
    return base


def _report_roster_targets(month: str, allx: pd.DataFrame, sup_of: dict[str, str]) -> dict:
    """برای اکسل‌های گزارش‌ساز، از «لیست ویزیتور و سرپرست» و تارگت‌های همان ماه در صفحه پورسانت
    (ماه بدون فهرست = فهرست آخرین ماه قبل):
    - listed: ویزیتورهای فهرست (فعال) با seller_key پیدا‌شده در داده، یا بدون کلید اگر هنوز فروشی ندارند (نفر تازه)؛
    - listed_supervisors: نام سرپرستان فهرست؛ هر کس بیرون از فهرست باشد در اکسل «غیرفعال» علامت می‌خورد؛
    - targets: seller_key ← تارگت ریالی ماه، تارگت تا امروز، فروش ناخالص ماه و درصد تحقق (همان صفحه پورسانت)
      و تحقق تعدادی هر گروه کالا."""
    if len(month) < 7:
        return {"roster_month": None, "listed": [], "listed_supervisors": [], "targets": {}, "supervisor_targets": {}}
    plan = COMM.get(month)
    rv = plan.get("visitors") or []
    if not rv:
        return {"roster_month": None, "listed": [], "listed_supervisors": [], "targets": {}, "supervisor_targets": {}}
    # ماه مبنای فهرست (ماهی که فایل لیست برایش بارگذاری شده، مثلاً مهر)؛ نفری که اولین فروشش بعد از شروع این ماه است
    # «تازه» حساب می‌شود و بیرون از لیست هم فعال است، ولی قدیمی‌های بیرون از لیست غیرفعال‌اند
    base = _roster_base(month, rv)
    first = allx[~allx["is_return"]].groupby("seller_key", observed=True)["date"].min()
    first_sale = {str(k): v for k, v in first.items() if isinstance(v, str)}
    match = K.match_sellers(rv, allx)
    listed = []
    for v in rv:
        k = (match.get(v["id"]) or {}).get("key")
        listed.append({"key": k, "label": v.get("name"), "branch": v.get("branch"), "seller_code": v.get("code"),
                       "supervisor": (sup_of.get(str(k)) if k is not None else None) or v.get("supervisor"), "note": v.get("note") or ""})
    sups = {K.clean_name(s.get("name")) for s in plan.get("supervisors") or []} | {K.clean_name(v.get("supervisor")) for v in rv}
    sups |= set(sup_of.values())
    targets = {}
    supervisor_targets = {}
    if plan.get("targets") or plan.get("supervisors") or plan.get("branch_targets"):
        d = STATE["data"]
        wd_e, wd_t = K.workdays(month, d["meta"].get("today"))
        day_share = wd_e / wd_t if wd_t else 1.0
        try:
            res = K.compute(plan, d["sales"], d["requests"], month, wd_e, wd_t, None)
        except Exception:  # noqa: BLE001 — نبود تارگت نباید گزارش را خراب کند
            res = {"visitors": [], "supervisors": []}
        for r in res.get("visitors") or []:
            if r.get("seller_key") is None or not (r.get("target_rial") or any(g.get("target") for g in r["groups"])):
                continue
            t_rial = r.get("target_rial")
            gross = float(r.get("gross") or 0.0)
            targets[str(r["seller_key"])] = {
                "target_rial": t_rial,
                "target_day": r.get("target_day"),
                "target_gross": gross,
                "target_progress": (gross / float(t_rial)) if t_rial else None,
                "target_ach": r.get("ach"),
                "target_remaining": max(0.0, float(t_rial) - gross) if t_rial else None,
                "target_groups": [
                    {
                        "group": g["key"],
                        "qty": g["qty"],
                        "target": g["target"],
                        "target_day": g["target_day"],
                        "ach": g["ach_day"],
                        "remaining": max(0.0, float(g["target"]) - float(g["qty"] or 0)),
                    }
                    for g in r["groups"]
                    if g.get("target")
                ],
            }
        for s in res.get("supervisors") or []:
            t1 = s.get("t1")
            if not t1:
                continue
            gross = float(s.get("gross") or 0.0)
            t1_f = float(t1)
            t_day = t1_f * day_share if day_share else None
            skey = f"{K.bkey(s.get('branch'))}|{K.clean_name(s.get('name'))}"
            supervisor_targets[skey] = {
                "branch": s.get("branch") or "",
                "name": s.get("name") or "",
                "target_rial": t1_f,
                "target_t2_rial": float(s["t2"]) if s.get("t2") else None,
                "target_day": t_day,
                "target_gross": gross,
                "target_progress": gross / t1_f if t1_f else None,
                "target_ach": gross / t_day if t_day else None,
                "target_remaining": max(0.0, t1_f - gross),
                "sales_scope": s.get("sales_scope") or "team",
            }
    return {"roster_month": month, "roster_base": base, "first_sale": first_sale,
            "listed": listed, "listed_supervisors": sorted(s for s in sups if s),
            "targets": targets, "supervisor_targets": supervisor_targets}


@app.get("/api/inactive")
def inactive(req: Request):
    """فروشندگان غیرفعال: از ۱۴۰۴ درخواست داشته‌اند ولی از ماه since (پیش‌فرض اردیبهشت ۱۴۰۵) هیچ درخواستی ندارند.
    کل تاریخچه بارگذاری‌شده بررسی می‌شود (فیلتر تاریخ اعمال نمی‌شود؛ بقیه فیلترها و ارزش افزوده بله)."""
    d = STATE["data"]
    ctx()
    since = (req.query_params.get("since") or "1405/02")[:7] + "/01"
    f = {k: v for k, v in filters(req).items() if k not in ("date_from", "date_to", "default_period")}
    s = with_vat(A.apply_filters(d["sales"], f, True), f)
    r = with_vat(A.apply_filters(d["requests"], f, False), f)
    if r is None or not len(r):
        return {"since": since, "rows": [], "months": [], "active": 0, "no_request": 0}
    key = "seller_key"
    mode = lambda x: x.value_counts().index[0]
    both = pd.concat([s[[key, "seller", "seller_code", "branch", "supervisor", "date"]],
                      r[[key, "seller", "seller_code", "branch", "supervisor", "date"]]])
    g = both.groupby(key, observed=True).agg(label=("seller", mode), seller_code=("seller_code", "first"),
                                             branch=("branch", mode), supervisor=("supervisor", mode),
                                             first_date=("date", "min"), last_any=("date", "max"))
    sale, ret = s[~s["is_return"]], s[s["is_return"]]
    g["last_req"] = r.groupby(key, observed=True)["date"].max()
    g["last_sale"] = sale.groupby(key, observed=True)["date"].max()
    g["last_return"] = ret.groupby(key, observed=True)["date"].max()
    g["req_docs"] = r.groupby(key, observed=True)["inv_id"].nunique()
    g["net"] = s.groupby(key, observed=True)["net"].sum()
    g["req_net"] = r.groupby(key, observed=True)["net"].sum()
    after = s[s["date"] >= since]
    g["sales_after"] = after[~after["is_return"]].groupby(key, observed=True)["net"].sum()
    g["returns_after"] = -after[after["is_return"]].groupby(key, observed=True)["net"].sum()
    g = g.fillna({"req_docs": 0, "net": 0, "req_net": 0, "sales_after": 0, "returns_after": 0})
    had = g[g["req_docs"] > 0]
    out = had[had["last_req"] < since].copy()
    out["status"] = np.where(out["sales_after"] > 0, "فاکتور مستقیم بدون درخواست",
                             np.where(out["returns_after"] > 0, "فقط برگشتی", "بدون فعالیت"))
    out = out.sort_values("last_req", ascending=False)

    # تاریخچه ماهانه هر فروشنده غیرفعال
    months = sorted(set(s["month"]) | set(r["month"]))
    ks = set(out.index)
    ss, rr = s[s[key].isin(ks)], r[r[key].isin(ks)]
    piv = lambda df, val, fn: df.pivot_table(index=key, columns="month", values=val, aggfunc=fn, fill_value=0, observed=True) \
        .reindex(index=out.index, columns=months, fill_value=0)
    h_net = piv(ss, "net", "sum")
    h_ret = piv(ss[ss["is_return"]].assign(net=lambda x: -x["net"]), "net", "sum")
    h_req = piv(rr, "inv_id", "nunique")
    h_reqnet = piv(rr, "net", "sum")
    h_inv = A._invoice_counts(ss, [key, "month"]).unstack(fill_value=0).reindex(index=out.index, columns=months, fill_value=0) \
        if len(ss) else h_req * 0
    rows = A.records(out.reset_index().rename(columns={key: "key"}))
    for row in rows:
        k = row["key"]
        row["hist"] = {"net": [float(x) for x in h_net.loc[k]], "returns": [float(x) for x in h_ret.loc[k]],
                       "req": [int(x) for x in h_req.loc[k]], "req_net": [float(x) for x in h_reqnet.loc[k]],
                       "invoices": [int(x) for x in h_inv.loc[k]]}
    return {"since": since, "months": months, "rows": rows,
            "active": int((had["last_req"] >= since).sum()), "no_request": int((g["req_docs"] == 0).sum())}


@app.get("/api/products")
def products(req: Request):
    tx, rq, c, f = frames(req)
    p = A.group_metrics(tx, rq, "product", c, f, ["brand", "category", "product_group"])
    abc = A.pareto(p)
    p["abc"] = p["key"].map(abc.pop("abc", {})).fillna("-")
    bc = tx.groupby(["brand", "category"])[["net", "qty"]].sum().reset_index()
    brands = A.group_metrics(tx, rq, "brand", c, f)
    cats = A.group_metrics(tx, rq, "category", c, f)
    groups = A.group_metrics(tx, rq, "group", c, f, ["category", "brand"])
    abc_cat = A.pareto(cats)
    abc_cat.pop("abc", None)
    return {"kpis": A.kpis(tx, rq, c, f), "pareto_cat": abc_cat,
            "brands": A.records(brands[[x for x in BASE_COLS + ["forecast_qty"] if x in brands]]),
            "categories": A.records(cats[[x for x in BASE_COLS + ["forecast_qty"] if x in cats]]),
            "groups": A.records(groups[[x for x in BASE_COLS + ["category", "brand"] if x in groups]]),
            "products": A.records(p[[x for x in BASE_COLS + ["brand", "category", "product_group", "abc"] if x in p]]),
            "brand_category": A.records(bc[(bc["net"] > 0) | (bc["qty"] > 0)]), "pareto": abc}


@app.get("/api/customers")
def customers(req: Request):
    tx, rq, c, f = frames(req)
    g = A.group_metrics(tx, rq, "customer", c, f, ["branch", "city", "seller"])
    # اولین خرید هر مشتری در کل تاریخچه بارگذاری‌شده (فقط فاکتور فروش با تعداد مثبت)
    s_all = STATE["data"]["sales"]
    first = s_all[~s_all["is_return"] & (s_all["qty"] > 0)].groupby("customer_code")["date"].min()
    g["first_date"] = g["key"].map(first)
    lo, hi = f.get("date_from") or "", f.get("date_to") or "9999"
    new_customers = int(((g["first_date"] >= lo) & (g["first_date"] <= hi) & (g["net"] > 0)).sum())
    g["days_active"] = g["key"].map(tx.groupby("customer_code")["date"].nunique()).fillna(0)
    ab = A.pareto(g)
    g["abc"] = g["key"].map(ab.pop("abc", {})).fillna("-")
    # توزیع مشتریان بر اساس دفعات خرید (روزهای دارای فاکتور مؤثر)
    freq = g[g["invoices"] > 0]["invoices"].clip(upper=5).value_counts().sort_index()
    return {"kpis": A.kpis(tx, rq, c, f), "new_customers": new_customers, "history_from": s_all["date"].min(),
            "customers": A.records(g[[x for x in BASE_COLS + ["branch", "city", "seller", "first_date",
                                                               "days_active", "abc"] if x in g]]),
            "pareto": ab,
            "frequency": [{"k": int(k), "count": int(v)} for k, v in freq.items()],
            "cities": A.records(A.group_metrics(tx, None, "city", c, f).head(20)[["key", "label", "net", "customers"]])}


def disc_seller(tx: pd.DataFrame) -> list[dict]:
    """جدول تخفیفات به تفکیک ویزیتور: همان discount_by روی seller_key، با نام ویزیتور، شعبه و سرپرست."""
    rows = A.discount_by(tx, "seller_key")
    sale = tx[~tx["is_return"]]
    names = sale.groupby("seller_key", observed=True)[[c for c in ("seller", "branch", "supervisor") if c in sale]].first()
    for r in rows:
        info = names.loc[r["key"]] if r["key"] in names.index else {}
        for c in ("seller", "branch", "supervisor"):
            r[c] = info.get(c) if hasattr(info, "get") else None
    return rows


@app.get("/api/analysis")
def analysis(req: Request):
    tx, rq, c, f = frames(req)
    sale = tx[~tx["is_return"]]
    ret = tx[tx["is_return"]]

    disc_by = lambda col: A.discount_by(tx, col)

    def ret_by(col, label=None):
        return A.returns_by(ret, sale, col, label or col)

    pay = tx.groupby("payment").agg(net=("net", "sum"), invoices=("customer_code", "size")).reset_index()
    pay["invoices"] = pay["payment"].map(A._invoice_counts(tx, ["payment"])).fillna(0)
    status = None
    if rq is not None and len(rq):
        st = rq.groupby(["branch", "status"])["net"].sum().unstack(fill_value=0)
        st = st.rename(columns={0: "open", 1: "done"}).reset_index()
        for k in ("open", "done"):
            if k not in st:
                st[k] = 0
        status = A.records(st.sort_values("done", ascending=False))
    price = sale[sale["qty"] > 0].copy()
    price["eff_price"] = price["net"] / price["qty"]
    bins = [0, 1e6, 2e6, 3e6, 5e6, 1e7, 5e7, np.inf]
    # مرزها به ریال؛ برچسب‌ها به تومان (۱ تومان = ۱۰ ریال)
    labels = ["< ۱۰۰ هزار", "۱۰۰–۲۰۰ هزار", "۲۰۰–۳۰۰ هزار", "۳۰۰–۵۰۰ هزار", "۵۰۰ هزار–۱ میلیون",
              "۱–۵ میلیون", "> ۵ میلیون"]
    price["band"] = pd.cut(price["eff_price"], bins=bins, labels=labels, right=False)
    pb = price.groupby("band", observed=False).agg(net=("net", "sum"), qty=("qty", "sum")).reset_index()
    return {"kpis": A.kpis(tx, rq, c, f),
            "disc_category": disc_by("category"), "disc_group": disc_by("product_group"), "disc_branch": disc_by("branch"), "disc_seller": disc_seller(tx),
            "ret_branch": ret_by("branch"), "ret_category": ret_by("category"), "ret_group": ret_by("product_group"),
            "ret_product": ret_by("product_code", "product"),
            "payment": A.records(pay.sort_values("net", ascending=False)),
            "req_status": status, "price_bands": A.records(pb.rename(columns={"band": "key"})),
            "trend": A.trend(tx, rq)}


@app.get("/api/detail/{dim}")
def detail(dim: str, key: str, req: Request):
    if dim not in A.DIMS:
        raise HTTPException(404, "بعد نامعتبر")
    tx, rq, c, f = frames(req)
    col, labcol = A.DIMS[dim]
    t = tx[tx[col] == key]
    r = rq[rq[col] == key] if rq is not None else None
    # محدوده والد، مثلاً گروه «اسپری مو» فقط در برند «پادینا»: within=brand:پادینا
    within = []
    for w in req.query_params.getlist("within"):
        wd, _, wk = w.partition(":")
        if wd not in A.DIMS or wd == dim or not wk:
            raise HTTPException(400, "محدوده نامعتبر")
        wcol, wlab = A.DIMS[wd]
        t = t[t[wcol] == wk]
        r = r[r[wcol] == wk] if r is not None else None
        within.append({"dim": wd, "key": wk})
    src = t if len(t) else (r if r is not None else t)
    if not len(src):
        raise HTTPException(404, "برای این مورد در محدوده فیلتر داده‌ای نیست.")
    label = src[labcol].value_counts().index[0]
    for w in within:
        w["label"] = src[A.DIMS[w["dim"]][1]].value_counts().index[0]
    scoped = {w["dim"] for w in within}
    # همه مقادیر هر بعد: تعداد کل و مهم‌ترین‌ها بر اساس فروش خالص (نه تعداد سطر)
    info = {}
    for k, (kc, lc) in (("branch", ("branch", "branch")), ("supervisor", ("supervisor", "supervisor")),
                        ("seller", ("seller_key", "seller")), ("brand", ("brand", "brand")),
                        ("category", ("category", "category")), ("group", ("product_group", "product_group")),
                        ("city", ("city", "city")),
                        ("route", ("route", "route")), ("payment", ("payment", "payment"))):
        if k == dim or k in scoped or kc not in src:
            continue
        g = src.groupby(kc).agg(net=("net", "sum"), label=(lc, "first")).sort_values("net", ascending=False)
        info[k] = {"count": int(len(g)),
                   "top": [{"key": str(i), "label": v} for i, v in g["label"].head(3).items()]}
    breakdowns = {}
    cols = ["key", "label", "net", "qty", "invoices", "customers", "share", "returns_net"]
    for d in ("branch", "supervisor", "seller", "brand", "category", "group", "product", "customer", "city"):
        if d == dim or d in scoped:
            continue
        g = A.group_metrics(t, None, d, c, f)
        if g["key"].nunique() > 1 or d in ("product", "customer"):
            breakdowns[d] = top(g, len(g), cols)  # همه موارد؛ نمودار ۱۲ مورد اول را نشان می‌دهد
    extra = {}
    if dim == "customer":
        cm = STATE["data"]["customers"]
        if cm is not None:
            m = cm[cm["customer_code"] == key]
            if len(m):
                extra["master"] = A.records(m.head(1))[0]
    code = src["seller_code"].iat[0] if dim == "seller" else (key if dim in ("product", "customer") else None)
    return {"dim": dim, "key": key, "code": code, "label": label, "within": within, "info": info, "kpis": A.kpis(t, r, c, f),
            "trend": A.trend(t, r), "breakdowns": breakdowns, "lines": A.lines(t), **extra}


# ---------------------------------------------------------------- گزارش‌های مشابه شیت‌های اکسل
def _dims(req: Request, default: str) -> list[str]:
    dims = [d for d in (req.query_params.get("dims") or default).split(",") if d]
    if not dims or any(d not in A.DIMS for d in dims):
        raise HTTPException(400, "ابعاد نامعتبر")
    return dims


def _report_day(req: Request, tx: pd.DataFrame) -> str:
    """روز گزارش؛ پیش‌فرض آخرین روز دارای فاکتور فروش در بازه انتخاب‌شده."""
    rd = req.query_params.get("report_day")
    dates = tx["date"] if len(tx) else STATE["data"]["sales"]["date"]
    return rd if rd else dates.max()


def _dates(f: dict) -> list[str]:
    d = STATE["data"]
    both = pd.concat([d["sales"]["date"], d["requests"]["date"]]) if d["requests"] is not None else d["sales"]["date"]
    ds = sorted(both.unique())
    keep = set(f["days"]) if f.get("days") else None
    return [x for x in ds if (not f.get("date_from") or x >= f["date_from"]) and (not f.get("date_to") or x <= f["date_to"])
            and (keep is None or x in keep)]


@app.get("/api/report_tree")
def report_tree(req: Request):
    tx, rq, c, f = frames(req)
    return A.report_tree(tx, rq, c, f, _dims(req, "branch,seller"), _report_day(req, tx))


@app.get("/api/category_matrix")
def category_matrix(req: Request):
    tx, rq, c, f = frames(req)
    cats = STATE["data"]["meta"].get("core_categories") or []
    return A.category_matrix(tx, _dims(req, "branch,seller"), cats)


@app.get("/api/team_report")
def team_report(req: Request):
    """گزارش کامل تیم فروش: شعبه ← فروشنده با خلاصه عملکرد، از ابتدای ماه و ماتریس گروه کالا."""
    tx, rq, c, f = frames(req)
    return A.team_report(tx, rq, c, f, STATE["data"]["meta"].get("core_categories") or [])


@app.get("/api/daily_matrix")
def daily_matrix(req: Request):
    tx, rq, c, f = frames(req)
    metric = req.query_params.get("metric", "net")
    if metric not in ("net", "qty", "invoices"):
        raise HTTPException(400, "شاخص نامعتبر")
    source = req.query_params.get("source", "sales")
    df = rq if source == "requests" else tx
    if df is None:
        raise HTTPException(404, "شیت درخواست در فایل نیست.")
    days, _ = A.elapsed_days(c, f, tx, rq)
    return A.daily_matrix(df, _dims(req, "branch,seller"), metric, _dates(f), days)


@app.get("/api/brand_share")
def brand_share(req: Request):
    tx, rq, c, f = frames(req)
    brands = tx.groupby("brand")["net"].sum().sort_values(ascending=False)
    return A.brand_share(tx, [b for b in brands.index if b != loader.UNKNOWN])


# ---------------------------------------------------------------- برنامه‌ریزی و تارگت (planning.py)
def planner() -> PL.Planner:
    """یک Planner برای هر نسخه داده و تنظیمات؛ قیمت‌ها، منحنی ماه و بک‌تست داخل آن کش می‌شوند."""
    c = ctx()
    cfg = read_config()
    key = (STATE["stamp"], json.dumps(cfg.get("plan") or {}, sort_keys=True), c["wd_total"], c["wd_elapsed"])
    p = STATE["planner"]
    if not p or p[0] != key:
        p = (key, PL.Planner(STATE["data"], cfg, c))
        STATE["planner"] = p
    return p[1]


def plan_months(pl: PL.Planner) -> list[str]:
    """ماه‌های قابل برنامه‌ریزی: ماه جاری و دو ماه بعد."""
    return [PL.month_add(pl.cur, k) for k in range(3)]


def _check_month(pl: PL.Planner, month: str | None) -> str:
    month = month or pl.cur
    if month not in plan_months(pl) and month not in PLANS.months():
        raise HTTPException(400, "ماه نامعتبر")
    return month


CELL_COLS = ["key", "branch", "category", "main", "base", "idx", "suggest", "final", "override", "jump",
             "last", "last_net", "ly", "ly_net", "price_net", "price_gross", "target_net", "target_gross"]


def _plan_payload(pl: PL.Planner, plan: dict, t: dict) -> dict:
    cells = t["cells"]
    out = {"month": t["month"], "main": t["main"], "wd": t["wd"], "wd_calendar": t["wd_calendar"],
           "warnings": t["warnings"], "last_month": t.get("last_month"), "ly_month": t.get("ly_month"),
           "plan": {k: plan.get(k) for k in ("growth", "wd", "locked", "locked_at", "updated_at", "saved")},
           "n_overrides": len(plan.get("overrides") or {}),
           "base_months": {b: v["base_months"] for b, v in (t.get("info") or {}).get("branches", {}).items()},
           "season": {"available": pl.season.get("available"), "factor_mm": t["month"][5:7]}}
    if not len(cells):
        return {**out, "cells": [], "branches": [], "categories": []}
    cols = [c for c in CELL_COLS if c in cells]
    out["cells"] = A.records(cells[cols])
    sums = ["target_net", "target_gross", "last_net", "ly_net"]
    b = cells.groupby("branch")[sums].sum().reset_index()
    b["overrides"] = b["branch"].map(cells[cells["override"].astype(bool)].groupby("branch").size()).fillna(0)
    out["branches"] = A.records(b.sort_values("target_net", ascending=False))
    cg = cells.groupby("category")[["suggest", "final", "last", "ly"] + sums].sum().reset_index()
    cg["main"] = cg["category"].isin(t["main"])
    out["categories"] = A.records(cg.sort_values("target_net", ascending=False))
    out["total"] = {k: float(cells[k].sum()) for k in sums}
    return out


@app.get("/api/plan/overview")
def plan_overview():
    pl = planner()
    months = []
    for m in plan_months(pl):
        p = PLANS.get(m)
        months.append({"month": m, "saved": p.get("saved", False), "locked": p.get("locked", False),
                       "current": m == pl.cur, "wd_calendar": pl.cal.wd_month(m), "abnormal": PL.is_abnormal(m, pl.ps)})
    se = pl.season
    return {"current": pl.cur, "today": pl.today, "months": months, "saved_months": PLANS.months(),
            "settings": pl.ps, "defaults": PL.DEFAULTS, "inputs_fetched": pl.inputs_fetched,
            "season": {"available": se.get("available"), "years": se.get("years"), "first": se.get("first"),
                       "last": se.get("last"), "total": se.get("total"), "by_cat": se.get("by_cat"),
                       "applied": {mm: PL.season_factor(se, pl.ps, "", mm) for mm in (f"{i:02d}" for i in range(1, 13))}},
            "curve": pl.pace_curve(), "main": pl.main_categories(),
            "branches": sorted(pl.first_month), "categories": sorted(pl.s["category"].unique().tolist())}


@app.get("/api/plan/target")
def plan_target(month: str | None = None):
    pl = planner()
    month = _check_month(pl, month)
    plan = PLANS.get(month)
    return _plan_payload(pl, plan, pl.target(plan))


class PlanReq(BaseModel):
    month: str
    growth: float | None = None
    wd: float | None = None
    clear_wd: bool = False
    overrides: dict[str, float | None] | None = None
    action: str | None = None   # lock | unlock | reset


@app.put("/api/plan/target")
def plan_save(body: PlanReq):
    pl = planner()
    month = _check_month(pl, body.month)
    plan = PLANS.get(month)
    if body.action == "unlock":
        plan.update(locked=False, locked_at=None, snapshot=None)
    elif plan.get("locked"):
        raise HTTPException(409, "تارگت این ماه قفل است؛ برای تغییر، اول قفل را باز کنید.")
    else:
        if body.growth is not None:
            plan["growth"] = min(max(body.growth, -0.9), 5.0)
        if body.wd is not None:
            plan["wd"] = min(max(body.wd, 1.0), 31.0)
        if body.clear_wd:
            plan["wd"] = None
        if body.overrides:
            ov = dict(plan.get("overrides") or {})
            for k, v in body.overrides.items():
                if PL.SEP not in k:
                    raise HTTPException(400, "کلید نامعتبر")
                if v is None:
                    ov.pop(k, None)
                else:
                    ov[k] = max(float(v), 0.0)
            plan["overrides"] = ov
        if body.action == "reset":
            plan["overrides"] = {}
        if body.action == "lock":
            t = pl.target(plan)
            if not len(t["cells"]):
                raise HTTPException(409, "تارگتی برای قفل کردن وجود ندارد.")
            keep = ["key", "branch", "category", "base", "idx", "suggest", "final", "override", "price_net", "price_gross"]
            now = time.strftime("%Y-%m-%d %H:%M")
            plan.update(locked=True, locked_at=now, snapshot={
                "created": now, "cells": A.records(t["cells"][keep]), "price_book": pl.price_book(),
                "info": t.get("info"), "wd": t["wd"], "main": t["main"]})
    plan = PLANS.put(plan)
    return _plan_payload(pl, plan, pl.target(plan))


@app.get("/api/plan/track")
def plan_track():
    pl = planner()
    plan = PLANS.get(pl.cur)
    t = pl.track(plan)
    out = _plan_payload(pl, plan, t)
    if len(t["cells"]):
        cols = CELL_COLS + ["actual", "actual_net", "basis", "basis_net", "ach", "ach_net", "forecast", "forecast_net",
                            "need_daily", "need_daily_net", "cur_daily", "cur_daily_net", "ratio", "status"]
        out["cells"] = A.records(t["cells"][[c for c in cols if c in t["cells"]]])
        out["branches"] = A.records(t["branches"].sort_values("target_net", ascending=False))
        out["categories"] = A.records(t["categories"].sort_values("target_net", ascending=False))
        out["total"] = t["total"]
    out.update(elapsed=t["elapsed"], wd_total=t["wd_total"], expected_share=t["expected_share"],
               thresholds={"green": pl.ps["green"], "yellow": pl.ps["yellow"]})
    return out


@app.get("/api/plan/compare")
def plan_compare(req: Request):
    pl = planner()
    q = req.query_params
    metric = q.get("metric", "qty")
    if metric not in ("qty", "net", "gross"):
        raise HTTPException(400, "شاخص نامعتبر")
    year = q.get("year") or pl.cur[:4]
    # تارگت ماه‌هایی که تارگت ذخیره‌شده دارند، به‌علاوه پیش‌نویس ماه جاری
    targets = {}
    for m in sorted(set(PLANS.months()) | {pl.cur}):
        if m[:4] == year:
            t = pl.target(PLANS.get(m))
            if len(t["cells"]):
                targets[m] = t["cells"]
    return pl.compare(year, q.getlist("category"), q.getlist("branch"), metric, q.get("lfl") == "1", targets)


@app.get("/api/plan/eval")
def plan_eval():
    pl = planner()
    if not hasattr(pl, "_bt"):
        pl._bt = pl.backtest(8)
    # تاریخچه تحقق: ماه‌های بسته‌ای که تارگت ذخیره‌شده دارند
    history = []
    for m in PLANS.months():
        if m >= pl.cur or m not in pl.months:
            continue
        p = PLANS.get(m)
        t = pl.target(p)
        if not len(t["cells"]):
            continue
        act = pl.mbc.loc[m].groupby(level="branch")["net"].sum()
        g = t["cells"].groupby("branch")["target_net"].sum()
        for b, v in g.items():
            history.append({"month": m, "branch": b, "target_net": float(v), "actual_net": float(act.get(b, 0.0)),
                            "ach": float(act.get(b, 0.0) / v) if v else None, "locked": bool(p.get("locked"))})
    return {"backtest": pl._bt, "history": history, "curve": pl.pace_curve()}


class PlanSettings(BaseModel):
    abnormal_months: list[str] | None = None
    farvardin_abnormal: bool | None = None
    base_months: int | None = None
    season: bool | None = None
    season_shrink: float | None = None
    green: float | None = None
    yellow: float | None = None
    price_alert: float | None = None


@app.put("/api/plan/settings")
def plan_settings(body: PlanSettings):
    cfg = read_config()
    ps = dict(cfg.get("plan") or {})
    for k, v in body.model_dump(exclude_none=True).items():
        if k == "abnormal_months":
            v = sorted({m.strip().replace("-", "/")[:7] for m in v if len(m.strip()) >= 7})
        elif k == "base_months":
            v = min(max(int(v), 1), 6)
        elif k in ("season_shrink", "green", "yellow", "price_alert"):
            v = min(max(float(v), 0.0), 2.0)
        ps[k] = v
    cfg["plan"] = ps
    write_config(cfg)
    return plan_overview()


# ---------------------------------------------------------------- موجودی و پیشنهاد سفارش (inventory.py)
INV_OVERVIEW: dict = {"key": None, "data": None, "at": 0.0}
# در حالت لایو stamp مدام عوض می‌شود؛ نمای کلی شعب (محاسبه همه شعب) حداکثر هر چند دقیقه یک بار دوباره ساخته می‌شود
INV_OVERVIEW_MIN_SECONDS = 300
INV_LOCK = threading.Lock()


@app.get("/api/inventory/branches")
def inventory_branches():
    """فهرست شعب هیبرید برای فیلتر شعبه (بدون محاسبه؛ حتی اگر محاسبه یک شعبه خطا بدهد)."""
    d = STATE["data"]
    ctx()
    branches = INV.inventory_branches(d)
    return {"branches": branches, "labels": INV.branch_labels(branches), "default": INV.settings(read_config())["branch"]}


def _inv_selection(d, cfg, branch, store) -> tuple[list[str], list[int] | None]:
    """شعب انتخابی (یک یا چند، با پارامتر branch تکراری) و انبارهای انتخابی (store تکراری؛ خالی = همه انبارها)."""
    branches = INV.inventory_branches(d)
    sel = [b for b in dict.fromkeys(branch or []) if b] or [INV.settings(cfg)["branch"]]
    bad = [b for b in sel if b not in branches]
    if bad:
        raise HTTPException(400, f"شعبه «{'، '.join(bad)}» در داده فروش نیست.")
    return sel, [int(x) for x in store] if store else None


# نتیجه محاسبه هر انتخاب (شعبه یا چند شعبه + انبار) نگه داشته می‌شود تا با هر به‌روزرسانی لایو فروش (stamp، هر دقیقه)
# انتخاب همه هیبریدها از نو (حدود ۲۰ محاسبه) ساخته نشود. موجودی مثل قبل لایو است: با هر بار خواندن دوباره موجودی
# از کارآمد (live_stock، هر ۱ تا ۵ دقیقه) نتیجه باطل می‌شود؛ تغییر فقط فروش تا ۵ دقیقه همان نتیجه را نگه می‌دارد.
# عوض شدن تنظیمات یا خواندن دوباره کامل داده کارآمد (snap) هم کش را باطل می‌کند
INV_MEMO: dict = {}
INV_MEMO_SECONDS = 300


def _inv_compute(d: dict, cfg: dict, sel, stores: list[int] | None = None, refresh: bool = False) -> dict:
    names = (sel,) if isinstance(sel, str) else tuple(sel)
    src = INV_SRC.get(list(names) if len(names) > 1 else names[0], force=refresh, stores=stores)
    key = (names, tuple(sorted(stores)) if stores else None, id(INV_SRC.snap),
           json.dumps(cfg.get("inventory") or {}, sort_keys=True), json.dumps(cfg.get("plan") or {}, sort_keys=True))
    hit = INV_MEMO.get(key)
    if hit and not refresh and hit[2] == src["fetched"] and (time.time() - hit[0] < INV_MEMO_SECONDS or hit[1] == STATE["stamp"]):
        return hit[3]
    r = INV.compute(d, src, cfg, branch=list(names) if len(names) > 1 else names[0])
    if len(INV_MEMO) > 32:
        INV_MEMO.clear()
    INV_MEMO[key] = (time.time(), STATE["stamp"], src["fetched"], r)
    return r


@app.get("/api/inventory")
def inventory(branch: list[str] | None = Query(None), store: list[int] | None = Query(None), refresh: bool = False):
    d = STATE["data"]
    ctx()
    cfg = read_config()
    branches = INV.inventory_branches(d)
    sel, stores = _inv_selection(d, cfg, branch, store)
    try:
        r = _inv_compute(d, cfg, sel, stores, refresh)
    except loader.DataError as e:
        raise HTTPException(409, str(e))
    return {**r, "rows": A.records(r["rows"]), "suppliers": A.records(r["suppliers"]), "branches": branches,
            "labels": INV.branch_labels(branches)}


@app.get("/api/inventory/branch-rows")
def inventory_branch_rows(branch: list[str] | None = Query(None), store: list[int] | None = Query(None), code: str | None = None):
    """چند شعبه با هم: موجودی و وضعیت هر کالا در هر شعبه، هر شعبه جدا محاسبه می‌شود (همان کنترل موجودی تک‌شعبه).
    جدا از /api/inventory خوانده می‌شود تا جدول اصلی منتظر محاسبه تک‌تک شعب نماند. code: فقط همین کالا (جزئیات کالا).
    خروجی: {کد کالا: [{شعبه، موجودی، وضعیت، ...}]}؛ شعبه‌ای که محاسبه‌اش ممکن نیست (سابقه کم) با خطا می‌آید."""
    d = STATE["data"]
    ctx()
    cfg = read_config()
    sel, stores = _inv_selection(d, cfg, branch, store)
    if len(sel) < 2:
        return {"rows": {}, "errors": {}}
    out: dict[str, list] = {}
    errors = {}
    keep = ["code", "stock", "value", "status", "c_low", "abc", "mean", "cover_months", "order", "open_req", "last_sale",
            "charge_date", "charge_qty", "charge_sold", "charge_pct"]
    for b in sel:
        try:
            ids = {x["id"] for x in INV_SRC.get(b)["stores"]}
            mine = [x for x in stores or [] if x in ids]
            rows = _inv_compute(d, cfg, b, mine or None)["rows"]
        except loader.DataError as e:
            errors[b] = str(e)
            continue
        rows = rows[[c for c in keep if c in rows]]
        if code:
            rows = rows[rows["code"].astype(str) == str(code)]
        for rec in A.records(rows):
            out.setdefault(str(rec["code"]), []).append({"branch": b, **rec})
    return {"rows": out, "errors": errors}


@app.get("/api/inventory/overview")
def inventory_overview(refresh: bool = False):
    """خلاصه همه شعب هیبرید؛ تا تغییر داده، تنظیمات یا موجودی کش می‌شود."""
    d = STATE["data"]
    ctx()
    cfg = read_config()
    with INV_LOCK:
        branches = INV.inventory_branches(d)
        if refresh:
            INV_SRC.get(branches[0], force=True)
        fetched = INV_SRC.get(branches[0])["fetched"]
        key = (STATE["stamp"], json.dumps(cfg.get("inventory") or {}, sort_keys=True),
               json.dumps(cfg.get("plan") or {}, sort_keys=True), fetched)
        old = INV_OVERVIEW["key"]
        if old == key:
            return INV_OVERVIEW["data"]
        # فقط داده لایو (فروش یا موجودی) عوض شده و تنظیمات همان است: تا چند دقیقه محاسبه سفارش قبلی کافی است،
        # ولی ستون‌های موجودی و ارزش انبار از آخرین موجودی خوانده‌شده تازه می‌شوند (سبک است)
        # نتیجه‌ای که شعبه خطادار دارد (مثلاً تقویم یا سابقه هنوز خوانده نشده بود) دوباره استفاده نمی‌شود
        if (not refresh and old and old[1:3] == key[1:3]
                and time.time() - INV_OVERVIEW["at"] < INV_OVERVIEW_MIN_SECONDS
                and not any(r.get("error") for r in INV_OVERVIEW["data"]["branches"])):
            res = dict(INV_OVERVIEW["data"])
            res["branches"] = [{**r, **INV.stock_totals(INV_SRC.get(r["branch"]))} for r in res["branches"]]
            res["fetched"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(fetched))
            return res
        out = []
        for b in branches:
            row = {"branch": b}
            try:
                src = INV_SRC.get(b)
                row.update(INV.stock_totals(src))
                # نمای کلی فقط با داده کارآمد: سفارش باز و بار در راه راهکاران در این جدول نیست
                r = INV.compute(d, {**src, "rk": None, "rk_error": None}, cfg, branch=b)
                k = r["kpis"]
                rows = r["rows"]
                row.update(k)
                row.update(inactive=r["inactive"], last_sale=r["last_branch_sale"], break_month=r["break_month"],
                           data_issue=r["data_issue"],
                           base_months=r["base_months"], deadline=r["orders"]["deadline"],
                           days_to_deadline=r["orders"]["days_to_deadline"],
                           items_a=int((rows["abc"] == "A").sum()), items_b=int((rows["abc"] == "B").sum()),
                           monthly_demand=float(rows["fc_now"].sum()),
                           cover_a=float(rows.loc[rows["abc"] == "A", "stock"].clip(lower=0).sum()
                                         / max(rows.loc[rows["abc"] == "A", "fc_now"].sum(), 1e-9)))
            except loader.DataError as e:
                row["error"] = str(e)
            out.append(row)
        res = {"branches": A.records(pd.DataFrame(out)), "labels": INV.branch_labels(branches), "today": d["meta"].get("today"),
               "fetched": time.strftime("%Y-%m-%d %H:%M", time.localtime(fetched))}
        INV_OVERVIEW.update(key=key, data=res, at=time.time())
        return res


class InvSettings(BaseModel):
    branch: list[str] | str | None = None  # شعبه(های)ی که بعد از ذخیره نمایش داده می‌شود (تنظیمات برای همه شعب یکی است)
    store: list[int] | None = None
    lead_days: int | None = None
    orders_per_month: int | None = None
    base_months: int | None = None
    a_safety: str | None = None
    z_a: float | None = None
    b_pct: float | None = None
    breadth: list[float] | None = None
    dead_days: int | None = None
    excess_months: float | None = None
    min_months_sold: int | None = None
    ly_weight: float | None = None
    break_detect: bool | None = None
    break_ratio: float | None = None
    inactive_days: int | None = None
    min_order_cartons: float | None = None
    min_gap_pct: float | None = None
    c_regular_months: int | None = None
    c_order_months: float | None = None
    return_keep_months: float | None = None
    return_keep_months_c: float | None = None
    return_keep_dead: int | None = None


@app.put("/api/inventory/settings")
def inventory_settings(body: InvSettings):
    cfg = read_config()
    s = dict(cfg.get("inventory") or {})
    for k, v in body.model_dump(exclude_none=True, exclude={"branch", "store"}).items():
        if k == "lead_days":
            v = min(max(int(v), 0), 60)
        elif k == "orders_per_month":
            v = min(max(int(v), 1), 8)
        elif k == "base_months":
            v = min(max(int(v), 2), 12)
        elif k == "a_safety" and v not in ("data", "breadth"):
            raise HTTPException(400, "حالت safety نامعتبر")
        elif k == "z_a":
            v = min(max(float(v), 0.0), 3.0)
        elif k == "b_pct":
            v = min(max(float(v), 0.0), 2.0)
        elif k == "breadth":
            if len(v) != 3:
                raise HTTPException(400, "سه درصد برای safety بر اساس مشتری لازم است.")
            v = [min(max(float(x), 0.0), 2.0) for x in v]
        elif k == "dead_days":
            v = min(max(int(v), 15), 720)
        elif k == "excess_months":
            v = min(max(float(v), 1.0), 36.0)
        elif k == "min_months_sold":
            v = min(max(int(v), 1), 6)
        elif k == "ly_weight":
            v = min(max(float(v), 0.0), 1.0)
        elif k == "break_ratio":
            v = min(max(float(v), 0.1), 0.9)
        elif k == "inactive_days":
            v = min(max(int(v), 3), 120)
        elif k == "min_order_cartons":
            v = min(max(float(v), 0.0), 10.0)
        elif k == "min_gap_pct":
            v = min(max(float(v), 0.0), 0.9)
        elif k == "c_regular_months":
            v = min(max(int(v), 1), 6)
        elif k == "c_order_months":
            v = min(max(float(v), 0.25), 6.0)
        elif k in ("return_keep_months", "return_keep_months_c"):
            v = min(max(float(v), 0.0), 12.0)
        elif k == "return_keep_dead":
            v = min(max(int(v), 0), 1000)
        s[k] = v
    cfg["inventory"] = s
    write_config(cfg)
    return inventory(branch=[body.branch] if isinstance(body.branch, str) else body.branch, store=body.store)


# ---------------------------------------------------------------- انبار کارخانه از راهکاران (جدا از محاسبه شعب)
KIND_LABEL = {"product": "انبار محصول", "chain": "زنجیره‌ای", "sample": "نمونه", "stale": "راکد", "waste": "ضایعات",
              "raw": "مواد اولیه و بسته‌بندی", "other": "سایر"}
FINISHED = ["product", "chain", "sample", "stale", "other"]  # انبارهای کالای ساخته‌شده


@app.get("/api/inventory/factory")
def inventory_factory(refresh: bool = False, branch: list[str] | None = Query(None), store: list[int] | None = Query(None)):
    """موجودی انبارهای کارخانه (راهکاران) کنار موجودی و فروش جمع شعب هیبرید (کارآمد)."""
    d = STATE["data"]
    ctx()
    try:
        f = FACTORY.get(force=refresh)
        branches = INV.hybrid_branches(d)
        INV_SRC.get(branches[0])  # کالا، قیمت و موجودی شعب از کارآمد
    except loader.DataError as e:
        raise HTTPException(409, str(e))
    sn = INV_SRC.snap
    st = f["stock"].copy()
    st["q"] = st["qty"].clip(lower=0)  # مانده منفی (ثبت دیرتر رسید) صفر حساب می‌شود
    prod = st[st["is_product"]]
    by = prod.pivot_table(index="code", columns="kind", values="q", aggfunc="sum", fill_value=0.0)
    by = by.reindex(columns=list(KIND_LABEL), fill_value=0.0)
    opn = f["open"]
    open_all = opn.groupby("code")["open"].sum()
    open_hyb = opn[opn["hybrid"]].groupby("code")["open"].sum()
    # جمع موجودی شعب هیبرید در کارآمد (بدون ضایعات) و میانگین فروش خالص ماهانه آن‌ها در ۳ ماه بسته اخیر
    hb = {sn["branches"][b] for b in branches if b in sn["branches"]}
    ks = sn["stock"][sn["stock"]["bid"].isin(hb) & ~sn["stock"]["waste"]]
    kq = ks.groupby(["bid", "code"])["qty"].sum().clip(lower=0)
    hyb_stock = kq.groupby(level=1).sum()
    # ارزش موجودی شعب هیبرید مثل «ارزش انبار» گزارش کارآمد: هر شعبه با میانگین قیمت خرید خودش
    avg = pd.concat({sn["branches"][b]: INV_SRC.get(b)["avg_price"] for b in branches if b in sn["branches"]}, names=["bid", "code"])
    hyb_val = (kq * avg.reindex(kq.index).fillna(0.0)).groupby(level=1).sum()
    sales = d["sales"][d["sales"]["branch"].isin(branches) & ~d["sales"]["is_sample"]]
    cur = (d["meta"].get("today") or sales["date"].max())[:7]
    last3 = sorted(m for m in sales["month"].unique() if m < cur)[-3:]
    hyb_month = sales[sales["month"].isin(last3)].groupby("product_code", observed=True)["qty"].sum() / max(len(last3), 1)
    # شعبه انتخاب‌شده در صفحه: موجودی و فروش ماهانه همان شعبه کنار جمع هیبریدها
    # (یک یا چند شعبه و انبارهای انتخابی؛ شعبه زنجیره‌ای جزو جمع هیبریدها نیست ولی انتخاب‌شدنی است)
    sel = [x for x in (branch or []) if x in INV.inventory_branches(d)]
    bid = sel or None
    if bid is not None:
        try:
            br_stock = INV_SRC.get(sel, stores=[int(x) for x in store] if store else None)["stock"].clip(lower=0)
        except loader.DataError as e:
            raise HTTPException(409, str(e))
        bs = d["sales"][d["sales"]["branch"].isin(sel) & ~d["sales"]["is_sample"] & d["sales"]["month"].isin(last3)]
        br_month = bs.groupby("product_code", observed=True)["qty"].sum() / max(len(last3), 1)
    # همه انبارهای راهکاران، حتی بدون مانده؛ ترتیب ستون‌ها: نوع انبار، بعد کد
    order = {k: i for i, k in enumerate(KIND_LABEL)}
    slist = f["stores"].assign(o=f["stores"]["kind"].map(order), n=pd.to_numeric(f["stores"]["store"], errors="coerce"))
    slist = slist.sort_values(["o", "n"])
    per_store = st.pivot_table(index="code", columns="store", values="q", aggfunc="sum", fill_value=0.0)
    codes = sorted(set(per_store.index[per_store.sum(axis=1) > 0]) | set(open_all.index) | set(hyb_stock.index[hyb_stock > 0]))
    g = sn["goods"].reindex(codes)
    names = st.sort_values("is_product", ascending=False).drop_duplicates("code").set_index("code")
    price = INV_SRC._any_price().reindex(codes)
    df = pd.DataFrame(index=pd.Index(codes, name="code"))
    df["product"] = g["name"].fillna(names["name"].reindex(codes))
    df["brand"] = g["brand"].fillna(loader.UNKNOWN)
    # گروه کالا از category_map.json، مثل بقیه داشبورد: کد کالا ← گروه کارآمد ← fallback
    cmap = sql_source._load_map()
    pmap = {k: v[0] for k, v in cmap.get("products", {}).items()}
    cat = pd.Series(codes, index=df.index).map(pmap).fillna(g["grp"].map(cmap.get("groups", {})))
    df["category"] = cat.fillna(cmap.get("fallback", loader.UNKNOWN))
    df["unit"] = names["unit"].reindex(codes)
    # کالای قابل فروش (تعریف‌شده در فروش راهکاران)؛ کالایی که فقط سفارش باز دارد هم قابل فروش است
    df["is_product"] = names["is_product"].reindex(codes).fillna(True).astype(bool)
    for k in KIND_LABEL:
        df["k_" + k] = by[k].reindex(codes).fillna(0.0)
    for sc in slist["store"]:
        df["s_" + sc] = per_store[sc].reindex(codes).fillna(0.0) if sc in per_store.columns else 0.0
    df["total"] = per_store.sum(axis=1).reindex(codes).fillna(0.0)  # جمع همه انبارها (واحد اصلی هر کالا)
    # جمع هر نوع انبار برای همه اقلام (k_ فقط کالای قابل فروش است و در آزاد و ارزش به کار می‌رود)
    for k in KIND_LABEL:
        sc = ["s_" + x for x in slist.loc[slist["kind"] == k, "store"]]
        df["t_" + k] = df[sc].sum(axis=1) if sc else 0.0
    df["open_all"] = open_all.reindex(codes).fillna(0.0)
    df["open_hybrid"] = open_hyb.reindex(codes).fillna(0.0)
    df["free"] = (df["k_product"] - df["open_all"]).clip(lower=0)
    df["short"] = df["open_all"] > df["k_product"]
    df["hybrid_stock"] = hyb_stock.reindex(codes).fillna(0.0)
    df["hybrid_monthly"] = hyb_month.reindex(codes).fillna(0.0).clip(lower=0)
    df["grand_total"] = df["total"] + df["hybrid_stock"]  # کارخانه (همه انبارها) + شعب هیبرید؛ کالای در راه در هیچ‌کدام نیست
    if bid is not None:
        df["branch_stock"] = br_stock.reindex(codes).fillna(0.0)
        df["branch_monthly"] = br_month.reindex(codes).fillna(0.0).clip(lower=0)
    df["price"] = price
    df["value"] = df["k_product"] * price.fillna(0.0)
    df["free_value"] = df["free"] * price.fillna(0.0)
    df["hybrid_value"] = hyb_val.reindex(codes).fillna(0.0)
    agg = (st.groupby("store")
           .apply(lambda x: pd.Series({"items": int((x["q"] > 0).sum()), "product_items": int(((x["q"] > 0) & x["is_product"]).sum()),
                                       "product_units": float(x.loc[x["is_product"], "q"].sum()),
                                       "units": float(x["q"].sum()), "negative": int((x["qty"] < 0).sum())}), include_groups=False))
    stores = slist[["store", "store_name", "kind"]].merge(agg, left_on="store", right_index=True, how="left").fillna(0)
    stores["value"] = [float((prod[prod["store"] == s]["q"] * INV_SRC._any_price().reindex(prod[prod["store"] == s]["code"]).fillna(0).values).sum())
                       for s in stores["store"]]
    stores["kind_label"] = stores["kind"].map(KIND_LABEL)
    k = {"product_units": float(df["k_product"].sum()), "product_value": float(df["value"].sum()),
         "product_skus": int((df["k_product"] > 0).sum()), "open_all": float(df["open_all"].sum()),
         "open_hybrid": float(df["open_hybrid"].sum()), "free_units": float(df["free"].sum()), "free_value": float(df["free_value"].sum()),
         "short_skus": int(df["short"].sum()), "other_units": float(df[["k_" + k for k in FINISHED if k != "product"]].sum().sum()),
         "hybrid_units": float(df["hybrid_stock"].sum()), "hybrid_value": float(df["hybrid_value"].sum()),
         "no_price": int(((df["k_product"] > 0) & df["price"].isna()).sum())}
    return {"kpis": k, "rows": A.records(df.reset_index().replace([np.inf, -np.inf], np.nan)),
            "stores": A.records(stores.sort_values("product_units", ascending=False)),
            "store_cols": A.records(slist[["store", "store_name", "kind"]]),
            "kinds": KIND_LABEL, "sellable_stores": f["settings"]["factory_stores"], "open_days": f["settings"]["open_days"],
            "last3": last3, "today": d["meta"].get("today"), "branch": "، ".join(sel) if bid is not None else None,
            "fetched": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(f["fetched"])), "live": FACTORY.is_live()}


# ---------------------------------------------------------------- حواله‌های فروش زنجیره‌ای و اینترنتی (remittance.py)
@app.get("/api/inventory/remittances")
def inventory_remittances(refresh: bool = False, all_states: bool = False):
    """حواله‌های فروش ثبت‌شده زنجیره‌ای و اینترنتی در راهکاران، با پیشنهاد تأیید هر کالا از موجودی و فروش همان شعبه در کارآمد.
    all_states: تأییدشده و در حال استفاده هم (برای بررسی پیشنهادها روی حواله‌های قبلی)."""
    d = STATE["data"]
    ctx()
    cfg = read_config()
    try:
        snap = RK_REMIT.get(force=refresh)
    except loader.DataError as e:
        raise HTTPException(409, str(e))
    today = d["meta"].get("today") or d["sales"]["date"].max()
    frames, channels = {}, []
    for ch in RM.CHANNELS:
        info = {**ch, "error": None, "simple": False}
        try:
            # موجودی = همه انبارهای خود شعبه در کارآمد، حتی ضایعات (مثل گزارش موجودی کارآمد برای همین شعبه):
            # زنجیره‌ای: انبار زنجیره ای و هایپر می؛ اینترنتی: هیبرید همدان، ضایعات هیبرید همدان و سایت اینترنتی.
            # انبارهای شعب دیگر (مثل دیجی کالا زیر هیبرید تهران) حساب نمی‌شوند.
            src = INV_SRC.get(ch["branch"])
            src = {**src, "stock": src["stock"].add(src["waste"], fill_value=0.0), "waste": src["waste"].iloc[:0]}
            info["stores"] = [x["name"] for x in src["stores"]]
        except loader.DataError as e:
            info["error"] = str(e)
            channels.append(info)
            continue
        try:
            rows = INV.compute(d, src, cfg, branch=ch["branch"])["rows"]
        except loader.DataError as e:  # سابقه کم: آمار ساده (میانگین ۳ ماه)
            rows, info["simple"], info["error"] = None, True, str(e)
        frames[ch["key"]] = RM.branch_frame(rows, src, d["sales"], ch["branch"], today)
        channels.append(info)
    r = RM.evaluate(snap, frames, [1, 2, 3] if all_states else [1])
    lines = r["lines"]
    return {"orders": r["orders"], "lines": A.records(lines.replace([np.inf, -np.inf], np.nan)) if len(lines) else [],
            "channels": channels, "verdicts": RM.VERDICT_LABEL, "states": RM.STATE_LABEL, "settings": r["settings"],
            "today": today,
            "fetched": _ts(snap["fetched"]), "live": RK_REMIT.is_live()}


# ---------------------------------------------------------------- فروش B2B (نمایندگان استانی) از راهکاران
def _rk_sales(refresh: bool = False) -> dict:
    try:
        return RK_SALES.get(force=refresh)
    except loader.DataError as e:
        raise HTTPException(409, str(e))


def _by_product(snap: dict, req: Request) -> dict:
    """فیلتر کالا (پارامتر تکراری product = کد کالا) و گروه کالا (پارامتر تکراری group = گروه کالای داشبورد، cat2)
    روی همه محاسبات؛ برای مقایسه با گزارش «فروش محصول به تفکیک مشتری» راهکاران"""
    lines = snap["lines"]
    codes = [c for c in req.query_params.getlist("product") if c]
    groups = [g for g in req.query_params.getlist("group") if g]
    if codes:
        lines = lines[lines["product_code"].isin(codes)]
    if groups:
        lines = lines[lines["cat2"].isin(groups)]
    return {**snap, "lines": lines} if codes or groups else snap


def _rk_payload(snap: dict, out: dict) -> dict:
    """جدول‌های DataFrame به رکورد، به‌علاوه زمان خواندن و وضعیت لایو"""
    out = {k: A.records(v) if isinstance(v, pd.DataFrame) else v for k, v in out.items()}
    return {**out, "today": snap["today"], "since": snap["since"], "periods": RS.periods(snap), "sale_days": RS.sale_days(snap),
            "fetched": _ts(snap["fetched"]), "live": RK_SALES.is_live()}


@app.get("/api/rk_sales")
def rk_sales(req: Request, period: str = "YTD", brand: str | None = None, refresh: bool = False):
    """نمای اصلی: KPIها، حباب استان‌ها، سهم برند، مشتریان ۸۰٪ فروش (شیت Bubble Chart)"""
    snap = _rk_sales(refresh)
    out = RS.summary(_by_product(snap, req), period, brand or None)
    out["brand_list"] = sorted(snap["customers"]["brand"].unique().tolist())
    # فهرست گروه‌ها از همه فروش‌ها (نه فقط گروه‌های انتخاب‌شده)، مرتب از پرفروش
    ln = snap["lines"]
    sold = ln[ln["kind"] == "S"].groupby("cat2")["net"].sum().sort_values(ascending=False).index.tolist()
    out["group_list"] = sold + sorted(set(ln["cat2"]) - set(sold))
    return _rk_payload(snap, out)


@app.get("/api/rk_sales/workspace")
def rk_sales_workspace(req: Request, period: str = "YTD", brand: str | None = None,
                       province: str | None = None, customer: str | None = None, quality_only: bool = False):
    import b2b_workspace
    snap = _rk_sales()
    if quality_only:
        snap = b2b_workspace.quality_snapshot(snap)
    out = b2b_workspace.report(_by_product(snap, req), period, brand, province, customer)
    out['options'] = {
        'brands': sorted(snap['customers']['brand'].dropna().unique().tolist()),
        'provinces': sorted(snap['customers']['province'].dropna().unique().tolist()),
        'groups': sorted(snap['lines']['cat2'].dropna().unique().tolist()),
        'customers': snap['customers'][['code', 'short', 'brand', 'province']].to_dict('records'),
    }
    return _rk_payload(snap, out)


@app.get("/api/rk_sales/goods_tree")
def rk_sales_goods_tree(req: Request, period: str = "YTD", brand: str | None = None):
    """جدول درختی برند ← گروه کالا ← کالا (تعداد و مبلغ فروش دوره)، با همان فیلترهای صفحه (کالا و گروه کالا)"""
    snap = _rk_sales()
    return _rk_payload(snap, RS.goods_tree(_by_product(snap, req), period, brand or None))


@app.get("/api/rk_sales/province")
def rk_sales_province(req: Request, name: str, period: str = "YTD", brand: str | None = None):
    snap = _rk_sales()
    return _rk_payload(snap, RS.province(_by_product(snap, req), name, period, brand or None))


@app.get("/api/rk_sales/customers")
def rk_sales_customers(req: Request, period: str = "YTD"):
    """همه نمایندگان B2B با فروش دوره (هر مشتری یک سطر، حتی بدون خرید)"""
    snap = _rk_sales()
    return _rk_payload(snap, RS.customer_list(_by_product(snap, req), period))


@app.get("/api/rk_sales/customer")
def rk_sales_customer(req: Request, code: str, period: str = "YTD"):
    snap = _rk_sales()
    out = RS.customer(_by_product(snap, req), code, period)
    if out is None:
        raise HTTPException(404, f"مشتری {code} در فهرست مشتریان B2B نیست.")
    return _rk_payload(snap, out)


@app.get("/api/rk_sales/customer_brand")
def rk_sales_customer_brand(req: Request, period: str = "YTD", cat: str | None = None):
    """شیت Customer Brand: نماینده × برند (ناخالص درخواست، خالص فاکتور، تعداد)"""
    snap = _rk_sales()
    return _rk_payload(snap, RS.customer_brand(_by_product(snap, req), period, cat or None))


@app.get("/api/rk_sales/total_report")
def rk_sales_total_report(req: Request, day: str | None = None, month: str | None = None):
    """شیت Total report: برند ← نماینده، بلوک‌های روز / ماه / سال و گروه‌های کالا"""
    snap = _rk_sales()
    return _rk_payload(snap, RS.total_report(_by_product(snap, req), day, month, req.query_params.getlist("cat") or None))


@app.get("/api/rk_sales/compare")
def rk_sales_compare(req: Request, dim: str = "customer", a_from: str | None = None, a_to: str | None = None,
                     b_from: str | None = None, b_to: str | None = None, bd: str = "cat2"):
    """مقایسه چند نماینده / برند / استان / گروه کالا / کالا در یک بازه و در صورت انتخاب، در بازه دوم.
    item تکراری = موردهای مقایسه؛ s_brand، s_province و s_cat1 محدوده؛ product فیلتر کالا. پیش‌فرض بازه: از ابتدای سال تا امروز"""
    snap = _rk_sales()
    today = snap["today"]
    a = (a_from or f"{today[:4]}/01/01", a_to or today)
    b = (b_from, b_to) if b_from and b_to else None
    p = req.query_params
    scope = {k: p.getlist(f"s_{k}") for k in ("brand", "province", "cat1")}
    return _rk_payload(snap, RS.compare(_by_product(snap, req), dim, p.getlist("item"), a, b, bd, scope))


@app.get("/api/rk_sales/reorder")
def rk_sales_reorder(brand: str | None = None, province: str | None = None, refresh: bool = False):
    """پیشنهاد ثبت سفارش هر فرد-برند B2B از روی چرخه خرید خودش (b2b_reorder)"""
    try:
        snap = RK_REORDER.get(force=refresh)
    except loader.DataError as e:
        raise HTTPException(409, str(e))
    out = BR.report(snap, brand or None, province or None)
    out["rows"] = A.records(out["rows"])
    return {**out, "fetched": _ts(snap["fetched"]), "live": RK_REORDER.is_live()}


@app.get("/api/rk_sales/products")
def rk_sales_products():
    """کالاهای فروخته یا درخواست‌شده به نمایندگان B2B، برای فیلتر کالا"""
    return {"products": RS.product_list(_rk_sales())}


# ---------------------------------------------------------------- فروش صادراتی از راهکاران (فایل Export SalesReport)
def _rk_export() -> dict:
    try:
        return RK_EXPORT.get()
    except loader.DataError as e:
        raise HTTPException(409, str(e))


def _rke_payload(snap: dict, out: dict) -> dict:
    out = {k: A.records(v) if isinstance(v, pd.DataFrame) else v for k, v in out.items()}
    return {**out, "fetched": _ts(snap["fetched"]), "live": RK_EXPORT.is_live()}


@app.get("/api/rk_export")
def rk_export(req: Request):
    """شیت‌های Dashboard، Customer، SKU&Category، Country و YTD Trend با فیلترهای اسلایسر"""
    snap = _rk_export()
    return _rke_payload(snap, RE.report(snap, RE.parse_filters(req.query_params)))


@app.get("/api/management-sales")
def management_sales(
    year: int | None = None,
    month: int | None = Query(default=None, ge=1, le=12),
    date_from: str | None = None,
    date_to: str | None = None,
):
    from management_sales import channel_report

    if date_from or date_to:
        if not (date_from and date_to):
            raise HTTPException(422, "هر دو تاریخ شروع و پایان الزامی است.")
        for value in (date_from, date_to):
            if not re.fullmatch(r"[0-9]{4}/[0-9]{2}/[0-9]{2}", value):
                raise HTTPException(422, "تاریخ را به شکل YYYY/MM/DD وارد کنید.")
        if date_from > date_to:
            raise HTTPException(422, "تاریخ شروع باید قبل از تاریخ پایان باشد.")
        month_key = None
        period = f"{date_from}..{date_to}"
    elif year is not None and month is not None:
        month_key = f"{year}/{month:02d}"
        period = month_key
    else:
        raise HTTPException(422, "سال و ماه یا بازه تاریخ الزامی است.")

    data = STATE["data"]
    channels = {
        "hybrid": channel_report(data["sales"], month_key, "hybrid", date_from=date_from, date_to=date_to)
        if data is not None else None
    }
    for key, load in (("b2b", _rk_sales), ("export", _rk_export)):
        try:
            channels[key] = channel_report(load()["lines"], month_key, key, date_from=date_from, date_to=date_to)
        except HTTPException:
            channels[key] = None
    meta = None
    if data is not None:
        m = data.get("meta") or {}
        months = [x for x in (m.get("months") or []) if x.get("loaded")]
        meta = {
            "month": m.get("month"),
            "today": m.get("today") or m.get("month_to"),
            "month_to": m.get("month_to"),
            "months": months,
            "dates": sorted(data["sales"]["date"].dropna().unique().tolist()) if "date" in data["sales"].columns else [],
        }
    return {"period": period, "channels": channels, "meta": meta}


@app.get("/api/rk_export/workspace")
def rk_export_workspace(req: Request, compare_year: str | None = None):
    import export_workspace
    snap = _rk_export()
    out = export_workspace.report(snap, RE.parse_filters(req.query_params), compare_year)
    out['sale_days'] = sorted(snap['lines'].loc[snap['lines'].kind.eq('S'), 'date'].unique().tolist())
    return _rke_payload(snap, out)


@app.get("/api/rk_export/compare")
def rk_export_compare(req: Request, dim: str = "customer", a_from: str | None = None, a_to: str | None = None,
                      b_from: str | None = None, b_to: str | None = None, bd: str = "cat2"):
    """مقایسه چند مشتری / کشور / برند / گروه کالا / کالا در فروش صادراتی در یک بازه و در صورت انتخاب، در بازه دوم."""
    snap = _rk_export()
    today = snap["today"]
    a = (a_from or f"{today[:4]}/01/01", a_to or today)
    b = (b_from, b_to) if b_from and b_to else None
    p = req.query_params
    scope = {
        "brand": p.getlist("s_brand"),
        "country": p.getlist("s_country"),
        "cat1": p.getlist("s_cat1"),
        "product": p.getlist("product"),
    }
    return _rke_payload(snap, RE.compare(snap, dim, p.getlist("item"), a, b, bd, scope))


@app.get("/api/finance-discounts")
def finance_discounts(source: Literal["karamad", "b2b", "export"], date_from: str | None = None,
                      date_to: str | None = None, group: str | None = None, invoice_id: str | None = None,
                      all_invoices: bool = False):
    from finance_discounts import (
        karamad_invoice_rates, karamad_registered_discounts,
        rahkaran_invoice_rates, rahkaran_registered_discounts, report,
    )

    for value in (date_from, date_to):
        if value and not re.fullmatch(r"[0-9]{4}/[0-9]{2}/[0-9]{2}", value):
            raise HTTPException(422, "تاریخ را به شکل YYYY/MM/DD وارد کنید.")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "تاریخ شروع باید قبل از تاریخ پایان باشد.")
    if source == "karamad":
        data = STATE["data"]
        if data is None:
            raise HTTPException(409, STATE["error"] or "دادهٔ کارآمد بارگذاری نشده است.")
        lines = data["sales"]
        today = data["meta"].get("today") or lines.date.max()
    else:
        snap = _rk_sales() if source == "b2b" else _rk_export()
        lines, today = snap["lines"], snap["today"]
    result = report(lines, source, today, date_from, date_to, group, invoice_id, all_invoices=all_invoices)
    if source != "karamad" and (all_invoices or group is not None) and result["rows"]:
        if all_invoices or invoice_id is None:
            ids = sorted({int(row["invoice_id"]) for row in result["rows"]
                          if re.fullmatch(r"[0-9]{1,19}", row["invoice_id"])})
            try:
                registered = rahkaran_invoice_rates(ENV_FILE, ids) if ids else {}
                for row in result["rows"]:
                    row["registered_rates"] = registered.get(row["invoice_id"])
            except (loader.DataError, pd.errors.DatabaseError):
                result["registered_error"] = "خواندن نرخ‌های ثبت‌شده از راهکاران ممکن نشد."
            return result
        if source == "b2b":
            result["registered_discounts"] = []
            if not re.fullmatch(r"[0-9]{1,19}", invoice_id):
                result["registered_error"] = "شناسهٔ سند برای خواندن تخفیف‌های ثبت‌شده در دسترس نیست."
                return result
            try:
                result["registered_discounts"] = rahkaran_registered_discounts(ENV_FILE, int(invoice_id))
            except (loader.DataError, pd.errors.DatabaseError):
                result["registered_error"] = "خواندن نرخ‌های ثبت‌شده از راهکاران ممکن نشد."
            return result
    if not all_invoices and source == "export" and group is not None and invoice_id and any(
        row["discount"] and row.get("item_id") is not None for row in result["rows"]
    ) and re.fullmatch(r"[0-9]{1,19}", invoice_id):
        try:
            titles = RE.invoice_discount_titles(ENV_FILE, int(invoice_id))
            for row in result["rows"]:
                row["discount_title"] = titles.get(row.get("item_id"))
        except (loader.DataError, pd.errors.DatabaseError):
            result["registered_error"] = "خواندن عنوان تخفیف‌ها از راهکاران ممکن نشد."
    if source != "karamad" or (group is None and not all_invoices) or not result["rows"]:
        return result
    if all_invoices or invoice_id is None:
        ids = sorted({int(row["invoice_id"]) for row in result["rows"]
                      if re.fullmatch(r"[0-9]{1,19}", row["invoice_id"])})
        try:
            registered = karamad_invoice_rates(ENV_FILE, ids) if ids else {}
            for row in result["rows"]:
                row["registered_rates"] = registered.get(row["invoice_id"])
        except (loader.DataError, pd.errors.DatabaseError):
            result["registered_error"] = "خواندن نرخ‌های ثبت‌شده از کارآمد ممکن نشد."
    else:
        result["registered_discounts"] = []
        if not re.fullmatch(r"[0-9]{1,19}", invoice_id):
            result["registered_error"] = "شناسهٔ سند برای خواندن تخفیف‌های ثبت‌شده در دسترس نیست."
            return result
        try:
            result["registered_discounts"] = karamad_registered_discounts(ENV_FILE, int(invoice_id))
        except (loader.DataError, pd.errors.DatabaseError):
            result["registered_error"] = "خواندن نرخ‌های ثبت‌شده از کارآمد ممکن نشد."
    return result


@app.get("/api/rk_export/goods_tree")
def rk_export_goods_tree(req: Request):
    """جدول درختی برند ← گروه کالا ← کالا صادرات (دلار و تعداد)، با فیلترهای اسلایسر"""
    snap = _rk_export()
    return _rke_payload(snap, RE.goods_tree(snap, RE.parse_filters(req.query_params)))


@app.get("/api/rk_export/month")
def rk_export_month(month: str):
    """فروش صادراتی یک ماه به دلار و ریال (نمای مدیر فروش صادرات را با فروش ریالی جمع می‌زند)"""
    if not re.fullmatch(r"\d{4}/\d{2}", month):
        raise HTTPException(400, "ماه باید به شکل ۱۴۰۵/۰۸ باشد.")
    return RE.month_rial(_rk_export(), month)


@app.get("/api/rk_export/customer")
def rk_export_customer(code: str, req: Request, compare_year: str | None = None):
    snap = _rk_export()
    f = RE.parse_filters(req.query_params)
    if f.get('date_from') and f.get('date_to'):
        from export_workspace import date_scope
        snap, f, compare_year = date_scope(snap, f, compare_year)
    out = RE.customer(snap, code, f, compare_year)
    if out is None:
        raise HTTPException(404, f"کد مشتری صادراتی {code} در فهرست نیست.")
    return _rke_payload(snap, out)


# ---------------------------------------------------------------- پورسانت نمایندگان راهکاران و صادرات
def _rkc_snap(channel: str) -> dict:
    if channel not in RKC.CHANNELS:
        raise HTTPException(400, "کانال نامعتبر (b2b یا export).")
    return _rk_sales() if channel == "b2b" else _rk_export()


def _rkc_payload(channel: str, month: str | None, snap: dict) -> dict:
    today = snap["today"]
    ms = RKC.months(snap["lines"], today)
    month = month if month in ms else today[:7]
    s = RK_COMM.get(channel, month)
    out = RKC.compute(snap, channel, month, s)
    return {**out, "channel": channel, "month": month, "months": ms, "current": today[:7], "today": today,
            "settings": s, "bases": RKC.BASES, "fetched": _ts(snap["fetched"]),
            "live": (RK_SALES if channel == "b2b" else RK_EXPORT).is_live()}


@app.get("/api/rk_commission")
def rk_commission(channel: str = "b2b", month: str | None = None):
    """جدول پورسانت نمایندگان B2B یا مشتریان صادراتی یک ماه (هنوز بدون دستورالعمل: مبنا و نرخ از تنظیمات ماه)"""
    return _rkc_payload(channel, month, _rkc_snap(channel))


# ---------------------------------------------------------------- فروش زنجیره‌ای به مصرف‌کننده (sell-out)
SELLOUT = CS.SelloutStore(ROOT / "data" / "chain_store", ROOT / "data" / "cache" / "sql", ENV_FILE)
# فروشگاه‌های اینترنتی (خانومی، اسنپ): همان روش زنجیره‌ای‌ها، پوشه و فهرست جدا
ONLINE = CS.SelloutStore(ROOT / "data" / "online_sale", ROOT / "data" / "cache" / "sql", ENV_FILE, CS.online_shops)
NO_MATCH = "بدون تطبیق در کارآمد"


def _product_info(d: dict | None) -> pd.DataFrame:
    """نام، برند و گروه هر کد کالا از فروش کارآمد (آخرین مقدار)."""
    if d is None:
        return pd.DataFrame(columns=["product", "brand", "category"])
    c = STATE.get("prod_info")
    if c and c[0] == STATE["stamp"]:
        return c[1]
    s = d["sales"][["product_code", "product", "brand", "brand_raw", "category"]]
    info = s.drop_duplicates("product_code", keep="last").set_index("product_code")
    STATE["prod_info"] = (STATE["stamp"], info)
    return info


def _guess_brand(name: str, aliases: dict) -> str:
    n = CS.norm(name).lower()
    for a, b in aliases.items():
        if a and a in n:
            return b
    return "سایر"


def _sellout_group(so: pd.DataFrame, si: pd.DataFrame, by: list[str], label: str) -> pd.DataFrame:
    """جمع sell-out و sell-in با کلید by؛ ستون label نام نمایشی."""
    a = so.groupby(by, dropna=False).agg(value=("value", "sum"), qty=("qty", "sum"), disc=("disc", "sum"),
                                         sku=("key", "nunique")).reset_index()
    if si is not None and len(si):
        b = si.groupby(by, dropna=False).agg(sellin_net=("net", "sum"), sellin_qty=("qty", "sum")).reset_index()
        a = a.merge(b, on=by, how="outer")
    else:
        a = a.assign(sellin_net=np.nan, sellin_qty=np.nan)
    for k in ("value", "qty", "disc", "sku"):
        a[k] = a[k].fillna(0)
    tot = a["value"].sum()
    a["share"] = a["value"] / tot if tot else np.nan
    a["sell_through"] = np.where(a["sellin_qty"] > 0, a["qty"] / a["sellin_qty"], np.nan)
    a["avg_price"] = np.where(a["qty"] > 0, a["value"] / a["qty"], np.nan)
    a["label"] = a[label].astype(str)
    a["key"] = a["label"] if len(by) == 1 else a[by].astype(str).agg("\x1f".join, axis=1)
    return a.sort_values(["value", "sellin_net"], ascending=False)


@app.get("/api/chain_sellout")
def chain_sellout(month: str | None = None, chain: str | None = None):
    return _sellout(SELLOUT, month, chain)


@app.get("/api/online_sellout")
def online_sellout(month: str | None = None, chain: str | None = None):
    return _sellout(ONLINE, month, chain)


def _sellout(store: CS.SelloutStore, month: str | None, chain: str | None) -> dict:
    """فروش فروشگاه به مشتری (فایل‌های ماهانه) کنار فروش ما به همان فروشگاه (کارآمد)؛ زنجیره‌ای‌ها یا فروشگاه‌های اینترنتی."""
    cfg = read_config()
    d = STATE["data"]
    today = (d["meta"].get("today") if d else None) or CS.jalali_today()
    files = store.sync(cfg, today)
    so = store.frame.copy()
    months = sorted(so["month"].unique().tolist())
    base = {"months": months, "files": files, "chains": sorted(so["chain"].unique().tolist()),
            "folder": str(store.folder), "barcode_error": store.bc_error}
    if not months:
        return {**base, "month": None}
    if month not in months and month != "all":
        month = months[-1]

    # کالا: بارکد → کد کارآمد → نام/برند/گروه کارآمد؛ بدون تطبیق: نام فایل زنجیره و برند از روی نام
    bc = {**store.barcodes(), **store.sku_map()}
    info = _product_info(d)
    aliases = {}
    if len(info):
        aliases = {CS.norm(r).lower(): b for r, b in zip(info["brand_raw"], info["brand"]) if isinstance(r, str) and len(r) > 2}
        aliases.update({CS.norm(b).lower(): b for b in info["brand"].dropna().unique() if len(str(b)) > 2})
    so["code"] = so["barcode"].map(bc)
    so["product"] = so["code"].map(info["product"]).fillna(so["name"])
    so["brand"] = so["code"].map(info["brand"])
    # برند ستون فایل (فروشگاه‌های اینترنتی) با نام برند کارآمد یکی می‌شود؛ وگرنه از روی نام کالا
    if "brand" in store.frame.columns:
        fb = store.frame["brand"].fillna("").map(lambda b: aliases.get(CS.norm(b).lower(), b) if b else None)
        so["brand"] = so["brand"].fillna(fb.reindex(so.index))
    so["brand"] = so["brand"].fillna(so["name"].map(lambda n: _guess_brand(n, aliases)))
    so["category"] = so["code"].map(info["category"]).fillna(NO_MATCH)
    so["key"] = so["code"].fillna("bc:" + so["barcode"].where(so["barcode"] != "", so["name"]))

    # sell-in: فروش خالص (بدون ارزش افزوده) کارآمد به مشتری‌های هر زنجیره، فقط زنجیره‌هایی که آن ماه فایل دارند
    cust = {str(c): ch["name"] for ch in store.chain_list(cfg) for c in ch.get("customers", [])}
    si = None
    if d is not None and cust:
        s = d["sales"]
        s = s[s["customer_code"].astype(str).isin(cust)]
        si = s.assign(chain=s["customer_code"].astype(str).map(cust), month=s["date"].str[:7],
                      key=s["product_code"])[["chain", "month", "key", "product", "brand", "category", "net", "qty"]]
        have = set(zip(so["month"], so["chain"]))
        trend_si = si.groupby(["month", "chain"]).agg(sellin_net=("net", "sum"), sellin_qty=("qty", "sum")).reset_index()
        si = si[[(m, c) in have for m, c in zip(si["month"], si["chain"])]]
    else:
        trend_si = pd.DataFrame(columns=["month", "chain", "sellin_net", "sellin_qty"])

    # روند ماهانه همه ماه‌ها (برای هر زنجیره)، پیش از فیلتر ماه
    tr = so.groupby(["month", "chain"]).agg(value=("value", "sum"), qty=("qty", "sum")).reset_index()
    tr = tr.merge(trend_si, on=["month", "chain"], how="left")
    if chain:
        tr = tr[tr["chain"] == chain]

    if month != "all":
        so = so[so["month"] == month]
        si = si[si["month"] == month] if si is not None else None
    if chain:
        so = so[so["chain"] == chain]
        si = si[si["chain"] == chain] if si is not None else None

    chains_t = _sellout_group(so, si, ["chain"], "chain")
    stores = so[so["store"] != ""]
    stores_t = _sellout_group(stores, None, ["chain", "store"], "store") if len(stores) else pd.DataFrame()
    brands_t = _sellout_group(so, si, ["brand"], "brand")
    cats_t = _sellout_group(so, si, ["category"], "category")
    # کالا: sell-in کالاهایی که در فایل نیامده‌اند هم می‌آید (فروخته‌شده به زنجیره ولی بدون فروش در فروشگاه)
    prod = _sellout_group(so, si, ["key"], "key")
    meta_cols = pd.concat([so[["key", "product", "brand", "category", "barcode"]],
                           si[["key", "product", "brand", "category"]].assign(barcode="") if si is not None else None])
    pm = meta_cols.drop_duplicates("key").set_index("key")
    prod_bc = so[so["barcode"] != ""].drop_duplicates("key").set_index("key")["barcode"]
    prod = prod.assign(label=prod["key"].map(pm["product"]), brand=prod["key"].map(pm["brand"]),
                       category=prod["key"].map(pm["category"]), barcode=prod["key"].map(prod_bc).fillna(""),
                       code=prod["key"].where(~prod["key"].astype(str).str.startswith("bc:"), ""),
                       chains=prod["key"].map(so.groupby("key")["chain"].nunique()).fillna(0),
                       stores=prod["key"].map(stores.groupby("key")["store"].nunique()).fillna(0))
    # تحلیل شعبه‌ای (فقط زنجیره‌هایی که ستون شعبه دارند، مثل هایپر می): برند و کالای هر شعبه
    store_rows, store_products = A.records(stores_t), []
    if len(stores):
        bq = stores.pivot_table(index=["chain", "store"], columns="brand", values="qty", aggfunc="sum")
        bv = stores.pivot_table(index=["chain", "store"], columns="brand", values="value", aggfunc="sum")
        for r in store_rows:
            ix = (r["chain"], r["store"])
            r["brand_qty"] = {b: A._num(v) for b, v in bq.loc[ix].items() if pd.notna(v)}
            r["brand_value"] = {b: A._num(v) for b, v in bv.loc[ix].items() if pd.notna(v)}
        sp = stores.groupby(["chain", "store", "key"]).agg(product=("product", "first"), brand=("brand", "first"),
                                                         category=("category", "first"), qty=("qty", "sum"),
                                                         value=("value", "sum")).reset_index()
        store_products = A.records(sp.rename(columns={"product": "label"}).sort_values("value", ascending=False))
    by_chain = so.pivot_table(index="key", columns="chain", values="qty", aggfunc="sum")
    prod_rows = A.records(prod.drop(columns=[c for c in ("chain",) if c in prod.columns]))
    for r in prod_rows:
        if r["key"] in by_chain.index:
            r["by_chain"] = {c: A._num(v) for c, v in by_chain.loc[r["key"]].items() if pd.notna(v)}

    k = {"value": float(so["value"].sum()), "qty": float(so["qty"].sum()), "disc": float(so["disc"].sum()),
         "sku": int(so["key"].nunique()), "chains": int(so["chain"].nunique()),
         "stores": int(stores.groupby(["chain", "store"]).ngroups) if len(stores) else 0,
         "unmatched": int(so.loc[so["code"].isna(), "key"].nunique()),
         "sellin_net": float(si["net"].sum()) if si is not None else None,
         "sellin_qty": float(si["qty"].sum()) if si is not None else None}
    k["sell_through"] = k["qty"] / k["sellin_qty"] if k["sellin_qty"] else None
    # یک زنجیره: جمع هر ستون عددی فایل اکسل خودش (با همان نام)، برای کارت‌هایی که با فایل تطبیق‌پذیرند
    file_columns, file_stats = [], None
    if chain:
        keys = sorted(set(zip(so["month"], so["chain"])))
        cols = []
        file_stats = {"lines": 0, "return_lines": 0, "files": 0}
        ret: dict = {}
        for key in keys:
            m = store.meta.get(key) or {}
            cols += [c for c in m.get("raw_columns", []) if c not in cols]
            st = m.get("stats") or {}
            file_stats["lines"] += st.get("lines", 0)
            file_stats["return_lines"] += st.get("return_lines", 0)
            file_stats["files"] += 1
            for c, v in (st.get("return_raw") or {}).items():
                ret[c] = ret.get(c, 0) + v
        raw = so["raw"] if "raw" in so.columns else pd.Series([], dtype=object)
        for c in cols:
            tot = float(sum((r or {}).get(c, 0) for r in raw if isinstance(r, dict)))
            file_columns.append({"label": c, "total": tot, "returns": ret.get(c, 0.0)})
    # زنجیره‌های تعریف‌شده که sell-in دارند ولی فایل sell-out این ماه را ندارند
    missing = []
    if d is not None and month != "all":
        s = d["sales"]
        for ch in store.chain_list(cfg):
            if ch["name"] in set(so["chain"]) or (chain and ch["name"] != chain):
                continue
            m = s["customer_code"].astype(str).isin([str(c) for c in ch.get("customers", [])]) & (s["date"].str[:7] == month)
            if m.any():
                missing.append({"chain": ch["name"], "sellin_net": float(s.loc[m, "net"].sum())})
    return {**base, "month": month, "chain": chain, "kpis": k, "missing": missing,
            "file_columns": file_columns, "file_stats": file_stats,
            "by_chain": A.records(chains_t), "stores": store_rows, "store_products": store_products, "brands": A.records(brands_t),
            "categories": A.records(cats_t), "products": prod_rows, "trend": A.records(tr.sort_values(["month", "chain"]))}


# ---------------------------------------------------------------- درصد تحقق و پورسانت
def _comm_month(month: str | None) -> str:
    d = STATE["data"]
    ctx()
    cur = d["meta"]["month"]
    month = (month or cur)[:7]
    if not (len(month) == 7 and month[4] == "/" and month.replace("/", "").isdigit()):
        raise HTTPException(400, "ماه نامعتبر")
    return month


def _comm_payload(month: str, plan: dict) -> dict:
    d = STATE["data"]
    c = ctx()
    cur = d["meta"]["month"]
    # ماه جاری: پیش‌بینی پایان ماه = فروش تا امروز ÷ روز کاری سپری‌شده × کل روز کاری
    # روز کاری = همه روزهای ماه به‌جز جمعه؛ سپری‌شده = از اول ماه تا امروز (خود امروز هم)
    wd_e, wd_t = K.workdays(month, d["meta"].get("today"))
    pace = (wd_t / wd_e) if month == cur and wd_e else None
    res = K.compute(plan, d["sales"], d["requests"], month, wd_e, wd_t, pace)
    # حقوق ثابت = جدول حقوق ثابت ماه (از اکسل پورسانت؛ plan["salaries"])؛ عدد حقوق و دستمزد کارآمد فقط برای مقایسه
    salary_error = None
    sal_v, sal_s = {}, {}
    try:
        sal_v, sal_s = PAY.match(PAYROLL.get(month), plan.get("visitors", []), plan.get("supervisors", []))
    except Exception as e:  # noqa: BLE001 — نبود اتصال نباید صفحه پورسانت را خراب کند
        salary_error = f"حقوق کارآمد (برای مقایسه) خوانده نشد: {e}"
    tab = plan.get("salaries") or {}
    for rows, db, own, employed in ((res["visitors"], sal_v, tab.get("visitors") or {}, lambda r: r["type"] == "employed"),
                                    (res["supervisors"], sal_s, tab.get("supervisors") or {}, lambda r: True)):
        for r in rows:
            pr = db.get(r["id"]) or {}
            amount = own.get(r["id"])
            r.update(salary=amount, salary_from=tab.get("from") if amount is not None else None,
                     salary_db=pr.get("salary"), salary_db_source=pr.get("salary_source"), salary_db_parts=pr.get("salary_parts") or [],
                     salary_emp=pr.get("salary_emp"), salary_job=pr.get("salary_job"),
                     salary_note=None if amount is not None else ("در جدول حقوق ثابت این ماه نیست" if employed(r) else None))
    months = sorted(set(d["sales"]["month"].unique()) | set(COMM.months()), reverse=True)
    return {"month": month, "current": cur, "months": months, "pace": pace, "wd_elapsed": wd_e, "wd_total": wd_t,
            "today": d["meta"].get("today"), "target_missing": plan.get("target_missing") or {},
            "import_notes": plan.get("import_notes") or {},
            "enrich_log": plan.get("enrich_log") or [], "enrich_error": plan.get("enrich_error"), "branch_targets": plan.get("branch_targets") or {}, "saved": plan.get("saved", False),
            "updated_at": plan.get("updated_at"), "roster_from": plan.get("roster_from"),
            "targets": plan.get("targets", {}), "rules": K.rules_payload(month), "types": K.TYPES,
            "salary_error": salary_error, **res}


@app.get("/api/commission")
def commission(month: str | None = None):
    month = _comm_month(month)
    return _comm_payload(month, COMM.get(month))


def _safe_factory(src: RK.FactorySource):
    try:
        return src.get()
    except Exception:  # noqa: BLE001 — نبود اتصال راهکاران نباید داده کارآمد را متوقف کند
        return None


_WARM_LOCK = threading.Lock()
_WARMING_RAHKARAN: set[str] = set()


def _warm_source(name: str, src: RK.FactorySource):
    with _WARM_LOCK:
        if name in _WARMING_RAHKARAN or src.snap is not None:
            return
        _WARMING_RAHKARAN.add(name)

    def _run():
        try:
            src.get()
            PB.warm_progress_cache(STATE["data"], RK_SALES.snap, RK_EXPORT.snap, (STATE["stamp"], RK_SALES.stamp, RK_EXPORT.stamp))
        except Exception:  # noqa: BLE001
            pass
        finally:
            with _WARM_LOCK:
                _WARMING_RAHKARAN.discard(name)

    threading.Thread(target=_run, daemon=True).start()


def _startup_warm_progress():
    try:
        PB.warm_progress_cache(STATE["data"], RK_SALES.snap, RK_EXPORT.snap, (STATE["stamp"], RK_SALES.stamp, RK_EXPORT.stamp))
        if RK.configured(ENV_FILE):
            _warm_source("b2b", RK_SALES)
            _warm_source("export", RK_EXPORT)
    except Exception:  # noqa: BLE001
        pass


@app.get("/api/sales-progress")
def sales_progress(req: Request, metric: str = "rial", vat: int = 1):
    """نمودارهای پیشرفت فروش: مقایسه چندساله ماه‌به‌ماه با فیلتر کل / واحد / برند / شهر-شعبه (ریالی و تعدادی)."""
    d = STATE["data"]
    if d is None:
        ctx()
    rk_ok = RK.configured(ENV_FILE)
    b2b_snap = RK_SALES.snap
    exp_snap = RK_EXPORT.snap
    warming = False
    if rk_ok:
        if b2b_snap is None:
            _warm_source("b2b", RK_SALES)
            warming = True
        if exp_snap is None:
            _warm_source("export", RK_EXPORT)
            warming = True

    p = req.query_params
    years = [x for x in p.getlist("year") if x]
    months = [x for x in p.getlist("month") if x]
    units = [x for x in p.getlist("unit") if x]
    brands = [x for x in p.getlist("brand") if x]
    branches = [x for x in p.getlist("branch") if x]
    cache_key = (STATE["stamp"], RK_SALES.stamp, RK_EXPORT.stamp)
    return PB.sales_progress(
        d, b2b_snap, exp_snap,
        years=years, months=months, metric=metric, vat=bool(vat),
        units=units, brands=brands, branches=branches,
        cache_key=cache_key, warming_rahkaran=warming,
    )


@app.get("/api/tv-board")
def tv_board(month: str | None = None):
    """داده ۷ صفحه تابلوی نمای کلی TV — بدون حقوق و پورسانت."""
    month = _comm_month(month)
    return PB.tv_board(
        STATE["data"], COMM.get(month), _safe_factory(RK_SALES), _safe_factory(RK_EXPORT),
        month=month, env_file=ENV_FILE, cache_key=(STATE["stamp"], RK_SALES.stamp, RK_EXPORT.stamp),
    )


class TvTargetsReq(BaseModel):
    month: str | None = None
    targets: dict[str, float | None]


@app.put("/api/tv-board/targets")
def tv_board_targets_save(body: TvTargetsReq):
    """ذخیره تارگت ماهانه ۴ واحد داخلی تابلوی TV (میلیون تومان)."""
    month = _comm_month(body.month)
    try:
        saved = PB.save_unit_targets(month, body.targets)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "month": month, "targets": saved}


class CommReq(BaseModel):
    month: str
    visitors: list[dict] | None = None
    supervisors: list[dict] | None = None
    targets: dict[str, dict] | None = None   # شناسه ویزیتور ← {"rial": ریال، "groups": {گروه: تعداد}}؛ فقط همین شناسه‌ها عوض می‌شوند


@app.put("/api/commission")
def commission_save(body: CommReq):
    month = _comm_month(body.month)
    plan = COMM.get(month)
    if body.visitors is not None:
        for v in body.visitors:
            if v.get("type") not in K.TYPES or not v.get("id") or not v.get("branch"):
                raise HTTPException(400, "ردیف ویزیتور نامعتبر")
        plan["visitors"] = body.visitors
    if body.supervisors is not None:
        plan["supervisors"] = body.supervisors
    if body.targets is not None:
        t = dict(plan.get("targets") or {})
        for vid, v in body.targets.items():
            rial = float(v["rial"]) if v.get("rial") else None
            groups = {g: float(q) for g, q in (v.get("groups") or {}).items() if g in K.GROUP_KEYS and q and float(q) > 0}
            if rial or groups:
                t[vid] = {**({"rial": rial} if rial else {}), "groups": groups}
            else:
                t.pop(vid, None)
        plan["targets"] = t
    return _comm_payload(month, COMM.put(plan))


def _comm_enrich(plan: dict):
    """تلفن و کد ویزیتورها از جدول ویزیتور کارآمد؛ اگر اتصال نباشد فقط هشدار ذخیره می‌شود."""
    try:
        with sql_source.connect(sql_source.settings(sql_source.read_env(ENV_FILE))) as cn:
            kv = pd.read_sql(K.KARAMAD_VISITORS_SQL, cn)
        plan["enrich_log"] = K.enrich_from_karamad(plan.get("visitors", []), kv)
        plan["enrich_error"] = None
    except Exception as e:  # noqa: BLE001 — نبود اتصال نباید بارگذاری فهرست را خراب کند
        plan["enrich_error"] = f"اطلاعات از کارآمد خوانده نشد: {e}"


@app.post("/api/commission/enrich")
def commission_enrich(month: str):
    month = _comm_month(month)
    plan = COMM.get(month)
    _comm_enrich(plan)
    return _comm_payload(month, COMM.put(plan))


@app.post("/api/commission/import")
async def commission_import(req: Request, month: str, kind: str, branch: str | None = None):
    """kind=roster: فایل «لیست ویزیتور و سرپرست» (هاشور آبی خانه نام = پورسانتی)؛ kind=targets: قالب تارگت همین صفحه.
    بدنه درخواست خود فایل xlsx است."""
    month = _comm_month(month)
    data = await req.body()
    if not data:
        raise HTTPException(400, "فایلی ارسال نشده است.")
    plan = COMM.get(month)
    try:
        if kind == "roster":
            plan.update(K.import_roster(data))
            _comm_enrich(plan)
            plan["rematched"] = K.rematch_missing(plan)
        elif kind == "targets":
            if not branch:
                raise ValueError("شعبه فایل تارگت انتخاب نشده است.")
            r = K.import_targets(data, plan.get("visitors", []), branch)
            if not r["targets"] and not r["missing"]:
                raise ValueError("هیچ ردیف تارگتی در فایل پیدا نشد (سطر سرستون باید خانه «ویزیتور» داشته باشد).")
            plan["targets"] = {**(plan.get("targets") or {}), **r["targets"]}
            plan["target_missing"] = {**(plan.get("target_missing") if isinstance(plan.get("target_missing"), dict) else {}),
                                      K.bkey(branch): r["missing"]}
            plan["import_notes"] = {**(plan.get("import_notes") or {}), K.bkey(branch): {
                "matched": len(r["targets"]), "missing": r["missing"], "unmapped": r["unmapped"], "rial_heads": r["rial_heads"]}}
        elif kind == "branch_targets":
            r = K.import_branch_targets(data)
            plan["branch_targets"] = r["targets"]
            plan["import_notes"] = {**(plan.get("import_notes") or {}), "_branches": {"matched": len(r["targets"]), "unmapped": r["unmapped"]}}
        else:
            raise HTTPException(400, "نوع فایل نامعتبر")
    except (ValueError, KeyError) as e:
        raise HTTPException(400, f"فایل خوانده نشد: {e}")
    return _comm_payload(month, COMM.put(plan))


# ---------------------------------------------------------------- مسابقه‌های فروش
# تعریف مسابقه بیرون از داشبورد (contest.save / contest.parse_targets)؛ داشبورد فقط نمایش و حذف دارد
@app.get("/api/contest")
def contest_list():
    today = CS.jalali_today()
    return {"contests": [CT.display_period(c, today) for c in
                         sorted(CT.load(), key=lambda c: c.get("created") or "", reverse=True)]}


@app.delete("/api/contest/{cid}")
def contest_delete(cid: str):
    if not CT.delete(cid):
        raise HTTPException(404, "مسابقه پیدا نشد.")
    return {"ok": True}


@app.get("/api/contest/{cid}/data")
def contest_data(cid: str, vat: str = "0", date_from: str | None = None, date_to: str | None = None):
    """date_from / date_to: بخشی از بازه مسابقه (بیرون از بازه مسابقه بریده می‌شود)."""
    c = CT.get(cid)
    if not c:
        raise HTTPException(404, "مسابقه پیدا نشد.")
    c = CT.display_period(c, CS.jalali_today())
    d = STATE["data"]
    if d is None:
        raise HTTPException(409, STATE["error"] or "داده‌ای بارگذاری نشده است.")
    tiers = branch_tiers()
    lo = max(c["date_from"], date_from or "")
    hi = min(c["date_to"], date_to or "9999")
    if lo > hi:
        raise HTTPException(400, "بازه انتخاب‌شده بیرون از بازه مسابقه است.")
    tf = lambda b: tier_of(b, tiers)
    # سرپرستان «لیست ویزیتور و سرپرست» ماه پایان مسابقه (صفحه پورسانت): در فهرست خودکار مسابقه نمی‌آیند
    plan = COMM.get(c["date_to"][:7])
    sups = [(s.get("branch"), s.get("name")) for s in plan.get("supervisors") or []]
    # سرپرست هر ویزیتور در همان لیست (برای شعبه‌های چندسرپرستی مثل تهران و اصفهان)
    vsup = {(v.get("branch"), str(v.get("code") or "")): v.get("supervisor") for v in plan.get("visitors") or [] if v.get("supervisor")}
    qual, qual_error = _contest_qualified(c["date_from"], lo, hi)
    r = CT.compute(c, d["sales"], tf, vat == "1", (lo, hi), sups, vsup, qual)
    r["rule"]["error"] = qual_error
    # ورود به مسابقه و درصد تحقق در صفحه از فروش خالص فاکتور شده (دارای درخواست در همین بازه) حساب می‌شود
    return {"contest": c, "period": {"from": lo, "to": hi}, **r}


CONTEST_QUAL_SQL = """
WITH qual_f AS (
    SELECT f.ID,
           CASE WHEN cd.PersianDate < ? THEN 1 ELSE 0 END AS is_exc
    FROM dbo.tblFactorF f
    JOIN dbo.tblBranch b ON b.ID = f.BranchRef
    JOIN dbo.tblCalendar cf ON cf.GregorianDate = f.DateE
    JOIN dbo.tblFactorD d ON d.ID = f.FactorDRef
    JOIN dbo.tblCalendar cd ON cd.GregorianDate = d.DateE
    LEFT JOIN dbo.tblVisitor vis ON vis.ID = f.VisitorRef
    WHERE b.Name LIKE N'%هیبرید%'
      AND cf.PersianDate BETWEEN ? AND ?
      AND (
          cd.PersianDate BETWEEN ? AND ?
          OR (b.Name LIKE N'%مرکزی%' AND vis.Code = 707 AND cd.PersianDate >= ? AND cd.PersianDate < ?)
      )
)
SELECT 'F' AS kind, ID, is_exc FROM qual_f
UNION ALL
SELECT 'B' AS kind, rb.ID, 0 AS is_exc
FROM dbo.tblFactorB rb
JOIN dbo.tblBranch b ON b.ID = rb.BranchRef
JOIN dbo.tblCalendar cb ON cb.GregorianDate = rb.DateE
WHERE b.Name LIKE N'%هیبرید%'
  AND cb.PersianDate BETWEEN ? AND ?
  AND (rb.FactorFRef IS NULL OR rb.FactorFRef IN (SELECT ID FROM qual_f))"""
CONTEST_QUAL: dict = {}
CONTEST_QUAL_SECONDS = 300


def _contest_qualified(start: str, lo: str, hi: str) -> tuple[dict | None, str | None]:
    key = (start, lo, hi)
    hit = CONTEST_QUAL.get(key)
    if hit and time.time() - hit[0] < CONTEST_QUAL_SECONDS:
        return hit[1], None
    try:
        cn = sql_source.connect(sql_source.settings(sql_source.read_env(ENV_FILE)))
        try:
            df = INV._read(cn, CONTEST_QUAL_SQL, [lo, lo, hi, lo, hi, start, lo, lo, hi])
        finally:
            cn.close()
    except Exception as e:  # noqa: BLE001 — بدون کارآمد، مسابقه فقط با تاریخ فاکتور حساب می‌شود
        return (hit[1] if hit else None), f"فیلتر تاریخ درخواست از کارآمد خوانده نشد: {e}"
    sales_ids, ret_ids, exc_ids = set(), set(), set()
    for kind, inv_id, is_exc in zip(df["kind"], df["ID"], df["is_exc"]):
        cid = loader._clean_code(inv_id)
        if not cid:
            continue
        if kind == "F":
            sales_ids.add(cid)
            if is_exc:
                exc_ids.add(cid)
        else:
            ret_ids.add(cid)
    qual = {"sales": sales_ids, "returns": ret_ids, "exception": exc_ids}
    CONTEST_QUAL[key] = (time.time(), qual)
    return qual, None


app.include_router(p02_source_router)

# ---------------------------------------------------------------- frontend
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = DIST / path
        if path and f.is_file():
            return FileResponse(f)
        # index.html نباید کش شود تا پس از هر build نسخه جدید باندل بارگذاری شود
        return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})


if os.environ.get("EXIR_STAGE20C_OFFLINE") != "1" and os.environ.get("EXIR_P02_CONTROLLED_RUNTIME") != "1":
    start()

if __name__ == "__main__":
    if "P02_MODE" not in os.environ and os.environ.get("EXIR_P02_CONTROLLED_RUNTIME") != "1":
        _p02_env = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "EXIR" / "P02" / "full" / "p02.env"
        if _p02_env.is_file():
            for _raw in _p02_env.read_text(encoding="utf-8").splitlines():
                _line = _raw.strip()
                if not _line or _line.startswith("#") or "=" not in _line:
                    continue
                _k, _, _v = _line.partition("=")
                _key = _k.strip()
                if _key.startswith("P02_"):
                    os.environ.setdefault(_key, _v.strip())
    cfg = read_config()
    if not CONFIG.exists():
        write_config(cfg)
    host = os.environ.get("SALES_HOST") or cfg["host"]  # RUN_UNIFIED: فقط 127.0.0.1 (از شبکه فقط پورت 5180 باز است)
    print(f"Dashboard: http://{host}:{cfg['port']}")
    uvicorn.run(app, host=host, port=int(os.environ.get("SALES_PORT") or cfg["port"]))
