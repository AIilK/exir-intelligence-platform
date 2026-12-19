"""تحلیل تاریخ فاکتور خرید بهای تمام شده کالاها (آلارم قیمت‌گذاری مجدد SKU).

بررسی می‌کند که آخرین فاکتور خرید ثبت‌شده در راهکاران برای هر SKU (یا اجزای روش ساخت آن)
چند روز از تاریخ روز فاصله دارد و کالاهایی که قیمت خریدشان قدیمی‌تر از آستانه (پیش‌فرض ۹۰ روز / ۳ ماه)
است را برای بازبینی قیمت‌گذاری فهرست می‌کند.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from datetime import date, datetime
from typing import Any, Callable

from sqlalchemy import text

from app.services import cogs_override_service
from app.services import pnl_live_service as pls
from app.utils.jalali import format_jalali_date

CACHE_SECONDS = 600
UNIT_CACHE_SECONDS = 1800
_cache: dict[tuple[str, int, str], tuple[float, dict[str, Any]]] = {}
_unit_cache: tuple[float, dict[str, str]] | None = None
_lock = threading.Lock()


def invalidate_cache(profile: str | None = None) -> None:
    """پاک‌کردن کش تحلیل بهای تمام شده بلافاصله بعد از ثبت یا حذف قیمت دستی."""
    global _unit_cache
    with _lock:
        if profile is None:
            _cache.clear()
            _unit_cache = None
        else:
            prof = cogs_override_service._normalize_profile(profile)
            for k in [k for k in _cache if k[2] == prof]:
                _cache.pop(k, None)

LATEST_PURCHASE_INVOICE_SQL = """
SELECT p.Code AS part, p.Name AS name, LTRIM(RTRIM(ISNULL(u.Name, N''))) AS unit,
       x.unit_price, x.inv_date, x.inv_no FROM (
  SELECT pi.PartRef,
         ii.Price * CASE WHEN ISNULL(i.OperationalCurrencyExchangeRate, 0) > 0 THEN i.OperationalCurrencyExchangeRate ELSE 1 END
           / NULLIF(ii.MajorUnitQuantity, 0) AS unit_price,
         i.InvoiceDate AS inv_date,
         i.Number AS inv_no,
         ROW_NUMBER() OVER (PARTITION BY pi.PartRef ORDER BY CASE WHEN ii.MajorUnitQuantity > 1 THEN 0 ELSE 1 END,
                            i.InvoiceDate DESC, ii.InvoiceItemID DESC) AS rn
  FROM PRC3.InvoiceItem ii
  JOIN PRC3.Invoice i ON i.InvoiceID = ii.InvoiceRef
  JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = ii.PurchaseItemRef
  WHERE ii.MajorUnitQuantity > 0 AND ii.Price > 0
) x JOIN LGS3.Part p ON p.PartID = x.PartRef
LEFT JOIN GNR3.Unit u ON u.UnitID = p.MajorUnitRef
WHERE x.rn = 1
"""

PART_UNITS_SQL = """
SELECT p.Code AS code, LTRIM(RTRIM(ISNULL(u.Name, N''))) AS unit
FROM LGS3.Part p
LEFT JOIN GNR3.Unit u ON u.UnitID = p.MajorUnitRef
"""


def _as_date(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str) and v.strip():
        try:
            return date.fromisoformat(v.strip()[:10])
        except ValueError:
            return None
    return None


def _classify_component(code: str, via_sub_bom: bool, is_bom: bool) -> str:
    """دسته‌بندی اقلام روش ساخت به پکیجینگ، نیمه‌ساخته یا سایر."""
    c = str(code or "").strip()
    if c.startswith(("3", "416", "125")):
        return "packaging"
    if c.startswith(("2", "8")):
        return "semi_finished"
    if via_sub_bom:
        return "semi_finished"
    if is_bom:
        return "packaging"
    return "other"


def _expand_leaves_detailed(
    part: str,
    boms: dict[str, dict[int, dict[str, Any]]],
    mult: float = 1.0,
    stack: frozenset[str] = frozenset(),
    depth: int = 0,
) -> dict[str, tuple[float, bool]]:
    """گسترش بازگشتی روش ساخت اصلی کالا به برگ‌های خریدنی با ضریب مصرف و پرچم عبور از زیرفرمول نیمه‌ساخته."""
    cands = boms.get(part)
    if not cands or part in stack:
        return {part: (mult, depth > 0)}
    b = sorted(cands.items(), key=lambda kv: (kv[1]["major"], kv[1]["active"], kv[0]))[-1][1]
    root = next((n for n in b["nodes"] if n["parent"] is None), None)
    kids = [n for n in b["nodes"] if root and n["parent"] == root["node"] and not n["ineffective"]]
    if not kids:
        return {part: (mult, depth > 0)}
    dq = float(b.get("dq") or 1.0) or 1.0
    out: dict[str, tuple[float, bool]] = {}
    next_stack = stack | {part}
    for n in kids:
        std = float(n["std"] or 0)
        q = std + (float(n["waste"]) if n["waste"] is not None else std * float(n["waste_pct"] or 0) / 100.0)
        child_mult = mult * q / dq
        if child_mult == 0:
            continue
        for lp, (lm, via_sub) in _expand_leaves_detailed(
            str(n["part"]).strip(), boms, child_mult, next_stack, depth + 1
        ).items():
            prev_mult, prev_via = out.get(lp, (0.0, False))
            out[lp] = (prev_mult + lm, prev_via or via_sub)
    return out if out else {part: (mult, depth > 0)}


def _expand_leaves(
    part: str,
    boms: dict[str, dict[int, dict[str, Any]]],
    mult: float = 1.0,
    stack: frozenset[str] = frozenset(),
) -> dict[str, float]:
    """گسترش بازگشتی روش ساخت اصلی کالا به برگ‌های خریدنی و جمع ضرایب مصرف هر برگ."""
    return {lp: val[0] for lp, val in _expand_leaves_detailed(part, boms, mult, stack, 0).items()}


def _unit_to_kg_divisor(unit: str) -> float:
    u = str(unit or "").strip()
    if "گرم" in u and "کیلو" not in u:
        return 1000.0
    return 1.0


def _direct_bom_children(
    part: str,
    boms: dict[str, dict[int, dict[str, Any]]],
) -> list[tuple[str, float]]:
    """استخراج اجزای مستقیم روش ساخت فعال یک کالا به صورت (کد جزء، ضریب مصرف هر واحد)."""
    cands = boms.get(part)
    if not cands:
        return []
    b = sorted(cands.items(), key=lambda kv: (kv[1]["major"], kv[1]["active"], kv[0]))[-1][1]
    root = next((n for n in b["nodes"] if n["parent"] is None), None)
    kids = [n for n in b["nodes"] if root and n["parent"] == root["node"] and not n["ineffective"]]
    if not kids:
        return []
    dq = float(b.get("dq") or 1.0) or 1.0
    merged: dict[str, float] = {}
    for n in kids:
        cp = str(n["part"]).strip()
        if not cp:
            continue
        std = float(n["std"] or 0)
        q = std + (float(n["waste"]) if n["waste"] is not None else std * float(n["waste_pct"] or 0) / 100.0)
        mult = q / dq
        if mult == 0:
            continue
        merged[cp] = merged.get(cp, 0.0) + mult
    return list(merged.items())


def _is_semi_finished_code(code: str, boms: dict[str, dict[int, dict[str, Any]]]) -> bool:
    c = str(code or "").strip()
    if not c:
        return False
    if c.startswith("8"):
        return True
    return c in boms and not c.startswith(("3", "416", "125"))


def _system_sf_price_per_kg(
    sf_code: str,
    boms: dict[str, dict[int, dict[str, Any]]],
    purchase_info: dict[str, dict[str, Any]],
    mat_ov_map: dict[str, dict[str, Any]],
    divisor: float,
) -> tuple[float, date | None, str, bool]:
    """محاسبه قیمت کیلویی نیمه‌ساخته بر اساس آخرین فاکتور خرید/قیمت مواد و پرچم وجود قیمت دستی در اجزا."""
    leaves = _expand_leaves_detailed(sf_code, boms)
    cost_per_unit = 0.0
    oldest_date: date | None = None
    oldest_inv_no = ""
    has_manual_leaf = False
    for lp, (lm, _) in leaves.items():
        info = purchase_info.get(lp)
        mat_ov = mat_ov_map.get(lp)
        if mat_ov:
            up = float(mat_ov["override_price"])
            dt = _as_date(mat_ov.get("effective_date"))
            inv_no = "دستی"
            has_manual_leaf = True
        else:
            up = float(info["unit_price"]) if info and info.get("unit_price") else 0.0
            dt = _as_date(info.get("inv_date")) if info else None
            inv_no = str(info.get("inv_no") or "") if info else ""
        cost_per_unit += lm * up
        if dt is not None and (oldest_date is None or dt < oldest_date):
            oldest_date = dt
            oldest_inv_no = inv_no
    return round(cost_per_unit * divisor, 2), oldest_date, oldest_inv_no, has_manual_leaf


def analyze_stale_cogs(
    sku_sales: dict[str, dict[str, Any]],
    boms: dict[str, dict[int, dict[str, Any]]],
    purchase_info: dict[str, dict[str, Any]],
    part_names: dict[str, str],
    group_of: Callable[[str], str],
    unit_cost_fallback: dict[str, float],
    as_of: date,
    days: int = 90,
    material_overrides: dict[str, dict[str, Any]] | None = None,
    sku_overrides: dict[str, dict[str, Any]] | None = None,
    part_units: dict[str, str] | None = None,
    semi_finished_overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """تحلیل کهنگی تاریخ فاکتور خرید بر حسب SKU، تفکیک پکیجینگ/نیمه‌ساخته و اعمال قیمت‌های دستی."""
    sku_rows: list[dict[str, Any]] = []
    stale_mat_acc: dict[str, dict[str, Any]] = {}
    sf_catalog_acc: dict[str, dict[str, Any]] = {}
    mat_ov_map = material_overrides or {}
    sku_ov_map = sku_overrides or {}
    sf_ov_map = semi_finished_overrides or {}
    unit_map = part_units or {}

    for sku, sdata in sku_sales.items():
        qty = float(sdata.get("qty") or 0)
        if qty <= 0:
            continue

        direct_kids = _direct_bom_children(sku, boms)
        is_bom = sku in boms and bool(direct_kids)
        components: list[dict[str, Any]] = []
        material_cost_unit = 0.0
        packaging_cost_unit = 0.0
        semi_finished_cost_unit = 0.0
        other_cost_unit = 0.0
        packaging_components = 0
        semi_finished_components = 0
        stale_cost_unit = 0.0
        stale_components = 0
        missing_components = 0

        leaf_acc: dict[str, tuple[float, bool]] = {}
        overridden_sf_children: list[tuple[str, float]] = []
        sku_sf_rows: list[dict[str, Any]] = []

        if direct_kids:
            for cp, cmult in direct_kids:
                if _is_semi_finished_code(cp, boms):
                    sf_unit = (unit_map.get(cp) or (str(purchase_info.get(cp, {}).get("unit") or ""))).strip().rstrip(".")
                    divisor = _unit_to_kg_divisor(sf_unit)
                    sys_per_kg, _, _, has_manual_leaf = _system_sf_price_per_kg(
                        cp, boms, purchase_info, mat_ov_map, divisor
                    )
                    sf_ov = sf_ov_map.get(cp)
                    sf_name = part_names.get(cp, "") or (sf_ov.get("part_name", "") if sf_ov else "")
                    if sf_ov:
                        eff_per_kg = float(sf_ov["override_price"])
                        sf_source = "manual"
                        sf_usd = sf_ov.get("usd_price")
                        sf_rate = sf_ov.get("usd_rate_rial")
                        sf_meta: dict[str, Any] | None = {
                            "id": sf_ov.get("id"),
                            "note": sf_ov.get("note") or "",
                            "updated_by": sf_ov.get("updated_by") or "",
                            "effective_date_jalali": sf_ov.get("effective_date_jalali") or "",
                            "usd_price": sf_usd,
                            "usd_rate_rial": sf_rate,
                        }
                        overridden_sf_children.append((cp, cmult))
                    else:
                        eff_per_kg = sys_per_kg
                        sf_source = "manual_components" if has_manual_leaf else "rahkaran"
                        sf_usd = None
                        sf_rate = None
                        sf_meta = None
                        for lp, (lm, via_sub) in _expand_leaves_detailed(
                            cp, boms, cmult, frozenset({sku}), 1
                        ).items():
                            prev_m, prev_v = leaf_acc.get(lp, (0.0, False))
                            leaf_acc[lp] = (prev_m + lm, prev_v or via_sub)

                    qty_kg = cmult / divisor
                    sku_sf_rows.append({
                        "code": cp,
                        "name": sf_name,
                        "unit": sf_unit,
                        "qty_per_sku": round(cmult, 6),
                        "qty_kg": round(qty_kg, 6),
                        "price_per_kg_rial": round(eff_per_kg, 2),
                        "system_price_per_kg_rial": sys_per_kg,
                        "cost_per_sku": round(qty_kg * eff_per_kg, 2),
                        "price_source": sf_source,
                        "usd_price": sf_usd,
                        "usd_rate_rial": sf_rate,
                        "override_meta": sf_meta,
                    })
                else:
                    for lp, (lm, via_sub) in _expand_leaves_detailed(
                        cp, boms, cmult, frozenset({sku}), 1
                    ).items():
                        prev_m, prev_v = leaf_acc.get(lp, (0.0, False))
                        leaf_acc[lp] = (prev_m + lm, prev_v or via_sub)
        else:
            leaf_acc = {sku: (1.0, False)}

        for sf_code, cmult in overridden_sf_children:
            sf_ov = sf_ov_map[sf_code]
            sf_unit = (unit_map.get(sf_code) or (str(purchase_info.get(sf_code, {}).get("unit") or ""))).strip().rstrip(".")
            divisor = _unit_to_kg_divisor(sf_unit)
            sys_per_kg, _, _, _ = _system_sf_price_per_kg(sf_code, boms, purchase_info, mat_ov_map, divisor)
            eff_per_kg = float(sf_ov["override_price"])
            unit_price = eff_per_kg / divisor
            system_unit_price = sys_per_kg / divisor
            cost_per_unit = (cmult / divisor) * eff_per_kg
            inv_date = _as_date(sf_ov.get("effective_date"))
            age_days = (as_of - inv_date).days if inv_date is not None else None
            if age_days is None:
                status = "missing"
                missing_components += 1
            elif age_days >= days:
                status = "stale"
                stale_components += 1
                stale_cost_unit += cost_per_unit
            else:
                status = "fresh"

            semi_finished_components += 1
            semi_finished_cost_unit += cost_per_unit
            material_cost_unit += cost_per_unit
            override_meta = {
                "id": sf_ov.get("id"),
                "note": sf_ov.get("note") or "",
                "updated_by": sf_ov.get("updated_by") or "",
                "effective_date_jalali": sf_ov.get("effective_date_jalali") or (format_jalali_date(inv_date) or ""),
                "usd_price": sf_ov.get("usd_price"),
                "usd_rate_rial": sf_ov.get("usd_rate_rial"),
            }
            components.append({
                "code": sf_code,
                "name": part_names.get(sf_code, "") or (sf_ov.get("part_name") or ""),
                "unit": sf_unit,
                "category": "semi_finished",
                "qty_per_unit": round(cmult, 6),
                "unit_price": round(unit_price, 4),
                "system_unit_price": round(system_unit_price, 4),
                "price_source": "manual",
                "override_meta": override_meta,
                "cost_per_unit": round(cost_per_unit, 2),
                "cost_share": 0.0,
                "invoice_date_jalali": format_jalali_date(inv_date) or "",
                "invoice_no": "دستی",
                "age_days": age_days,
                "status": status,
            })

        for lp, (mult, via_sub_bom) in leaf_acc.items():
            category = _classify_component(lp, via_sub_bom, is_bom)
            if category == "packaging":
                packaging_components += 1
            elif category == "semi_finished":
                semi_finished_components += 1

            info = purchase_info.get(lp)
            system_unit_price = float(info["unit_price"]) if info and info.get("unit_price") else 0.0
            mat_ov = mat_ov_map.get(lp)

            if mat_ov:
                unit_price = float(mat_ov["override_price"])
                inv_date = _as_date(mat_ov.get("effective_date"))
                price_source = "manual"
                override_meta = {
                    "id": mat_ov.get("id"),
                    "note": mat_ov.get("note") or "",
                    "updated_by": mat_ov.get("updated_by") or "",
                    "effective_date_jalali": mat_ov.get("effective_date_jalali") or (format_jalali_date(inv_date) or ""),
                    "usd_price": mat_ov.get("usd_price"),
                    "usd_rate_rial": mat_ov.get("usd_rate_rial"),
                }
            else:
                unit_price = system_unit_price
                inv_date = _as_date(info.get("inv_date")) if info else None
                price_source = "rahkaran" if info and unit_price > 0 else "missing"
                override_meta = None

            cost_per_unit = mult * unit_price
            material_cost_unit += cost_per_unit
            if category == "packaging":
                packaging_cost_unit += cost_per_unit
            elif category == "semi_finished":
                semi_finished_cost_unit += cost_per_unit
            else:
                other_cost_unit += cost_per_unit

            age_days = (as_of - inv_date).days if inv_date is not None else None
            if age_days is None:
                status = "missing"
                missing_components += 1
            elif age_days >= days:
                status = "stale"
                stale_components += 1
                stale_cost_unit += cost_per_unit
            else:
                status = "fresh"

            raw_unit = unit_map.get(lp) or (str(info.get("unit") or "") if info else "")
            comp_unit = raw_unit.strip().rstrip(".")

            components.append({
                "code": lp,
                "name": (info.get("name") if info else None) or part_names.get(lp, ""),
                "unit": comp_unit,
                "category": category,
                "qty_per_unit": round(mult, 6),
                "unit_price": round(unit_price, 2),
                "system_unit_price": round(system_unit_price, 2),
                "price_source": price_source,
                "override_meta": override_meta,
                "cost_per_unit": round(cost_per_unit, 2),
                "cost_share": 0.0,
                "invoice_date_jalali": format_jalali_date(inv_date) or "",
                "invoice_no": "دستی" if price_source == "manual" else (str(info.get("inv_no") or "") if info else ""),
                "age_days": age_days,
                "status": status,
            })

        system_unit_cost_m2 = (
            material_cost_unit * pls.METHOD2_MARKUP
            if material_cost_unit > 0
            else float(unit_cost_fallback.get(sku, 0.0) or 0.0)
        )
        sku_ov = sku_ov_map.get(sku)

        for comp in components:
            comp["cost_share"] = round(comp["cost_per_unit"] / material_cost_unit, 4) if material_cost_unit > 0 else 0.0
        components.sort(key=lambda c: (-c["cost_share"], -(c["age_days"] or -1)))

        dated_stale = [c for c in components if c["status"] == "stale" and c["age_days"] is not None]
        dated_all = [c for c in components if c["age_days"] is not None]
        oldest = max(dated_stale or dated_all, key=lambda c: c["age_days"]) if (dated_stale or dated_all) else None

        if sku_ov:
            unit_cost_m2 = float(sku_ov["override_price"])
            sku_eff_date = _as_date(sku_ov.get("effective_date"))
            sku_age = (as_of - sku_eff_date).days if sku_eff_date is not None else 0
            sku_price_source = "manual"
            sku_override_meta = {
                "id": sku_ov.get("id"),
                "note": sku_ov.get("note") or "",
                "updated_by": sku_ov.get("updated_by") or "",
                "effective_date_jalali": sku_ov.get("effective_date_jalali") or (format_jalali_date(sku_eff_date) or ""),
            }
            if sku_age < days:
                stale_cost_share = 0.0
                alarm_level = "ok"
                needs_repricing = False
            else:
                stale_cost_share = 1.0
                alarm_level = "critical"
                needs_repricing = True
        else:
            unit_cost_m2 = system_unit_cost_m2
            sku_price_source = (
                "manual_components"
                if any(c["price_source"] == "manual" for c in components)
                else "rahkaran"
            )
            sku_override_meta = None
            stale_cost_share = (stale_cost_unit / material_cost_unit) if material_cost_unit > 0 else 0.0
            if stale_components > 0 and stale_cost_share >= 0.5:
                alarm_level = "critical"
            elif stale_components > 0:
                alarm_level = "warning"
            elif missing_components > 0 and material_cost_unit == 0:
                alarm_level = "missing"
            else:
                alarm_level = "ok"
            needs_repricing = stale_components > 0

        cogs_mrial = qty * unit_cost_m2 * pls.COGS_FACTOR / 1e6
        stale_cogs_mrial = cogs_mrial * stale_cost_share
        sku_name = part_names.get(sku, "")
        sku_group = group_of(sku)
        brands = sorted(b for b in (sdata.get("brands") or set()) if b)
        channels = sorted(ch for ch in (sdata.get("channels") or set()) if ch)

        sku_rows.append({
            "code": sku,
            "name": sku_name,
            "group": sku_group,
            "brands": brands,
            "channels": channels,
            "qty": round(qty),
            "material_cost_unit": round(material_cost_unit, 2),
            "packaging_cost_unit": round(packaging_cost_unit, 2),
            "semi_finished_cost_unit": round(semi_finished_cost_unit, 2),
            "other_cost_unit": round(other_cost_unit, 2),
            "packaging_components": packaging_components,
            "semi_finished_components": semi_finished_components,
            "semi_finished_codes": sku_sf_rows,
            "unit_cost_m2": round(unit_cost_m2, 2),
            "system_unit_cost_m2": round(system_unit_cost_m2, 2),
            "price_source": sku_price_source,
            "override_meta": sku_override_meta,
            "cogs_mrial": round(cogs_mrial, 2),
            "stale_cogs_mrial": round(stale_cogs_mrial, 2),
            "stale_cost_share": round(stale_cost_share, 4),
            "total_components": len(components),
            "stale_components": stale_components,
            "missing_components": missing_components,
            "is_bom": is_bom,
            "oldest_invoice_jalali": (
                sku_override_meta["effective_date_jalali"]
                if sku_ov and sku_override_meta
                else (oldest["invoice_date_jalali"] if oldest else "")
            ),
            "max_age_days": (
                ((as_of - _as_date(sku_ov.get("effective_date"))).days if _as_date(sku_ov.get("effective_date")) else 0)
                if sku_ov
                else (oldest["age_days"] if oldest else None)
            ),
            "alarm_level": alarm_level,
            "needs_repricing": needs_repricing,
            "components": components,
        })

        for sf in sku_sf_rows:
            sf_code = sf["code"]
            cat = sf_catalog_acc.get(sf_code)
            if cat is None:
                cat = sf_catalog_acc[sf_code] = {
                    "code": sf_code,
                    "name": sf["name"],
                    "unit": sf["unit"],
                    "price_per_kg_rial": sf["price_per_kg_rial"],
                    "system_price_per_kg_rial": sf["system_price_per_kg_rial"],
                    "price_source": sf["price_source"],
                    "usd_price": sf["usd_price"],
                    "usd_rate_rial": sf["usd_rate_rial"],
                    "override_meta": sf["override_meta"],
                    "skus": [],
                }
            cat["skus"].append({
                "code": sku,
                "name": sku_name,
                "group": sku_group,
                "brands": brands,
                "qty_per_sku": sf["qty_per_sku"],
                "qty_kg": sf["qty_kg"],
                "packaging_cost_unit": round(packaging_cost_unit, 2),
                "semi_finished_cost_unit": round(semi_finished_cost_unit, 2),
                "unit_cost_m2": round(unit_cost_m2, 2),
            })

        for comp in components:
            if comp["status"] != "stale":
                continue
            lp = comp["code"]
            impact = qty * comp["cost_per_unit"] * pls.METHOD2_MARKUP * pls.COGS_FACTOR / 1e6
            mat = stale_mat_acc.get(lp)
            if mat is None:
                mat = stale_mat_acc[lp] = {
                    "code": lp,
                    "name": comp["name"],
                    "category": comp["category"],
                    "unit_price": comp["unit_price"],
                    "system_unit_price": comp["system_unit_price"],
                    "price_source": comp["price_source"],
                    "invoice_date_jalali": comp["invoice_date_jalali"],
                    "invoice_no": comp["invoice_no"],
                    "age_days": comp["age_days"],
                    "cogs_impact_mrial": 0.0,
                    "_skus": {},
                }
            mat["cogs_impact_mrial"] += impact
            prev_imp = mat["_skus"].get(sku, (sku_name, 0.0))[1]
            mat["_skus"][sku] = (sku_name, prev_imp + impact)

    sku_rows.sort(key=lambda r: (-int(r["needs_repricing"]), -r["stale_cogs_mrial"], -r["cogs_mrial"]))

    stale_materials: list[dict[str, Any]] = []
    for mat in stale_mat_acc.values():
        affected = sorted(
            ({"code": k, "name": v[0], "cogs_impact_mrial": round(v[1], 2)} for k, v in mat["_skus"].items()),
            key=lambda x: -x["cogs_impact_mrial"],
        )
        stale_materials.append({
            "code": mat["code"],
            "name": mat["name"],
            "category": mat["category"],
            "unit_price": mat["unit_price"],
            "system_unit_price": mat["system_unit_price"],
            "price_source": mat["price_source"],
            "invoice_date_jalali": mat["invoice_date_jalali"],
            "invoice_no": mat["invoice_no"],
            "age_days": mat["age_days"],
            "affected_sku_count": len(affected),
            "cogs_impact_mrial": round(mat["cogs_impact_mrial"], 2),
            "affected_skus": affected[:10],
        })
    stale_materials.sort(key=lambda m: -m["cogs_impact_mrial"])

    total_cogs = sum(r["cogs_mrial"] for r in sku_rows)
    alarm_skus = [r for r in sku_rows if r["needs_repricing"]]
    critical_skus = [r for r in alarm_skus if r["alarm_level"] == "critical"]
    warning_skus = [r for r in alarm_skus if r["alarm_level"] == "warning"]
    ok_skus = [r for r in sku_rows if r["alarm_level"] == "ok"]
    alarm_cogs = sum(r["cogs_mrial"] for r in alarm_skus)
    stale_weighted_cogs = sum(r["stale_cogs_mrial"] for r in alarm_skus)

    semi_finished_catalog: list[dict[str, Any]] = []
    for cat in sf_catalog_acc.values():
        skus_sorted = sorted(cat["skus"], key=lambda x: (-x["qty_kg"], x["code"]))
        semi_finished_catalog.append({
            "code": cat["code"],
            "name": cat["name"],
            "unit": cat["unit"],
            "sku_count": len(skus_sorted),
            "price_per_kg_rial": cat["price_per_kg_rial"],
            "system_price_per_kg_rial": cat["system_price_per_kg_rial"],
            "price_source": cat["price_source"],
            "usd_price": cat["usd_price"],
            "usd_rate_rial": cat["usd_rate_rial"],
            "override_meta": cat["override_meta"],
            "skus": skus_sorted,
        })
    semi_finished_catalog.sort(key=lambda x: (-x["sku_count"], x["code"]))

    summary = {
        "as_of_jalali": format_jalali_date(as_of) or "",
        "threshold_days": days,
        "total_skus": len(sku_rows),
        "alarm_skus": len(alarm_skus),
        "critical_skus": len(critical_skus),
        "warning_skus": len(warning_skus),
        "ok_skus": len(ok_skus),
        "total_cogs_mrial": round(total_cogs, 2),
        "alarm_cogs_mrial": round(alarm_cogs, 2),
        "stale_weighted_cogs_mrial": round(stale_weighted_cogs, 2),
        "stale_cogs_ratio": round(stale_weighted_cogs / total_cogs, 4) if total_cogs > 0 else 0.0,
        "stale_materials_count": len(stale_materials),
        "manual_overrides_count": len(mat_ov_map) + len(sku_ov_map) + len(sf_ov_map),
    }
    return {
        "summary": summary,
        "skus": sku_rows,
        "stale_materials": stale_materials,
        "semi_finished_catalog": semi_finished_catalog,
    }


def _load_purchase_info() -> dict[str, dict[str, Any]]:
    rows = pls._rahkaran_rows(LATEST_PURCHASE_INVOICE_SQL, {})
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        code = str(r["part"]).strip()
        if not code:
            continue
        out[code] = {
            "name": str(r["name"] or "").strip(),
            "unit": str(r.get("unit") or "").strip().rstrip("."),
            "unit_price": float(r["unit_price"] or 0),
            "inv_date": _as_date(r["inv_date"]),
            "inv_no": str(r["inv_no"] or "").strip(),
        }
    return out


def _load_part_units() -> dict[str, str]:
    global _unit_cache
    with _lock:
        if _unit_cache and time.time() - _unit_cache[0] < UNIT_CACHE_SECONDS:
            return _unit_cache[1]
    try:
        rows = pls._rahkaran_rows(PART_UNITS_SQL, {})
        out: dict[str, str] = {}
        for r in rows:
            code = str(r["code"] or "").strip()
            unit = str(r["unit"] or "").strip().rstrip(".")
            if code and unit:
                out[code] = unit
    except Exception:  # noqa: BLE001
        return {}
    with _lock:
        _unit_cache = (time.time(), out)
    return out


def _collect_sku_sales(p: dict[str, Any], m: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    sku_sales: dict[str, dict[str, Any]] = defaultdict(lambda: {"qty": 0.0, "brands": set(), "channels": set()})
    warnings: list[str] = []
    a, b = p["from"], p["to"]
    has_channel_map = bool(m.get("channel"))

    # ۱. راهکاران (B2B و صادرات)
    try:
        for r in pls._rahkaran_rows(pls.QTY_SQL, {"a": a, "b": b}):
            dl = str(r["dl"]).strip()
            ch = m["channel"].get(dl)
            if has_channel_map and ch not in ("b2b", "export"):
                continue
            if ch != "export" and pls._is_b2b_excluded(r.get("dl_title"), ch):
                continue
            part = pls._code(r["part"])
            if not part:
                continue
            q = float(r["qty"] or 0)
            br = m["brand"].get(dl) or m["product_brand"].get(part) or "Other"
            ch_label = "صادرات" if ch == "export" else ("B2B" if ch == "b2b" else "راهکاران")
            entry = sku_sales[part]
            entry["qty"] += q
            entry["brands"].add(br)
            entry["channels"].add(ch_label)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"خواندن فروش تعدادی راهکاران (B2B/صادرات) ناموفق بود: {exc}")

    # ۲. کارآمد (هیبرید)
    try:
        with pls._karamad().connect() as c:
            hrows = [dict(r) for r in c.execute(text(pls.HYBRID_SQL), {"a": a, "b": b}).mappings().all()]
        for r in hrows:
            part = pls._code(r["goods"])
            if not part:
                continue
            q = float(r["qty"] or 0)
            br = pls._brand(r["brand"]) or m["product_brand"].get(part) or "Other"
            entry = sku_sales[part]
            entry["qty"] += q
            entry["brands"].add(br)
            entry["channels"].add("هیبرید")
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"خواندن فروش تعدادی کارآمد (هیبرید) ناموفق بود: {exc}")

    return {k: v for k, v in sku_sales.items() if v["qty"] > 0}, warnings


def get_stale_cogs(
    period: str | None = None,
    days: int = 90,
    refresh: bool = False,
    profile: str = "cogs",
) -> dict[str, Any]:
    """گزارش SKUهایی که بهای تمام شده آن‌ها متکی بر فاکتورهای خرید قدیمی‌تر از `days` روز است."""
    p = pls._period(period)
    prof = cogs_override_service._normalize_profile(profile)
    cache_key = (p["key"], days, prof)
    if not refresh:
        with _lock:
            hit = _cache.get(cache_key)
            if hit and time.time() - hit[0] < CACHE_SECONDS:
                return hit[1]

    m = pls.master()
    sku_sales, warnings = _collect_sku_sales(p, m)
    if not sku_sales and len(warnings) >= 2:
        raise RuntimeError(" | ".join(warnings))

    boms = pls._bom_tree()
    purchase_info = _load_purchase_info()
    part_names = pls._part_names()
    part_units = _load_part_units()
    overrides = cogs_override_service.list_active_overrides(profile=prof)
    as_of = date.today()
    result = analyze_stale_cogs(
        sku_sales=sku_sales,
        boms=boms,
        purchase_info=purchase_info,
        part_names=part_names,
        group_of=pls._group_of,
        unit_cost_fallback=m.get("unit_cost") or {},
        as_of=as_of,
        days=days,
        material_overrides=overrides["materials"],
        sku_overrides=overrides["skus"],
        part_units=part_units,
        semi_finished_overrides=overrides["semi_finished"],
    )
    payload = {
        "status": "ready",
        "profile": prof,
        "period": p,
        "periods": pls.periods(),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "warnings": warnings,
        "usd_rate": cogs_override_service.get_usd_rate(profile=prof),
        **result,
    }
    with _lock:
        _cache[cache_key] = (time.time(), payload)
    return payload


def get_sku_components_for_allocation(
    sku_code: str,
    period: str | None = None,
    profile: str = "cogs",
) -> list[dict[str, Any]]:
    """استخراج اجزای روش ساخت یک SKU با قیمت‌های موثر فعلی برای تسهیم نیمه‌ساخته."""
    sku = str(sku_code or "").strip()
    if not sku:
        return []
    prof = cogs_override_service._normalize_profile(profile)
    data = get_stale_cogs(period=period, profile=prof)
    for row in data.get("skus", []):
        if row["code"] == sku:
            return list(row.get("components") or [])

    boms = pls._bom_tree()
    purchase_info = _load_purchase_info()
    part_names = pls._part_names()
    part_units = _load_part_units()
    overrides = cogs_override_service.list_active_overrides(profile=prof)
    res = analyze_stale_cogs(
        sku_sales={sku: {"qty": 1.0, "brands": set(), "channels": set()}},
        boms=boms,
        purchase_info=purchase_info,
        part_names=part_names,
        group_of=pls._group_of,
        unit_cost_fallback={},
        as_of=date.today(),
        material_overrides=overrides["materials"],
        sku_overrides=overrides["skus"],
        part_units=part_units,
        semi_finished_overrides=overrides["semi_finished"],
    )
    rows = res.get("skus") or []
    return list(rows[0].get("components") or []) if rows else []
