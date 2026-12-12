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

from app.services import pnl_live_service as pls
from app.utils.jalali import format_jalali_date

CACHE_SECONDS = 600
_cache: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
_lock = threading.Lock()

LATEST_PURCHASE_INVOICE_SQL = """
SELECT p.Code AS part, p.Name AS name, x.unit_price, x.inv_date, x.inv_no FROM (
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
) x JOIN LGS3.Part p ON p.PartID = x.PartRef WHERE x.rn = 1
"""


def _as_date(v: Any) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    return v if isinstance(v, date) else None


def _expand_leaves(
    part: str,
    boms: dict[str, dict[int, dict[str, Any]]],
    mult: float = 1.0,
    stack: frozenset[str] = frozenset(),
) -> dict[str, float]:
    """گسترش بازگشتی روش ساخت اصلی کالا به برگ‌های خریدنی و جمع ضرایب مصرف هر برگ."""
    cands = boms.get(part)
    if not cands or part in stack:
        return {part: mult}
    b = sorted(cands.items(), key=lambda kv: (kv[1]["major"], kv[1]["active"], kv[0]))[-1][1]
    root = next((n for n in b["nodes"] if n["parent"] is None), None)
    kids = [n for n in b["nodes"] if root and n["parent"] == root["node"] and not n["ineffective"]]
    if not kids:
        return {part: mult}
    dq = float(b.get("dq") or 1.0) or 1.0
    out: dict[str, float] = defaultdict(float)
    next_stack = stack | {part}
    for n in kids:
        std = float(n["std"] or 0)
        q = std + (float(n["waste"]) if n["waste"] is not None else std * float(n["waste_pct"] or 0) / 100.0)
        child_mult = mult * q / dq
        if child_mult == 0:
            continue
        for lp, lm in _expand_leaves(str(n["part"]).strip(), boms, child_mult, next_stack).items():
            out[lp] += lm
    return dict(out) if out else {part: mult}


def analyze_stale_cogs(
    sku_sales: dict[str, dict[str, Any]],
    boms: dict[str, dict[int, dict[str, Any]]],
    purchase_info: dict[str, dict[str, Any]],
    part_names: dict[str, str],
    group_of: Callable[[str], str],
    unit_cost_fallback: dict[str, float],
    as_of: date,
    days: int = 90,
) -> dict[str, Any]:
    """تحلیل کهنگی تاریخ فاکتور خرید بر حسب SKU و شاخص معکوس اقلام خریدنی قدیمی."""
    sku_rows: list[dict[str, Any]] = []
    stale_mat_acc: dict[str, dict[str, Any]] = {}

    for sku, sdata in sku_sales.items():
        qty = float(sdata.get("qty") or 0)
        if qty <= 0:
            continue

        leaves = _expand_leaves(sku, boms)
        is_bom = sku in boms and not (len(leaves) == 1 and sku in leaves)
        components: list[dict[str, Any]] = []
        material_cost_unit = 0.0
        stale_cost_unit = 0.0
        stale_components = 0
        missing_components = 0

        for lp, mult in leaves.items():
            info = purchase_info.get(lp)
            unit_price = float(info["unit_price"]) if info and info.get("unit_price") else 0.0
            cost_per_unit = mult * unit_price
            material_cost_unit += cost_per_unit
            inv_date = _as_date(info.get("inv_date")) if info else None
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

            components.append({
                "code": lp,
                "name": (info.get("name") if info else None) or part_names.get(lp, ""),
                "qty_per_unit": round(mult, 6),
                "unit_price": round(unit_price, 2),
                "cost_per_unit": round(cost_per_unit, 2),
                "cost_share": 0.0,
                "invoice_date_jalali": format_jalali_date(inv_date) or "",
                "invoice_no": str(info.get("inv_no") or "") if info else "",
                "age_days": age_days,
                "status": status,
            })

        unit_cost_m2 = (
            material_cost_unit * pls.METHOD2_MARKUP
            if material_cost_unit > 0
            else float(unit_cost_fallback.get(sku, 0.0) or 0.0)
        )
        cogs_mrial = qty * unit_cost_m2 * pls.COGS_FACTOR / 1e6
        stale_cost_share = (stale_cost_unit / material_cost_unit) if material_cost_unit > 0 else 0.0
        stale_cogs_mrial = cogs_mrial * stale_cost_share

        for comp in components:
            comp["cost_share"] = round(comp["cost_per_unit"] / material_cost_unit, 4) if material_cost_unit > 0 else 0.0
        components.sort(key=lambda c: (-c["cost_share"], -(c["age_days"] or -1)))

        dated_stale = [c for c in components if c["status"] == "stale" and c["age_days"] is not None]
        dated_all = [c for c in components if c["age_days"] is not None]
        oldest = max(dated_stale or dated_all, key=lambda c: c["age_days"]) if (dated_stale or dated_all) else None

        if stale_components > 0 and stale_cost_share >= 0.5:
            alarm_level = "critical"
        elif stale_components > 0:
            alarm_level = "warning"
        elif missing_components > 0 and material_cost_unit == 0:
            alarm_level = "missing"
        else:
            alarm_level = "ok"

        needs_repricing = stale_components > 0
        sku_name = part_names.get(sku, "")
        brands = sorted(b for b in (sdata.get("brands") or set()) if b)
        channels = sorted(ch for ch in (sdata.get("channels") or set()) if ch)

        sku_rows.append({
            "code": sku,
            "name": sku_name,
            "group": group_of(sku),
            "brands": brands,
            "channels": channels,
            "qty": round(qty),
            "material_cost_unit": round(material_cost_unit, 2),
            "unit_cost_m2": round(unit_cost_m2, 2),
            "cogs_mrial": round(cogs_mrial, 2),
            "stale_cogs_mrial": round(stale_cogs_mrial, 2),
            "stale_cost_share": round(stale_cost_share, 4),
            "total_components": len(leaves),
            "stale_components": stale_components,
            "missing_components": missing_components,
            "is_bom": is_bom,
            "oldest_invoice_jalali": oldest["invoice_date_jalali"] if oldest else "",
            "max_age_days": oldest["age_days"] if oldest else None,
            "alarm_level": alarm_level,
            "needs_repricing": needs_repricing,
            "components": components,
        })

        for comp in components:
            if comp["status"] != "stale":
                continue
            lp = comp["code"]
            impact = qty * comp["cost_per_unit"] * pls.METHOD2_MARKUP * pls.COGS_FACTOR / 1e6
            mat = stale_mat_acc.get(lp)
            if mat is None:
                info = purchase_info.get(lp, {})
                mat = stale_mat_acc[lp] = {
                    "code": lp,
                    "name": comp["name"],
                    "unit_price": round(float(info.get("unit_price") or comp["unit_price"]), 2),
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
            "unit_price": mat["unit_price"],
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
    }
    return {"summary": summary, "skus": sku_rows, "stale_materials": stale_materials}


def _load_purchase_info() -> dict[str, dict[str, Any]]:
    rows = pls._rahkaran_rows(LATEST_PURCHASE_INVOICE_SQL, {})
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        code = str(r["part"]).strip()
        if not code:
            continue
        out[code] = {
            "name": str(r["name"] or "").strip(),
            "unit_price": float(r["unit_price"] or 0),
            "inv_date": _as_date(r["inv_date"]),
            "inv_no": str(r["inv_no"] or "").strip(),
        }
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


def get_stale_cogs(period: str | None = None, days: int = 90, refresh: bool = False) -> dict[str, Any]:
    """گزارش SKUهایی که بهای تمام شده آن‌ها متکی بر فاکتورهای خرید قدیمی‌تر از `days` روز است."""
    p = pls._period(period)
    cache_key = (p["key"], days)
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
    )
    payload = {
        "status": "ready",
        "period": p,
        "periods": pls.periods(),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "warnings": warnings,
        **result,
    }
    with _lock:
        _cache[cache_key] = (time.time(), payload)
    return payload
