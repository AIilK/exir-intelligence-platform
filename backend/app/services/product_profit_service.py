"""سرویس محاسبه سود کالا به ریز SKU و گروه کالا بر اساس لیست قیمت کانال‌ها و بهای تمام شده.

منابع:
- قیمت کانال‌ها: `channel_prices_service.overview`
- بهای تمام شده هر SKU: `pnl_stale_cogs_service.get_stale_cogs` (نسخه ۱ یا نسخه ۲)
- تنظیمات درصد Opex و تخفیف دستی مدیریت: ذخیره محلی در جدول `product_profit_settings`
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import Column, DateTime, String, Text
from sqlalchemy.orm import Session

from app.database.base import Base
from app.database.session import SessionLocal, engine
from app.services import channel_prices_service, cogs_override_service, pnl_stale_cogs_service
from app.utils.jalali import format_jalali_date, format_jalali_datetime

KARAMAD_CASH_DISCOUNT_PCT = 22.0

DEFAULT_OPEX_PCT: dict[str, float] = {
    "karamad": 25.0,
    "karamad_cash": 25.0,
    "rahkaran": 15.0,
    "chain": 10.0,
    "online": 10.0,
    "export": 10.0,
}

MARGIN_CHANNELS: tuple[str, ...] = ("chain", "online")
DEFAULT_CHANNEL_MARGIN_PCT: dict[str, float] = {
    "chain": 30.0,
    "online": 30.0,
}

CHANNEL_DEFS: list[dict[str, Any]] = [
    {"key": "karamad", "label": "کارآمد چکی", "default_opex_pct": 25.0},
    {"key": "karamad_cash", "label": "کارآمد نقدی", "default_opex_pct": 25.0},
    {"key": "rahkaran", "label": "راهکاران", "default_opex_pct": 15.0},
    {"key": "chain", "label": "زنجیره‌ای", "default_opex_pct": 10.0, "default_margin_pct": 30.0},
    {"key": "online", "label": "اینترنتی", "default_opex_pct": 10.0, "default_margin_pct": 30.0},
    {"key": "export", "label": "صادرات", "default_opex_pct": 10.0},
]
VALID_CHANNELS = tuple(c["key"] for c in CHANNEL_DEFS)
DEFAULT_SETTINGS_KEY = "default"

_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

_tables_lock = threading.Lock()
_initialized_binds: set[int] = set()

_ACTIVE_NO_COGS_TTL_SECONDS = 600
_active_no_cogs_lock = threading.Lock()
_active_no_cogs_cache: dict[tuple[str, ...], tuple[float, set[str]]] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def _norm_search(value: Any) -> str:
    s = str(value or "").replace("ي", "ی").replace("ك", "ک").replace("\xa0", " ").replace("\u200c", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s.translate(_PERSIAN_DIGITS).translate(_ARABIC_DIGITS).lower()


class ProductProfitSetting(Base):
    """تنظیمات درصد Opex کانال‌ها و تخفیف‌های دستی مدیریت برای محاسبه سود کالا."""

    __tablename__ = "product_profit_settings"

    key = Column(String(60), primary_key=True)
    value_json = Column(Text, nullable=False)
    updated_by = Column(String(120), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now, onupdate=_now)


def init_tables(bind: Any = None) -> None:
    target = bind or engine
    key = id(target)
    with _tables_lock:
        Base.metadata.create_all(bind=target, tables=[ProductProfitSetting.__table__])
        _initialized_binds.add(key)


def _ensure_tables(db: Session | None = None) -> None:
    target = db.get_bind() if db is not None else engine
    if id(target) not in _initialized_binds:
        init_tables(target)


def _open_session(db: Session | None = None) -> tuple[Session, bool]:
    if db is not None:
        _ensure_tables(db)
        return db, False
    _ensure_tables(None)
    return SessionLocal(), True


def _sanitize_opex(raw: dict[str, Any] | None) -> dict[str, float]:
    out = dict(DEFAULT_OPEX_PCT)
    if not isinstance(raw, dict):
        return out
    for ch in VALID_CHANNELS:
        if ch in raw and raw[ch] is not None and raw[ch] != "":
            try:
                val = float(raw[ch])
                out[ch] = round(max(0.0, min(100.0, val)), 2)
            except (TypeError, ValueError):
                pass
    return out


def _sanitize_channel_margin(raw: dict[str, Any] | None) -> dict[str, float]:
    out = dict(DEFAULT_CHANNEL_MARGIN_PCT)
    if not isinstance(raw, dict):
        return out
    for ch in MARGIN_CHANNELS:
        if ch in raw and raw[ch] is not None and raw[ch] != "":
            try:
                val = float(raw[ch])
                out[ch] = round(max(0.0, min(100.0, val)), 2)
            except (TypeError, ValueError):
                pass
    return out


def _sanitize_discounts(raw: dict[str, Any] | None) -> dict[str, float]:
    out: dict[str, float] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        key = str(k or "").strip()
        if not key or v is None or v == "":
            continue
        try:
            val = float(v)
        except (TypeError, ValueError):
            continue
        if val > 0:
            out[key] = round(min(99.9, val), 2)
    return out


def get_settings(db: Session | None = None) -> dict[str, Any]:
    session, should_close = _open_session(db)
    try:
        row = session.get(ProductProfitSetting, DEFAULT_SETTINGS_KEY)
        if row is None:
            return {
                "opex_pct": dict(DEFAULT_OPEX_PCT),
                "channel_margin_pct": dict(DEFAULT_CHANNEL_MARGIN_PCT),
                "channel_discounts": {},
                "sku_discounts": {},
                "updated_at": None,
                "updated_by": None,
            }
        try:
            parsed = json.loads(row.value_json or "{}")
        except Exception:  # noqa: BLE001
            parsed = {}
        return {
            "opex_pct": _sanitize_opex(parsed.get("opex_pct")),
            "channel_margin_pct": _sanitize_channel_margin(parsed.get("channel_margin_pct")),
            "channel_discounts": _sanitize_discounts(parsed.get("channel_discounts")),
            "sku_discounts": _sanitize_discounts(parsed.get("sku_discounts")),
            "updated_at": _iso(row.updated_at),
            "updated_by": row.updated_by,
        }
    finally:
        if should_close:
            session.close()


def save_settings(
    opex_pct: dict[str, Any] | None = None,
    channel_margin_pct: dict[str, Any] | None = None,
    channel_discounts: dict[str, Any] | None = None,
    sku_discounts: dict[str, Any] | None = None,
    updated_by: str | None = None,
    db: Session | None = None,
) -> dict[str, Any]:
    session, should_close = _open_session(db)
    try:
        clean_opex = _sanitize_opex(opex_pct)
        clean_margin = _sanitize_channel_margin(channel_margin_pct)
        clean_ch_disc = {
            k: v for k, v in _sanitize_discounts(channel_discounts).items() if k in VALID_CHANNELS
        }
        clean_sku_disc = _sanitize_discounts(sku_discounts)
        payload = {
            "opex_pct": clean_opex,
            "channel_margin_pct": clean_margin,
            "channel_discounts": clean_ch_disc,
            "sku_discounts": clean_sku_disc,
        }
        now = _now()
        row = session.get(ProductProfitSetting, DEFAULT_SETTINGS_KEY)
        if row is None:
            row = ProductProfitSetting(
                key=DEFAULT_SETTINGS_KEY,
                value_json=json.dumps(payload, ensure_ascii=False),
                updated_by=updated_by,
                updated_at=now,
            )
            session.add(row)
        else:
            row.value_json = json.dumps(payload, ensure_ascii=False)
            row.updated_by = updated_by
            row.updated_at = now
        session.commit()
        session.refresh(row)
        return {
            **payload,
            "updated_at": _iso(row.updated_at),
            "updated_by": row.updated_by,
        }
    finally:
        if should_close:
            session.close()


def compute_channel_profit(
    price_rial: float | None,
    cogs_rial: float | None,
    opex_pct: float,
    discount_pct: float = 0.0,
    channel_margin_pct: float = 0.0,
) -> dict[str, Any] | None:
    """محاسبه سود خالص و درصد سود برای یک کالا در یک کانال."""
    if price_rial is None:
        return None
    try:
        price = float(price_rial)
    except (TypeError, ValueError):
        return None
    if price <= 0:
        return None

    d = max(0.0, min(99.9, float(discount_pct or 0.0)))
    o = max(0.0, min(100.0, float(opex_pct or 0.0)))
    m = max(0.0, min(100.0, float(channel_margin_pct or 0.0)))
    discount_rial = price * (d / 100.0)
    net_price_rial = price - discount_rial
    opex_rial = net_price_rial * (o / 100.0)
    channel_margin_rial = net_price_rial * (m / 100.0)

    has_cogs = cogs_rial is not None and float(cogs_rial) > 0
    if not has_cogs:
        return {
            "price_rial": round(price, 2),
            "discount_pct": round(d, 2),
            "discount_rial": round(discount_rial, 2),
            "net_price_rial": round(net_price_rial, 2),
            "opex_pct": round(o, 2),
            "opex_rial": round(opex_rial, 2),
            "channel_margin_pct": round(m, 2),
            "channel_margin_rial": round(channel_margin_rial, 2),
            "profit_rial": None,
            "margin_pct": None,
        }

    cogs = float(cogs_rial)
    profit_rial = net_price_rial - cogs - opex_rial - channel_margin_rial
    margin_pct = round((profit_rial / net_price_rial) * 100.0, 2) if net_price_rial > 0 else None
    return {
        "price_rial": round(price, 2),
        "discount_pct": round(d, 2),
        "discount_rial": round(discount_rial, 2),
        "net_price_rial": round(net_price_rial, 2),
        "opex_pct": round(o, 2),
        "opex_rial": round(opex_rial, 2),
        "channel_margin_pct": round(m, 2),
        "channel_margin_rial": round(channel_margin_rial, 2),
        "profit_rial": round(profit_rial, 2),
        "margin_pct": margin_pct,
    }


def _extract_usd_rate(sc: dict[str, Any]) -> float:
    usd_info = sc.get("usd_rate") or {}
    for key in ("effective_usd_rate_rial", "saved_usd_rate_rial", "live_usd_rate_rial"):
        val = usd_info.get(key)
        if val is not None:
            try:
                f = float(val)
                if f > 0:
                    return f
            except (TypeError, ValueError):
                pass
    return 0.0


def _lookup_missing_cogs(
    missing_codes: list[str],
    cogs_profile: str,
    warnings: list[str],
) -> dict[str, dict[str, Any]]:
    if not missing_codes:
        return {}
    try:
        from datetime import date
        from app.services import pnl_live_service as pls

        m = pls.master()
        boms = pls._bom_tree()
        purchase_info = pnl_stale_cogs_service._load_purchase_info()
        part_names = pls._part_names()
        part_units = pnl_stale_cogs_service._load_part_units()
        overrides = cogs_override_service.list_active_overrides(profile=cogs_profile)
        res = pnl_stale_cogs_service.analyze_stale_cogs(
            sku_sales={code: {"qty": 1.0, "brands": set(), "channels": set()} for code in missing_codes},
            boms=boms,
            purchase_info=purchase_info,
            part_names=part_names,
            group_of=pls._group_of,
            unit_cost_fallback=m.get("unit_cost") or {},
            as_of=date.today(),
            material_overrides=overrides["materials"],
            sku_overrides=overrides["skus"],
            part_units=part_units,
            semi_finished_overrides=overrides["semi_finished"],
        )
        return {row["code"]: row for row in (res.get("skus") or []) if row.get("code")}
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"محاسبه بهای تمام شده برای {len(missing_codes)} کد بدون فروش اخیر ناموفق بود: {exc}")
        return {}


def _lookup_active_no_cogs_codes(
    codes: list[str],
    warnings: list[str],
    refresh: bool = False,
) -> set[str] | None:
    """شناسایی کدهای بدون بهای تمام‌شده که موجودی مثبت یا فروش در ۲ سال اخیر در راهکاران دارند."""
    if not codes:
        return set()
    cache_key = tuple(sorted(set(codes)))
    now = time.monotonic()
    if not refresh:
        with _active_no_cogs_lock:
            hit = _active_no_cogs_cache.get(cache_key)
            if hit and now - hit[0] < _ACTIVE_NO_COGS_TTL_SECONDS:
                return set(hit[1])

    try:
        from sqlalchemy import text
        from app.database.sqlserver import get_sqlserver_engine

        eng = get_sqlserver_engine()
        active: set[str] = set()
        unique_codes = list(cache_key)
        with eng.connect() as conn:
            fy_row = conn.execute(
                text("SELECT TOP 1 FiscalYearID FROM GNR3.FiscalYear ORDER BY FiscalYearID DESC")
            ).fetchone()
            fy_id = fy_row[0] if fy_row is not None else None

            for i in range(0, len(unique_codes), 300):
                chunk = unique_codes[i : i + 300]
                in_list = ",".join("N'" + c.replace("'", "''") + "'" for c in chunk)
                if fy_id is not None:
                    q_stock = f"""
                        SELECT p.Code
                        FROM LGS3.InventoryVoucherItem vi
                        JOIN LGS3.InventoryVoucher v ON v.InventoryVoucherID = vi.InventoryVoucherRef
                        JOIN LGS3.InventoryVoucherSpecification sp
                          ON sp.InventoryVoucherSpecificationID = v.InventoryVoucherSpecificationRef
                        JOIN LGS3.Part p ON p.PartID = vi.PartRef
                        WHERE p.Code IN ({in_list})
                          AND v.FiscalYearRef = :fy
                          AND v.State <> 3
                          AND sp.TypeOfEffectOnStock = 1
                        GROUP BY p.Code
                        HAVING SUM(CASE WHEN sp.Direction = 1 THEN vi.Quantity ELSE -vi.Quantity END) > 0
                    """
                    for r in conn.execute(text(q_stock), {"fy": fy_id}):
                        active.add(str(r[0]).strip())

                q_sales_2y = f"""
                    SELECT p.Code
                    FROM SLS3.InvoiceItem ii
                    JOIN SLS3.Invoice i ON i.InvoiceID = ii.InvoiceRef
                    JOIN SLS3.Product pr ON pr.ProductID = ii.ProductRef
                    JOIN LGS3.Part p ON p.PartID = pr.PartRef
                    WHERE p.Code IN ({in_list})
                      AND i.Date >= DATEADD(YEAR, -2, GETDATE())
                      AND i.Status IN (2, 11)
                    GROUP BY p.Code
                    HAVING SUM(ii.Quantity) > 0
                """
                for r in conn.execute(text(q_sales_2y)):
                    active.add(str(r[0]).strip())

        with _active_no_cogs_lock:
            _active_no_cogs_cache[cache_key] = (time.monotonic(), set(active))
        return active
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"بررسی موجودی و فروش ۲ سال اخیر کالاهای بدون بهای تمام‌شده ناموفق بود: {exc}")
        return None


def get_overview(
    cogs_profile: str = "cogs",
    refresh: bool = False,
    db: Session | None = None,
) -> dict[str, Any]:
    prof = cogs_override_service._normalize_profile(cogs_profile)
    cp = channel_prices_service.overview(refresh=refresh)
    sc = pnl_stale_cogs_service.get_stale_cogs(period=None, refresh=refresh, profile=prof)

    warnings: list[str] = list(sc.get("warnings") or [])
    errors: list[str] = list(cp.get("errors") or [])

    cogs_map: dict[str, dict[str, Any]] = {
        str(row["code"]).strip(): row
        for row in (sc.get("skus") or [])
        if row.get("code")
    }
    matrix_rows = cp.get("matrix") or []
    missing_codes = [
        str(r["code"]).strip()
        for r in matrix_rows
        if r.get("code") and str(r["code"]).strip() not in cogs_map
    ]
    if missing_codes:
        extra_cogs = _lookup_missing_cogs(missing_codes, prof, warnings)
        for code, row in extra_cogs.items():
            cogs_map.setdefault(code, row)

    usd_rate_rial = _extract_usd_rate(sc)
    items: list[dict[str, Any]] = []
    priced_counts: dict[str, int] = {ch: 0 for ch in VALID_CHANNELS}

    for r in matrix_rows:
        code = str(r.get("code") or "").strip()
        if not code:
            continue
        karamad_rial = r.get("hybrid_karamad_rial")
        rahkaran_rial = r.get("b2b_rial") if r.get("b2b_rial") else r.get("hybrid_rahkaran_rial")
        chain_vals = [float(v) for v in (r.get("chain_prices") or {}).values() if v and float(v) > 0]
        chain_rial = (sum(chain_vals) / len(chain_vals)) if chain_vals else r.get("chain_min_rial")
        online_rial = r.get("internet_rial")
        export_price = r.get("export_price")
        export_rial = (
            round(float(export_price) * float(usd_rate_rial), 2)
            if (export_price and usd_rate_rial and usd_rate_rial > 0)
            else None
        )

        karamad_val = float(karamad_rial) if karamad_rial and float(karamad_rial) > 0 else None
        karamad_cash_val = (
            round(karamad_val * (1.0 - KARAMAD_CASH_DISCOUNT_PCT / 100.0), 2)
            if karamad_val is not None
            else None
        )
        prices = {
            "karamad": karamad_val,
            "karamad_cash": karamad_cash_val,
            "rahkaran": float(rahkaran_rial) if rahkaran_rial and float(rahkaran_rial) > 0 else None,
            "chain": float(chain_rial) if chain_rial and float(chain_rial) > 0 else None,
            "online": float(online_rial) if online_rial and float(online_rial) > 0 else None,
            "export": float(export_rial) if export_rial and float(export_rial) > 0 else None,
        }

        crow = cogs_map.get(code)
        raw_unit_cost = crow.get("unit_cost_m2") if crow else None
        cogs_rial = float(raw_unit_cost) if (raw_unit_cost is not None and float(raw_unit_cost) > 0) else None

        items.append(
            {
                "code": code,
                "name": r.get("name") or (crow.get("name") if crow else "") or "",
                "brand": r.get("brand") or "نامشخص",
                "category": r.get("category") or (crow.get("group") if crow else "") or "سایر",
                "cogs_rial": round(cogs_rial, 2) if cogs_rial is not None else None,
                "cogs_source": crow.get("price_source") if crow else "missing",
                "cogs_alarm": crow.get("alarm_level") if crow else "missing",
                "packaging_rial": r.get("packaging_rial"),
                "packaging_cost_unit": crow.get("packaging_cost_unit") if crow else None,
                "semi_finished_cost_unit": crow.get("semi_finished_cost_unit") if crow else None,
                "sales_qty": crow.get("qty") if crow else 0,
                "prices": prices,
                "b2b_rial": r.get("b2b_rial"),
                "hybrid_rahkaran_rial": r.get("hybrid_rahkaran_rial"),
                "hybrid_karamad_rial": r.get("hybrid_karamad_rial"),
                "chain_prices": r.get("chain_prices") or {},
                "chain_min_rial": r.get("chain_min_rial"),
                "chain_max_rial": r.get("chain_max_rial"),
                "internet_rial": r.get("internet_rial"),
                "export_price": r.get("export_price"),
                "export_currency": r.get("export_currency"),
                "b2b_list_title": (r.get("b2b_list") or {}).get("title") if r.get("b2b_list") else None,
                "hybrid_rahkaran_list_title": (
                    (r.get("hybrid_rahkaran_list") or {}).get("title")
                    if r.get("hybrid_rahkaran_list")
                    else None
                ),
                "hybrid_karamad_source": r.get("hybrid_karamad_source"),
            }
        )

    no_cogs_codes = [it["code"] for it in items if it["cogs_rial"] is None]
    active_no_cogs = _lookup_active_no_cogs_codes(no_cogs_codes, warnings, refresh=refresh)
    inactive_no_cogs_excluded = 0
    if active_no_cogs is not None:
        before_no_cogs = len(no_cogs_codes)
        items = [it for it in items if it["cogs_rial"] is not None or it["code"] in active_no_cogs]
        after_no_cogs = sum(1 for it in items if it["cogs_rial"] is None)
        inactive_no_cogs_excluded = max(0, before_no_cogs - after_no_cogs)

    for it in items:
        for ch, pval in it["prices"].items():
            if pval is not None:
                priced_counts[ch] += 1

    channels = [
        {
            **ch,
            "priced_count": priced_counts[ch["key"]],
        }
        for ch in CHANNEL_DEFS
    ]

    return {
        "status": "success",
        "cogs_profile": prof,
        "generated_at": cp.get("generated_at") or format_jalali_datetime(datetime.now()) or "",
        "sold_from_jalali": cp.get("sold_from_jalali") or channel_prices_service.SOLD_FROM_DATE_JALALI,
        "usd_rate_rial": usd_rate_rial,
        "errors": errors,
        "warnings": warnings,
        "channels": channels,
        "default_opex_pct": dict(DEFAULT_OPEX_PCT),
        "default_channel_margin_pct": dict(DEFAULT_CHANNEL_MARGIN_PCT),
        "inactive_no_cogs_excluded": inactive_no_cogs_excluded,
        "settings": get_settings(db=db),
        "brands": cp.get("brands") or [],
        "categories": cp.get("categories") or [],
        "chain_columns": cp.get("chain_columns") or [],
        "items": items,
    }


def _to_toman(rial: float | None) -> int | None:
    if rial is None:
        return None
    return round(float(rial) / 10.0)


def export_excel(
    cogs_profile: str = "cogs",
    opex_pct: dict[str, Any] | None = None,
    channel_margin_pct: dict[str, Any] | None = None,
    channel_discounts: dict[str, Any] | None = None,
    sku_discounts: dict[str, Any] | None = None,
    brand: str | None = None,
    category: str | None = None,
    search: str | None = None,
    visible_channels: list[str] | None = None,
    db: Session | None = None,
) -> tuple[bytes, str]:
    ov = get_overview(cogs_profile=cogs_profile, refresh=False, db=db)
    stored = ov["settings"]

    eff_opex = _sanitize_opex(opex_pct if opex_pct is not None else stored["opex_pct"])
    eff_margin = _sanitize_channel_margin(
        channel_margin_pct if channel_margin_pct is not None else stored.get("channel_margin_pct")
    )
    eff_ch_disc = _sanitize_discounts(
        channel_discounts if channel_discounts is not None else stored["channel_discounts"]
    )
    eff_sku_disc = _sanitize_discounts(
        sku_discounts if sku_discounts is not None else stored["sku_discounts"]
    )

    vis = [c for c in (visible_channels or []) if c in VALID_CHANNELS]
    if not vis:
        vis = [c["key"] for c in ov["channels"] if c["priced_count"] > 0] or ["karamad", "rahkaran", "chain"]
    ch_labels = {c["key"]: c["label"] for c in CHANNEL_DEFS}

    items = ov["items"]
    if brand and brand != "all":
        items = [it for it in items if it["brand"] == brand]
    if category and category != "all":
        items = [it for it in items if it["category"] == category]
    if search and search.strip():
        q = _norm_search(search)
        items = [
            it
            for it in items
            if q in _norm_search(it["code"])
            or q in _norm_search(it["name"])
            or q in _norm_search(it["brand"])
            or q in _norm_search(it["category"])
        ]

    wb = Workbook()
    header_fill = PatternFill(start_color="0F2B3C", end_color="0F2B3C", fill_type="solid")
    header_font = Font(name="Tahoma", size=10, bold=True, color="E7F3F3")
    body_font = Font(name="Tahoma", size=10, color="111827")
    thin_side = Side(style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    rtl_align = Alignment(horizontal="right", vertical="center")
    num_align = Alignment(horizontal="left", vertical="center")

    def write_sheet(ws, headers: list[str], data_rows: list[list[Any]], num_cols: set[int], pct_cols: set[int]) -> None:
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
                if col_idx in pct_cols:
                    c.alignment = num_align
                    c.number_format = "0.0"
                elif col_idx in num_cols:
                    c.alignment = num_align
                    c.number_format = "#,##0"
                else:
                    c.alignment = rtl_align
        for col_idx in range(1, len(headers) + 1):
            col_letter = get_column_letter(col_idx)
            max_len = max(
                (len(str(ws.cell(row=r, column=col_idx).value or "")) for r in range(1, min(ws.max_row + 1, 500))),
                default=12,
            )
            ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 46)

    # Sheet 1: سود به ریز SKU
    ws1 = wb.active
    ws1.title = "سود به ریز SKU"
    headers1 = ["کد کالا", "نام کالا", "گروه کالا", "برند", "بهای تمام شده (تومان)", "تخفیف دستی SKU (%)"]
    num_cols1 = {5}
    pct_cols1 = {6}
    for ch in vis:
        lbl = ch_labels[ch]
        base_col = len(headers1) + 1
        headers1.extend([
            f"قیمت {lbl} (تومان)",
            f"سود خالص {lbl} (تومان)",
            f"درصد سود {lbl} (%)",
        ])
        num_cols1.update({base_col, base_col + 1})
        pct_cols1.add(base_col + 2)

    group_acc: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "sku_count": 0,
            "with_cogs": 0,
            "cogs_sum": 0.0,
            "channels": {
                ch: {"count": 0, "net_sum": 0.0, "profit_sum": 0.0}
                for ch in vis
            },
        }
    )

    data1: list[list[Any]] = []
    for it in items:
        code = it["code"]
        cat = it["category"] or "سایر"
        sku_disc = eff_sku_disc.get(code)
        cogs_rial = it["cogs_rial"]

        grp = group_acc[cat]
        grp["sku_count"] += 1
        if cogs_rial is not None and cogs_rial > 0:
            grp["with_cogs"] += 1
            grp["cogs_sum"] += cogs_rial

        row_vals: list[Any] = [
            code,
            it["name"],
            cat,
            it["brand"],
            _to_toman(cogs_rial),
            sku_disc,
        ]
        for ch in vis:
            disc = sku_disc if sku_disc is not None else eff_ch_disc.get(ch, 0.0)
            res = compute_channel_profit(
                it["prices"].get(ch),
                cogs_rial,
                eff_opex.get(ch, DEFAULT_OPEX_PCT[ch]),
                disc,
                channel_margin_pct=eff_margin.get(ch, 0.0),
            )
            if res is None:
                row_vals.extend([None, None, None])
            else:
                row_vals.extend([
                    _to_toman(res["price_rial"]),
                    _to_toman(res["profit_rial"]),
                    res["margin_pct"],
                ])
                if res["profit_rial"] is not None and res["net_price_rial"] > 0:
                    ch_acc = grp["channels"][ch]
                    ch_acc["count"] += 1
                    ch_acc["net_sum"] += res["net_price_rial"]
                    ch_acc["profit_sum"] += res["profit_rial"]
        data1.append(row_vals)

    write_sheet(ws1, headers1, data1, num_cols1, pct_cols1)

    # Sheet 2: سود به تفکیک گروه کالا
    ws2 = wb.create_sheet("سود به تفکیک گروه کالا")
    headers2 = ["گروه کالا", "تعداد SKU", "دارای بهای تمام شده", "میانگین بهای تمام شده (تومان)"]
    num_cols2 = {2, 3, 4}
    pct_cols2: set[int] = set()
    for ch in vis:
        lbl = ch_labels[ch]
        base_col = len(headers2) + 1
        headers2.extend([
            f"تعداد {lbl}",
            f"درصد سود گروه {lbl} (%)",
            f"میانگین سود {lbl} (تومان)",
        ])
        num_cols2.update({base_col, base_col + 2})
        pct_cols2.add(base_col + 1)

    data2: list[list[Any]] = []
    for cat_name in sorted(group_acc.keys()):
        g = group_acc[cat_name]
        avg_cogs = (g["cogs_sum"] / g["with_cogs"]) if g["with_cogs"] > 0 else None
        row2: list[Any] = [cat_name, g["sku_count"], g["with_cogs"], _to_toman(avg_cogs)]
        for ch in vis:
            cacc = g["channels"][ch]
            cnt = cacc["count"]
            if cnt > 0 and cacc["net_sum"] > 0:
                margin = round((cacc["profit_sum"] / cacc["net_sum"]) * 100.0, 2)
                avg_profit = _to_toman(cacc["profit_sum"] / cnt)
                row2.extend([cnt, margin, avg_profit])
            else:
                row2.extend([0, None, None])
        data2.append(row2)

    write_sheet(ws2, headers2, data2, num_cols2, pct_cols2)

    buf = BytesIO()
    wb.save(buf)
    today_str = (format_jalali_date(datetime.now()) or "export").replace("/", "-")
    return buf.getvalue(), f"product-profit-{today_str}.xlsx"
