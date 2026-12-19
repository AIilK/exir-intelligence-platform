"""سرویس تجمیع قیمت کانال‌ها و لیست قیمت‌ها از راهکاران و کارآمد (فقط‌خواندنی).

منابع:
- راهکاران (SLS3.PriceList, SLS3.PriceListItem, SLS3.PriceListResultRow, SLS3.Product,
  GNR3.EntityGroup, GNR3.Currency, GNR3.Unit)
- کارآمد (dbo.tblPriceType, dbo.tblGoodsPrice WHERE Price > 0, dbo.tblGoodsConsumerPrice,
  dbo.tblGoods, dbo.tblGoodsBrand, dbo.tblGoodsCategory, dbo.tblBranch)
"""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime
from io import BytesIO
import json
import re
import threading
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import text

from app.core.config import BACKEND_DIR
from app.utils.jalali import format_jalali_date, format_jalali_datetime
from app.utils.swr_cache import swr_get

CACHE_SECONDS = 600
MIN_PRICE_DATE = "2023-03-21"  # ۱۴۰۲/۰۱/۰۱
MIN_PRICE_DATE_JALALI = "1402/01/01"
SOLD_FROM_DATE = "2026-03-21"  # ۱۴۰۵/۰۱/۰۱
SOLD_FROM_DATE_JALALI = "1405/01/01"
KARAMAD_CASH_DISCOUNT_PCT = 22.0


def _karamad_cash_rial(val: float | None) -> float | None:
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if num <= 0:
        return None
    return round(num * (1.0 - KARAMAD_CASH_DISCOUNT_PCT / 100.0), 2)

_cache: dict[str, tuple[float, Any]] = {}
_lock = threading.Lock()

_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

CHANNEL_META: list[dict[str, str]] = [
    {"key": "b2b", "label": "B2B (راهکاران)", "erp": "راهکاران", "tone": "sales"},
    {"key": "hybrid_rahkaran", "label": "هیبرید (راهکاران)", "erp": "راهکاران", "tone": "fin"},
    {"key": "hybrid_karamad", "label": "کارآمد", "erp": "کارآمد", "tone": "fin"},
    {"key": "chain", "label": "فروشگاه‌های زنجیره‌ای", "erp": "هر دو سیستم", "tone": "warn"},
    {"key": "internet", "label": "فروش اینترنتی", "erp": "هر دو سیستم", "tone": "sales"},
    {"key": "export", "label": "صادرات (دلاری)", "erp": "راهکاران", "tone": "good"},
]

CHANNEL_LABELS: dict[str, str] = {
    "b2b": "B2B",
    "hybrid": "هیبرید",
    "hybrid_rahkaran": "هیبرید (راهکاران)",
    "hybrid_karamad": "کارآمد",
    "chain": "فروشگاه‌های زنجیره‌ای",
    "internet": "فروش اینترنتی",
    "export": "صادرات (دلاری)",
}


def _clean_text(value: Any) -> str:
    s = str(value or "").replace("ي", "ی").replace("ك", "ک").replace("\xa0", " ").replace("\u200c", " ")
    return re.sub(r"\s+", " ", s).strip()


def _norm_search(value: Any) -> str:
    return _clean_text(value).translate(_PERSIAN_DIGITS).translate(_ARABIC_DIGITS).lower()


def _clean_code(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    s = str(value).translate(_PERSIAN_DIGITS).translate(_ARABIC_DIGITS).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    val = float(value)
    return val if val > 0 else None


def _load_sales_product_map() -> dict[str, Any]:
    """خواندن نگاشت گروه کالا و برند از ماژول فروش (sales/category_map.json و sales/data/rahkaran/products.csv)."""
    sales_dir = BACKEND_DIR.parent / "sales"
    cmap_path = sales_dir / "category_map.json"
    rk_csv_path = sales_dir / "data" / "rahkaran" / "products.csv"

    products: dict[str, tuple[str | None, str | None]] = {}
    groups: dict[str, str] = {}
    brands: dict[str, str] = {}
    fallback = "سایر"

    if cmap_path.is_file():
        try:
            raw = json.loads(cmap_path.read_text(encoding="utf-8"))
            fallback = _clean_text(raw.get("fallback")) or "سایر"
            for k, v in (raw.get("products") or {}).items():
                code = _clean_code(k)
                if code and isinstance(v, (list, tuple)) and len(v) >= 2:
                    cat_v = _clean_text(v[0]) if v[0] else None
                    brand_v = _clean_text(v[1]) if v[1] else None
                    products[code] = (cat_v or None, brand_v or None)
            for k, v in (raw.get("groups") or {}).items():
                ck = _clean_text(k)
                cv = _clean_text(v)
                if ck and cv:
                    groups[ck] = cv
            for k, v in (raw.get("brands") or {}).items():
                ck = _clean_text(k)
                cv = _clean_text(v)
                if ck and cv:
                    brands[ck] = cv
        except Exception:  # noqa: BLE001
            pass

    rk_csv: dict[str, tuple[str | None, str | None]] = {}
    if rk_csv_path.is_file():
        try:
            with rk_csv_path.open("r", encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    code = _clean_code(row.get("code"))
                    if not code:
                        continue
                    cat1 = _clean_text(row.get("cat1")) or None
                    br = _clean_text(row.get("brand")) or None
                    rk_csv[code] = (cat1, br)
        except Exception:  # noqa: BLE001
            pass

    return {
        "products": products,
        "groups": groups,
        "brands": brands,
        "fallback": fallback,
        "rk_csv": rk_csv,
    }


_BRAND_EN_TO_FA: dict[str, str] = {
    "adonis": "آدونیس",
    "arkia": "آرکیا",
    "base": "بیس",
    "ibrahim companey": "ابراهیم کمپانی",
    "ibrahim company": "ابراهیم کمپانی",
    "jevo": "جوو",
    "kalyon": "کالیون",
    "laser": "لیزر",
    "lorient": "لورینت",
    "mg": "ام جی",
    "mulhens": "مولهنس",
    "oradent": "اورادنت",
    "padina": "پادینا",
    "rozetti": "رزتی",
    "tacori": "تاکوری",
    "unbranded": "بدون برند",
    "upsky": "آپ اسکای",
    "up sky": "آپ اسکای",
    "vina": "وینا",
}


def _normalize_brand_fa(brand: str | None) -> str:
    cleaned = _clean_text(brand)
    if not cleaned or cleaned == "نامشخص":
        return "نامشخص"
    return _BRAND_EN_TO_FA.get(cleaned.lower(), cleaned)


def _resolve_taxonomy(code: str, raw_brand: str, raw_category: str, smap: dict[str, Any]) -> tuple[str, str]:
    """تعیین (برند، گروه کالا) بر اساس نگاشت دقیق بخش فروش و یکسان‌سازی نام برند به فارسی."""
    mapped = smap["products"].get(code)
    rk_entry = smap["rk_csv"].get(code)

    cat = mapped[0] if mapped else None
    if not cat and raw_category and raw_category != "نامشخص":
        cat = smap["groups"].get(_clean_text(raw_category))
    if not cat and rk_entry:
        cat = rk_entry[0]
    if not cat:
        cat = smap["fallback"]

    brand = mapped[1] if mapped else None
    if not brand and raw_brand and raw_brand != "نامشخص":
        cleaned_b = _clean_text(raw_brand)
        brand = smap["brands"].get(cleaned_b) or cleaned_b
    if not brand and rk_entry:
        brand = rk_entry[1]
    brand = _normalize_brand_fa(brand)

    return brand, cat


def classify_rahkaran_list(title: str, groups: str, currency_ref: int | None) -> str:
    haystack = _clean_text(f"{title} {groups}")
    if currency_ref is not None and int(currency_ref) != 1:
        return "export"
    if re.search(r"صادرات|دلار|ارمنستان|افغانستان|عراق|تاجیکستان|خارجی", haystack):
        return "export"
    if re.search(r"اینترنت|خانومی|اسنپ|آنلاین|دیجی", haystack):
        return "internet"
    if re.search(r"هیبرید|انبار پخش|پخش", haystack):
        return "hybrid"
    if re.search(r"زنجیره|هایپر|شهروند|سپه|افق|رفاه|مادر دزفول", haystack):
        return "chain"
    return "b2b"


def classify_karamad_type(name: str) -> str:
    text_val = _clean_text(name)
    if re.search(r"اینترنت|خانومی|اسنپ|سایت|آنلاین", text_val):
        return "internet"
    if re.search(r"زنجیره|هایپر|شهروند|سپه|مادر دزفول|بهشتی|اسپار|پلاس وان", text_val):
        return "chain"
    if re.search(r"هیبرید|تهران شرق", text_val):
        return "hybrid"
    return "retail"


def _fetch_rahkaran_data() -> dict[str, Any]:
    from app.database.sqlserver import get_sqlserver_engine

    engine = get_sqlserver_engine()
    lists: list[dict[str, Any]] = []
    items_by_list: dict[int, list[dict[str, Any]]] = defaultdict(list)
    products_by_code: dict[str, dict[str, Any]] = {}

    with engine.connect() as conn:
        list_rows = conn.execute(
            text(
                """
                SELECT
                    pl.PriceListID,
                    pl.Number,
                    pl.Title,
                    pl.StartDate,
                    pl.EndDate,
                    pl.PriceListType,
                    pl.SalesDocumentType,
                    pl.CurrencyRef,
                    pl.State,
                    cur.Title AS CurrencyTitle,
                    CASE WHEN pl.State = 2 AND pl.StartDate <= GETDATE() AND (pl.EndDate IS NULL OR pl.EndDate >= GETDATE()) THEN 1 ELSE 0 END AS IsActive,
                    (SELECT COUNT(*) FROM SLS3.PriceListItem pli WHERE pli.PriceListRef = pl.PriceListID AND (pli.Fee >= 10 OR (COALESCE(pli.CurrencyRef, pl.CurrencyRef) <> 1 AND pli.Fee > 0))) AS ItemCount,
                    STRING_AGG(CAST(eg.Name AS nvarchar(max)), N' | ') AS CustomerGroups
                FROM SLS3.PriceList pl
                LEFT JOIN GNR3.Currency cur ON cur.CurrencyID = pl.CurrencyRef
                LEFT JOIN SLS3.PriceListResultRow rr ON rr.PriceListRef = pl.PriceListID
                LEFT JOIN GNR3.EntityGroup eg ON eg.EntityGroupID = rr.GroupCustomerRef
                WHERE pl.StartDate >= :min_date
                GROUP BY
                    pl.PriceListID, pl.Number, pl.Title, pl.StartDate, pl.EndDate,
                    pl.PriceListType, pl.SalesDocumentType, pl.CurrencyRef, pl.State,
                    pl.LastModificationDate, cur.Title
                ORDER BY pl.StartDate DESC, pl.LastModificationDate DESC, pl.PriceListID DESC
                """
            ),
            {"min_date": MIN_PRICE_DATE},
        ).fetchall()

        for row in list_rows:
            title = _clean_text(row.Title)
            groups = _clean_text(row.CustomerGroups)
            currency_ref = int(row.CurrencyRef) if row.CurrencyRef is not None else 1
            channel = classify_rahkaran_list(title, groups, currency_ref)
            is_official_b2b = (currency_ref == 1) and (
                (("کارکنان شرکت" in groups) and ("اهدایی" not in title))
                or ("آدونیس" in title and channel == "b2b")
            )
            lists.append(
                {
                    "price_list_id": int(row.PriceListID),
                    "number": _clean_code(row.Number),
                    "title": title,
                    "channel": channel,
                    "channel_label": CHANNEL_LABELS.get(channel, channel),
                    "is_official_b2b": is_official_b2b,
                    "currency": _clean_text(row.CurrencyTitle) or "ریال",
                    "currency_ref": currency_ref,
                    "start_date": format_jalali_date(row.StartDate) or "",
                    "start_date_iso": row.StartDate.isoformat() if row.StartDate else "",
                    "end_date": format_jalali_date(row.EndDate) or "",
                    "state": int(row.State) if row.State is not None else 0,
                    "is_active": bool(row.IsActive),
                    "item_count": int(row.ItemCount or 0),
                    "customer_groups": groups,
                }
            )

        item_rows = conn.execute(
            text(
                """
                SELECT
                    pli.PriceListRef,
                    pli.RowNumber,
                    pli.Fee,
                    pli.ReductionTolerance,
                    pli.AdditionTolerance,
                    pli.CurrencyRef,
                    cur.Title AS CurrencyTitle,
                    p.ProductID,
                    p.Number AS ProductCode,
                    p.Name AS ProductName,
                    u.Name AS UnitName
                FROM SLS3.PriceListItem pli
                JOIN SLS3.PriceList pl ON pl.PriceListID = pli.PriceListRef
                JOIN SLS3.Product p ON p.ProductID = pli.ProductRef
                LEFT JOIN GNR3.Currency cur ON cur.CurrencyID = COALESCE(pli.CurrencyRef, pl.CurrencyRef)
                LEFT JOIN GNR3.Unit u ON u.UnitID = pli.ProductUnitRef
                WHERE pl.State = 2 AND pl.StartDate <= GETDATE() AND (pl.EndDate IS NULL OR pl.EndDate >= GETDATE())
                  AND pl.StartDate >= :min_date
                  AND pli.Fee IS NOT NULL AND (pli.Fee >= 10 OR (COALESCE(pli.CurrencyRef, pl.CurrencyRef) <> 1 AND pli.Fee > 0))
                ORDER BY pl.StartDate DESC, pl.LastModificationDate DESC, pli.PriceListRef DESC, pli.RowNumber ASC
                """
            ),
            {"min_date": MIN_PRICE_DATE},
        ).fetchall()

        for row in item_rows:
            code = _clean_code(row.ProductCode)
            if not code:
                continue
            name = _clean_text(row.ProductName)
            list_id = int(row.PriceListRef)
            fee = float(row.Fee)
            currency_ref = int(row.CurrencyRef) if row.CurrencyRef is not None else 1
            currency = _clean_text(row.CurrencyTitle) or "ریال"
            entry = {
                "code": code,
                "name": name,
                "product_id": int(row.ProductID),
                "unit": _clean_text(row.UnitName) or "عدد",
                "fee": fee,
                "currency_ref": currency_ref,
                "currency": currency,
                "reduction_tolerance": float(row.ReductionTolerance) if row.ReductionTolerance is not None else None,
                "addition_tolerance": float(row.AdditionTolerance) if row.AdditionTolerance is not None else None,
            }
            items_by_list[list_id].append(entry)
            if code not in products_by_code:
                products_by_code[code] = {"code": code, "name": name}

    return {
        "lists": lists,
        "lists_by_id": {x["price_list_id"]: x for x in lists},
        "items_by_list": dict(items_by_list),
        "products_by_code": products_by_code,
    }


def _fetch_karamad_data() -> dict[str, Any]:
    from app.database.karamad_sqlserver import get_karamad_sqlserver_engine

    engine = get_karamad_sqlserver_engine()
    types: list[dict[str, Any]] = []
    goods_by_code: dict[str, dict[str, Any]] = {}
    # (price_type_id, branch_id) -> {code: price}
    prices_by_type_branch: dict[tuple[int, int], dict[str, float]] = defaultdict(dict)
    # (price_type_id, branch_id) -> {code: jalali_date}
    dates_by_type_branch: dict[tuple[int, int], dict[str, str]] = defaultdict(dict)
    # code -> list of entries
    entries_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    # code -> {branch_id: price}
    consumer_by_code_branch: dict[str, dict[int, float]] = defaultdict(dict)
    branches_map: dict[int, str] = {}

    with engine.connect() as conn:
        for row in conn.execute(text("SELECT ID, Name FROM dbo.tblBranch ORDER BY ID")).fetchall():
            branches_map[int(row.ID)] = _clean_text(row.Name)

        pt_rows = conn.execute(
            text("SELECT ID, Code, Name, Status FROM dbo.tblPriceType ORDER BY ID")
        ).fetchall()

        goods_rows = conn.execute(
            text(
                """
                SELECT
                    g.ID,
                    g.Code,
                    g.Name,
                    b.Name AS BrandName,
                    cat.Name AS CategoryName
                FROM dbo.tblGoods g
                LEFT JOIN dbo.tblGoodsBrand b ON b.ID = g.BrandRef
                LEFT JOIN dbo.tblGoodsCategory cat ON cat.ID = g.CategoryRef
                WHERE g.Status = 1
                """
            )
        ).fetchall()

        goods_id_to_code: dict[int, str] = {}
        for row in goods_rows:
            code = _clean_code(row.Code)
            if not code:
                continue
            gid = int(row.ID)
            goods_id_to_code[gid] = code
            goods_by_code[code] = {
                "goods_id": gid,
                "code": code,
                "name": _clean_text(row.Name),
                "brand": _clean_text(row.BrandName) or "نامشخص",
                "category": _clean_text(row.CategoryName) or "نامشخص",
            }

        cp_rows = conn.execute(
            text(
                """
                SELECT cp.BranchRef, cp.GoodsRef, cp.Price
                FROM dbo.tblGoodsConsumerPrice cp
                WHERE cp.Price > 0
                """
            )
        ).fetchall()
        for row in cp_rows:
            code = goods_id_to_code.get(int(row.GoodsRef))
            if not code:
                continue
            consumer_by_code_branch[code][int(row.BranchRef)] = float(row.Price)

        gp_rows = conn.execute(
            text(
                """
                SELECT
                    gp.GoodsRef,
                    gp.PriceTypeRef,
                    gp.BranchRef,
                    gp.Price,
                    COALESCE(h.LastChange, g.EditDate, g.CreateDate) AS EffectiveDate
                FROM dbo.tblGoodsPrice gp
                JOIN dbo.tblGoods g ON g.ID = gp.GoodsRef AND g.Status = 1
                LEFT JOIN (
                    SELECT GoodsRef, PriceTypeRef, BranchRef, MAX(ChangeDate) AS LastChange
                    FROM dbo.tblGoodsPriceHistory
                    WHERE Price >= 10 AND ChangeDate >= :min_date
                      AND (
                        (BranchRef = 1 AND PriceTypeRef = 1)
                        OR (BranchRef = 3 AND PriceTypeRef NOT IN (1, 44))
                        OR (BranchRef = 19 AND PriceTypeRef = 44)
                      )
                    GROUP BY GoodsRef, PriceTypeRef, BranchRef
                ) h ON h.GoodsRef = gp.GoodsRef AND h.PriceTypeRef = gp.PriceTypeRef AND h.BranchRef = gp.BranchRef
                WHERE gp.Price >= 10
                  AND (
                    (gp.BranchRef = 1 AND gp.PriceTypeRef = 1)
                    OR (gp.BranchRef = 3 AND gp.PriceTypeRef NOT IN (1, 44))
                    OR (gp.BranchRef = 19 AND gp.PriceTypeRef = 44)
                  )
                  AND COALESCE(h.LastChange, g.EditDate, g.CreateDate) >= :min_date
                """
            ),
            {"min_date": MIN_PRICE_DATE},
        ).fetchall()

        branches_by_type_counts: dict[int, dict[int, set[str]]] = defaultdict(lambda: defaultdict(set))
        raw_entries: list[tuple[str, dict[str, Any]]] = []
        jdate_cache: dict[Any, str] = {}

        for gid, pt_id, br_id, raw_price, eff_dt in gp_rows:
            code = goods_id_to_code.get(int(gid))
            if not code:
                continue
            pt_id = int(pt_id)
            br_id = int(br_id)
            price = float(raw_price)
            if eff_dt is not None:
                d_key = eff_dt.date() if hasattr(eff_dt, "date") else eff_dt
                last_date = jdate_cache.get(d_key)
                if last_date is None:
                    last_date = format_jalali_date(d_key) or ""
                    jdate_cache[d_key] = last_date
                effective_dt_iso = eff_dt.isoformat()
            else:
                last_date = ""
                effective_dt_iso = ""
            prices_by_type_branch[(pt_id, br_id)][code] = price
            dates_by_type_branch[(pt_id, br_id)][code] = last_date
            branches_by_type_counts[pt_id][br_id].add(code)
            raw_entries.append(
                (
                    code,
                    {
                        "price_type_id": pt_id,
                        "branch_id": br_id,
                        "branch_name": branches_map.get(br_id, f"شعبه {br_id}"),
                        "price": price,
                        "last_date": last_date,
                        "effective_dt_iso": effective_dt_iso,
                    },
                )
            )

        for row in pt_rows:
            pt_id = int(row.ID)
            if pt_id not in branches_by_type_counts:
                continue
            name = _clean_text(row.Name)
            br_list = sorted(
                (
                    {
                        "branch_id": br_id,
                        "branch_name": branches_map.get(br_id, f"شعبه {br_id}"),
                        "count": len(codes_set),
                    }
                    for br_id, codes_set in branches_by_type_counts.get(pt_id, {}).items()
                ),
                key=lambda x: (-x["count"], x["branch_id"]),
            )
            primary = br_list[0] if br_list else None
            primary_br = primary["branch_id"] if primary else None
            if primary_br == 1 and pt_id == 1:
                channel = "hybrid"
                channel_label = "کارآمد"
                display_name = "کارآمد"
            elif primary_br == 19 and pt_id == 44:
                channel = "internet"
                channel_label = CHANNEL_LABELS["internet"]
                display_name = name
            else:
                channel = "chain"
                channel_label = CHANNEL_LABELS["chain"]
                display_name = name
            types.append(
                {
                    "price_type_id": pt_id,
                    "code": int(row.Code) if row.Code is not None else pt_id,
                    "name": display_name,
                    "status": bool(row.Status),
                    "channel": channel,
                    "channel_label": channel_label,
                    "primary_branch_id": primary_br,
                    "primary_branch_name": primary["branch_name"] if primary else "",
                    "goods_count": primary["count"] if primary else 0,
                    "total_rows": sum(b["count"] for b in br_list),
                    "branches": br_list,
                }
            )

        types_by_id = {t["price_type_id"]: t for t in types}
        for code, entry in raw_entries:
            t_meta = types_by_id.get(entry["price_type_id"])
            if t_meta:
                entries_by_code[code].append(
                    {
                        **entry,
                        "name": t_meta["name"],
                        "channel": t_meta["channel"],
                        "channel_label": t_meta["channel_label"],
                        "is_primary_branch": entry["branch_id"] == t_meta["primary_branch_id"],
                    }
                )

    return {
        "types": types,
        "types_by_id": {t["price_type_id"]: t for t in types},
        "branches_map": branches_map,
        "goods_by_code": goods_by_code,
        "prices_by_type_branch": dict(prices_by_type_branch),
        "dates_by_type_branch": dict(dates_by_type_branch),
        "entries_by_code": dict(entries_by_code),
        "consumer_by_code_branch": dict(consumer_by_code_branch),
    }


def _pick_consumer_price(branch_prices: dict[int, float] | None) -> float | None:
    if not branch_prices:
        return None
    if 1 in branch_prices and branch_prices[1] > 0:
        return branch_prices[1]
    vals = [v for v in branch_prices.values() if v > 0]
    return max(vals) if vals else None


def _fetch_packaging_costs(all_codes: set[str]) -> dict[str, float]:
    """دریافت بهای پکیجینگ هر کالا (به ریال) مستقیماً از BOM و آخرین فاکتور خرید دیتابیس راهکاران (بدون قیمت‌های دستی داشبورد)."""
    if not all_codes:
        return {}
    try:
        from app.services import pnl_live_service as pls, pnl_stale_cogs_service as sc_svc

        boms = pls._bom_tree()
        purchase_info = sc_svc._load_purchase_info()
        pkg_by_code: dict[str, float] = {}
        for sku in all_codes:
            direct_kids = sc_svc._direct_bom_children(sku, boms)
            is_bom = sku in boms and bool(direct_kids)
            if not direct_kids:
                continue
            leaf_acc: dict[str, tuple[float, bool]] = {}
            for cp, cmult in direct_kids:
                for lp, (lm, via_sub) in sc_svc._expand_leaves_detailed(
                    cp, boms, cmult, frozenset({sku}), 1
                ).items():
                    prev_m, prev_v = leaf_acc.get(lp, (0.0, False))
                    leaf_acc[lp] = (prev_m + lm, prev_v or via_sub)
            pkg = 0.0
            for lp, (mult, via_sub_bom) in leaf_acc.items():
                if sc_svc._classify_component(lp, via_sub_bom, is_bom) == "packaging":
                    info = purchase_info.get(lp)
                    unit_p = float(info["unit_price"]) if info and info.get("unit_price") else 0.0
                    pkg += mult * unit_p
            if pkg > 0:
                pkg_by_code[sku] = round(pkg, 2)
        return pkg_by_code
    except Exception:  # noqa: BLE001
        return {}


def _build_snapshot() -> dict[str, Any]:
    errors: list[str] = []
    rk: dict[str, Any] = {"lists": [], "lists_by_id": {}, "items_by_list": {}, "products_by_code": {}}
    kd: dict[str, Any] = {
        "types": [],
        "types_by_id": {},
        "branches_map": {},
        "goods_by_code": {},
        "prices_by_type_branch": {},
        "dates_by_type_branch": {},
        "entries_by_code": {},
        "consumer_by_code_branch": {},
    }

    with ThreadPoolExecutor(max_workers=2) as pool:
        rk_fut = pool.submit(_fetch_rahkaran_data)
        kd_fut = pool.submit(_fetch_karamad_data)
        try:
            rk = rk_fut.result()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"خطا در دریافت لیست‌های قیمت راهکاران: {exc}")
        try:
            kd = kd_fut.result()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"خطا در دریافت بخش‌های قیمت کارآمد: {exc}")

    active_lists = [pl for pl in rk["lists"] if pl["is_active"]]
    # active_lists is already ordered newest StartDate DESC, LastModificationDate DESC, PriceListID DESC
    # Build per-code Rahkaran active entries
    rk_entries_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pl in active_lists:
        lid = pl["price_list_id"]
        for item in rk["items_by_list"].get(lid, []):
            rk_entries_by_code[item["code"]].append(
                {
                    "price_list_id": lid,
                    "number": pl["number"],
                    "title": pl["title"],
                    "channel": pl["channel"],
                    "channel_label": pl["channel_label"],
                    "is_official_b2b": pl["is_official_b2b"],
                    "currency": item["currency"],
                    "currency_ref": item["currency_ref"],
                    "start_date": pl["start_date"],
                    "fee": item["fee"],
                    "unit": item["unit"],
                    "customer_groups": pl["customer_groups"],
                    "reduction_tolerance": item["reduction_tolerance"],
                    "addition_tolerance": item["addition_tolerance"],
                }
            )

    # Pick the newest price per (price_type_id, code) across all branches in Karamad
    latest_by_type: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
    for code, entries in kd["entries_by_code"].items():
        for entry in entries:
            pid = entry["price_type_id"]
            cur = latest_by_type[pid].get(code)
            key_new = (entry.get("effective_dt_iso", ""), 1 if entry.get("is_primary_branch") else 0, entry["price"])
            if cur is None:
                latest_by_type[pid][code] = entry
            else:
                key_cur = (cur.get("effective_dt_iso", ""), 1 if cur.get("is_primary_branch") else 0, cur["price"])
                if key_new > key_cur:
                    latest_by_type[pid][code] = entry

    # Recompute distinct product count per Karamad price type (across branches)
    for t in kd["types"]:
        t["goods_count"] = len(latest_by_type.get(t["price_type_id"], {}))

    hybrid_kd_types = [t for t in kd["types"] if t["channel"] == "hybrid" and t["goods_count"] > 0]
    # Prefer ID 41 ("لیست قیمت هیبرید") first, then remaining hybrid types
    hybrid_kd_types.sort(key=lambda x: (0 if x["price_type_id"] == 41 else 1, -x["goods_count"], x["price_type_id"]))

    chain_kd_types = sorted(
        [t for t in kd["types"] if t["channel"] == "chain" and t["goods_count"] > 0],
        key=lambda x: (-x["goods_count"], x["price_type_id"]),
    )
    chain_columns = [
        {"price_type_id": ct["price_type_id"], "name": ct["name"], "goods_count": ct["goods_count"]}
        for ct in chain_kd_types
    ]
    internet_kd_types = [t for t in kd["types"] if t["channel"] == "internet" and t["goods_count"] > 0]
    internet_kd_types.sort(key=lambda x: (0 if x["price_type_id"] == 44 else 1, -x["goods_count"]))

    all_codes = set(rk_entries_by_code.keys()) | set(kd["entries_by_code"].keys())
    packaging_by_code = _fetch_packaging_costs(all_codes)
    smap = _load_sales_product_map()
    matrix: list[dict[str, Any]] = []
    brands_set: set[str] = set()
    categories_set: set[str] = set()

    for code in sorted(all_codes):
        kd_good = kd["goods_by_code"].get(code)
        rk_good = rk["products_by_code"].get(code)
        rk_entries = rk_entries_by_code.get(code, [])
        kd_entries = kd["entries_by_code"].get(code, [])

        name = (kd_good["name"] if kd_good else "") or (rk_good["name"] if rk_good else "")
        raw_brand = kd_good["brand"] if kd_good else "نامشخص"
        raw_category = kd_good["category"] if kd_good else "نامشخص"
        brand, category = _resolve_taxonomy(code, raw_brand, raw_category, smap)
        if brand and brand != "نامشخص":
            brands_set.add(brand)
        if category:
            categories_set.add(category)

        # Latest active Rahkaran price per channel (B2B prefers official کارکنان شرکت + آدونیس; Export prefers آرام)
        b2b_entry = next(
            (e for e in rk_entries if e["channel"] == "b2b" and e["currency_ref"] == 1 and e.get("is_official_b2b")),
            None,
        ) or next((e for e in rk_entries if e["channel"] == "b2b" and e["currency_ref"] == 1), None)
        hybrid_rk_entry = next((e for e in rk_entries if e["channel"] == "hybrid" and e["currency_ref"] == 1), None)
        internet_rk_entry = next((e for e in rk_entries if e["channel"] == "internet" and e["currency_ref"] == 1), None)
        chain_rk_entry = next((e for e in rk_entries if e["channel"] == "chain" and e["currency_ref"] == 1), None)
        export_entry = next(
            (e for e in rk_entries if e["channel"] == "export" and "آرام" in e["title"]),
            None,
        ) or next((e for e in rk_entries if e["channel"] == "export"), None)

        # Karamad official Hybrid (Branch 1, PT 1 - کارآمد)
        hybrid_e = latest_by_type.get(1, {}).get(code)
        hybrid_kd_price = hybrid_e["price"] if hybrid_e else None
        hybrid_kd_source = "کارآمد" if hybrid_kd_price else None

        internet_kd_price = None
        internet_kd_source = None
        for it in internet_kd_types:
            e = latest_by_type.get(it["price_type_id"], {}).get(code)
            if e:
                internet_kd_price = e["price"]
                internet_kd_source = f"{it['name']} ({e['branch_name']})"
                break

        chain_prices: dict[str, float] = {}
        chain_vals: list[float] = []
        for ct in chain_kd_types:
            e = latest_by_type.get(ct["price_type_id"], {}).get(code)
            if e:
                chain_prices[str(ct["price_type_id"])] = e["price"]
                chain_vals.append(e["price"])
        if chain_rk_entry and not chain_vals:
            chain_vals.append(chain_rk_entry["fee"])

        consumer_rial = _pick_consumer_price(kd["consumer_by_code_branch"].get(code))

        b2b_rial = b2b_entry["fee"] if b2b_entry else None
        hybrid_rk_rial = hybrid_rk_entry["fee"] if hybrid_rk_entry else None
        internet_rk_rial = internet_rk_entry["fee"] if internet_rk_entry else None
        internet_rial = internet_kd_price
        chain_min_rial = min(chain_vals) if chain_vals else None
        chain_max_rial = max(chain_vals) if chain_vals else None

        spread_pct = None
        if b2b_rial and hybrid_kd_price and b2b_rial > 0:
            spread_pct = round(((hybrid_kd_price - b2b_rial) / b2b_rial) * 100.0, 1)

        date_candidates = [e["start_date"] for e in rk_entries if e.get("start_date")] + [
            e["last_date"] for e in kd_entries if e.get("last_date")
        ]
        last_date = max(date_candidates) if date_candidates else ""

        matrix.append(
            {
                "code": code,
                "name": name,
                "brand": brand,
                "category": category,
                "packaging_rial": packaging_by_code.get(code),
                "in_rahkaran": bool(rk_entries),
                "in_karamad": bool(kd_entries),
                "last_date": last_date,
                "b2b_rial": b2b_rial,
                "b2b_list": (
                    {"id": b2b_entry["price_list_id"], "title": b2b_entry["title"], "start_date": b2b_entry["start_date"]}
                    if b2b_entry
                    else None
                ),
                "hybrid_rahkaran_rial": hybrid_rk_rial,
                "hybrid_rahkaran_list": (
                    {
                        "id": hybrid_rk_entry["price_list_id"],
                        "title": hybrid_rk_entry["title"],
                        "start_date": hybrid_rk_entry["start_date"],
                    }
                    if hybrid_rk_entry
                    else None
                ),
                "hybrid_karamad_rial": hybrid_kd_price,
                "hybrid_karamad_cash_rial": _karamad_cash_rial(hybrid_kd_price),
                "hybrid_karamad_source": hybrid_kd_source,
                "internet_rahkaran_rial": internet_rk_rial,
                "internet_karamad_rial": internet_kd_price,
                "internet_karamad_source": internet_kd_source,
                "internet_rial": internet_rial,
                "chain_prices": chain_prices,
                "chain_min_rial": chain_min_rial,
                "chain_max_rial": chain_max_rial,
                "chain_count": len(chain_prices),
                "export_price": export_entry["fee"] if export_entry else None,
                "export_currency": export_entry["currency"] if export_entry else None,
                "export_list": (
                    {
                        "id": export_entry["price_list_id"],
                        "title": export_entry["title"],
                        "start_date": export_entry["start_date"],
                    }
                    if export_entry
                    else None
                ),
                "consumer_rial": consumer_rial,
                "spread_hybrid_vs_b2b_pct": spread_pct,
                "rk_count": len(rk_entries),
                "kd_count": len(kd_entries),
            }
        )

    # Channel summary cards
    rk_channel_lists: dict[str, int] = defaultdict(int)
    for pl in active_lists:
        rk_channel_lists[pl["channel"]] += 1
    kd_channel_types: dict[str, int] = defaultdict(int)
    for t in kd["types"]:
        if t["goods_count"] > 0:
            kd_channel_types[t["channel"]] += 1

    channel_sku_counts = {
        "b2b": sum(1 for r in matrix if r["b2b_rial"]),
        "hybrid_rahkaran": sum(1 for r in matrix if r["hybrid_rahkaran_rial"]),
        "hybrid_karamad": sum(1 for r in matrix if r["hybrid_karamad_rial"]),
        "chain": sum(1 for r in matrix if r["chain_min_rial"]),
        "internet": sum(1 for r in matrix if r["internet_rial"]),
        "export": sum(1 for r in matrix if r["export_price"]),
    }
    channel_section_counts = {
        "b2b": rk_channel_lists["b2b"],
        "hybrid_rahkaran": rk_channel_lists["hybrid"],
        "hybrid_karamad": kd_channel_types["hybrid"],
        "chain": kd_channel_types["chain"] + rk_channel_lists["chain"],
        "internet": kd_channel_types["internet"] + rk_channel_lists["internet"],
        "export": rk_channel_lists["export"],
    }

    channels = [
        {
            **meta,
            "section_count": channel_section_counts[meta["key"]],
            "sku_count": channel_sku_counts[meta["key"]],
        }
        for meta in CHANNEL_META
    ]

    summary = {
        "total_products": len(matrix),
        "matched_products": sum(1 for r in matrix if r["in_rahkaran"] and r["in_karamad"]),
        "active_rahkaran_lists": len(active_lists),
        "total_rahkaran_lists": len(rk["lists"]),
        "karamad_price_types": len(kd["types"]),
        "karamad_active_types": sum(1 for t in kd["types"] if t["goods_count"] > 0),
        "consumer_priced_count": sum(1 for r in matrix if r["consumer_rial"]),
    }

    return {
        "generated_at": format_jalali_datetime(datetime.now()) or "",
        "errors": errors,
        "summary": summary,
        "channels": channels,
        "chain_columns": chain_columns,
        "rahkaran_lists": rk["lists"],
        "karamad_types": kd["types"],
        "brands": sorted(brands_set),
        "categories": sorted(categories_set),
        "matrix": matrix,
        "_rk_lists_by_id": rk["lists_by_id"],
        "_rk_items_by_list": rk["items_by_list"],
        "_rk_entries_by_code": dict(rk_entries_by_code),
        "_kd_types_by_id": kd["types_by_id"],
        "_kd_branches_map": kd["branches_map"],
        "_kd_goods_by_code": kd["goods_by_code"],
        "_kd_prices_by_type_branch": kd["prices_by_type_branch"],
        "_kd_dates_by_type_branch": kd["dates_by_type_branch"],
        "_kd_latest_by_type": dict(latest_by_type),
        "_kd_entries_by_code": kd["entries_by_code"],
        "_kd_consumer_by_code_branch": kd["consumer_by_code_branch"],
        "_packaging_by_code": packaging_by_code,
        "_sales_map": smap,
    }


def _get_snapshot(refresh: bool = False) -> dict[str, Any]:
    return swr_get(
        _cache,
        _lock,
        "snapshot",
        CACHE_SECONDS,
        _build_snapshot,
        refresh=refresh,
        keep=lambda snap: not snap["errors"],
    )


def warm_up() -> None:
    """پیش‌ساخت غیرمسدودکنندهٔ کش لیست قیمت‌ها هنگام راه‌اندازی سرور."""
    threading.Thread(
        target=lambda: _get_snapshot(refresh=False),
        name="channel-prices-warmup",
        daemon=True,
    ).start()


def overview(refresh: bool = False, include_expired: bool = False) -> dict[str, Any]:
    snap = _get_snapshot(refresh=refresh)
    rk_lists = snap["rahkaran_lists"] if include_expired else [x for x in snap["rahkaran_lists"] if x["is_active"]]
    return {
        "status": "success",
        "generated_at": snap["generated_at"],
        "min_date_jalali": MIN_PRICE_DATE_JALALI,
        "sold_from_jalali": SOLD_FROM_DATE_JALALI,
        "errors": snap["errors"],
        "summary": snap["summary"],
        "channels": snap["channels"],
        "chain_columns": snap["chain_columns"],
        "rahkaran_lists": rk_lists,
        "karamad_types": snap["karamad_types"],
        "brands": snap["brands"],
        "categories": snap["categories"],
        "matrix": snap["matrix"],
    }


def _fetch_rahkaran_list_items_direct(price_list_id: int) -> list[dict[str, Any]]:
    from app.database.sqlserver import get_sqlserver_engine

    with get_sqlserver_engine().connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT
                    pli.RowNumber,
                    pli.Fee,
                    pli.ReductionTolerance,
                    pli.AdditionTolerance,
                    pli.CurrencyRef,
                    cur.Title AS CurrencyTitle,
                    p.ProductID,
                    p.Number AS ProductCode,
                    p.Name AS ProductName,
                    u.Name AS UnitName
                FROM SLS3.PriceListItem pli
                JOIN SLS3.PriceList pl ON pl.PriceListID = pli.PriceListRef
                JOIN SLS3.Product p ON p.ProductID = pli.ProductRef
                LEFT JOIN GNR3.Currency cur ON cur.CurrencyID = COALESCE(pli.CurrencyRef, pl.CurrencyRef)
                LEFT JOIN GNR3.Unit u ON u.UnitID = pli.ProductUnitRef
                WHERE pli.PriceListRef = :list_id AND pl.StartDate >= :min_date AND pli.Fee IS NOT NULL AND (pli.Fee >= 10 OR (COALESCE(pli.CurrencyRef, pl.CurrencyRef) <> 1 AND pli.Fee > 0))
                ORDER BY pli.RowNumber ASC
                """
            ),
            {"list_id": price_list_id, "min_date": MIN_PRICE_DATE},
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        code = _clean_code(row.ProductCode)
        if not code:
            continue
        out.append(
            {
                "code": code,
                "name": _clean_text(row.ProductName),
                "product_id": int(row.ProductID),
                "unit": _clean_text(row.UnitName) or "عدد",
                "fee": float(row.Fee),
                "currency_ref": int(row.CurrencyRef) if row.CurrencyRef is not None else 1,
                "currency": _clean_text(row.CurrencyTitle) or "ریال",
                "reduction_tolerance": float(row.ReductionTolerance) if row.ReductionTolerance is not None else None,
                "addition_tolerance": float(row.AdditionTolerance) if row.AdditionTolerance is not None else None,
            }
        )
    return out


def section_items(source: str, section_id: int, branch_id: int | None = None) -> dict[str, Any]:
    snap = _get_snapshot()
    src = source.strip().lower()
    smap = snap["_sales_map"]

    if src == "rahkaran":
        meta = snap["_rk_lists_by_id"].get(section_id)
        if not meta:
            raise KeyError(f"لیست قیمت راهکاران {section_id} پیدا نشد.")
        items = snap["_rk_items_by_list"].get(section_id)
        if items is None:
            items = _fetch_rahkaran_list_items_direct(section_id)
        enriched = []
        for it in items:
            kd_good = snap["_kd_goods_by_code"].get(it["code"])
            brand, category = _resolve_taxonomy(
                it["code"],
                kd_good["brand"] if kd_good else "نامشخص",
                kd_good["category"] if kd_good else "نامشخص",
                smap,
            )
            consumer = _pick_consumer_price(snap["_kd_consumer_by_code_branch"].get(it["code"]))
            enriched.append(
                {
                    **it,
                    "brand": brand,
                    "category": category,
                    "packaging_rial": snap.get("_packaging_by_code", {}).get(it["code"]),
                    "consumer_price": consumer,
                }
            )
        return {
            "status": "success",
            "source": "rahkaran",
            "meta": meta,
            "items": enriched,
        }

    if src == "karamad":
        meta = snap["_kd_types_by_id"].get(section_id)
        if not meta:
            raise KeyError(f"بخش قیمت کارآمد {section_id} پیدا نشد.")
        branches = meta["branches"]

        items: list[dict[str, Any]] = []
        if branch_id is None:
            latest_map = snap["_kd_latest_by_type"].get(section_id, {})
            for code, entry in latest_map.items():
                good = snap["_kd_goods_by_code"].get(code)
                if not good:
                    continue
                brand, category = _resolve_taxonomy(code, good["brand"], good["category"], smap)
                br_id = entry["branch_id"]
                cp_map = snap["_kd_consumer_by_code_branch"].get(code, {})
                consumer = cp_map.get(br_id) or _pick_consumer_price(cp_map)
                items.append(
                    {
                        "code": code,
                        "name": good["name"],
                        "brand": brand,
                        "category": category,
                        "packaging_rial": snap.get("_packaging_by_code", {}).get(code),
                        "branch_id": br_id,
                        "branch_name": entry["branch_name"],
                        "price": entry["price"],
                        "last_date": entry.get("last_date", ""),
                        "consumer_price": consumer,
                    }
                )
        else:
            target_branches = [b["branch_id"] for b in branches] if branch_id == 0 else [branch_id]
            for br_id in target_branches:
                br_name = snap["_kd_branches_map"].get(br_id, f"شعبه {br_id}")
                price_map = snap["_kd_prices_by_type_branch"].get((section_id, br_id), {})
                date_map = snap["_kd_dates_by_type_branch"].get((section_id, br_id), {})
                for code, price in price_map.items():
                    good = snap["_kd_goods_by_code"].get(code)
                    if not good:
                        continue
                    brand, category = _resolve_taxonomy(code, good["brand"], good["category"], smap)
                    cp_map = snap["_kd_consumer_by_code_branch"].get(code, {})
                    consumer = cp_map.get(br_id) or _pick_consumer_price(cp_map)
                    items.append(
                        {
                            "code": code,
                            "name": good["name"],
                            "brand": brand,
                            "category": category,
                            "packaging_rial": snap.get("_packaging_by_code", {}).get(code),
                            "branch_id": br_id,
                            "branch_name": br_name,
                            "price": price,
                            "last_date": date_map.get(code, ""),
                            "consumer_price": consumer,
                        }
                    )
        items.sort(key=lambda x: (x["code"], x["branch_id"]))
        return {
            "status": "success",
            "source": "karamad",
            "meta": meta,
            "selected_branch_id": branch_id,
            "branches": branches,
            "items": items,
        }

    raise ValueError("منبع باید rahkaran یا karamad باشد.")


def product_detail(code: str) -> dict[str, Any]:
    snap = _get_snapshot()
    norm_code = _clean_code(code)
    matrix_row = next((r for r in snap["matrix"] if r["code"] == norm_code), None)
    if not matrix_row:
        raise KeyError(f"کالایی با کد {norm_code} در لیست قیمت‌ها پیدا نشد.")

    rk_entries = snap["_rk_entries_by_code"].get(norm_code, [])
    kd_entries = sorted(
        snap["_kd_entries_by_code"].get(norm_code, []),
        key=lambda x: (
            x.get("effective_dt_iso", ""),
            1 if x.get("is_primary_branch") else 0,
            x["price"],
        ),
        reverse=True,
    )
    cp_map = snap["_kd_consumer_by_code_branch"].get(norm_code, {})
    consumer_prices = [
        {
            "branch_id": br_id,
            "branch_name": snap["_kd_branches_map"].get(br_id, f"شعبه {br_id}"),
            "price": price,
        }
        for br_id, price in sorted(cp_map.items())
    ]

    return {
        "status": "success",
        "product": matrix_row,
        "rahkaran_prices": rk_entries,
        "karamad_prices": kd_entries,
        "consumer_prices": consumer_prices,
    }


def _parse_section_token(token: str, snap: dict[str, Any]) -> tuple[dict[str, Any], dict[str, float]]:
    parts = [p.strip() for p in token.split(":") if p.strip()]
    if len(parts) < 2:
        raise ValueError(f"فرمت شناسه بخش قیمت نامعتبر است: {token}")
    src = parts[0].lower()
    sec_id = int(parts[1])

    if src == "rahkaran":
        meta = snap["_rk_lists_by_id"].get(sec_id)
        if not meta:
            raise KeyError(f"لیست قیمت راهکاران {sec_id} پیدا نشد.")
        items = snap["_rk_items_by_list"].get(sec_id)
        if items is None:
            items = _fetch_rahkaran_list_items_direct(sec_id)
        price_map = {it["code"]: it["fee"] for it in items}
        col = {
            "key": f"rahkaran:{sec_id}",
            "source": "rahkaran",
            "section_id": sec_id,
            "label": f"{meta['title']} (#{meta['number']})",
            "short_label": meta["title"],
            "channel": meta["channel"],
            "channel_label": meta["channel_label"],
            "currency": meta["currency"],
            "currency_ref": meta["currency_ref"],
        }
        return col, price_map

    if src == "karamad":
        meta = snap["_kd_types_by_id"].get(sec_id)
        if not meta:
            raise KeyError(f"بخش قیمت کارآمد {sec_id} پیدا نشد.")
        if len(parts) >= 3 and int(parts[2]) > 0:
            br_id = int(parts[2])
            price_map = snap["_kd_prices_by_type_branch"].get((sec_id, br_id), {})
            br_name = snap["_kd_branches_map"].get(br_id, f"شعبه {br_id}")
        else:
            br_id = None
            latest_map = snap["_kd_latest_by_type"].get(sec_id, {})
            price_map = {code: entry["price"] for code, entry in latest_map.items()}
            br_name = "جدیدترین"
        col = {
            "key": f"karamad:{sec_id}:{br_id or 0}",
            "source": "karamad",
            "section_id": sec_id,
            "branch_id": br_id,
            "label": f"{meta['name']} ({br_name})",
            "short_label": meta["name"],
            "channel": meta["channel"],
            "channel_label": meta["channel_label"],
            "currency": "ریال",
            "currency_ref": 1,
        }
        return col, price_map

    raise ValueError(f"منبع نامعتبر در مقایسه: {src}")


def compare_sections(sections: list[str]) -> dict[str, Any]:
    cleaned = [s.strip() for s in dict.fromkeys(sections) if s.strip()]
    if len(cleaned) < 2 or len(cleaned) > 6:
        raise ValueError("برای مقایسه باید بین ۲ تا ۶ بخش قیمت انتخاب شود.")

    snap = _get_snapshot()
    columns: list[dict[str, Any]] = []
    maps: list[tuple[dict[str, Any], dict[str, float]]] = []
    all_codes: set[str] = set()

    for tok in cleaned:
        col, pmap = _parse_section_token(tok, snap)
        columns.append(col)
        maps.append((col, pmap))
        all_codes |= set(pmap.keys())

    # Map product metadata from matrix or goods
    meta_by_code = {r["code"]: r for r in snap["matrix"]}
    rows: list[dict[str, Any]] = []

    for code in sorted(all_codes):
        m = meta_by_code.get(code)
        kd_good = snap["_kd_goods_by_code"].get(code)
        name = (m["name"] if m else "") or (kd_good["name"] if kd_good else "")
        if m:
            brand = m["brand"]
        elif kd_good:
            brand, _ = _resolve_taxonomy(code, kd_good["brand"], kd_good["category"], snap["_sales_map"])
        else:
            brand, _ = _resolve_taxonomy(code, "نامشخص", "نامشخص", snap["_sales_map"])

        prices: dict[str, float | None] = {}
        rial_vals: list[float] = []
        present_count = 0
        for col, pmap in maps:
            val = pmap.get(code)
            prices[col["key"]] = val
            if val is not None:
                present_count += 1
                if col["currency_ref"] == 1:
                    rial_vals.append(val)

        min_rial = min(rial_vals) if rial_vals else None
        max_rial = max(rial_vals) if rial_vals else None
        diff_rial = (max_rial - min_rial) if (len(rial_vals) >= 2 and min_rial is not None and max_rial is not None) else None
        diff_pct = round((diff_rial / min_rial) * 100.0, 1) if (diff_rial is not None and min_rial and min_rial > 0) else None

        rows.append(
            {
                "code": code,
                "name": name,
                "brand": brand,
                "prices": prices,
                "present_count": present_count,
                "min_rial": min_rial,
                "max_rial": max_rial,
                "diff_rial": diff_rial,
                "diff_pct": diff_pct,
            }
        )

    return {
        "status": "success",
        "columns": columns,
        "rows": rows,
    }


def _filter_matrix(
    rows: list[dict[str, Any]],
    channel: str | None = None,
    brand: str | None = None,
    search: str | None = None,
) -> list[dict[str, Any]]:
    out = rows
    if channel and channel != "all":
        if channel == "b2b":
            out = [r for r in out if r["b2b_rial"]]
        elif channel == "hybrid_rahkaran":
            out = [r for r in out if r["hybrid_rahkaran_rial"]]
        elif channel == "hybrid_karamad":
            out = [r for r in out if r["hybrid_karamad_rial"]]
        elif channel == "hybrid":
            out = [r for r in out if r["hybrid_rahkaran_rial"] or r["hybrid_karamad_rial"]]
        elif channel == "internet":
            out = [r for r in out if r["internet_rial"]]
        elif channel == "chain":
            out = [r for r in out if r["chain_min_rial"]]
        elif channel == "export":
            out = [r for r in out if r["export_price"]]
        elif channel == "matched":
            out = [r for r in out if r["in_rahkaran"] and r["in_karamad"]]
    if brand and brand != "all":
        out = [r for r in out if r["brand"] == brand]
    if search and search.strip():
        q = _norm_search(search)
        out = [
            r
            for r in out
            if q in _norm_search(r["code"]) or q in _norm_search(r["name"]) or q in _norm_search(r["brand"])
        ]
    return out


def _product_family_prefix(code: Any) -> str:
    s = str(code or "").strip()
    return s[:-3] if len(s) >= 8 and s.isdigit() else s


def _dedupe_matrix_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse same-price model/shade variants into one representative per product family."""
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        rk = r.get("b2b_rial") if r.get("b2b_rial") is not None else r.get("hybrid_rahkaran_rial")
        kd = r.get("hybrid_karamad_rial")
        inet = r.get("internet_rial")
        pkg = r.get("packaging_rial")
        cp = tuple(sorted((str(k), v) for k, v in (r.get("chain_prices") or {}).items()))
        key = (
            r.get("brand") or "",
            r.get("category") or "",
            _product_family_prefix(r.get("code")),
            rk,
            kd,
            inet,
            pkg,
            cp,
        )
        groups[key].append(r)
    return [min(bucket, key=lambda x: str(x.get("code") or "")) for bucket in groups.values()]


def export_excel(
    channel: str | None = None,
    brand: str | None = None,
    search: str | None = None,
    dedupe: bool = True,
) -> tuple[bytes, str]:
    snap = _get_snapshot()
    rows = _filter_matrix(snap["matrix"], channel=channel, brand=brand, search=search)
    if dedupe:
        rows = _dedupe_matrix_rows(rows)

    wb = Workbook()
    header_fill = PatternFill(start_color="0F2B3C", end_color="0F2B3C", fill_type="solid")
    header_font = Font(name="Tahoma", size=10, bold=True, color="E7F3F3")
    body_font = Font(name="Tahoma", size=10, color="111827")
    thin_side = Side(style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    rtl_align = Alignment(horizontal="right", vertical="center")
    num_align = Alignment(horizontal="left", vertical="center")

    def write_sheet(ws, headers: list[str], data_rows: list[list[Any]], num_cols: set[int]) -> None:
        ws.views.sheetView[0].rightToLeft = True
        ws.freeze_panes = "A2"
        ws.append(headers)
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = rtl_align
            cell.border = border
        ws.row_dimensions[1].height = 24
        for row_vals in data_rows:
            ws.append(row_vals)
        for row_idx in range(2, ws.max_row + 1):
            for col_idx in range(1, len(headers) + 1):
                c = ws.cell(row=row_idx, column=col_idx)
                c.font = body_font
                c.border = border
                if col_idx in num_cols:
                    c.alignment = num_align
                    c.number_format = "#,##0"
                else:
                    c.alignment = rtl_align
        for col_idx in range(1, len(headers) + 1):
            col_letter = get_column_letter(col_idx)
            max_len = max((len(str(ws.cell(row=r, column=col_idx).value or "")) for r in range(1, min(ws.max_row + 1, 500))), default=12)
            ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 46)

    # Sheet 1: مقایسه کانال‌ها
    ws1 = wb.active
    ws1.title = "مقایسه کانال‌ها"
    headers1 = [
        "کد کالا",
        "نام کالا",
        "برند",
        "گروه کالا",
        "پکیجینگ (ریال)",
        "B2B راهکاران (ریال)",
        "هیبرید راهکاران (ریال)",
        "کارآمد چکی (ریال)",
        "کارآمد نقدی (ریال)",
        "اینترنتی (ریال)",
        "زنجیره‌ای حداقل (ریال)",
        "زنجیره‌ای حداکثر (ریال)",
        "صادراتی (ارزی)",
        "واحد ارز صادرات",
        "مصرف‌کننده (ریال)",
        "اختلاف هیبرید به B2B (%)",
        "آخرین تاریخ قیمت",
    ]
    data1 = [
        [
            r["code"],
            r["name"],
            r["brand"],
            r["category"],
            r.get("packaging_rial"),
            r["b2b_rial"],
            r["hybrid_rahkaran_rial"],
            r["hybrid_karamad_rial"],
            _karamad_cash_rial(r.get("hybrid_karamad_rial")),
            r["internet_rial"],
            r["chain_min_rial"],
            r["chain_max_rial"],
            r["export_price"],
            r["export_currency"] or "",
            r["consumer_rial"],
            r["spread_hybrid_vs_b2b_pct"],
            r["last_date"],
        ]
        for r in rows
    ]
    write_sheet(ws1, headers1, data1, {5, 6, 7, 8, 9, 10, 11, 12, 13, 15})

    # Sheet 2: فروشگاه‌های زنجیره‌ای (به تفکیک هر فروشگاه)
    chain_cols = snap.get("chain_columns") or []
    ws_chain = wb.create_sheet("فروشگاه‌های زنجیره‌ای")
    headers_chain = [
        "کد کالا",
        "نام کالا",
        "برند",
        "گروه کالا",
        "کارآمد چکی (ریال)",
        "کارآمد نقدی (ریال)",
        *[c["name"] for c in chain_cols],
    ]
    chain_rows = [r for r in rows if r["chain_prices"]]
    data_chain = [
        [
            r["code"],
            r["name"],
            r["brand"],
            r["category"],
            r["hybrid_karamad_rial"],
            _karamad_cash_rial(r.get("hybrid_karamad_rial")),
            *[r["chain_prices"].get(str(c["price_type_id"])) for c in chain_cols],
        ]
        for r in chain_rows
    ]
    write_sheet(ws_chain, headers_chain, data_chain, set(range(5, len(headers_chain) + 1)))

    # Sheet 3: لیست‌های قیمت راهکاران
    ws2 = wb.create_sheet("لیست‌های قیمت راهکاران")
    headers2 = ["شناسه", "شماره", "عنوان لیست قیمت", "کانال", "ارز", "تاریخ شروع", "تاریخ پایان", "وضعیت", "تعداد کالا", "گروه مشتریان هدف"]
    data2 = [
        [
            pl["price_list_id"],
            pl["number"],
            pl["title"],
            pl["channel_label"],
            pl["currency"],
            pl["start_date"],
            pl["end_date"] or "باز",
            "فعال" if pl["is_active"] else "منقضی/غیرفعال",
            pl["item_count"],
            pl["customer_groups"],
        ]
        for pl in snap["rahkaran_lists"]
    ]
    write_sheet(ws2, headers2, data2, {1, 9})

    # Sheet 4: بخش‌های قیمت کارآمد
    ws3 = wb.create_sheet("بخش‌های قیمت کارآمد")
    headers3 = ["شناسه", "کد", "نام بخش قیمت", "کانال", "وضعیت", "شعبه اصلی", "تعداد کالا در شعبه اصلی", "کل ردیف‌های قیمت‌دار"]
    data3 = [
        [
            t["price_type_id"],
            t["code"],
            t["name"],
            t["channel_label"],
            "فعال" if t["status"] else "غیرفعال",
            t["primary_branch_name"],
            t["goods_count"],
            t["total_rows"],
        ]
        for t in snap["karamad_types"]
    ]
    write_sheet(ws3, headers3, data3, {1, 2, 7, 8})

    buf = BytesIO()
    wb.save(buf)
    today_str = (format_jalali_date(datetime.now()) or "export").replace("/", "-")
    return buf.getvalue(), f"channel-prices-{today_str}.xlsx"
