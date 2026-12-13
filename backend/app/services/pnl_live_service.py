"""سود و زیان (P&L) لایو از SQL — همان چیدمان اکسل‌های B2B / صادرات / هیبرید، ولی اعداد از دیتابیس.

منبع هر ردیف (همه مبالغ میلیون ریال):
- B2B و صادرات (راهکاران، FIN3 به تفکیک تفصیلی سطح ۴ = مشتری):
    فروش ناخالص   611001 (B2B) / 611017 (صادرات) — بستانکار منهای بدهکار
    برگشت از فروش 611011
    تخفیفات       611012 (B2B) / 611016 (صادرات)؛ نوع تخفیف = تفصیلی سطح ۵
    تعداد         فاکتور فروش منهای برگشت از فروش (SLS3) به تفکیک کالا
    بهای تمام شده تعداد خالص هر کالا × بهای واحد «روش دوم» (شیت Cost) × ضریب ۱.۲ اکسل
    هزینه‌ها (فقط B2B، تخصیص به نسبت تعداد): 7110 دفاتر تهران (حقوق)، 7130 مراکز هزینه B2B، 712022 کارمزد بانکی
- هیبرید (کارآمد، dbo.vwFactorFBLinesFull، فقط شعبه‌های «هیبرید» — همان شیت sales 1405 اکسل):
    فروش ناخالص = جمع قبل تخفیف، برگشت = برگشت از فروش به تاریخ برگشت، تخفیف = حجمی + نقدی (خالص برگشت)،
    ارزش افزوده، تعداد خالص، بهای تمام شده مثل بالا.
    هزینه‌ها از اسناد حسابداری کارآمد (tblVoucherLines، کل 81/83/85/87 شعبه‌های هیبرید)؛
    پورسانت = معین 8138، بهره‌وری = 8137 و 8704 (همان دسته‌بندی شیت «هزینه ها» اکسل).
- مالیات ۲۵٪ سود قبل مالیات (مثل اکسل).

نگاشت مشتری ← کانال/برند و کالا ← بهای واحد از شیت‌های Map و Cost اکسل‌ها (داده پایه، نه عدد گزارش) خوانده و کش می‌شود.
بهای واحد «روش دوم» در خود اکسل هم از کارپوشه دستی برنامه‌ریزی می‌آید
(//isa-server/planning/1.Manager/1404/Cost of goods- manual 1405.xlsx)، نه از SQL.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.services import pnl_service

COGS_FACTOR = 1.2
TAX_RATE = 0.25
BRANDS = ["Padina", "Base", "Arkia", "Lorient", "Kalyon", "Vina", "Jevo", "MULHENS", "Tacori", "Oradent"]
HYBRID_BRANDS = BRANDS + ["UpSky", "Rozetti"]
BRAND_ALIASES = {
    "padina": "Padina", "پادینا": "Padina", "base": "Base", "بیس": "Base", "arkia": "Arkia", "آرکیا": "Arkia", "ارکیا": "Arkia",
    "lorient": "Lorient", "لورینت": "Lorient", "kalyon": "Kalyon", "کالیون": "Kalyon", "vina": "Vina", "وینا": "Vina",
    "jevo": "Jevo", "جوو": "Jevo", "mulhens": "MULHENS", "مولهنس": "MULHENS", "tacori": "Tacori", "تاکوری": "Tacori",
    "oradent": "Oradent", "اورادنت": "Oradent", "upsky": "UpSky", "آپ اسکای": "UpSky", "آپاسکای": "UpSky",
    "rozetti": "Rozetti", "رزتی": "Rozetti",
}
B2B_SALARY_DLS = ("500004", "501001", "501010")             # 7110 دفاتر تهران کادوس / اکسیر / فراز بهداشت
B2B_SGA_DLS = ("570000", "521007", "104265", "580000")      # 7130 مراکز هزینه B2B
CHANNEL_GL = {"b2b": {"gross": "611001", "discount": "611012", "return": "611011", "channel": "b2b"},
              "export": {"gross": "611017", "discount": "611016", "return": None, "channel": "export"}}
B2B_EXCLUDED_CHANNELS = {"hybrid", "tehran wh"}
B2B_EXCLUDED_TITLE_KEYWORDS = ("هیبرید", "انبار پخش", "انبارپخش")
QUARTERS = {1: ("01", "03"), 2: ("04", "06"), 3: ("07", "09"), 4: ("10", "12")}
CACHE_SECONDS = 3600
LIVE_CACHE_VERSION = 3
MASTER_VERSION = 1

_lock = threading.Lock()
_sf_meta_lock = threading.Lock()
_sf_locks: dict[str, threading.Lock] = {}
_jobs: dict[str, dict[str, Any]] = {}
_results: dict[str, tuple[float, dict[str, Any]]] = {}
_sub_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_last_refresh_clear_at = 0.0


def _singleflight(cache: dict[str, tuple[float, Any]], key: str, ttl: float, builder, *, refresh: bool = False):
    """جلوگیری از اجرای هم‌زمان و تکراری یک کوئری/محاسبه بین چند ترد."""
    if not refresh:
        hit = cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    with _sf_meta_lock:
        key_lock = _sf_locks.setdefault(key, threading.Lock())
    with key_lock:
        if not refresh:
            hit = cache.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
        val = builder()
        cache[key] = (time.time(), val)
        return val


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "").replace("ي", "ی").replace("ك", "ک").replace("‌", "")).strip().lower()


def _is_b2b_excluded(title: Any, channel: str | None = None) -> bool:
    """حذف صریح فروش‌های هیبرید و انبار پخش از بخش B2B راهکاران در P&L."""
    if channel in B2B_EXCLUDED_CHANNELS:
        return True
    norm_title = _norm(title)
    return any(kw in norm_title for kw in B2B_EXCLUDED_TITLE_KEYWORDS)


def _brand(name: Any) -> str | None:
    n = _norm(name)
    if n in BRAND_ALIASES:
        return BRAND_ALIASES[n]
    for alias, brand in BRAND_ALIASES.items():   # «. گردانی (مولهنس) - اهواز» ← برند داخل عنوان
        if len(alias) > 2 and alias in n:
            return brand
    return None


def _code(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v or "").strip()


# ------------------------------------------------------------------ دوره‌ها (شمسی ← میلادی با تقویم کارآمد)
def _karamad():
    from app.database.karamad_sqlserver import get_karamad_sqlserver_engine
    return get_karamad_sqlserver_engine()


def _rahkaran():
    from app.database.sqlserver import get_sqlserver_engine
    return get_sqlserver_engine()


_range_cache: dict[tuple[int, str, str], tuple[date, date] | None] = {}


def _load_jalali_ranges(years: list[int]) -> None:
    """بارگذاری یک‌جای بازه میلادی همه فصل‌های سال‌های خواسته‌شده در یک کوئری."""
    missing = [y for y in years if any((y, a, b) not in _range_cache for a, b in QUARTERS.values())]
    if not missing:
        return
    y_min, y_max = min(missing), max(missing)
    sql = """
    SELECT LEFT(PersianDate, 4) AS y,
           CASE
             WHEN SUBSTRING(PersianDate, 6, 2) IN ('01', '02', '03') THEN 1
             WHEN SUBSTRING(PersianDate, 6, 2) IN ('04', '05', '06') THEN 2
             WHEN SUBSTRING(PersianDate, 6, 2) IN ('07', '08', '09') THEN 3
             ELSE 4
           END AS q,
           MIN(GregorianDate) AS d_from,
           MAX(GregorianDate) AS d_to
    FROM dbo.tblCalendar
    WHERE PersianDate >= :a AND PersianDate < :b
    GROUP BY LEFT(PersianDate, 4),
             CASE
               WHEN SUBSTRING(PersianDate, 6, 2) IN ('01', '02', '03') THEN 1
               WHEN SUBSTRING(PersianDate, 6, 2) IN ('04', '05', '06') THEN 2
               WHEN SUBSTRING(PersianDate, 6, 2) IN ('07', '08', '09') THEN 3
               ELSE 4
             END
    """
    rows = _karamad_rows(sql, {"a": f"{y_min}/01/01", "b": f"{y_max}/12/99"})
    found: dict[tuple[int, int], tuple[date, date]] = {}
    for r in rows:
        try:
            yy = int(str(r["y"]).strip())
            qq = int(r["q"])
        except (TypeError, ValueError):
            continue
        if r["d_from"] and r["d_to"]:
            fd = r["d_from"].date() if isinstance(r["d_from"], datetime) else r["d_from"]
            td = r["d_to"].date() if isinstance(r["d_to"], datetime) else r["d_to"]
            found[(yy, qq)] = (fd, td)
    for y in missing:
        for q, (a, b) in QUARTERS.items():
            _range_cache.setdefault((y, a, b), found.get((y, q)))


def _jalali_range(year: int, m_from: str, m_to: str) -> tuple[date, date] | None:
    k = (year, m_from, m_to)
    if k in _range_cache:
        return _range_cache[k]
    with _karamad().connect() as c:
        row = c.execute(text("SELECT MIN(GregorianDate), MAX(GregorianDate) FROM dbo.tblCalendar "
                             "WHERE PersianDate >= :a AND PersianDate < :b"),
                        {"a": f"{year}/{m_from}/01", "b": f"{year}/{m_to}/99"}).first()
    if not row or not row[0]:
        _range_cache[k] = None
        return None
    to_d = row[1].date() if isinstance(row[1], datetime) else row[1]
    from_d = row[0].date() if isinstance(row[0], datetime) else row[0]
    _range_cache[k] = (from_d, to_d)
    return from_d, to_d


def last_closed_quarter() -> tuple[int, int]:
    """آخرین فصلی که پورسانتش پرداخت و ثبت شده (تنظیم PNL_LAST_CLOSED_QUARTER، مثل 1405-Q2)."""
    from app.core.config import settings
    m = re.match(r"(\d{4})-Q([1-4])$", (settings.pnl_last_closed_quarter or "").strip())
    if not m:
        t = date.today()
        return t.year - 621, 1
    return int(m.group(1)), int(m.group(2))


def _year_periods(year: int) -> list[dict[str, Any]]:
    """فصل‌های بسته‌شده سال + «کل سال» (اگر سال کامل بسته نشده: از ابتدای سال تا پایان آخرین فصل بسته‌شده)."""
    cy, cq = last_closed_quarter()
    out = []
    for q, (a, b) in QUARTERS.items():
        if (year, q) > (cy, cq):
            continue
        rng = _jalali_range(year, a, b)
        if rng:
            out.append({"key": f"{year}-Q{q}", "label": f"{year} Q{q}", "from": rng[0].isoformat(), "to": rng[1].isoformat(),
                        "complete": True, "quarters": [q]})
    if out:
        qs = [p["quarters"][0] for p in out]
        label = f"{year}" if len(qs) == 4 else f"{year} (Q1–Q{qs[-1]})"
        out.append({"key": f"{year}", "label": label, "from": out[0]["from"], "to": out[-1]["to"], "complete": True, "quarters": qs})
    return out


def periods(year: int | None = None) -> list[dict[str, Any]]:
    """دوره‌های P&L: فقط فصل‌های بسته‌شده (پورسانت پرداخت‌شده) سال جاری و سال قبل، و «کل سال» هرکدام.
    پیش‌فرض: جمع فصل‌های بسته‌شده سال جاری (با ستون جدای هر فصل و کل سال قبل)."""
    cy, _ = last_closed_quarter()
    years = [year] if year else [cy, cy - 1]
    _load_jalali_ranges(years)
    out = []
    for y in years:
        out += _year_periods(y)
    default = f"{cy}" if any(p["key"] == f"{cy}" for p in out) else (out[0]["key"] if out else None)
    return [dict(p, default=p["key"] == default) for p in out]


def _period(key: str | None) -> dict[str, Any]:
    year = int(re.match(r"(\d{4})", key).group(1)) if key else None
    for p in periods(year) if year else periods():
        if p["key"] == key or (not key and p["default"]):
            return p
    raise KeyError(f"{key}: این دوره بسته نشده (پورسانتش ثبت نشده) یا وجود ندارد")


# ------------------------------------------------------------------ داده پایه از اکسل B2B (Map / Cost)
def _load_master() -> dict[str, Any]:
    files = pnl_service.find_files()
    path = files.get("b2b")
    cache = pnl_service.CACHE_DIR / "live_master.json"
    fp = ({k: [f.name, f.stat().st_mtime] for k, f in files.items() if f} | {"v": MASTER_VERSION}) if path else None
    if cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if fp is None or data.get("source") == fp:
                return data
        except (OSError, ValueError):
            pass
    if path is None:
        return {"source": None, "channel": {}, "brand": {}, "product_brand": {}, "unit_cost": {}}
    channel, brand, product_brand, unit_cost = {}, {}, {}, {}
    for i, r in enumerate(pnl_service._rows(path, "Map")):
        if i == 0 or not r:
            continue
        if len(r) > 3 and r[0] not in (None, "") and r[3]:
            channel[_code(r[0])] = _norm(r[3])
        if len(r) > 7 and r[5] not in (None, "") and r[7]:
            product_brand[_code(r[5])] = _brand(r[7]) or str(r[7])
        if len(r) > 19 and r[17] not in (None, "") and r[19]:
            brand[_code(r[17])] = _brand(r[19]) or str(r[19])
    for key in ("b2b", "export", "hybrid"):
        src = files.get(key)
        if src is None:
            continue
        sheet = next((n for n in pnl_service._sheet_names(src) if _norm(n) == "cost"), None)
        if not sheet:
            continue
        code_col = cost_col = None
        for i, r in enumerate(pnl_service._rows(src, sheet)):
            if code_col is None:
                heads = [_norm(x) for x in r]
                if "روش دوم" not in heads:
                    continue
                cost_col = heads.index("روش دوم")
                code_col = max(j for j, h in enumerate(heads[:cost_col]) if h == "کد")
                continue
            if r and len(r) > cost_col and r[code_col] not in (None, ""):
                v = r[cost_col]
                if isinstance(v, (int, float)) and v > 0:
                    unit_cost.setdefault(_code(r[code_col]), float(v))
    data = {"source": fp, "channel": channel, "brand": brand, "product_brand": product_brand, "unit_cost": unit_cost}
    pnl_service.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def master() -> dict[str, Any]:
    return _singleflight(_bom_cache, "__master", 600, _load_master)


# ------------------------------------------------------------------ ساخت گزارش در قالب اکسل
class Report:
    def __init__(self, brands: list[str]):
        self.brands = brands
        self.rows: list[dict[str, Any]] = []

    def add(self, label: str, values: dict[str, float], kind: str = "line", canon: str | None = None,
            group: str | None = None, source: str | None = None, ratio_base: str | None = None) -> dict[str, float]:
        vals = {b: round(values.get(b, 0.0), 2) for b in self.brands}
        self.rows.append({"label": label, "code": None, "kind": kind, "canon": canon, "group": group, "source": source,
                          "ratio_base": ratio_base, "values": vals, "periods": {"p0": {"value": round(sum(vals.values()), 2), "ratio": None}}})
        return vals

    def ratio(self, label: str, num: dict[str, float], den: dict[str, float], canon: str | None = None):
        vals = {b: (num.get(b, 0) / den[b]) if den.get(b) else None for b in self.brands}
        tn, td = sum(num.values()), sum(den.values())
        self.rows.append({"label": label, "code": None, "kind": "ratio", "canon": canon, "group": None,
                          "values": vals, "periods": {"p0": {"value": tn / td if td else None, "ratio": None}}})

    def finish(self, net_key: str = "net") -> list[dict[str, Any]]:
        for r in self.rows:
            den = _ratio_base_value(self.rows, r, net_key)
            if r["kind"] not in ("ratio", "share") and r["canon"] != "qty" and den:
                r["periods"]["p0"]["ratio"] = (r["periods"]["p0"]["value"] or 0) / den
        return self.rows


def _ratio_base_value(rows: list[dict[str, Any]], row: dict[str, Any], default: str = "net") -> float | None:
    """مخرج «On sales» هر ردیف: پیش‌فرض فروش خالص؛ تخفیف و سربار تولید نسبت به فروش ناخالص."""
    canon = row.get("ratio_base") or default
    base = next((r for r in rows if r.get("canon") == canon), None)
    return base["periods"]["p0"]["value"] if base else None


def _sub(a: dict[str, float], *bs: dict[str, float]) -> dict[str, float]:
    out = defaultdict(float, a)
    for b in bs:
        for k, v in b.items():
            out[k] -= v
    return dict(out)


def _alloc(total: float, share: dict[str, float]) -> dict[str, float]:
    return {b: total * s for b, s in share.items()}


def _std_rows(rep: Report, std: dict[str, dict[str, float]] | None):
    """بلوک «بهای تمام شده استاندارد (جذبی)» کنار بهای تمام شده فعلی: مواد مستقیم + دستمزد مستقیم + سربار تولید."""
    if not std:
        return None
    dm, lab, oh = std.get("dm", {}), std.get("labour", {}), std.get("overhead", {})
    total = {b: dm.get(b, 0) + lab.get(b, 0) + oh.get(b, 0) for b in rep.brands}
    rep.add("بهای تمام شده استاندارد (جذبی)", total, kind="total", canon="cogs_std",
            source="استاندارد ۸ / IAS 2: مواد مستقیم + دستمزد مستقیم + سربار تولید جذب‌شده")
    rep.add("مواد مستقیم (روش ساخت × میانگین موزون خرید)", dm, group="cogs_std", source="میانگین موزون فاکتورهای خرید ۱۲ ماه منتهی به پایان دوره")
    rep.add("دستمزد مستقیم تولید", lab, group="cogs_std", source="دستمزد مراکز تولیدی طبق طبقه‌بندی راهکاران (7110)، جذب به نسبت مواد مستقیم تولید دوره")
    rep.add("سربار تولید", oh, group="cogs_std",
            source="طبقه‌بندی راهکاران: سربار مراکز تولیدی + کل مراکز خدماتی و دفاتر، بدون انتقال به کار در جریان ساخت و کارمزد بانکی؛ جذب به نسبت مواد مستقیم تولید دوره")
    return total


def _tail(rep: Report, net: dict[str, float], cogs: dict[str, float], qty: dict[str, float],
          opex_lines: list[tuple[str, dict[str, float], str | None, str]], after_op: list[tuple[str, dict[str, float], str]],
          std: dict[str, dict[str, float]] | None = None, cogs_groups: dict[str, dict[str, float]] | None = None):
    """بهای تمام شده ← سود ناخالص ← هزینه‌ها ← سود عملیاتی ← (کارمزد) ← مالیات ← سود خالص."""
    rep.add("cost of goods sold", cogs, canon="cogs", source="تعداد خالص × (روش ساخت × آخرین فاکتور خرید × ۱.۳) × ۱.۲")
    # سهم هر گروه کالا از بهای تمام شده (ستون On sales این ردیف‌ها = درصد از کل بهای تمام شده)
    for g, vals in sorted((cogs_groups or {}).items(), key=lambda kv: -sum(kv[1].values())):
        rep.add(g, vals, group="cogs_group", ratio_base="cogs", source="بهای تمام شده این گروه کالا؛ درصد = سهم از کل بهای تمام شده")
    std_total = _std_rows(rep, std)
    gp = rep.add("Gross Profit", _sub(net, cogs), kind="total", canon="gp")
    if std_total is not None:
        rep.add("Gross Profit (استاندارد)", _sub(net, std_total), kind="total", canon="gp_std",
                source="فروش خالص − بهای تمام شده استاندارد")
    tq = sum(qty.values())
    share = {b: (qty.get(b, 0) / tq if tq else 0) for b in rep.brands}
    rep.rows.append({"label": "سهم تخصیص هزینه (بر اساس تعداد)", "code": None, "kind": "share", "canon": None, "group": "opex",
                     "values": share, "periods": {"p0": {"value": 1.0 if tq else 0, "ratio": None}}})
    opex = defaultdict(float)
    for label, vals, group, source in opex_lines:
        v = rep.add(label, vals, group=group or "opex", source=source)
        for b, x in v.items():
            opex[b] += x
    rep.add("Total Expenses", dict(opex), kind="total", canon="opex")
    op = rep.add("OPERATION PROFIT", _sub(gp, opex), kind="total", canon="op")
    pre = op
    for label, vals, source in after_op:
        v = rep.add(label, vals, source=source)
        pre = _sub(pre, v)
    if after_op:
        pre = rep.add("سود قبل مالیات", pre, kind="total")
    tax = rep.add("TAX", {b: TAX_RATE * v for b, v in pre.items()}, canon="tax", source="۲۵٪ سود قبل مالیات")
    np_ = rep.add("NET PROFIT", _sub(pre, tax), kind="total", canon="np")
    rep.ratio("NET MARGIN", np_, net, canon="margin")
    return share


# ------------------------------------------------------------------ B2B / صادرات (راهکاران)
GL_SQL = """
SELECT sl.Code AS sl, LTRIM(RTRIM(vi.DLLevel4)) AS dl4, LTRIM(RTRIM(vi.DLLevel5)) AS dl5, d5.Title AS dl5_title,
       d4.Title AS dl4_title, SUM(ISNULL(vi.Debit, 0)) AS debit, SUM(ISNULL(vi.Credit, 0)) AS credit
FROM FIN3.VoucherItem vi
JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
JOIN FIN3.SL sl ON sl.SLID = vi.SLRef
LEFT JOIN FIN3.DL d4 ON d4.Code = vi.DLLevel4
LEFT JOIN FIN3.DL d5 ON d5.Code = vi.DLLevel5
WHERE sl.Code IN :codes AND v.Date >= :a AND v.Date < DATEADD(day, 1, :b) AND v.VoucherTypeRef NOT IN (5, 6, 7, 11)
GROUP BY sl.Code, vi.DLLevel4, vi.DLLevel5, d5.Title, d4.Title
"""
EXPENSE_SQL = """
SELECT LEFT(sl.Code, 4) AS gl, LTRIM(RTRIM(vi.DLLevel4)) AS dl4, sl.Code AS sl,
       SUM(ISNULL(vi.Debit, 0)) - SUM(ISNULL(vi.Credit, 0)) AS amount
FROM FIN3.VoucherItem vi
JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
JOIN FIN3.SL sl ON sl.SLID = vi.SLRef
WHERE (sl.Code LIKE '7110%' OR sl.Code LIKE '7130%' OR sl.Code = '712022') AND v.Date >= :a AND v.Date < DATEADD(day, 1, :b)
  AND v.VoucherTypeRef NOT IN (5, 6, 7, 11)   -- بستن حساب‌ها / افتتاحیه / اختتامیه
GROUP BY LEFT(sl.Code, 4), vi.DLLevel4, sl.Code
"""
QTY_SQL = """
SELECT d.Code AS dl, d.Title AS dl_title, p.Code AS part, SUM(q.qty) AS qty
FROM (
  SELECT i.CustomerRef, ii.ProductRef, ii.Quantity AS qty FROM SLS3.Invoice i
  JOIN SLS3.InvoiceItem ii ON ii.InvoiceRef = i.InvoiceID
  WHERE i.Status IN (2, 11) AND i.Date >= :a AND i.Date < DATEADD(day, 1, :b)
  UNION ALL
  SELECT r.CustomerRef, ri.ProductRef, -ri.Quantity FROM SLS3.ReturnInvoice r
  JOIN SLS3.ReturnInvoiceItem ri ON ri.ReturnInvoiceRef = r.ReturnInvoiceID
  WHERE r.Status IN (2, 11) AND r.Date >= :a AND r.Date < DATEADD(day, 1, :b)   -- 1 = پیش‌نویس (تکراری)
) q
JOIN SLS3.Customer c ON c.CustomerID = q.CustomerRef
JOIN FIN3.DL d ON d.ReferenceID = c.PartyRef AND d.DLTypeRef IN (1, 2)   -- تفصیلی شخص (حقیقی/حقوقی)
JOIN SLS3.Product sp ON sp.ProductID = q.ProductRef
JOIN LGS3.Part p ON p.PartID = sp.PartRef
GROUP BY d.Code, d.Title, p.Code
"""


def _rahkaran_rows(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    from sqlalchemy import bindparam
    stmt = text(sql)
    if ":codes" in sql:
        stmt = stmt.bindparams(bindparam("codes", expanding=True))
    with _rahkaran().connect() as c:
        return [dict(r) for r in c.execute(stmt, params).mappings().all()]


# ------------------------------------------------------------------ بهای تمام شده از SQL: روش ساخت × آخرین فاکتور خرید
# بهای مواد هر محصول = Σ (مصرف استاندارد + ضایعات هر جزء در روش ساخت اصلی) × بهای جزء ÷ مقدار تجزیه؛
# جزء نیمه‌ساخته روش ساخت خودش را دارد (بازگشتی)، جزء خریدنی = آخرین فاکتور خرید تا پایان دوره.
# مثل ستون «روش دوم» اکسل، بهای مواد × ۱.۳ و در گزارش × ۱.۲.
METHOD2_MARKUP = 1.3
PURCHASE_PRICE_SQL = """
SELECT p.Code AS part, x.unit_price FROM (
  SELECT pi.PartRef,
         ii.Price * CASE WHEN ISNULL(i.OperationalCurrencyExchangeRate, 0) > 0 THEN i.OperationalCurrencyExchangeRate ELSE 1 END
           / NULLIF(ii.MajorUnitQuantity, 0) AS unit_price,
         -- سطرهای تعدیلی (مقدار ۱ با مبلغ کل) فقط وقتی که خرید واقعی دیگری نباشد
         ROW_NUMBER() OVER (PARTITION BY pi.PartRef ORDER BY CASE WHEN ii.MajorUnitQuantity > 1 THEN 0 ELSE 1 END,
                            i.InvoiceDate DESC, ii.InvoiceItemID DESC) AS rn
  FROM PRC3.InvoiceItem ii
  JOIN PRC3.Invoice i ON i.InvoiceID = ii.InvoiceRef
  JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = ii.PurchaseItemRef
  WHERE i.InvoiceDate < DATEADD(day, 1, :end) AND ii.MajorUnitQuantity > 0 AND ii.Price > 0
) x JOIN LGS3.Part p ON p.PartID = x.PartRef WHERE x.rn = 1
"""
BOM_SQL = """
SELECT b.BillOfMaterialID AS bom, bp.Code AS product, b.IsMajor AS major, b.Status AS status, b.DecompositionQuantity AS dq,
       n.BillOfMaterialNodeID AS node, n.ParentNodeRef AS parent, p.Code AS part, n.StandardConsumption AS std,
       n.WastageConsumption AS waste, n.WastageConsumptionPercent AS waste_pct, n.IsIneffective AS ineffective
FROM CAC3.BillOfMaterial b
JOIN LGS3.Part bp ON bp.PartID = b.PartRef
JOIN CAC3.BillOfMaterialNode n ON n.BillOfMaterialRef = b.BillOfMaterialID
JOIN LGS3.Part p ON p.PartID = n.PartRef
"""
_bom_cache: dict[str, tuple[float, Any]] = {}


def _bom_tree() -> dict[str, dict[int, dict[str, Any]]]:
    """همه روش‌های ساخت (CAC3.BillOfMaterial) گروه‌بندی‌شده به تفکیک محصول؛ ۳۰ دقیقه کش."""
    def _load():
        with _rahkaran().connect() as c:
            rows = [dict(r) for r in c.execute(text(BOM_SQL)).mappings()]
        boms: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
        for r in rows:
            b = boms[str(r["product"]).strip()].setdefault(r["bom"], {"major": bool(r["major"]), "active": r["status"] == 1,
                                                                        "dq": float(r["dq"] or 0) or 1.0, "nodes": []})
            b["nodes"].append(r)
        return boms

    return _singleflight(_bom_cache, "__tree", 1800, _load)


def _rollup(prices: dict[str, float]) -> tuple[dict[str, float], set[str]]:
    """بهای مواد هر کالا با روش ساخت اصلی (بازگشتی برای نیمه‌ساخته‌ها) و فهرست کالاهای تولیدی (دارای روش ساخت)."""
    boms = _bom_tree()
    cache: dict[str, float | None] = {}
    made: set[str] = set()

    def cost(part: str, stack: frozenset) -> float | None:
        if part in cache:
            return cache[part]
        cands = boms.get(part)
        if not cands or part in stack:
            cache[part] = prices.get(part)
            return cache[part]
        b = sorted(cands.items(), key=lambda kv: (kv[1]["major"], kv[1]["active"], kv[0]))[-1][1]
        root = next((n for n in b["nodes"] if n["parent"] is None), None)
        kids = [n for n in b["nodes"] if root and n["parent"] == root["node"] and not n["ineffective"]]
        if not kids:
            cache[part] = prices.get(part)
            return cache[part]
        made.add(part)
        total = 0.0
        for n in kids:
            std = float(n["std"] or 0)
            q = std + (float(n["waste"]) if n["waste"] is not None else std * float(n["waste_pct"] or 0) / 100)
            cc = cost(str(n["part"]).strip(), stack | {part})
            total += q * (cc or 0.0)
        cache[part] = total / b["dq"]
        return cache[part]

    out = {}
    for part in set(boms) | set(prices):
        v = cost(part, frozenset())
        if v:
            out[part] = v
    return out, made


def _karamad_rows(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    from sqlalchemy.exc import DBAPIError

    for attempt in range(2):
        try:
            with _karamad().connect() as c:
                c.execute(text("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED"))
                return [dict(r) for r in c.execute(text(sql), params).mappings().all()]
        except DBAPIError as exc:
            msg = str(exc)
            if attempt == 0 and ("1205" in msg or "40001" in msg):
                time.sleep(0.3)
                continue
            raise
    return []


def _prices(sql: str, end: str) -> dict[str, float]:
    with _rahkaran().connect() as c:
        return {str(r["part"]).strip(): float(r["unit_price"]) for r in c.execute(text(sql), {"end": end}).mappings() if r["unit_price"]}


KARAMAD_PURCHASE_LAST_SQL = """
SELECT x.part, x.unit_price FROM (
  SELECT GoodsCode AS part,
         CAST(SumPrice AS float) / NULLIF(CAST(TotalT AS float), 0) AS unit_price,
         ROW_NUMBER() OVER (PARTITION BY GoodsCode ORDER BY DateE DESC, ID DESC) AS rn
  FROM dbo.vwFactorKLinesFull
  WHERE DateE < DATEADD(day, 1, :end) AND TotalT > 0 AND SumPrice > 0
) x WHERE x.rn = 1
"""
KARAMAD_PURCHASE_WAVG_SQL = """
SELECT GoodsCode AS part,
       SUM(CAST(SumPrice AS float)) / NULLIF(SUM(CAST(TotalT AS float)), 0) AS unit_price
FROM dbo.vwFactorKLinesFull
WHERE DateE >= DATEADD(year, -1, :end) AND DateE < DATEADD(day, 1, :end)
  AND TotalT > 0 AND SumPrice > 0
GROUP BY GoodsCode
"""


def _karamad_prices(sql: str, end: str) -> dict[str, float]:
    try:
        rows = _karamad_rows(sql, {"end": end})
    except Exception:  # noqa: BLE001 — در محیط تست/آفلاین اگر کارآمد در دسترس نبود، فقط از راهکاران بخوان
        return {}
    return {_code(r["part"]): float(r["unit_price"]) for r in rows if r.get("part") is not None and r.get("unit_price")}


def _merge_purchase_prices(rahkaran: dict[str, float], karamad: dict[str, float]) -> dict[str, float]:
    """قیمت خرید راهکاران اولویت دارد؛ اقلام بازرگانی/تکمیلی بدون قیمت راهکاران از فاکتور خرید کارآمد پر می‌شوند."""
    return {**karamad, **rahkaran}


def _last_purchase_prices(end: str) -> dict[str, float]:
    def _load():
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_r = pool.submit(_prices, PURCHASE_PRICE_SQL, end)
            f_k = pool.submit(_karamad_prices, KARAMAD_PURCHASE_LAST_SQL, end)
            return _merge_purchase_prices(f_r.result(), f_k.result())

    return _singleflight(_bom_cache, f"last_px:{end}", 1800, _load)


def _wavg_purchase_prices(end: str) -> dict[str, float]:
    def _load():
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_r = pool.submit(_prices, WAVG_PRICE_SQL, end)
            f_k = pool.submit(_karamad_prices, KARAMAD_PURCHASE_WAVG_SQL, end)
            return _merge_purchase_prices(f_r.result(), f_k.result())

    return _singleflight(_bom_cache, f"wavg_px:{end}", 1800, _load)


def bom_costs(end: str) -> dict[str, float]:
    """بهای مواد هر کالا (ریال، بدون ضریب) با آخرین فاکتور خرید تا تاریخ end؛ ۳۰ دقیقه کش."""
    def _load():
        prices = _last_purchase_prices(end)
        out, _ = _rollup(prices)
        return out

    return _singleflight(_bom_cache, f"last:{end}", 1800, _load)


# ------------------------------------------------------------------ بهای تمام شده استاندارد (هزینه‌یابی جذبی، استاندارد ۸ / IAS 2)
# بهای واحد = مواد مستقیم + دستمزد مستقیم + سربار تولید جذب‌شده
#   مواد مستقیم   = روش ساخت × میانگین موزون قیمت خرید ۱۲ ماه منتهی به پایان دوره (نه آخرین خرید)
#   دستمزد و سربار = هزینه‌های واقعی همان دوره با طبقه‌بندی خود راهکاران (CAC3.ConversionSL):
#                    دستمزد = معین‌های نوع دستمزد در مراکز تولیدی؛
#                    سربار  = معین‌های نوع سربار در مراکز تولیدی + همه هزینه مراکز خدماتی و دفاتر (که راهکاران روی تولید سرشکن می‌کند)؛
#                    به نسبت مواد مستقیمِ تولید همان دوره (رسید «دریافت از تولید») روی هر محصول جذب می‌شود.
#   کنار گذاشته می‌شود: سند «انتقال به کار در جریان ساخت» (بستن هزینه به موجودی، نه هزینه جدید)،
#                    کارمزد بانکی 712022 (ردیف جدا در P&L دارد) و سندهای EXCLUDED_CONVERSION_VOUCHERS.
#   کالای خریداری‌شده برای فروش (بدون روش ساخت) فقط بهای خرید دارد.
PRODUCTION_CENTERS = ("500001", "500002", "500003")   # مرکز تولیدی اکسیرکادوس / کادوس / فراز بهداشت
CONVERSION_LABOUR_TYPE = 2                            # CAC3.ConversionSL.Type: 1 = سربار، 2 = دستمزد
EXCLUDED_CONVERSION_VOUCHERS = (315794,)              # سند ۲۷۷۹۴ (۳۸۸٬۷۵۰ م.ر «سفر و اقامت»، ۲۵ بهمن ۱۴۰۴)؛ در انتظار تأیید مالی
WAVG_PRICE_SQL = """
SELECT p.Code AS part,
       SUM(ii.Price * CASE WHEN ISNULL(i.OperationalCurrencyExchangeRate, 0) > 0 THEN i.OperationalCurrencyExchangeRate ELSE 1 END)
         / NULLIF(SUM(ii.MajorUnitQuantity), 0) AS unit_price
FROM PRC3.InvoiceItem ii
JOIN PRC3.Invoice i ON i.InvoiceID = ii.InvoiceRef
JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = ii.PurchaseItemRef
JOIN LGS3.Part p ON p.PartID = pi.PartRef
WHERE i.InvoiceDate >= DATEADD(year, -1, :end) AND i.InvoiceDate < DATEADD(day, 1, :end) AND ii.MajorUnitQuantity > 1 AND ii.Price > 0
GROUP BY p.Code
"""
PRODUCTION_SQL = """
SELECT p.Code AS part, SUM(i.Quantity) AS qty
FROM LGS3.InventoryVoucherItem i
JOIN LGS3.vwInventoryVoucherWithAllStates v ON v.InventoryVoucherID = i.InventoryVoucherRef
JOIN LGS3.Part p ON p.PartID = i.PartRef
WHERE v.InventoryVoucherSpecificationRef = 4 AND i.Date >= :a AND i.Date < DATEADD(day, 1, :b)   -- 4 = دریافت از تولید
GROUP BY p.Code
"""
CONVERSION_SQL = f"""
SELECT sl.Code AS sl, LEFT(sl.Code, 4) AS gl, LTRIM(RTRIM(vi.DLLevel4)) AS dl, m.kind,
       SUM(ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0)) AS amount
FROM FIN3.VoucherItem vi
JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
JOIN FIN3.SL sl ON sl.SLID = vi.SLRef
JOIN (SELECT s2.Code AS code, MAX(c.Type) AS kind FROM CAC3.ConversionSL c
      JOIN FIN3.SL s2 ON s2.SLID = c.SLRef
      WHERE c.FiscalYearRef = (SELECT MAX(FiscalYearRef) FROM CAC3.ConversionSL)
      GROUP BY s2.Code) m ON m.code = sl.Code
JOIN (SELECT DISTINCT LTRIM(RTRIM(Number)) AS dl FROM GNR3.CostCenter) cc ON cc.dl = LTRIM(RTRIM(vi.DLLevel4))
WHERE LEFT(sl.Code, 1) = '7' AND sl.Code <> '712022'
  AND v.Date >= :a AND v.Date < DATEADD(day, 1, :b) AND v.VoucherTypeRef NOT IN (5, 6, 7, 11)
  AND ISNULL(v.Description, '') NOT LIKE N'%انتقال به کار در جریان%'
  AND v.VoucherID NOT IN ({", ".join(map(str, EXCLUDED_CONVERSION_VOUCHERS))})
GROUP BY sl.Code, LEFT(sl.Code, 4), LTRIM(RTRIM(vi.DLLevel4)), m.kind
"""


def _conversion_pools(rows: list[dict[str, Any]]) -> tuple[float, float, dict[str, float]]:
    """(دستمزد، سربار، جمع به تفکیک کل): دستمزدِ مراکز تولیدی دستمزد است و هر هزینه دیگر سربار."""
    labour = overhead = 0.0
    by_gl: dict[str, float] = defaultdict(float)
    for r in rows:
        amount = float(r["amount"] or 0)
        by_gl[r["gl"]] += amount
        if r["dl"] in PRODUCTION_CENTERS and int(r["kind"]) == CONVERSION_LABOUR_TYPE:
            labour += amount
        else:
            overhead += amount
    return labour, overhead, dict(by_gl)


def standard_cost(p: dict[str, Any]) -> dict[str, Any]:
    """بهای واحد استاندارد هر کالا (مواد، دستمزد، سربار) برای دوره p؛ ۳۰ دقیقه کش."""
    def _load():
        with ThreadPoolExecutor(max_workers=4) as pool:
            f_last = pool.submit(_last_purchase_prices, p["to"])
            f_wavg = pool.submit(_wavg_purchase_prices, p["to"])
            f_prod = pool.submit(_rahkaran_rows, PRODUCTION_SQL, {"a": p["from"], "b": p["to"]})
            f_conv = pool.submit(_rahkaran_rows, CONVERSION_SQL, {"a": p["from"], "b": p["to"]})
            last = f_last.result()
            wavg = f_wavg.result()
            prod_rows = f_prod.result()
            conv_rows = f_conv.result()
        prices = {**last, **wavg}   # میانگین موزون؛ اگر خرید ۱۲ ماهه نبود آخرین خرید
        dm, made = _rollup(prices)
        produced = {str(r["part"]).strip(): float(r["qty"] or 0) for r in prod_rows}
        labour, overhead, conv = _conversion_pools(conv_rows)
        dm_production = sum(q * dm.get(part, 0.0) for part, q in produced.items() if q > 0)
        return {"dm": dm, "made": made,
                "labour_rate": labour / dm_production if dm_production else 0.0,
                "overhead_rate": overhead / dm_production if dm_production else 0.0,
                "summary": {"labour": labour, "overhead": overhead, "dm_production": dm_production,
                            "units_produced": sum(q for q in produced.values() if q > 0), "by_gl": conv}}

    return _singleflight(_bom_cache, f"std:{p['from']}:{p['to']}", 1800, _load)


def _std_split(std: dict[str, Any], part: str, qty: float) -> tuple[float, float, float] | None:
    """(مواد، دستمزد، سربار) به ریال برای qty عدد از part؛ None اگر بهای مواد معلوم نیست."""
    unit = std["dm"].get(part)
    if not unit:
        return None
    dm = qty * unit
    if part not in std["made"]:
        return dm, 0.0, 0.0
    return dm, dm * std["labour_rate"], dm * std["overhead_rate"]


def _unit_cost(m: dict[str, Any], part: str, bom: dict[str, float] | None = None, used: dict[str, int] | None = None) -> float | None:
    """بهای واحد «روش دوم» (ریال): اول از روش ساخت × آخرین خرید (SQL)، وگرنه شیت Cost اکسل، وگرنه میانگین گروه کالا."""
    if bom and bom.get(part):
        if used is not None:
            used["sql"] = used.get("sql", 0) + 1
        return bom[part] * METHOD2_MARKUP
    if used is not None:
        used["excel"] = used.get("excel", 0) + 1
    if part in m["unit_cost"]:
        return m["unit_cost"][part]
    groups = m.setdefault("_groups", {})
    if not groups:
        acc: dict[str, list[float]] = defaultdict(list)
        for code, v in m["unit_cost"].items():
            acc[code[:7]].append(v); acc[code[:5]].append(v)
        groups.update({k: sum(v) / len(v) for k, v in acc.items()})
    return groups.get(part[:7]) or groups.get(part[:5])


# ------------------------------------------------------------------ گروه کالا (همان نگاشت داشبورد فروش: sales/category_map.json)
CATEGORY_MAP = Path(__file__).resolve().parents[3] / "sales" / "category_map.json"
NO_GROUP = "بدون گروه"
_group_cache: dict[str, Any] = {}


def _group_of(part: str) -> str:
    """گروه کالای هر کد کالا؛ کد ناشناخته = گروه غالب هم‌پیشوند (۷ و بعد ۵ رقم اول)، وگرنه «بدون گروه»."""
    now = time.time()
    if "exact" not in _group_cache or now - _group_cache.get("checked_at", 0) > 30:
        try:
            mtime = CATEGORY_MAP.stat().st_mtime
        except OSError:
            return NO_GROUP
        _group_cache["checked_at"] = now
        if _group_cache.get("mtime") != mtime:
            try:
                prods = json.loads(CATEGORY_MAP.read_text(encoding="utf-8")).get("products") or {}
            except (OSError, ValueError):
                prods = {}
            exact = {str(k).strip(): (v[0] if isinstance(v, list) and v else v) or NO_GROUP for k, v in prods.items()}
            votes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
            for k, g in exact.items():
                votes[k[:7]][g] += 1
                votes[k[:5]][g] += 1
            prefix = {p: max(c, key=c.get) for p, c in votes.items()}
            _group_cache.update(mtime=mtime, exact=exact, prefix=prefix)
    return _group_cache["exact"].get(part) or _group_cache["prefix"].get(part[:7]) or _group_cache["prefix"].get(part[:5]) or NO_GROUP


PART_NAME_SQL = "SELECT Code AS part, Name AS name FROM LGS3.Part"


def _part_names() -> dict[str, str]:
    def _load():
        try:
            return {str(r["part"]).strip(): str(r["name"] or "").strip() for r in _rahkaran_rows(PART_NAME_SQL, {})}
        except Exception:  # noqa: BLE001 — نبود نام کالا نباید گزارش را خراب کند
            return {}

    return _singleflight(_bom_cache, "__names", 1800, _load)


def _cogs_group_detail(products: dict[str, dict[str, float]]) -> dict[str, Any]:
    """جزئیات «بهای تمام شده به تفکیک گروه کالا»: هر گروه با سهمش از بهای تمام شده و ریز کالاهایش (باز شدنی)."""
    names = _part_names()
    total = sum(v["cogs"] for v in products.values()) or 0.0
    groups: dict[str, list[tuple[str, dict[str, float]]]] = defaultdict(list)
    for part, v in products.items():
        groups[_group_of(part)].append((part, v))
    rows = []
    for g, items in sorted(groups.items(), key=lambda kv: -sum(v["cogs"] for _, v in kv[1])):
        gc = sum(v["cogs"] for _, v in items)
        rows.append({"cells": [g, len(items), round(sum(v["qty"] for _, v in items)), round(gc), (gc / total) if total else None],
                     "children": [[part, names.get(part, ""), round(v["qty"]), round(v["unit"]), round(v["cogs"]), (v["cogs"] / gc) if gc else None]
                                  for part, v in sorted(items, key=lambda kv: -kv[1]["cogs"])]})
    return {"key": "cogs_groups", "title": "بهای تمام شده به تفکیک گروه کالا", "source": "SQL",
            "tree": {"columns": ["گروه کالا", "تعداد کالا", "تعداد خالص", "بهای تمام شده (م.ر)", "سهم از بهای تمام شده"],
                     "pct_columns": [4],
                     "child_columns": ["کد کالا", "نام کالا", "تعداد خالص", "بهای واحد روش دوم (ریال)", "بهای تمام شده (م.ر)", "سهم از گروه"],
                     "child_pct_columns": [5], "rows": rows, "total": [None, None, None, round(total), 1.0 if total else None]}}


def _customer_brand(m: dict[str, Any], dl: str, title: Any) -> str:
    return m["brand"].get(dl) or _brand(title) or "Other"


def build_ledger(key: str, p: dict[str, Any]) -> dict[str, Any]:
    cfg, m = CHANNEL_GL[key], master()
    a, b = p["from"], p["to"]
    codes = [c for c in (cfg["gross"], cfg["discount"], cfg["return"]) if c]
    with ThreadPoolExecutor(max_workers=5) as pool:
        f_gl = pool.submit(_rahkaran_rows, GL_SQL, {"codes": codes, "a": a, "b": b})
        f_qty = pool.submit(_rahkaran_rows, QTY_SQL, {"a": a, "b": b})
        f_bom = pool.submit(bom_costs, b)
        f_std = pool.submit(standard_cost, p)
        f_exp = pool.submit(_rahkaran_rows, EXPENSE_SQL, {"a": a, "b": b}) if key == "b2b" else None
        gl = f_gl.result()
        qty_rows = f_qty.result()
        bom = f_bom.result()
        std_cost = f_std.result()
        exp_rows = f_exp.result() if f_exp else []
    gross, ret, disc = defaultdict(float), defaultdict(float), defaultdict(float)
    disc_types: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    customers: dict[str, dict[str, Any]] = {}
    unmapped = defaultdict(float)
    in_channel: set[str] = set()
    excluded_dls: set[str] = set()
    for r in gl:
        dl = r["dl4"] or ""
        ch = m["channel"].get(dl)
        if key == "b2b" and _is_b2b_excluded(r.get("dl4_title"), ch):
            excluded_dls.add(dl)
            continue
        if ch != cfg["channel"] and not (key == "export" and r["sl"] in (cfg["gross"], cfg["discount"])):
            if ch is None and r["sl"] == cfg["gross"]:
                unmapped[f"{dl} {r['dl4_title'] or ''}".strip()] += (float(r["credit"]) - float(r["debit"])) / 1e6
            continue
        in_channel.add(dl)
        br = _customer_brand(m, dl, r["dl4_title"])
        amt = (float(r["credit"]) - float(r["debit"])) / 1e6
        cust = customers.setdefault(dl, {"name": r["dl4_title"] or dl, "brand": br, "gross": 0.0, "return": 0.0, "discount": 0.0})
        if r["sl"] == cfg["gross"]:
            gross[br] += amt; cust["gross"] += amt
        elif r["sl"] == cfg["return"]:
            ret[br] -= amt; cust["return"] -= amt
        else:
            disc[br] -= amt; cust["discount"] -= amt
            disc_types[(r["dl5_title"] or "سایر تخفیفات").strip()][br] -= amt

    qty, cogs = defaultdict(float), defaultdict(float)
    missing_cost = defaultdict(float)
    cost_used = {}
    std_vals: dict[str, dict[str, float]] = {"dm": defaultdict(float), "labour": defaultdict(float), "overhead": defaultdict(float)}
    products: dict[str, dict[str, float]] = defaultdict(lambda: {"qty": 0.0, "cogs": 0.0, "unit": 0.0})
    cogs_groups: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    brand_parts: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    for r in qty_rows:
        dl = str(r["dl"]).strip()
        if key == "b2b" and (dl in excluded_dls or _is_b2b_excluded(r.get("dl_title"), m["channel"].get(dl))):
            continue
        if dl not in in_channel and m["channel"].get(dl) != cfg["channel"]:
            continue
        br = customers.get(dl, {}).get("brand") or _customer_brand(m, dl, None)
        q = float(r["qty"] or 0)
        part = str(r["part"]).strip()
        qty[br] += q
        brand_parts[br][part][0] += q
        split = _std_split(std_cost, part, q)
        if split:
            std_vals["dm"][br] += split[0] / 1e6; std_vals["labour"][br] += split[1] / 1e6; std_vals["overhead"][br] += split[2] / 1e6
        unit = _unit_cost(m, part, bom, cost_used)
        if unit is None:
            missing_cost[part] += q
            continue
        c = q * unit * COGS_FACTOR / 1e6
        cogs[br] += c
        cogs_groups[_group_of(part)][br] += c
        brand_parts[br][part][1] += c
        products[part]["qty"] += q; products[part]["cogs"] += c; products[part]["unit"] = unit

    brands = BRANDS + (["Other"] if any(k == "Other" for k in list(gross) + list(qty)) else [])
    rep = Report(brands)
    rep.add("Net Sales(QqtY)", qty, canon="qty", source="SLS3 فاکتور فروش − برگشت")
    rep.add("Gross Sales (Mrials)", gross, canon="gross", source=f"معین {cfg['gross']}")
    rep.add("Return", ret, canon="return", source=f"معین {cfg['return']}" if cfg["return"] else None)
    rep.add("Discounts", disc, canon="discount", ratio_base="gross", source=f"معین {cfg['discount']}؛ درصد نسبت به فروش ناخالص")
    net = rep.add("Total Net Sales", _sub(gross, ret, disc), kind="total", canon="net")
    for title, vals in sorted(disc_types.items(), key=lambda kv: -sum(kv[1].values())):
        rep.add(title, vals, group="discount_detail", ratio_base="gross", source=f"تفصیلی سطح ۵ معین {cfg['discount']}")
    rep.ratio("%", {b: disc.get(b, 0) for b in brands}, {b: gross.get(b, 0) for b in brands})

    opex_lines, after_op, expenses = [], [], []
    if key == "b2b":
        tq = sum(qty.values())
        share = {b: (qty.get(b, 0) / tq if tq else 0) for b in brands}
        sal = sga = bank = 0.0
        for r in exp_rows:
            amt = float(r["amount"] or 0) / 1e6
            dl = (r["dl4"] or "").strip()
            if r["gl"] == "7110" and dl in B2B_SALARY_DLS:
                sal += amt; expenses.append(["7110", dl, r["sl"], amt])
            elif r["gl"] == "7130" and dl in B2B_SGA_DLS:
                sga += amt; expenses.append(["7130", dl, r["sl"], amt])
            elif r["sl"] == "712022":
                bank += amt
        opex_lines = [("هزینه های حقوق و دستمزد", _alloc(sal, share), "opex", "7110 دفاتر تهران"),
                      ("هزینه های فروش ، اداری و عمومی", _alloc(sga, share), "opex", "7130 مراکز هزینه B2B")]
        after_op = [("هزینه کارمزدهای بانکی", _alloc(bank, share), "712022")]
    _tail(rep, net, dict(cogs), dict(qty), opex_lines, after_op, std_vals, cogs_groups)

    details = [
        _cogs_group_detail(products),
        _table_detail("customers", "مشتریان (لایو)", ["کد", "مشتری", "برند", "فروش ناخالص", "برگشت", "تخفیف", "فروش خالص"],
                      sorted(([dl, c["name"], c["brand"], round(c["gross"]), round(c["return"]), round(c["discount"]),
                               round(c["gross"] - c["return"] - c["discount"])] for dl, c in customers.items()), key=lambda x: -x[6])),
        _table_detail("products", "بهای تمام شده به تفکیک کالا", ["کد کالا", "بهای مواد (روش ساخت × آخرین خرید، ریال)",
                      "بهای روش دوم (× ۱.۳)", "تعداد خالص", "بهای تمام شده (م.ر، × ۱.۲)"],
                      sorted(([k, round(bom.get(k, 0)), round(v["unit"]), round(v["qty"]), round(v["cogs"])] for k, v in products.items()),
                             key=lambda x: -x[4])),
    ]
    if expenses:
        details.append(_table_detail("expenses", "هزینه‌ها (اسناد)", ["کل", "مرکز هزینه", "معین", "مبلغ"],
                                     sorted(([g, d, s, round(x)] for g, d, s, x in expenses), key=lambda x: -x[3])))
    warnings = []
    if missing_cost:
        warnings.append(f"{len(missing_cost)} کالا ({round(sum(missing_cost.values())):,} عدد) نه روش ساخت/فاکتور خرید دارد نه بهای اکسل؛ در بهای تمام شده نیامده.")
    if cost_used.get("excel"):
        warnings.append(f"بهای {cost_used['excel']:,} ردیف کالا از روش ساخت/فاکتور خرید درنیامد و از شیت Cost اکسل خوانده شد.")
    if unmapped:
        warnings.append(f"{len(unmapped)} مشتری با فروش {round(sum(unmapped.values())):,} م.ر در شیت Map کانال ندارد و کنار گذاشته شد.")
    return {"report": rep, "details": details, "warnings": warnings, "brand_parts": brand_parts}


def _table_detail(key: str, title: str, columns: list[str], rows: list[list[Any]], limit: int = 2000) -> dict[str, Any]:
    return {"key": key, "title": title, "source": "SQL", "table": {"columns": columns, "rows": rows[:limit]}}


# ------------------------------------------------------------------ هیبرید + زنجیره‌ای + اینترنتی (کارآمد)
HYBRID_BRANCH_PREDICATE_V = (
    "(v.BranchName LIKE N'%هیبرید%' OR v.BranchName LIKE N'%زنجیره%' "
    "OR v.BranchName LIKE N'%اینترنت%' OR v.BranchName LIKE N'%تهران - شرق%')"
)
HYBRID_BRANCH_PREDICATE_B = (
    "(b.Name LIKE N'%هیبرید%' OR b.Name LIKE N'%زنجیره%' "
    "OR b.Name LIKE N'%اینترنت%' OR b.Name LIKE N'%تهران - شرق%')"
)

HYBRID_SQL = f"""
SELECT v.BrandName AS brand, v.GoodsCode AS goods, v.BranchName AS branch, v.FactorType AS kind,
       SUM(v.TotalT) AS qty, SUM(v.SumPrice) AS gross, SUM(v.Discount) AS vol_disc,
       SUM(v.CashDiscount) AS cash_disc, SUM(v.Vat) AS vat
FROM dbo.vwFactorFBLinesFull v
WHERE v.DateE >= :a AND v.DateE < DATEADD(day, 1, :b) AND {HYBRID_BRANCH_PREDICATE_V}
GROUP BY v.BrandName, v.GoodsCode, v.BranchName, v.FactorType
"""


# هزینه‌های هیبرید، زنجیره‌ای و اینترنتی: اسناد حسابداری کارآمد — کل ۸۱/۸۳/۸۵/۸۷ شعبه‌های مرتبط
HYBRID_EXPENSE_SQL = f"""
SELECT g.Code AS gl, s.Code AS sl, s.Name AS sl_name, b.Name AS branch, SUM(l.Debtor - l.Creditor) AS amount
FROM dbo.tblVoucherLines l
JOIN dbo.tblVoucher v ON v.ID = l.VoucherRef
JOIN dbo.tblSL s ON s.ID = l.SLRef
JOIN dbo.tblGL g ON g.ID = s.GLRef
JOIN dbo.tblBranch b ON b.ID = v.BranchRef
WHERE v.DateE >= :a AND v.DateE < DATEADD(day, 1, :b) AND g.Code IN ('81', '83', '85', '87')
  AND ISNULL(l.isDeleted, 0) = 0 AND {HYBRID_BRANCH_PREDICATE_B} AND v.KindRef NOT IN (13, 14, 32)   -- اختتامیه/افتتاحیه
GROUP BY g.Code, s.Code, s.Name, b.Name
"""
# ترتیب و دسته‌بندی ردیف‌ها مثل اکسل: پورسانت (8138) و بهره‌وری (8137، 8704) جدا از حقوق و توزیع
HYBRID_EXPENSE_LINES = [
    ("هزینه های حقوق و دستمزد", "opex", "کل 81 (به‌جز 8137، 8138)"),
    ("هزینه های اداری وتشکیلاتی", "opex", "کل 83"),
    ("هزینه های مالی", "opex", "کل 85"),
    ("هزینه های توزیع و فروش", "opex", "کل 87 (به‌جز 8704)"),
    ("هزینه پورسانت هیبرید من", "پورسانت", "معین 8138"),
    ("بهره وری", "پورسانت", "معین 8137 و 8704"),
]


def _hybrid_expense_line(gl: str, sl: str) -> str:
    if sl == "8138":
        return "هزینه پورسانت هیبرید من"
    if sl in ("8137", "8704"):
        return "بهره وری"
    return {"81": "هزینه های حقوق و دستمزد", "83": "هزینه های اداری وتشکیلاتی",
            "85": "هزینه های مالی", "87": "هزینه های توزیع و فروش"}[gl]


def build_hybrid(p: dict[str, Any]) -> dict[str, Any]:
    m = master()
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_rows = pool.submit(_karamad_rows, HYBRID_SQL, {"a": p["from"], "b": p["to"]})
        f_exp = pool.submit(_karamad_rows, HYBRID_EXPENSE_SQL, {"a": p["from"], "b": p["to"]})
        f_bom = pool.submit(bom_costs, p["to"])
        f_std = pool.submit(standard_cost, p)
        rows = f_rows.result()
        exp_rows = f_exp.result()
        bom = f_bom.result()
        std_cost = f_std.result()
    gross, ret, vol, cash, vat, qty, cogs = (defaultdict(float) for _ in range(7))
    branches: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    products: dict[str, dict[str, float]] = defaultdict(lambda: {"qty": 0.0, "cogs": 0.0, "unit": 0.0})
    cogs_groups: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    brand_parts: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    missing_cost = defaultdict(float)
    cost_used = {}
    std_vals: dict[str, dict[str, float]] = {"dm": defaultdict(float), "labour": defaultdict(float), "overhead": defaultdict(float)}
    for r in rows:
        br = _brand(r["brand"]) or "Other"
        sale = r["kind"] == "فروش"
        g = float(r["gross"] or 0) / 1e6
        q = float(r["qty"] or 0)
        (gross if sale else ret)[br] += g if sale else -g
        vol[br] += float(r["vol_disc"] or 0) / 1e6
        cash[br] += float(r["cash_disc"] or 0) / 1e6
        vat[br] += float(r["vat"] or 0) / 1e6
        qty[br] += q
        brand_parts[br][_code(r["goods"])][0] += q
        split = _std_split(std_cost, _code(r["goods"]), q)
        if split:
            std_vals["dm"][br] += split[0] / 1e6; std_vals["labour"][br] += split[1] / 1e6; std_vals["overhead"][br] += split[2] / 1e6
        unit = _unit_cost(m, _code(r["goods"]), bom, cost_used)
        if unit is None:
            missing_cost[_code(r["goods"])] += q
        else:
            cogs[br] += q * unit * COGS_FACTOR / 1e6
            cogs_groups[_group_of(_code(r["goods"]))][br] += q * unit * COGS_FACTOR / 1e6
            brand_parts[br][_code(r["goods"])][1] += q * unit * COGS_FACTOR / 1e6
            pr = products[_code(r["goods"])]
            pr["qty"] += q; pr["cogs"] += q * unit * COGS_FACTOR / 1e6; pr["unit"] = unit
        b = branches[str(r["branch"]).strip()]
        b["gross" if sale else "return"] += g if sale else -g
        b["discount"] += (float(r["vol_disc"] or 0) + float(r["cash_disc"] or 0)) / 1e6
        b["qty"] += q
    brands = HYBRID_BRANDS + (["Other"] if "Other" in gross or "Other" in qty else [])
    rep = Report(brands)
    disc = {b: vol.get(b, 0) + cash.get(b, 0) for b in brands}
    rep.add("Net Sales(QqtY)", qty, canon="qty", source="کارآمد، فروش − برگشت")
    rep.add("Gross Sales (Mrials)", gross, canon="gross", source="جمع قبل تخفیف فاکتورهای فروش")
    rep.add("Return", ret, canon="return", source="برگشت از فروش (به تاریخ برگشت)")
    rep.ratio("Discount %", disc, gross)
    rep.add("Discount", disc, canon="discount", ratio_base="gross")
    net = rep.add("Total Net Sales", _sub(gross, ret, disc), kind="total", canon="net")
    rep.add("Value added", vat, canon="vat")
    rep.add("تخفیف حجمی", vol, group="discount_detail", ratio_base="gross")
    rep.add("تخفیف نقدی", cash, group="discount_detail", ratio_base="gross")
    rep.add("جمع تخفیفات", disc, kind="total", ratio_base="gross")
    totals: dict[str, float] = defaultdict(float)
    for r in exp_rows:
        totals[_hybrid_expense_line(str(r["gl"]).strip(), str(r["sl"]).strip())] += float(r["amount"] or 0) / 1e6
    tq = sum(qty.values())
    share = {b: (qty.get(b, 0) / tq if tq else 0) for b in brands}
    opex_lines = [(label, _alloc(totals.get(label, 0.0), share), group, f"اسناد حسابداری کارآمد، {src}، تخصیص به نسبت تعداد")
                  for label, group, src in HYBRID_EXPENSE_LINES]
    _tail(rep, net, dict(cogs), dict(qty), opex_lines, [], std_vals, cogs_groups)
    details = [_cogs_group_detail(products),
               _table_detail("branches", "شعبه‌های هیبرید، زنجیره‌ای و اینترنتی (لایو)", ["شعبه", "تعداد خالص", "فروش ناخالص", "برگشت", "تخفیف", "فروش خالص"],
                             sorted(([k, round(v["qty"]), round(v["gross"]), round(v["return"]), round(v["discount"]),
                                      round(v["gross"] - v["return"] - v["discount"])] for k, v in branches.items()), key=lambda x: -x[5])),
               _table_detail("products", "بهای تمام شده به تفکیک کالا", ["کد کالا", "بهای مواد (روش ساخت × آخرین خرید، ریال)",
                             "بهای روش دوم (× ۱.۳)", "تعداد خالص", "بهای تمام شده (م.ر، × ۱.۲)"],
                             sorted(([k, round(bom.get(k, 0)), round(v["unit"]), round(v["qty"]), round(v["cogs"])] for k, v in products.items()),
                                    key=lambda x: -x[4])),
               _table_detail("expenses", "هزینه‌ها (اسناد کارآمد)", ["کل", "معین", "عنوان", "شعبه", "ردیف P&L", "مبلغ"],
                             sorted(([str(r["gl"]).strip(), str(r["sl"]).strip(), r["sl_name"], str(r["branch"]).strip(),
                                      _hybrid_expense_line(str(r["gl"]).strip(), str(r["sl"]).strip()), round(float(r["amount"] or 0) / 1e6)]
                                     for r in exp_rows), key=lambda x: -x[5]))]
    warnings = []
    if missing_cost:
        warnings.append(f"{len(missing_cost)} کالا ({round(sum(missing_cost.values())):,} عدد) نه روش ساخت/فاکتور خرید دارد نه بهای اکسل؛ در بهای تمام شده نیامده.")
    if cost_used.get("excel"):
        warnings.append(f"بهای {cost_used['excel']:,} ردیف کالا از روش ساخت/فاکتور خرید درنیامد و از شیت Cost اکسل خوانده شد.")
    return {"report": rep, "details": details, "warnings": warnings, "brand_parts": brand_parts}


# ------------------------------------------------------------------ مقایسه با اکسل و خروجی
def _excel_compare(key: str, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    try:
        cached = json.loads((pnl_service.CACHE_DIR / f"{key}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rep = cached.get("report") or {}
    ex = {(r.get("canon") or r["label"]): r for r in rep.get("rows", [])}
    p0 = (rep.get("periods") or [{}])[0]
    for r in rows:
        e = ex.get(r.get("canon") or r["label"])
        if e:
            r["periods"]["excel"] = {"value": (e["periods"].get(p0.get("key"), {}) or {}).get("value"), "ratio": None}
    return {"label": f"اکسل ({p0.get('label', '')})", "modified": cached.get("modified")}


def _comparison_periods(p: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """ستون‌های مقایسه: همه فصل‌های قبلیِ همان سال (جدیدترین اول؛ برای Q1 فصل آخر سال قبل)،
    همان فصل سال قبل و کل سال قبل (برای کل سال: فقط سال قبل)."""
    m = re.match(r"(\d{4})(?:-Q(\d))?$", p["key"])
    if not m:
        return []
    year, q = int(m.group(1)), int(m.group(2) or 0)
    if q:
        wanted = [f"{year}-Q{i}" for i in range(q - 1, 0, -1)] or [f"{year - 1}-Q4"]
        wanted.append(f"{year - 1}-Q{q}")
    else:
        # «کل سال»: ریز هر فصل بسته‌شده همان سال (به ترتیب) و بعد کل سال قبل
        wanted = [f"{year}-Q{i}" for i in p.get("quarters") or []] if len(p.get("quarters") or []) > 1 else []
    wanted.append(f"{year - 1}")
    out = []
    for k in wanted:
        try:
            out.append((k, _period(k)))
        except (KeyError, AttributeError):
            continue
    return out


def _attach_period(rows: list[dict[str, Any]], key: str, other: list[dict[str, Any]]):
    """جمع هر ردیف دوره دیگر را با کلید canon/عنوان کنار ردیف دوره جاری می‌گذارد (+ «On sales» با همان مخرج ردیف)."""
    by_key = {(r.get("canon") or r["label"]): r for r in other}
    seen = set()
    for r in rows:
        k = r.get("canon") or r["label"]
        o = by_key.get(k)
        seen.add(k)
        v = o["periods"]["p0"]["value"] if o else None
        den = _ratio_base_value(other, r)
        r["periods"][key] = {"value": v, "ratio": (v / den) if (v is not None and den and r["kind"] not in ("ratio", "share")
                                                                  and r.get("canon") != "qty") else None,
                             "brands": dict(o["values"]) if o else None}
    # نوع تخفیف یا گروه کالایی یا هزینه عملیاتی که فقط در دوره مقایسه بوده: ردیف صفر برای دوره جاری
    for group in ("discount_detail", "cogs_group", "opex"):
        _insert_missing(rows, key, other, seen, group)


def _insert_missing(rows: list[dict[str, Any]], key: str, other: list[dict[str, Any]], seen: set, group: str):
    last_detail = max((i for i, r in enumerate(rows) if r.get("group") == group), default=None)
    if last_detail is None:
        return
    for o in other:
        k = o.get("canon") or o["label"]
        if o.get("group") == group and k not in seen:
            v = o["periods"]["p0"]["value"]
            den = _ratio_base_value(other, o)
            new = {**o, "values": {b: 0.0 for b in rows[0]["values"]}, "periods": {"p0": {"value": 0.0, "ratio": 0.0},
                   key: {"value": v, "ratio": (v / den) if den and v is not None else None, "brands": dict(o["values"])}}}
            last_detail += 1
            rows.insert(last_detail, new)
            seen.add(k)


# ------------------------------------------------------------------ کل سازمان (تجمیعی همه کانال‌ها + کل هزینه‌ها و خریدها)
LIVE_TITLES = {
    "all": "کل سازمان (تجمیعی)",
    "hybrid": "هیبرید، زنجیره‌ای و اینترنتی",
    "b2b": "B2B",
    "export": "صادرات",
}

ORG_RAHKARAN_EXPENSE_SQL = f"""
SELECT g.Code AS gl, LTRIM(RTRIM(g.Title)) AS gl_title,
       sl.Code AS sl, LTRIM(RTRIM(sl.Title)) AS sl_title,
       LTRIM(RTRIM(vi.DLLevel4)) AS dl4, LTRIM(RTRIM(d4.Title)) AS dl4_title,
       SUM(ISNULL(vi.Debit, 0) - ISNULL(vi.Credit, 0)) AS amount
FROM FIN3.VoucherItem vi
JOIN FIN3.Voucher v ON v.VoucherID = vi.VoucherRef
JOIN FIN3.SL sl ON sl.SLID = vi.SLRef
JOIN FIN3.GL g ON g.GLID = sl.GLRef
JOIN FIN3.AccountGroup ag ON ag.AccountGroupID = g.AccountGroupRef
LEFT JOIN FIN3.DL d4 ON d4.Code = vi.DLLevel4
WHERE ag.Code = '71' AND g.Code NOT IN ('7160', '7170', '7180')
  AND v.Date >= :a AND v.Date < DATEADD(day, 1, :b)
  AND v.VoucherTypeRef NOT IN (5, 6, 7, 11)
  AND ISNULL(v.Description, '') NOT LIKE N'%انتقال به کار در جریان%'
  AND v.VoucherID NOT IN ({", ".join(map(str, EXCLUDED_CONVERSION_VOUCHERS))})
GROUP BY g.Code, g.Title, sl.Code, sl.Title, LTRIM(RTRIM(vi.DLLevel4)), d4.Title
"""

ORG_KARAMAD_EXPENSE_SQL = """
SELECT g.Code AS gl, s.Code AS sl, s.Name AS sl_name, b.Name AS branch,
       SUM(l.Debtor - l.Creditor) AS amount
FROM dbo.tblVoucherLines l
JOIN dbo.tblVoucher v ON v.ID = l.VoucherRef
JOIN dbo.tblSL s ON s.ID = l.SLRef
JOIN dbo.tblGL g ON g.ID = s.GLRef
JOIN dbo.tblBranch b ON b.ID = v.BranchRef
WHERE v.DateE >= :a AND v.DateE < DATEADD(day, 1, :b)
  AND g.Code IN ('81', '83', '85', '87')
  AND ISNULL(l.isDeleted, 0) = 0
  AND v.KindRef NOT IN (13, 14, 32)
GROUP BY g.Code, s.Code, s.Name, b.Name
"""

CONVERSION_SL_SQL = """
SELECT DISTINCT s2.Code AS code
FROM CAC3.ConversionSL c
JOIN FIN3.SL s2 ON s2.SLID = c.SLRef
WHERE c.FiscalYearRef = (SELECT MAX(FiscalYearRef) FROM CAC3.ConversionSL)
"""
COST_CENTER_DL_SQL = "SELECT DISTINCT LTRIM(RTRIM(Number)) AS dl FROM GNR3.CostCenter"

RAHKARAN_PURCHASE_SUMMARY_SQL = """
SELECT ISNULL(c.Title, N'ریال') AS currency, COUNT(DISTINCT i.InvoiceID) AS cnt,
       SUM(ii.Price * CASE WHEN ISNULL(i.OperationalCurrencyExchangeRate, 0) > 0 THEN i.OperationalCurrencyExchangeRate ELSE 1 END) AS total_rial
FROM PRC3.Invoice i
JOIN PRC3.InvoiceItem ii ON ii.InvoiceRef = i.InvoiceID
LEFT JOIN GNR3.Currency c ON c.CurrencyID = i.CurrencyRef
WHERE i.InvoiceDate >= :a AND i.InvoiceDate < DATEADD(day, 1, :b)
GROUP BY ISNULL(c.Title, N'ریال')
"""

KARAMAD_PURCHASE_SUMMARY_SQL = """
SELECT LTRIM(RTRIM(SupplierName)) AS supplier, COUNT(*) AS cnt,
       SUM(CAST(FactorPrice AS float)) AS total_rial
FROM dbo.vwFactorK
WHERE DateE >= :a AND DateE < DATEADD(day, 1, :b)
GROUP BY LTRIM(RTRIM(SupplierName))
"""


ORG_OPEX_CATEGORIES = [
    (
        "هزینه‌های حقوق، دستمزد و کارکنان",
        "opex",
        "تجمیع راهکاران (کل 7110 غیرتولیدی به‌جز پورسانت 711056 و کل 7190) + کارآمد (کل 81 به‌جز 8137 و 8138)، تخصیص به نسبت تعداد",
    ),
    (
        "هزینه‌های فروش، توزیع، اداری و عمومی",
        "opex",
        "تجمیع راهکاران (کل 7130 غیرتولیدی) + کارآمد (کل 83 و کل 87 به‌جز 8704)، تخصیص به نسبت تعداد",
    ),
    (
        "سایر هزینه‌های عملیاتی",
        "opex",
        "راهکاران (کل 7120 غیرتولیدی به‌جز کارمزد بانکی 712022 و سایر کل‌های غیرتولیدی گروه 71)، تخصیص به نسبت تعداد",
    ),
    (
        "هزینه پورسانت",
        "opex",
        "تجمیع راهکاران (معین 711056 پورسانت دفتر) + کارآمد (معین 8138 پورسانت شعب)، تخصیص به نسبت تعداد",
    ),
    (
        "بهره‌وری",
        "opex",
        "همه شعب کارآمد (معین 8137 و 8704)، تخصیص به نسبت تعداد",
    ),
]
ORG_FINANCIAL_LABEL = "هزینه‌های مالی و کارمزدهای بانکی"
ORG_FINANCIAL_SOURCE = "تجمیع راهکاران (معین 712022 کارمزد بانکی) + کارآمد (کل 85 هزینه‌های مالی)، تخصیص به نسبت تعداد"


def _partition_org_expenses(
    rahkaran_rows: list[dict[str, Any]],
    karamad_rows: list[dict[str, Any]],
    conversion_sl_codes: set[str],
    cost_center_dls: set[str],
) -> dict[str, Any]:
    """تفکیک و تجمیع هزینه‌های راهکاران (گروه ۷۱ به‌جز ۷۱۶۰/۷۱۷۰/۷۱۸۰) و کارآمد (کل ۸۱/۸۳/۸۵/۸۷) بدون دوگانه‌شماری با بهای تمام‌شده استاندارد."""
    production_absorbed = 0.0
    financial_expenses = 0.0
    opex_by_category: dict[str, float] = defaultdict(float)
    audit_rows: list[list[Any]] = []

    for r in rahkaran_rows:
        amt = float(r.get("amount") or 0) / 1e6
        if not amt:
            continue
        gl = str(r.get("gl") or "").strip()
        sl = str(r.get("sl") or "").strip()
        sl_title = str(r.get("sl_title") or sl).strip()
        dl4 = str(r.get("dl4") or "").strip()
        dl4_title = str(r.get("dl4_title") or dl4 or "عمومی").strip()

        if sl == "712022":
            financial_expenses += amt
            bucket_label = ORG_FINANCIAL_LABEL
        elif sl in conversion_sl_codes and dl4 in cost_center_dls:
            production_absorbed += amt
            bucket_label = "تولید (در بهای تمام‌شده استاندارد)"
        elif sl == "711056":
            cat = "هزینه پورسانت"
            opex_by_category[cat] += amt
            bucket_label = cat
        elif gl in ("7110", "7190"):
            cat = "هزینه‌های حقوق، دستمزد و کارکنان"
            opex_by_category[cat] += amt
            bucket_label = cat
        elif gl == "7130":
            cat = "هزینه‌های فروش، توزیع، اداری و عمومی"
            opex_by_category[cat] += amt
            bucket_label = cat
        else:
            cat = "سایر هزینه‌های عملیاتی"
            opex_by_category[cat] += amt
            bucket_label = cat

        audit_rows.append(["راهکاران", gl, f"{sl} {sl_title}".strip(), f"{dl4} {dl4_title}".strip(), bucket_label, round(amt, 2)])

    for r in karamad_rows:
        amt = float(r.get("amount") or 0) / 1e6
        if not amt:
            continue
        gl = str(r.get("gl") or "").strip()
        sl = str(r.get("sl") or "").strip()
        sl_name = str(r.get("sl_name") or sl).strip()
        branch = str(r.get("branch") or "").strip()

        if gl == "85":
            financial_expenses += amt
            bucket_label = ORG_FINANCIAL_LABEL
        elif sl == "8138":
            cat = "هزینه پورسانت"
            opex_by_category[cat] += amt
            bucket_label = cat
        elif sl in ("8137", "8704"):
            cat = "بهره‌وری"
            opex_by_category[cat] += amt
            bucket_label = cat
        elif gl == "81":
            cat = "هزینه‌های حقوق، دستمزد و کارکنان"
            opex_by_category[cat] += amt
            bucket_label = cat
        elif gl in ("83", "87"):
            cat = "هزینه‌های فروش، توزیع، اداری و عمومی"
            opex_by_category[cat] += amt
            bucket_label = cat
        else:
            cat = "سایر هزینه‌های عملیاتی"
            opex_by_category[cat] += amt
            bucket_label = cat

        audit_rows.append(["کارآمد", gl, f"{sl} {sl_name}".strip(), branch, bucket_label, round(amt, 2)])

    audit_rows.sort(key=lambda x: -abs(float(x[5])))
    return {
        "production_absorbed": production_absorbed,
        "financial_expenses": financial_expenses,
        "opex_by_category": dict(opex_by_category),
        "grand_total_all_expenses": production_absorbed + sum(opex_by_category.values()) + financial_expenses,
        "audit_rows": audit_rows,
    }


def _sum_brand_row(results: list[dict[str, Any]], canon: str, brands: list[str]) -> dict[str, float]:
    out = {b: 0.0 for b in brands}
    for res in results:
        row = next((r for r in res["report"].rows if r.get("canon") == canon), None)
        if not row:
            continue
        for b in brands:
            out[b] += float(row["values"].get(b) or 0.0)
    return out


def _copy_channel_result(res: dict[str, Any]) -> dict[str, Any]:
    """کپی ایزوله از خروجی کانال تا finish() و _attach_period() کش مشترک را تغییر ندهند."""
    rep = Report(list(res["report"].brands))
    rep.rows = copy.deepcopy(res["report"].rows)
    return {
        "report": rep,
        "details": copy.deepcopy(res["details"]),
        "warnings": list(res.get("warnings") or []),
        "brand_parts": res.get("brand_parts") or {},
    }


def _build_channel(key: str, p: dict[str, Any], *, refresh: bool = False) -> dict[str, Any]:
    """ساخت یک کانال (hybrid/b2b/export) با کش مشترک بین گزارش کانال و کل سازمان."""
    cache_key = f"ch:{key}:{p['from']}:{p['to']}"
    res = _singleflight(
        _sub_cache,
        cache_key,
        CACHE_SECONDS,
        lambda: build_hybrid(p) if key == "hybrid" else build_ledger(key, p),
        refresh=refresh,
    )
    return _copy_channel_result(res)


def _conversion_sl_codes() -> set[str]:
    return _singleflight(
        _bom_cache,
        "__conv_sls",
        1800,
        lambda: {str(r["code"]).strip() for r in _rahkaran_rows(CONVERSION_SL_SQL, {})},
    )


def _cost_center_dls() -> set[str]:
    return _singleflight(
        _bom_cache,
        "__cc_dls",
        1800,
        lambda: {str(r["dl"]).strip() for r in _rahkaran_rows(COST_CENTER_DL_SQL, {})},
    )


def build_org(p: dict[str, Any]) -> dict[str, Any]:
    """صورت سود و زیان کل سازمان: جمع فروش همه کانال‌ها − بهای تمام‌شده استاندارد − همه هزینه‌های سازمان (بدون دوگانه‌شماری)."""
    a, b = p["from"], p["to"]

    def _karamad_purchases():
        try:
            return _karamad_rows(KARAMAD_PURCHASE_SUMMARY_SQL, {"a": a, "b": b})
        except Exception:  # noqa: BLE001
            return []

    with ThreadPoolExecutor(max_workers=6) as pool:
        f_hyb = pool.submit(_build_channel, "hybrid", p)
        f_b2b = pool.submit(_build_channel, "b2b", p)
        f_exp = pool.submit(_build_channel, "export", p)
        f_rexp = pool.submit(_rahkaran_rows, ORG_RAHKARAN_EXPENSE_SQL, {"a": a, "b": b})
        f_kexp = pool.submit(_karamad_rows, ORG_KARAMAD_EXPENSE_SQL, {"a": a, "b": b})
        f_rpur = pool.submit(_rahkaran_rows, RAHKARAN_PURCHASE_SUMMARY_SQL, {"a": a, "b": b})
        f_kpur = pool.submit(_karamad_purchases)
        f_csl = pool.submit(_conversion_sl_codes)
        f_cdl = pool.submit(_cost_center_dls)
        f_std = pool.submit(standard_cost, p)

        ch_specs = [
            ("hybrid", LIVE_TITLES["hybrid"], f_hyb.result()),
            ("b2b", LIVE_TITLES["b2b"], f_b2b.result()),
            ("export", LIVE_TITLES["export"], f_exp.result()),
        ]
        rahkaran_exp = f_rexp.result()
        karamad_exp = f_kexp.result()
        rahkaran_pur = f_rpur.result()
        karamad_pur = f_kpur.result()
        conv_sls = f_csl.result()
        cc_dls = f_cdl.result()
        std_cost = f_std.result()

    sub_results = [res for _, _, res in ch_specs]

    has_other = any("Other" in res["report"].brands for res in sub_results)
    brands = HYBRID_BRANDS + (["Other"] if has_other else [])

    qty = _sum_brand_row(sub_results, "qty", brands)
    gross = _sum_brand_row(sub_results, "gross", brands)
    ret = _sum_brand_row(sub_results, "return", brands)
    disc = _sum_brand_row(sub_results, "discount", brands)
    net = _sum_brand_row(sub_results, "net", brands)
    cogs_m2 = _sum_brand_row(sub_results, "cogs", brands)

    # جمع بهای تمام‌شده استاندارد (مواد مستقیم + دستمزد + سربار جذب‌شده) و گروه‌های کالایی
    std_dm = {br: 0.0 for br in brands}
    std_lab = {br: 0.0 for br in brands}
    std_oh = {br: 0.0 for br in brands}
    cogs_groups: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    brand_parts: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    products: dict[str, dict[str, float]] = defaultdict(lambda: {"qty": 0.0, "cogs": 0.0, "unit": 0.0})

    for res in sub_results:
        for r in res["report"].rows:
            if r.get("group") == "cogs_group":
                for br in brands:
                    cogs_groups[r["label"]][br] += float(r["values"].get(br) or 0.0)
        for br, parts in (res.get("brand_parts") or {}).items():
            if br not in brands:
                continue
            for part, vals in parts.items():
                q_p, c_p = float(vals[0] or 0.0), float(vals[1] or 0.0)
                brand_parts[br][part][0] += q_p
                brand_parts[br][part][1] += c_p
                products[part]["qty"] += q_p
                products[part]["cogs"] += c_p
                if q_p:
                    products[part]["unit"] = (c_p * 1e6) / (q_p * COGS_FACTOR)
                split = _std_split(std_cost, part, q_p)
                if split:
                    std_dm[br] += split[0] / 1e6
                    std_lab[br] += split[1] / 1e6
                    std_oh[br] += split[2] / 1e6

    cogs_std_total = {br: std_dm[br] + std_lab[br] + std_oh[br] for br in brands}
    part_exp = _partition_org_expenses(rahkaran_exp, karamad_exp, conv_sls, cc_dls)

    rep = Report(brands)
    rep.add("Net Sales(QqtY)", qty, canon="qty", source="جمع کل فروش خالص تعدادی همه کانال‌ها")
    rep.add("Gross Sales (Mrials)", gross, canon="gross", source="جمع فروش ناخالص هیبرید، زنجیره‌ای، اینترنتی، B2B و صادرات")
    rep.add("Return", ret, canon="return", source="جمع برگشت از فروش همه کانال‌ها")
    rep.add("Discounts", disc, canon="discount", ratio_base="gross", source="جمع تخفیفات همه کانال‌ها؛ درصد نسبت به فروش ناخالص")
    net_row = rep.add("Total Net Sales", net, kind="total", canon="net")

    tq = sum(qty.values())
    share = {br: (qty.get(br, 0.0) / tq if tq else 0.0) for br in brands}

    opex_lines: list[tuple[str, dict[str, float], str | None, str]] = []
    for label, group, src in ORG_OPEX_CATEGORIES:
        amt = part_exp["opex_by_category"].get(label, 0.0)
        if abs(amt) < 1e-6:
            continue
        opex_lines.append((label, _alloc(amt, share), group, src))

    after_op: list[tuple[str, dict[str, float], str]] = []
    if abs(part_exp["financial_expenses"]) >= 1e-6:
        after_op.append((ORG_FINANCIAL_LABEL, _alloc(part_exp["financial_expenses"], share), ORG_FINANCIAL_SOURCE))

    # در گزارش کل سازمان، بهای تمام‌شده اصلی = استاندارد (جذبی) برای جلوگیری از دوگانه‌شماری با هزینه‌های تولید
    rep.add("cost of goods sold", cogs_std_total, canon="cogs",
            source="بهای تمام‌شده استاندارد (مواد مستقیم + دستمزد و سربار جذب‌شده تولید)")
    rep.add("مواد مستقیم (روش ساخت × میانگین موزون خرید)", std_dm, group="cogs_std",
            source="میانگین موزون فاکتورهای خرید راهکاران + کارآمد (بازرگانی)")
    rep.add("دستمزد مستقیم تولید", std_lab, group="cogs_std",
            source="دستمزد مراکز تولیدی راهکاران (7110) جذب‌شده در تولید")
    rep.add("سربار تولید", std_oh, group="cogs_std",
            source="سربار مراکز تولیدی و خدماتی راهکاران جذب‌شده در تولید")
    rep.add("بهای تمام‌شده (روش دوم اکسل — مرجع)", cogs_m2, group="cogs_std",
            source="مرجع محاسبه روش دوم اکسل (ضریب ۱.۲)؛ در جمع سود کل سازمان اعمال نشده است")
    for g, vals in sorted(cogs_groups.items(), key=lambda kv: -sum(kv[1].values())):
        rep.add(g, vals, group="cogs_group", ratio_base="cogs", source="بهای تمام‌شده روش دوم به تفکیک گروه کالا")

    gp = rep.add("Gross Profit", _sub(net_row, cogs_std_total), kind="total", canon="gp")
    rep.rows.append({
        "label": "سهم تخصیص هزینه (بر اساس تعداد)", "code": None, "kind": "share", "canon": None, "group": "opex",
        "values": share, "periods": {"p0": {"value": 1.0 if tq else 0.0, "ratio": None}},
    })
    opex_acc = defaultdict(float)
    for label, vals, group, source in opex_lines:
        v = rep.add(label, vals, group=group or "opex", source=source)
        for br, x in v.items():
            opex_acc[br] += x
    rep.add("Total Expenses", dict(opex_acc), kind="total", canon="opex")
    op = rep.add("OPERATION PROFIT", _sub(gp, opex_acc), kind="total", canon="op")
    pre = op
    for label, vals, source in after_op:
        v = rep.add(label, vals, source=source)
        pre = _sub(pre, v)
    if after_op:
        pre = rep.add("سود قبل مالیات", pre, kind="total")
    tax = rep.add("TAX", {br: TAX_RATE * v for br, v in pre.items()}, canon="tax", source="۲۵٪ سود قبل مالیات")
    np_ = rep.add("NET PROFIT", _sub(pre, tax), kind="total", canon="np")
    rep.ratio("NET MARGIN", np_, net_row, canon="margin")

    # جدول خلاصه خریدها (راهکاران + کارآمد/بازرگانی)
    purchase_rows: list[list[Any]] = []
    for r in rahkaran_pur:
        purchase_rows.append(["راهکاران (PRC3.Invoice)", f"فاکتورهای خرید ({r['currency']})", int(r["cnt"] or 0), round(float(r["total_rial"] or 0) / 1e6, 2)])
    for r in karamad_pur:
        purchase_rows.append(["کارآمد (vwFactorK)", str(r["supplier"] or "نامشخص"), int(r["cnt"] or 0), round(float(r["total_rial"] or 0) / 1e6, 2)])
    purchase_rows.sort(key=lambda x: -float(x[3] or 0))

    ch_summary_rows = []
    split_canons = ("gross", "return", "discount", "net", "cogs", "gp", "opex", "op", "tax", "np")
    channel_split: dict[str, dict[str, float | None]] = {c: {} for c in split_canons}
    channel_titles: dict[str, str] = {}
    for ch_key, title, res in ch_specs:
        channel_titles[ch_key] = title
        by_c = {r.get("canon"): r["periods"]["p0"]["value"] for r in res["report"].rows if r.get("canon")}
        for c in split_canons:
            channel_split[c][ch_key] = by_c.get(c)
        ch_summary_rows.append([
            title,
            round(float(by_c.get("qty") or 0)),
            round(float(by_c.get("gross") or 0)),
            round(float(by_c.get("return") or 0)),
            round(float(by_c.get("discount") or 0)),
            round(float(by_c.get("net") or 0)),
            round(float(by_c.get("cogs") or 0)),
            round(float(by_c.get("opex") or 0)),
            round(float(by_c.get("np") or 0)),
        ])

    details = [
        _table_detail("org_expenses", "همه هزینه‌های سازمان (راهکاران + کارآمد)",
                      ["سیستم", "کل", "معین / شرح", "مرکز هزینه / شعبه", "دسته‌بندی در P&L", "مبلغ (م.ر)"],
                      part_exp["audit_rows"]),
        _table_detail("purchases", "فاکتورهای خرید دوره (راهکاران + کارآمد)",
                      ["سیستم", "طرف حساب / شرح", "تعداد فاکتور", "مبلغ کل (م.ر)"],
                      purchase_rows),
        _table_detail("channels_summary", "خلاصه کانال‌های فروش",
                      ["کانال", "تعداد خالص", "فروش ناخالص", "برگشت", "تخفیف", "فروش خالص", "بهای تمام‌شده", "هزینه کانال", "سود خالص"],
                      ch_summary_rows),
        _cogs_group_detail(products),
    ]
    warnings = list(dict.fromkeys(w for res in sub_results for w in (res.get("warnings") or [])))
    return {"report": rep, "details": details, "warnings": warnings, "brand_parts": brand_parts,
            "channel_split": channel_split, "channel_titles": channel_titles}


def _build(key: str, p: dict[str, Any]) -> dict[str, Any]:
    t0 = time.time()
    comp_periods = _comparison_periods(p)

    def _build_one(target_p: dict[str, Any]) -> dict[str, Any]:
        return build_org(target_p) if key == "all" else _build_channel(key, target_p)

    with ThreadPoolExecutor(max_workers=min(4, 1 + len(comp_periods))) as pool:
        f_main = pool.submit(_build_one, p)
        f_sc = pool.submit(standard_cost, p)
        f_comps = [(cp, pool.submit(_build_one, cp)) for _, cp in comp_periods]

        res = f_main.result()
        sc = f_sc.result()["summary"]
        comp_results = []
        for cp, fut in f_comps:
            try:
                comp_results.append((cp, fut.result()))
            except Exception:  # noqa: BLE001 — نبودِ یک دوره مقایسه نباید گزارش اصلی را خراب کند
                continue

    rows = res["report"].finish()
    res["details"].append(_table_detail("standard_cost", "بهای تمام شده استاندارد — مبنای محاسبه", ["شرح", "مبلغ (م.ر) / مقدار"], [
        ["دستمزد مستقیم تولید (دستمزد مراکز تولیدی طبق راهکاران)", round(sc["labour"] / 1e6)],
        ["سربار تولید (طبق راهکاران، با مراکز خدماتی و دفاتر)", round(sc["overhead"] / 1e6)],
        ["مواد مستقیمِ تولید دوره (رسید دریافت از تولید × بهای مواد)", round(sc["dm_production"] / 1e6)],
        ["نرخ جذب دستمزد (٪ از مواد مستقیم)", round(100 * sc["labour"] / sc["dm_production"], 1) if sc["dm_production"] else 0],
        ["نرخ جذب سربار (٪ از مواد مستقیم)", round(100 * sc["overhead"] / sc["dm_production"], 1) if sc["dm_production"] else 0],
        ["تعداد تولید دوره (عدد)", round(sc["units_produced"])],
    ]))
    periods_meta = [{"key": "p0", "label": p["label"], "has_ratio": True}]
    # ریز کالا و مشتری هر دوره برای پنجره جزئیات ستون‌های دوره
    period_parts = {"p0": _period_parts_payload(res.get("brand_parts") or {}, res["report"].brands)}
    period_customers = {"p0": _customers_rows(res["details"])}
    for i, (cp, ores) in enumerate(comp_results, start=1):
        other = ores["report"].finish()
        _attach_period(rows, f"p{i}", other)
        period_parts[f"p{i}"] = _period_parts_payload(ores.get("brand_parts") or {}, ores["report"].brands)
        period_customers[f"p{i}"] = _customers_rows(ores["details"])
        # هم‌طول با دوره جاری (فصل با فصل، کل سال با کل سال هم‌تعداد فصل)؟ کارت «رشد» فقط با دوره هم‌طول مقایسه می‌کند
        same = len(cp.get("quarters") or []) == len(p.get("quarters") or []) and ("Q" in cp["key"]) == ("Q" in p["key"])
        periods_meta.append({"key": f"p{i}", "label": cp["label"], "has_ratio": True, "comparable": same})
    # اکسل‌ها گزارش آخرین فصل کامل‌شده‌اند؛ برای دوره‌های دیگر ستون مقایسه گمراه‌کننده است
    cy, cq = last_closed_quarter()
    excel = _excel_compare(key, rows) if key != "all" and p["key"] == f"{cy}-Q{cq}" else None
    if excel:
        periods_meta.append({"key": "excel", "label": excel["label"], "has_ratio": False})
    report = {"brands": res["report"].brands, "periods": periods_meta, "rows": rows,
              "settings": {"method": "Absorption" if key == "all" else "Method2", "return_mode": "WithReturn", "cost_multiplier": COGS_FACTOR}, "unit": "میلیون ریال"}
    out = {"key": key, "title": LIVE_TITLES.get(key) or pnl_service.SOURCES[key]["title"], "status": "ready", "live": True,
           "period": p, "modified": datetime.now().isoformat(timespec="seconds"), "built_seconds": round(time.time() - t0, 1),
           "warnings": res["warnings"], "excel": excel, "report": report, "details": res["details"],
           "brand_parts": _brand_parts_payload(res.get("brand_parts") or {}),
           "period_parts": period_parts, "period_customers": {k: v for k, v in period_customers.items() if v}}
    if res.get("channel_split"):
        out["channel_split"] = res["channel_split"]
    if res.get("channel_titles"):
        out["channel_titles"] = res["channel_titles"]
    return out


def _period_parts_payload(bp: dict[str, dict[str, list[float]]], brands: list[str]) -> list[list[Any]]:
    """ریز کالاهای یک دوره (جمع همه برندها): [کد، نام، گروه کالا، تعداد خالص، بهای تمام شده (م.ر)، برندها]."""
    names = _part_names()
    tot: dict[str, list[Any]] = {}
    for br, parts in bp.items():
        if br not in brands:  # همان برندهای ستون‌های گزارش، تا جمع کالاها با ردیف بهای تمام شده یکی باشد
            continue
        for part, v in parts.items():
            if not (v[0] or v[1]):
                continue
            t = tot.setdefault(part, [0.0, 0.0, set()])
            t[0] += v[0]; t[1] += v[1]; t[2].add(br)
    return sorted(([part, names.get(part, ""), _group_of(part), round(t[0]), round(t[1], 2), "، ".join(sorted(t[2]))]
                   for part, t in tot.items()), key=lambda x: -x[4])


def _customers_rows(details: list[dict[str, Any]]) -> list[list[Any]] | None:
    """جدول مشتریان (B2B/صادرات): [کد، مشتری، برند، فروش ناخالص، برگشت، تخفیف، فروش خالص]."""
    d = next((x for x in details if x.get("key") == "customers"), None)
    return d["table"]["rows"] if d and d.get("table") else None


def _brand_parts_payload(bp: dict[str, dict[str, list[float]]]) -> dict[str, list[list[Any]]]:
    """ریز کالاهای هر برند برای پنجره جزئیات سلول‌های جدول: [کد، نام، گروه کالا، تعداد خالص، بهای تمام شده (م.ر)]."""
    names = _part_names()
    return {br: sorted(([part, names.get(part, ""), _group_of(part), round(v[0]), round(v[1], 2)]
                        for part, v in parts.items() if v[0] or v[1]), key=lambda x: -x[4])
            for br, parts in bp.items()}


def _disk_cache_path(key: str, period_key: str) -> Path:
    safe_key = re.sub(r"[^a-zA-Z0-9_-]", "_", key)
    safe_period = re.sub(r"[^a-zA-Z0-9_-]", "_", period_key)
    return pnl_service.CACHE_DIR / f"live_v{LIVE_CACHE_VERSION}_{safe_key}_{safe_period}.json"


def _read_disk_cache(key: str, period_key: str) -> tuple[float, dict[str, Any]] | None:
    path = _disk_cache_path(key, period_key)
    if not path.exists():
        return None
    try:
        mtime = path.stat().st_mtime
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("status") == "ready":
            return mtime, data
    except (OSError, ValueError):
        return None
    return None


def _write_disk_cache(key: str, period_key: str, payload: dict[str, Any]) -> None:
    path = _disk_cache_path(key, period_key)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _run(job_key: str, key: str, p: dict[str, Any]):
    job = _jobs[job_key]
    try:
        data = _build(key, p)
        _results[job_key] = (time.time(), data)
        _write_disk_cache(key, p["key"], data)
        job.update(state="done", message="")
    except Exception as exc:  # noqa: BLE001
        job.update(state="error", message=f"{type(exc).__name__}: {str(exc)[:300]}")


def _strip_drilldown(payload: dict[str, Any]) -> dict[str, Any]:
    """نسخه سبک پاسخ P&L بدون داده‌های سنگین پنجره جزئیات (brand_parts / period_parts / period_customers)."""
    out = {k: v for k, v in payload.items() if k not in ("brand_parts", "period_parts", "period_customers")}
    out["has_drilldown"] = True
    return out


def load(key: str, period: str | None = None, refresh: bool = False, lite: bool = False) -> dict[str, Any]:
    """P&L لایو یک کانال یا کل سازمان (all)؛ کش حافظه + دیسک (SWR) با ساخت پس‌زمینه."""
    global _last_refresh_clear_at
    if key != "all" and key not in pnl_service.SOURCES:
        raise KeyError(key)
    p = _period(period)
    job_key = f"{key}:{p['key']}"
    if refresh:
        with _lock:
            if time.time() - _last_refresh_clear_at > 5.0:
                _sub_cache.clear()
                _bom_cache.clear()
                _last_refresh_clear_at = time.time()
    hit = _results.get(job_key)
    if hit is None and not refresh:
        disk_hit = _read_disk_cache(key, p["key"])
        if disk_hit is not None:
            _results[job_key] = disk_hit
            hit = disk_hit
    if hit and not refresh and time.time() - hit[0] < CACHE_SECONDS:
        return _strip_drilldown(hit[1]) if lite else hit[1]
    with _lock:
        job = _jobs.get(job_key)
        if not job or job.get("state") != "running":
            job = _jobs[job_key] = {"state": "running", "message": "خواندن از SQL", "started": time.time()}
            threading.Thread(target=_run, args=(job_key, key, p), daemon=True).start()
    if job.get("state") == "error" and not hit:
        return {"key": key, "status": "error", "message": job["message"], "live": True, "period": p}
    if hit:   # نسخه قبلی تا ساخت نسخه تازه
        res = {**hit[1], "status": "ready", "refreshing": True}
        return _strip_drilldown(res) if lite else res
    return {"key": key, "status": "building", "live": True, "period": p, "message": job.get("message"),
            "elapsed": round(time.time() - job.get("started", time.time()))}


def load_drilldown(key: str, period: str | None = None) -> dict[str, Any]:
    """فقط داده‌های پنجره جزئیات (ریز کالا و مشتری) از کش یا ساخت کامل."""
    data = load(key, period, refresh=False, lite=False)
    return {
        "key": key,
        "status": data.get("status"),
        "period": data.get("period"),
        "brand_parts": data.get("brand_parts"),
        "period_parts": data.get("period_parts"),
        "period_customers": data.get("period_customers"),
    }
