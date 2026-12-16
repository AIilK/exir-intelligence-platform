"""Net invoiced units (sales minus returns) by SKU across the three sales channels."""
import csv
import datetime as dt
from collections import defaultdict
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from jalali import to_jalali


TITLE = "فروش تجمیعی به تفکیک SKU"
ROSTERS = Path(__file__).resolve().parents[1] / "sales" / "data" / "rahkaran"
INTERNAL_MARKERS = ("هیبرید", "زنجیره", "اینترنت", "انبار پخش", "انتقال داخلی")
NON_SALES_MARKERS = ("اهدایی", "نمونه", "کارکنان", "مرجوعی", "مواد اولیه")
# Prefixes used by the Rahkaran dashboard to recognize new accounts per brand.
REP_PREFIXES = ("79", "81", "82", "83", "84", "85", "86", "874", "875", "88", "89", "92")
EXPORT_MARKERS = ("صادرات", "عراق", "بغداد", "اربیل", "سلیمانیه", "افغانستان", "هرات", "کابل",
                  "ارمنستان", "ایروان", "روسیه", "باکو", "جمهوری آذربایجان", "عمان", "امارات",
                  "دبی", "تاجیکستان", "تاجکستان", "ترکمنستان", "ازبکستان", "اربکستان",
                  "قزاقستان", "گرجستان", "ترکیه", "سنگال", "قطر", "کویت")

HYBRID_SQL = """
SELECT sale.period, v.GoodsCode, MAX(v.GoodsName), SUM(v.TotalT)
FROM dbo.vwFactorFBLinesFull v
CROSS APPLY (VALUES (CASE WHEN v.DateE >= ? THEN 0 WHEN v.DateE >= ? THEN 1 ELSE 2 END)) sale(period)
WHERE v.DateE >= ? AND v.DateE < ? AND v.FactorType IN (N'فروش', N'برگشت از فروش')
  AND REPLACE(v.BranchName, N'ي', N'ی') LIKE N'%هیبرید%'
GROUP BY sale.period, v.GoodsCode"""

RAHKARAN_SQL = """
SELECT sale.period, c.Number, p.FullName, pr.Number, MAX(pr.Name), SUM(lines.qty)
FROM (
  SELECT i.Date, i.CustomerRef, ii.ProductRef, ii.MajorUnitQuantity AS qty
  FROM SLS3.InvoiceItem ii
  JOIN SLS3.Invoice i ON i.InvoiceID = ii.InvoiceRef
  WHERE i.Status IN (2, 11)
  UNION ALL
  SELECT r.Date, r.CustomerRef, ri.ProductRef, -ri.MajorUnitQuantity AS qty
  FROM SLS3.ReturnInvoiceItem ri
  JOIN SLS3.ReturnInvoice r ON r.ReturnInvoiceID = ri.ReturnInvoiceRef
  WHERE r.Status IN (2, 11)
) lines
JOIN SLS3.Customer c ON c.CustomerID = lines.CustomerRef
JOIN GNR3.Party p ON p.PartyID = c.PartyRef
JOIN SLS3.Product pr ON pr.ProductID = lines.ProductRef
CROSS APPLY (VALUES (CASE WHEN lines.Date >= ? THEN 0 WHEN lines.Date >= ? THEN 1 ELSE 2 END)) sale(period)
WHERE lines.Date >= ? AND lines.Date < ?
GROUP BY sale.period, c.Number, p.FullName, pr.Number"""

_TRANSLATION = str.maketrans("يك۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "یک01234567890123456789")


def _text(value):
    return str(value if value is not None else "").translate(_TRANSLATION).replace("\u200c", " ").strip()


def _roster(filename):
    with (ROSTERS / filename).open(encoding="utf-8-sig", newline="") as stream:
        return {_text(row["code"]) for row in csv.DictReader(stream) if _text(row["code"])}


def channel(code, name, b2b_codes, export_codes):
    code, name = _text(code), _text(name)
    if any(marker in name for marker in INTERNAL_MARKERS + NON_SALES_MARKERS):
        return None
    if code in export_codes:
        return "export"
    if code in b2b_codes:
        return "b2b"
    if len(code) == 6 and code.isascii() and code.isdecimal() and code.startswith(REP_PREFIXES):
        return "export" if any(marker in name for marker in EXPORT_MARKERS) else "b2b"
    return None


def summarize(hybrid, rahkaran, b2b_codes, export_codes):
    by_sku = {}

    def add(item, code, title, qty):
        sku = _text(code)
        if not sku:
            return
        row = by_sku.setdefault(sku, {"title": "", "hybrid": Decimal(0), "b2b": Decimal(0), "export": Decimal(0)})
        row["title"] = row["title"] or (title or "").strip()
        if qty is not None:
            row[item] += Decimal(str(qty))

    for code, title, qty in hybrid:
        add("hybrid", code, title, qty)
    for customer, name, code, title, qty in rahkaran:
        item = channel(customer, name, b2b_codes, export_codes)
        if item:
            add(item, code, title, qty)

    return [[sku, row["title"], row["hybrid"], row["b2b"], row["export"], row["hybrid"] + row["b2b"] + row["export"]]
            for sku, row in sorted(by_sku.items())]


def _year_start(year):
    march_days = (dt.date(year + 621, 3, day) for day in range(19, 23))
    return next(day for day in march_days if to_jalali(day) == (year, 1, 1))


def _fetch_by_period(connect, prefix, sql, bounds):
    rows = defaultdict(list)
    with closing(connect(prefix)) as conn:
        for period, *row in conn.cursor().execute(sql, *bounds):
            rows[period].append(row)
    return rows


def fetch(connect):
    b2b_codes, export_codes = _roster("b2b_customers.csv"), _roster("export_customers.csv")
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=3, minutes=30))).date()
    year = to_jalali(today)[0]
    bounds = (_year_start(year), _year_start(year - 1), _year_start(year - 2), today + dt.timedelta(days=1))
    hybrid = _fetch_by_period(connect, "KARAMAD_SQLSERVER_", HYBRID_SQL, bounds)
    rahkaran = _fetch_by_period(connect, "SQLSERVER_", RAHKARAN_SQL, bounds)

    years = range(year, year - 3, -1)
    sales_labels = ("هیبرید", "B2B", "صادرات", "جمع فروش خالص")
    columns = ["کد کالا (SKU)", "عنوان کالا"] + [
        f"{label} {sales_year} (تعداد)" for sales_year in years for label in sales_labels
    ]
    by_sku = {}
    for period, _ in enumerate(years):
        start = 2 + period * len(sales_labels)
        sales = summarize(hybrid[period], rahkaran[period], b2b_codes, export_codes)
        for sku, title, *quantities in sales:
            row = by_sku.setdefault(sku, [sku, ""] + [Decimal(0)] * (len(columns) - 2))
            row[1] = row[1] or title
            row[start:start + len(sales_labels)] = quantities

    return columns, [by_sku[sku] for sku in sorted(by_sku)]
