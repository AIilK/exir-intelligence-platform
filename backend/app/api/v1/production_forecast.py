"""Authenticated API for the production forecast workspace."""
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.auth.guard import require_admin
from app.core.config import settings
from app.services import mrp_supplier_claims_service as supplier_claims
from app.services import production_forecast as service

router = APIRouter(prefix="/forecast", tags=["production forecast"], default_response_class=JSONResponse)
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك‌", "01234567890123456789یک ")


class DistributorOverrideIn(BaseModel):
    key: str = Field(..., min_length=1, max_length=160)
    months: dict[str, float] = Field(default_factory=dict)
    note: str = Field("", max_length=240)


class PlannedEventIn(BaseModel):
    month: str = Field(..., pattern=r"^\d{4}/(0[1-9]|1[0-2])$")
    type: Literal["promotion", "price_hike", "event"] = "promotion"
    channel: Literal["all", "hybrid", "b2b"] = "all"
    scope: str = Field("همه", max_length=80)
    expected_lift_pct: float = Field(0.0, ge=-80.0, le=300.0)
    apply_to_forecast: bool = False
    note: str = Field("", max_length=240)


class BatchSizeIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=60)
    batch_size: float = Field(..., gt=0.0, le=1e9)
    note: str = Field("", max_length=240)


class BatchSizeBulkIn(BaseModel):
    items: list[BatchSizeIn] = Field(default_factory=list)
    replace: bool = False


def norm(value):
    return str(value or "").translate(DIGITS).lower().strip()


def data(scope: str = "18m"):
    plan = service.snapshot("plan")
    if not plan:
        raise HTTPException(503, "هنوز برنامهٔ تولید منتشر نشده است.")
    return service.apply_production_scope(service.effective_plan(plan), scope)


@router.get("/overview")
def overview(scope: Literal["12m", "18m", "all"] = "18m"):
    plan = data(scope)
    base = plan["overview"]
    hz = service.overview_horizons(plan)
    econ_map = service.sku_unit_economics([p["code"] for p in plan["products"]])
    return {
        **base,
        "totals": {**base["totals"], **hz["safety_totals"]},
        "horizons": hz["horizons"],
        "production_by_horizon": hz["production_by_horizon"],
        "margin_alerts": service.summarize_margin_alerts(plan["products"], econ_map),
        "external": service.external_with_live_usd(),
        "jobs": {"plan": service.status("refresh"), "market": service.status("market")},
        "scheduler": {"enabled": settings.forecast_refresh_enabled, "plan_hour": "06:15",
                      "market_hour": "09:15", "market_day": "شنبه", "month_close_day": 3},
    }


@router.get("/categories")
def categories(period: Literal["monthly", "quarterly", "annual"] = "monthly",
               selected: str = Query("", max_length=12),
               scope: Literal["12m", "18m", "all"] = "18m"):
    try:
        return service.category_production(data(scope), period, selected)
    except ValueError:
        raise HTTPException(422, "بازهٔ انتخاب‌شده در پیش‌بینی منتشرشده وجود ندارد.")


def _filtered_products(mode: str, horizon: int, query: str, scope: str = "18m", sort: str = ""):
    if horizon not in service.HORIZONS:
        raise HTTPException(422, "افق باید ۱، ۲، ۳، ۴، ۶ یا ۱۲ ماه باشد.")
    plan = data(scope)
    months = sorted(plan["overview"]["months"])
    seasonality = plan["overview"].get("seasonality")
    needle = norm(query)
    matched = [row for row in plan["products"] if not needle or
               needle in norm(" ".join(str(row.get(k) or "") for k in ("code", "name", "brand", "category")))]
    econ_map = service.sku_unit_economics([row["code"] for row in matched])
    rows = []
    for row in matched:
        hz = {k: v for k, v in service.product_horizons(row, months, seasonality=seasonality).items() if k != "monthly_breakdown"}
        total_stock = round(float(row.get("factory_stock_1_4") or 0.0) + float(row.get("branch_stock") or 0.0), 1)
        gross_target = round(float(hz.get(f"demand_{horizon}") or 0.0) + float(hz.get(f"safety_{horizon}") or 0.0), 1)
        econ = service.enrich_product_economics(row, econ_map.get(str(row["code"])))
        rows.append({**row, **hz, **econ, "total_stock": total_stock, f"gross_target_{horizon}": gross_target})

    if mode == "all":
        rows = [row for row in rows if not row.get("scope_excluded") and (row.get("has_forecast") or needle)]
        default_sort = lambda row: row.get(f"demand_{horizon}") or 0.0
    elif mode == "inventory":
        default_sort = lambda row: row.get("total_stock") or 0.0
    elif mode == "overstock":
        rows = [row for row in rows if (row.get("overstock_units") or 0) > 0]
        default_sort = lambda row: row.get("overstock_units") or 0.0
    elif mode == "dead":
        rows = [row for row in rows if row.get("health_status") == "dead"]
        default_sort = lambda row: row.get("total_stock") or 0.0
    elif mode == "rebalance":
        rows = [row for row in rows if row.get("health_status") == "rebalance"]
        default_sort = lambda row: row.get("rebalance_qty") or 0.0
    elif mode == "negative_margin":
        rows = [row for row in rows if not row.get("scope_excluded") and row.get("margin_alarm") in ("negative", "channel_negative")]
        default_sort = lambda row: -(row.get("margin_pct") if row.get("margin_pct") is not None else 9999.0)
    else:
        field = {"production": f"production_need_{horizon}", "demand": f"demand_{horizon}", "safety": f"safety_{horizon}"}[mode]
        rows = [row for row in rows if row[field] > 0 or (needle and not row.get("scope_excluded"))]
        default_sort = lambda row: row.get(field) or 0.0

    if sort == "cover":
        rows.sort(key=lambda row: (float(row.get("stock_cover_months") if row.get("stock_cover_months") is not None else 9999), -(row.get(f"demand_{horizon}") or 0.0)))
    elif sort == "margin_asc":
        rows.sort(key=lambda row: (row.get("margin_pct") is None, row.get("margin_pct") if row.get("margin_pct") is not None else 9999.0, -(row.get(f"demand_{horizon}") or 0.0)))
    elif sort == "cogs":
        rows.sort(key=lambda row: row.get("cogs_unit_toman") or 0.0, reverse=True)
    elif sort in ("need", "demand", "gross_target", "safety", "inventory"):
        sort_map = {
            "need": lambda row: row.get(f"production_need_{horizon}") or 0.0,
            "demand": lambda row: row.get(f"demand_{horizon}") or 0.0,
            "gross_target": lambda row: row.get(f"gross_target_{horizon}") or 0.0,
            "safety": lambda row: row.get(f"safety_{horizon}") or 0.0,
            "inventory": lambda row: row.get("total_stock") or 0.0,
        }
        rows.sort(key=sort_map[sort], reverse=True)
    else:
        rows.sort(key=default_sort, reverse=True)

    rev_sum = 0.0
    cogs_sum = 0.0
    unweighted_margins = []
    for r in rows:
        sell_t = r.get("sell_price_toman")
        cogs_t = r.get("cogs_unit_toman")
        mp = r.get("margin_pct")
        if mp is not None:
            unweighted_margins.append(float(mp))
        d_qty = max(0.0, float(r.get(f"demand_{horizon}") or 0.0))
        if d_qty > 0 and sell_t and cogs_t:
            rev_sum += d_qty * float(sell_t)
            cogs_sum += d_qty * float(cogs_t)
    weighted_margin_pct = (
        round(((rev_sum - cogs_sum) / rev_sum) * 100.0, 1)
        if rev_sum > 0
        else (round(sum(unweighted_margins) / len(unweighted_margins), 1) if unweighted_margins else None)
    )

    summary = {
        "demand": round(sum(float(r.get(f"demand_{horizon}") or 0.0) for r in rows), 1),
        "safety": round(sum(float(r.get(f"safety_{horizon}") or 0.0) for r in rows), 1),
        "gross_target": round(sum(float(r.get(f"gross_target_{horizon}") or 0.0) for r in rows), 1),
        "inventory": round(sum(float(r.get("total_stock") or 0.0) for r in rows), 1),
        "production_need": round(sum(float(r.get(f"production_need_{horizon}") or 0.0) for r in rows), 1),
        "negative_margin_skus": sum(1 for r in rows if r.get("margin_alarm") in ("negative", "channel_negative")),
        "weighted_margin_pct": weighted_margin_pct,
    }
    return months, rows, summary


@router.get("/products")
def products(mode: Literal["all", "production", "inventory", "demand", "safety", "overstock", "dead", "rebalance", "negative_margin"] = "all",
             horizon: int = Query(4), query: str = Query("", max_length=80),
             scope: Literal["12m", "18m", "all"] = "18m",
             sort: Literal["", "need", "demand", "gross_target", "safety", "inventory", "cover", "margin_asc", "cogs"] = "",
             offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)):
    _, rows, summary = _filtered_products(mode, horizon, query, scope=scope, sort=sort)
    return {"total": len(rows), "summary": summary, "rows": rows[offset:offset + limit]}


@router.get("/products/export")
def export_products(mode: Literal["all", "production", "inventory", "demand", "safety", "overstock", "dead", "rebalance", "negative_margin"] = "all",
                    horizon: int = Query(4), query: str = Query("", max_length=80),
                    scope: Literal["12m", "18m", "all"] = "18m",
                    sort: Literal["", "need", "demand", "gross_target", "safety", "inventory", "cover", "margin_asc", "cogs"] = ""):
    months, rows, summary = _filtered_products(mode, horizon, query, scope=scope, sort=sort)
    return {"months": months, "mode": mode, "horizon": horizon, "scope": scope, "total": len(rows), "summary": summary, "rows": rows}


@router.get("/products/{code}")
def product(code: str):
    plan = data()
    record = next((row for row in plan["products"] if row["code"] == code), None)
    if record is None:
        raise HTTPException(404, "کالا پیدا نشد.")
    months = sorted(plan["overview"]["months"])
    hz = service.product_horizons(record, months, seasonality=plan["overview"].get("seasonality"))
    econ = service.enrich_product_economics(record, service.sku_unit_economics([code]).get(code))
    enriched = {**record, **econ, **{k: v for k, v in hz.items() if k != "monthly_breakdown"}}
    return {"product": enriched, "monthly_breakdown": hz["monthly_breakdown"],
            "factory": plan["factory_details"].get(code, []),
            "branches": plan["branch_details"].get(code, [])}


@router.get("/rivals")
def rivals(channel: Literal["retail", "wholesale"] = "retail",
           category: str = Query("", max_length=40), query: str = Query("", max_length=80),
           offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    market = service.snapshot("market", {})
    entries = market.get("products", []) + market.get("live_products", [])
    words = norm(query).split()
    rows = [row for row in entries if row["channel"] == channel and (not category or row["category"] == category) and
            all(word in norm(" ".join(str(row.get(k) or "") for k in ("title", "brand", "company", "source"))) for word in words)]
    rows.sort(key=lambda row: (row.get("date") or "", row.get("source") or "", row.get("company") or ""), reverse=True)
    timeline = [x for x in market.get("retail_history", []) if channel == "retail" and x["category"] == category]
    return {"total": len(rows), "rows": rows[offset:offset + limit], "trend": timeline,
            "torob_observations": market.get("torob_observations"),
            "torob_last_date": market.get("torob_last_date"), "refreshed_at": market.get("live_updated_at"),
            "last_offer_date": rows[0]["date"] if rows else None}


@router.post("/refresh", status_code=202, dependencies=[Depends(require_admin)])
def refresh():
    if not service.launch("refresh", background=True):
        raise HTTPException(409, "به‌روزرسانی در حال اجراست.")
    return {"state": "running"}


@router.post("/refresh-market", status_code=202, dependencies=[Depends(require_admin)])
def refresh_market():
    if not service.launch("market", background=True):
        raise HTTPException(409, "به‌روزرسانی بازار در حال اجراست.")
    return {"state": "running"}


@router.get("/distributors")
def distributors(status: Literal["all", "due", "overridden"] = "all",
                 query: str = Query("", max_length=80),
                 offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100)):
    doc = service.snapshot("distributors", {"closed_month": None, "months": [], "summary": {}, "rows": []})
    overrides = service.get_overrides().get("overrides", {})
    needle = norm(query)
    enriched = []
    for row in doc.get("rows", []):
        ov = overrides.get(row["key"])
        effective_fc = {
            m: float(ov["months"][m]) if (ov and m in ov.get("months", {})) else float(val)
            for m, val in row.get("forecast", {}).items()
        }
        base_total = float(row.get("total_forecast") or 0.0)
        eff_total = sum(effective_fc.values())
        item = {
            **row,
            "override": ov,
            "has_override": bool(ov),
            "effective_forecast": effective_fc,
            "effective_total": round(eff_total, 1),
            "delta_total": round(eff_total - base_total, 1),
        }
        if status == "due" and item["reorder_status"] not in ("overdue", "due_soon"):
            continue
        if status == "overridden" and not item["has_override"]:
            continue
        if needle:
            hay = norm(" ".join([item["distributor"], item["brand"], " ".join(item.get("accounts", []))]))
            if needle not in hay:
                continue
        enriched.append(item)
    summary = {
        **doc.get("summary", {}),
        "active_overrides": len(overrides),
        "override_delta_units": round(sum(r["delta_total"] for r in enriched if r["has_override"]), 1)
        if status == "all" and not needle else None,
    }
    if summary.get("override_delta_units") is None:
        all_rows = doc.get("rows", [])
        tot_delta = 0.0
        for r in all_rows:
            ov = overrides.get(r["key"])
            if ov:
                for m, bv in r.get("forecast", {}).items():
                    if m in ov.get("months", {}):
                        tot_delta += float(ov["months"][m]) - float(bv or 0.0)
        summary["override_delta_units"] = round(tot_delta, 1)
    return {
        "closed_month": doc.get("closed_month"),
        "months": doc.get("months", []),
        "summary": summary,
        "total": len(enriched),
        "rows": enriched[offset:offset + limit],
    }


@router.put("/distributors/overrides")
def save_distributor_override(payload: DistributorOverrideIn, admin: dict = Depends(require_admin)):
    doc = service.snapshot("distributors", {"rows": [], "months": []})
    row = next((r for r in doc.get("rows", []) if r["key"] == payload.key), None)
    if row is None:
        raise HTTPException(404, "ردیف توزیع‌کننده و برند پیدا نشد.")
    valid_months = set(doc.get("months", []))
    clean_months = {}
    for m, val in payload.months.items():
        if m not in valid_months:
            raise HTTPException(422, f"ماه {m} در افق فعال وجود ندارد.")
        if val < 0:
            raise HTTPException(422, "مقدار پیش‌بینی نمی‌تواند منفی باشد.")
        clean_months[m] = round(float(val), 1)
    entry = service.set_override(
        row["key"], row["distributor"], row["brand"], clean_months,
        note=payload.note, user=str(admin.get("username") or "admin"),
    )
    return {"override": entry}


@router.delete("/distributors/overrides/{key:path}", dependencies=[Depends(require_admin)])
def remove_distributor_override(key: str):
    if not service.delete_override(key):
        raise HTTPException(404, "تعدیلی برای این ردیف ثبت نشده است.")
    return {"deleted": key}


@router.get("/events")
def list_events():
    return service.get_events()


@router.post("/events", status_code=201)
def create_event(payload: PlannedEventIn, admin: dict = Depends(require_admin)):
    event = {
        "id": uuid4().hex[:12],
        "month": payload.month,
        "type": payload.type,
        "channel": payload.channel,
        "scope": payload.scope.strip() or "همه",
        "expected_lift_pct": round(float(payload.expected_lift_pct), 2),
        "apply_to_forecast": bool(payload.apply_to_forecast),
        "note": payload.note.strip(),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "created_by": str(admin.get("username") or "admin"),
    }
    return {"event": service.add_event(event)}


@router.delete("/events/{event_id}", dependencies=[Depends(require_admin)])
def remove_event(event_id: str):
    if not service.delete_event(event_id):
        raise HTTPException(404, "رویداد پیدا نشد.")
    return {"deleted": event_id}


@router.get("/batch-sizes")
def list_batch_sizes():
    return service.get_batch_sizes()


@router.put("/batch-sizes")
def save_batch_size(payload: BatchSizeIn, admin: dict = Depends(require_admin)):
    entry = service.set_batch_size(
        payload.code, payload.batch_size, note=payload.note, user=str(admin.get("username") or "admin"),
    )
    return {"item": entry}


@router.post("/batch-sizes/bulk")
def save_batch_sizes_bulk(payload: BatchSizeBulkIn, admin: dict = Depends(require_admin)):
    res = service.bulk_set_batch_sizes(
        [{"code": it.code, "batch_size": it.batch_size, "note": it.note} for it in payload.items],
        user=str(admin.get("username") or "admin"),
        replace=payload.replace,
    )
    return res


@router.delete("/batch-sizes/{code}", dependencies=[Depends(require_admin)])
def remove_batch_size(code: str):
    if not service.delete_batch_size(code):
        raise HTTPException(404, "بچ ساختی برای این کالا ثبت نشده است.")
    return {"deleted": code}


@router.get("/accuracy")
def accuracy():
    return service.snapshot("accuracy_history", {
        "closed_month": None,
        "archived_models": [],
        "live_evaluated_count": 0,
        "live_monthly": [],
        "pending_forecasts": [],
        "backtest_summary": {},
        "backtest_monthly": [],
    })


@router.get("/usd-live")
def usd_live(force: bool = False):
    ext = service.external_with_live_usd(force=force)
    usd = ext.get("usd")
    if not usd:
        raise HTTPException(503, "نرخ لحظه‌ای دلار در دسترس نیست.")
    return usd


def _top_models_doc():
    doc = service.snapshot("top10_models")
    if not doc:
        raise HTTPException(503, "مقایسهٔ ۱۰ مدل برتر هنوز ساخته نشده است.")
    return doc


def _filtered_top_model_products(channel: str, period: str, sort_by: str, query: str):
    doc = _top_models_doc()
    months = doc.get("months", [])
    models = doc.get("models", [])
    model_ids = [m["id"] for m in models]
    if period not in ("4m", "3m", *months):
        raise HTTPException(422, "بازهٔ انتخاب‌شده نامعتبر است.")

    month_idx = months.index(period) if period in months else None
    needle = norm(query)
    rows = []
    for p in doc.get("products", []):
        if needle:
            hay = norm(" ".join(str(p.get(k) or "") for k in ("code", "name", "brand", "category")))
            if needle not in hay:
                continue
        preds = p.get("preds", {})
        values = {}
        for mid in model_ids:
            entry = preds.get(mid) or {}
            h_arr = entry.get("h") or [0.0, 0.0, 0.0, 0.0]
            b_arr = entry.get("b") or [0.0, 0.0, 0.0, 0.0]
            if month_idx is not None:
                hv = float(h_arr[month_idx]) if month_idx < len(h_arr) else 0.0
                bv = float(b_arr[month_idx]) if month_idx < len(b_arr) else 0.0
            elif period == "3m":
                hv = float(sum(h_arr[:3]))
                bv = float(sum(b_arr[:3]))
            else:
                hv = float(sum(h_arr[:4]))
                bv = float(sum(b_arr[:4]))
            val = hv if channel == "hybrid" else (bv if channel == "b2b" else hv + bv)
            values[mid] = round(val, 1)

        vals_list = list(values.values())
        min_v = min(vals_list) if vals_list else 0.0
        max_v = max(vals_list) if vals_list else 0.0
        avg_v = (sum(vals_list) / len(vals_list)) if vals_list else 0.0
        spread_pct = round(100.0 * (max_v - min_v) / avg_v, 1) if avg_v > 1.0 else 0.0
        rows.append({
            "code": p["code"],
            "name": p.get("name", ""),
            "brand": p.get("brand", ""),
            "category": p.get("category", ""),
            "hybrid_class": p.get("hybrid_class", "—"),
            "b2b_class": p.get("b2b_class", "—"),
            "stock": p.get("stock", 0.0),
            "annual_base": p.get("annual_base", 0.0),
            "values": values,
            "min_val": round(min_v, 1),
            "max_val": round(max_v, 1),
            "spread_pct": spread_pct,
        })

    if sort_by == "spread":
        rows.sort(key=lambda r: (r["max_val"] - r["min_val"], r["spread_pct"]), reverse=True)
    else:
        key_id = sort_by if sort_by in model_ids else (model_ids[0] if model_ids else "")
        if key_id:
            rows.sort(key=lambda r: r["values"].get(key_id, 0.0), reverse=True)

    compact_models = [
        {"rank": m["rank"], "id": m["id"], "short_label": m["short_label"], "name_fa": m["name_fa"], "is_live_champion": m["is_live_champion"]}
        for m in models
    ]
    return doc, compact_models, rows


@router.get("/top-models")
def top_models():
    doc = _top_models_doc()
    return {
        "closed_month": doc.get("closed_month"),
        "months": doc.get("months", []),
        "generated_at": doc.get("generated_at"),
        "sku_count": doc.get("sku_count", 0),
        "models": doc.get("models", []),
    }


@router.get("/top-models/products")
def top_models_products(
    channel: Literal["total", "hybrid", "b2b"] = "total",
    period: str = Query("4m", max_length=16),
    sort_by: str = Query("", max_length=40),
    query: str = Query("", max_length=80),
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=100),
):
    doc, models, rows = _filtered_top_model_products(channel, period, sort_by, query)
    return {
        "months": doc.get("months", []),
        "models": models,
        "total": len(rows),
        "rows": rows[offset:offset + limit],
    }


@router.get("/top-models/products/export")
def top_models_products_export(
    channel: Literal["total", "hybrid", "b2b"] = "total",
    period: str = Query("4m", max_length=16),
    sort_by: str = Query("", max_length=40),
    query: str = Query("", max_length=80),
):
    doc, models, rows = _filtered_top_model_products(channel, period, sort_by, query)
    return {"months": doc.get("months", []), "models": models, "total": len(rows), "rows": rows}


@router.get("/top-models/products/{code}")
def top_models_product(code: str):
    doc = _top_models_doc()
    prod = next((p for p in doc.get("products", []) if p["code"] == code), None)
    if prod is None:
        raise HTTPException(404, "کالا در نتایج مدل‌ها پیدا نشد.")
    months = doc.get("months", [])
    breakdown = []
    for m in doc.get("models", []):
        entry = prod.get("preds", {}).get(m["id"]) or {}
        h_arr = [round(float(x), 1) for x in (entry.get("h") or [0.0] * len(months))]
        b_arr = [round(float(x), 1) for x in (entry.get("b") or [0.0] * len(months))]
        t_arr = [round(hv + bv, 1) for hv, bv in zip(h_arr, b_arr)]
        breakdown.append({
            "rank": m["rank"],
            "id": m["id"],
            "short_label": m["short_label"],
            "name_fa": m["name_fa"],
            "is_live_champion": m["is_live_champion"],
            "combined_3m_wape": m["combined_3m_wape"],
            "hybrid": h_arr,
            "b2b": b_arr,
            "total": t_arr,
            "sum_4m": round(sum(t_arr), 1),
        })
    return {
        "months": months,
        "product": {
            "code": prod["code"],
            "name": prod.get("name", ""),
            "brand": prod.get("brand", ""),
            "category": prod.get("category", ""),
            "hybrid_class": prod.get("hybrid_class", "—"),
            "b2b_class": prod.get("b2b_class", "—"),
            "stock": prod.get("stock", 0.0),
            "annual_base": prod.get("annual_base", 0.0),
        },
        "models": breakdown,
    }


class ManualMrpItem(BaseModel):
    code: str = Field(..., min_length=1, max_length=60)
    qty: float = Field(..., ge=0.0, le=1e9)


class ManualMrpIn(BaseModel):
    items: list[ManualMrpItem] = Field(default_factory=list)
    stores: list[str] | None = None
    kind: Literal["all", "raw", "packaging", "non_bom", "other"] = "all"
    status: Literal["all", "buy", "covered", "active"] = "active"
    query: str = Field("", max_length=80)


def _parse_stores(stores: str | None) -> list[str] | None:
    if stores is None:
        return None
    return [s.strip() for s in stores.split(",") if s.strip()]


def _mrp_docs():
    plan = service.snapshot("plan")
    if not plan:
        raise HTTPException(503, "هنوز برنامهٔ تولید منتشر نشده است.")
    mrp_doc = service.snapshot("mrp_data")
    if not mrp_doc:
        raise HTTPException(503, "دادهٔ MRP (فرمول‌های اصلی و موجودی مواد) هنوز ساخته نشده است.")
    return plan, mrp_doc


def _mrp_computed(horizon: int, stores: str | None = None, scope: str = "18m", *, include_all_scope_for_excel: bool = False):
    if horizon not in service.HORIZONS:
        raise HTTPException(422, "افق باید ۱، ۲، ۳، ۴، ۶ یا ۱۲ ماه باشد.")
    plan, mrp_doc = _mrp_docs()
    return mrp_doc, service.compute_mrp(
        plan,
        mrp_doc,
        horizon,
        selected_stores=_parse_stores(stores),
        scope=scope,
        include_all_scope_for_excel=include_all_scope_for_excel,
    )


def _mrp_effective_last_date(row: dict) -> str:
    return str(row.get("last_invoice_pd") or "").strip() or str(row.get("last_purchase_pd") or "").strip()


def _mrp_effective_net_price_toman(row: dict) -> float:
    net = float(row.get("last_net_unit_price") or 0.0)
    val = net if net > 0 else float(row.get("last_unit_price") or 0.0)
    return round(val / 10.0, 2) if val > 0 else 0.0


def _filter_mrp_rows(
    rows: list[dict],
    kind: str,
    status: str,
    query: str,
    *,
    supplier: str = "",
    item_group: str = "",
    purchase_filter: str = "all",
    sort_by: str = "default",
    sort_dir: str = "desc",
) -> list[dict]:
    needle = norm(query)
    sup_needle = norm(supplier)
    grp_needle = norm(item_group)
    out = []
    for row in rows:
        if kind == "non_bom":
            if not row.get("is_non_bom"):
                continue
        elif kind != "all" and row["kind"] != kind:
            continue
        if grp_needle and norm(row.get("item_group") or "") != grp_needle:
            continue
        if sup_needle:
            sup_list = row.get("suppliers") or []
            if not any(sup_needle in norm(s) for s in sup_list):
                continue
        if status == "buy" and row["status"] != "buy":
            continue
        if status == "covered" and row["status"] != "covered":
            continue
        if status == "active" and row["required_qty"] <= 0:
            continue
        last_buy_pd = _mrp_effective_last_date(row)
        net_price_toman = _mrp_effective_net_price_toman(row)
        if purchase_filter == "bought_1405" and float(row.get("bought_1405") or 0.0) <= 0:
            continue
        if purchase_filter == "bought_1404" and float(row.get("bought_1404") or 0.0) <= 0:
            continue
        if (
            purchase_filter == "bought_1404_1405"
            and float(row.get("bought_1404") or 0.0) <= 0
            and float(row.get("bought_1405") or 0.0) <= 0
        ):
            continue
        if purchase_filter == "has_price" and net_price_toman <= 0:
            continue
        if needle:
            hay = norm(" ".join(str(row.get(k) or "") for k in ("code", "name", "unit", "item_group", "last_supplier")))
            if needle not in hay:
                continue
        item = {k: v for k, v in row.items() if not k.startswith("_")}
        item["last_buy_pd"] = last_buy_pd
        item["last_net_unit_price_toman"] = net_price_toman
        out.append(item)

    if sort_by != "default":
        is_desc = sort_dir != "asc"
        if sort_by == "last_purchase_date":
            with_val = [r for r in out if r["last_buy_pd"]]
            without_val = [r for r in out if not r["last_buy_pd"]]
            with_val.sort(
                key=lambda r: (
                    norm(r["last_buy_pd"]),
                    float(r["last_net_unit_price_toman"]),
                    float(r.get("bought_1405") or 0.0),
                ),
                reverse=is_desc,
            )
            out = with_val + without_val
        elif sort_by == "last_price":
            with_val = [r for r in out if r["last_net_unit_price_toman"] > 0]
            without_val = [r for r in out if r["last_net_unit_price_toman"] <= 0]
            with_val.sort(
                key=lambda r: (r["last_net_unit_price_toman"], norm(r["last_buy_pd"])),
                reverse=is_desc,
            )
            out = with_val + without_val
        else:
            field_map = {
                "bought_1405": "bought_1405",
                "bought_1404": "bought_1404",
                "used_1405": "used_1405",
                "used_1404": "used_1404",
                "net_buy": "net_buy_qty",
                "required": "required_qty",
                "stock": "current_stock",
            }
            field = field_map.get(sort_by)
            if field:
                out.sort(
                    key=lambda r: (float(r.get(field) or 0.0), float(r.get("net_buy_qty") or 0.0)),
                    reverse=is_desc,
                )
    return out


def _round_order_qty(net_buy: float, unit: str, typical_qty: float) -> tuple[float, str]:
    """Compute a clean procurement order recommendation based on net shortage and typical batch size."""
    if net_buy <= 0:
        return 0.0, ""
    # Clean rounding step based on order magnitude
    if net_buy >= 100000:
        step = 5000.0
    elif net_buy >= 10000:
        step = 1000.0
    elif net_buy >= 1000:
        step = 500.0
    elif net_buy >= 100:
        step = 50.0
    elif net_buy >= 20:
        step = 10.0
    else:
        step = 1.0
    rounded = float(int((net_buy + step - 0.0001) // step) * step)
    if typical_qty > 0 and net_buy < typical_qty <= net_buy * 1.45:
        return round(typical_qty, 0), f"هماهنگ با تیراژ معمول سفارش ({int(round(typical_qty)):,} {unit})"
    if typical_qty > 0 and net_buy < typical_qty * 0.5:
        return round(rounded, 0), f"کسری کمتر از تیراژ معمول ({int(round(typical_qty)):,} {unit}) — امکان تجمیع سفارش"
    return round(rounded, 0), "گرد شده به بالا بر اساس کسری خالص برنامه"


def _build_supplier_proposal(mrp_doc: dict, all_rows: list[dict], supplier: str) -> dict | None:
    sup_needle = norm(supplier)
    if not sup_needle:
        return None
    ings_map = mrp_doc.get("ingredients", {})
    matched_rows = [r for r in all_rows if any(sup_needle in norm(s) for s in (r.get("suppliers") or []))]
    buy_items = []
    in_transit_items = []
    est_total_toman = 0.0
    for r in matched_rows:
        ing = ings_map.get(r["code"]) or {}
        invs = ing.get("procurement_invoices") or []
        sup_inv = next((x for x in invs if sup_needle in norm(x.get("supplier") or "")), None)
        if not sup_inv and invs:
            sup_inv = invs[0]
        unit_price = float((sup_inv or {}).get("unit_price") or r.get("last_unit_price") or 0.0)
        net_unit_price = float((sup_inv or {}).get("net_unit_price") or r.get("last_net_unit_price") or 0.0)
        last_pd = str((sup_inv or {}).get("pd") or r.get("last_invoice_pd") or "")
        last_qty = float((sup_inv or {}).get("qty") or 0.0)
        open_pr = float(r.get("open_pr_qty") or 0.0)
        net_buy = float(r.get("net_buy_qty") or 0.0)

        prs_1405 = [
            p for p in (r.get("open_prs") or [])
            if str(p.get("pd") or "").startswith("1405")
            or str(p.get("d") or "") >= "2026-03-21"
        ]
        open_pr_1405 = round(sum(float(p.get("open_qty") or 0.0) for p in prs_1405), 2)
        if open_pr_1405 > 0:
            in_transit_items.append({
                "code": r["code"],
                "name": r["name"],
                "unit": r["unit"],
                "item_group": r.get("item_group") or "",
                "open_pr_qty": open_pr_1405,
                "open_pr_count": len(prs_1405),
                "open_prs": prs_1405,
                "required_qty": float(r.get("required_qty") or 0.0),
                "current_stock": float(r.get("current_stock") or 0.0),
                "net_buy_qty": net_buy,
            })
        if net_buy > 0:
            rec_qty, rec_note = _round_order_qty(net_buy, r["unit"], float(r.get("typical_order_qty") or 0.0))
            est_toman = round((rec_qty * net_unit_price) / 10.0, 0) if net_unit_price > 0 else 0.0
            est_total_toman += est_toman
            buy_items.append({
                "code": r["code"],
                "name": r["name"],
                "unit": r["unit"],
                "item_group": r.get("item_group") or "",
                "required_qty": float(r.get("required_qty") or 0.0),
                "current_stock": float(r.get("current_stock") or 0.0),
                "weighing_stock": float(r.get("weighing_stock") or 0.0),
                "open_pr_qty": open_pr,
                "open_pr_count": int(r.get("open_pr_count") or len(r.get("open_prs") or [])),
                "open_prs": r.get("open_prs") or [],
                "net_buy_qty": net_buy,
                "recommended_qty": rec_qty,
                "recommendation_note": rec_note,
                "typical_order_qty": float(r.get("typical_order_qty") or 0.0),
                "supplier_last_pd": last_pd,
                "supplier_last_qty": last_qty,
                "supplier_last_unit_price": unit_price,
                "supplier_last_net_unit_price": net_unit_price,
                "estimated_toman": est_toman,
            })
    buy_items.sort(key=lambda x: (x["estimated_toman"], x["net_buy_qty"]), reverse=True)
    in_transit_items.sort(key=lambda x: x["open_pr_qty"], reverse=True)
    claims = supplier_claims.get_supplier_claims_detail(supplier)
    return {
        "supplier": supplier,
        "total_items": len(matched_rows),
        "to_buy_count": len(buy_items),
        "in_transit_count": len(in_transit_items),
        "covered_count": sum(1 for r in matched_rows if r.get("status") == "covered"),
        "estimated_total_toman": round(est_total_toman, 0),
        "buy_items": buy_items,
        "in_transit_items": in_transit_items,
        "pending_proforma_count": int(claims.get("pending_items_count") or 0),
        "paid_proforma_count": int(claims.get("paid_proformas_count") or 0),
        "prepayment_balance_toman": float((claims.get("financial") or {}).get("balance_toman") or 0.0),
        "supplier_claims": claims,
    }


def _enrich_available_suppliers(available_suppliers: list[dict]) -> list[dict]:
    claims_summary = supplier_claims.get_all_supplier_claims_summary()
    enriched: list[dict] = []
    seen_keys: set[str] = set()

    for sup in available_suppliers or []:
        sname = str(sup.get("supplier") or "").strip()
        nkey = supplier_claims._norm_sup(sname)
        seen_keys.add(nkey)
        c_info = claims_summary.get(nkey)
        if c_info is None and nkey:
            c_info = next((v for k, v in claims_summary.items() if nkey in k or k in nkey), None)
            if c_info:
                seen_keys.add(supplier_claims._norm_sup(c_info.get("supplier_name")))
        enriched.append({
            **sup,
            "open_proforma_items_count": int((c_info or {}).get("open_proforma_items_count") or 0),
            "prepayment_balance_toman": float((c_info or {}).get("prepayment_balance_toman") or 0.0),
            "paid_proforma_count": int((c_info or {}).get("paid_proforma_count") or 0),
            "prepayment_status_label": str((c_info or {}).get("prepayment_status_label") or ""),
        })

    for nkey, c_info in claims_summary.items():
        if nkey in seen_keys:
            continue
        open_cnt = int(c_info.get("open_proforma_items_count") or 0)
        bal_toman = float(c_info.get("prepayment_balance_toman") or 0.0)
        if open_cnt <= 0 and bal_toman <= 0:
            continue
        seen_keys.add(nkey)
        enriched.append({
            "supplier": str(c_info.get("supplier_name") or "").strip(),
            "total": 0,
            "to_buy": 0,
            "in_transit": 0,
            "open_proforma_items_count": open_cnt,
            "prepayment_balance_toman": bal_toman,
            "paid_proforma_count": int(c_info.get("paid_proforma_count") or 0),
            "prepayment_status_label": str(c_info.get("prepayment_status_label") or ""),
        })

    enriched.sort(
        key=lambda x: (
            int(x.get("to_buy") or 0)
            + int(x.get("open_proforma_items_count") or 0) * 2
            + (3 if float(x.get("prepayment_balance_toman") or 0.0) > 0 else 0),
            int(x.get("to_buy") or 0),
            float(x.get("prepayment_balance_toman") or 0.0),
            int(x.get("total") or 0),
        ),
        reverse=True,
    )
    return enriched


def _filtered_mrp(
    horizon: int,
    kind: str,
    status: str,
    query: str,
    stores: str | None = None,
    scope: str = "18m",
    supplier: str = "",
    item_group: str = "",
    purchase_filter: str = "all",
    sort_by: str = "default",
    sort_dir: str = "desc",
):
    mrp_doc, computed = _mrp_computed(horizon, stores=stores, scope=scope)
    rows = _filter_mrp_rows(
        computed["rows"],
        kind,
        status,
        query,
        supplier=supplier,
        item_group=item_group,
        purchase_filter=purchase_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    proposal = _build_supplier_proposal(mrp_doc, computed["rows"], supplier) if supplier else None
    summary = {
        **computed["summary"],
        "available_suppliers": _enrich_available_suppliers(computed["summary"].get("available_suppliers", [])),
    }
    return summary, rows, proposal


@router.get("/mrp")
def mrp(
    horizon: int = Query(4),
    kind: Literal["all", "raw", "packaging", "non_bom", "other"] = "all",
    status: Literal["all", "buy", "covered", "active"] = "all",
    query: str = Query("", max_length=80),
    supplier: str = Query("", max_length=120),
    item_group: str = Query("", max_length=60),
    purchase_filter: Literal["all", "bought_1405", "bought_1404", "bought_1404_1405", "has_price"] = "all",
    sort: Literal[
        "default",
        "last_purchase_date",
        "last_price",
        "bought_1405",
        "bought_1404",
        "used_1405",
        "used_1404",
        "net_buy",
        "required",
        "stock",
    ] = "default",
    sort_dir: Literal["desc", "asc"] = "desc",
    stores: str | None = Query(None, max_length=200),
    scope: Literal["12m", "18m", "all"] = "18m",
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=100),
):
    summary, rows, proposal = _filtered_mrp(
        horizon,
        kind,
        status,
        query,
        stores=stores,
        scope=scope,
        supplier=supplier,
        item_group=item_group,
        purchase_filter=purchase_filter,
        sort_by=sort,
        sort_dir=sort_dir,
    )
    return {
        "summary": summary,
        "total": len(rows),
        "rows": rows[offset:offset + limit],
        "supplier_proposal": proposal,
    }


@router.get("/mrp/export")
def mrp_export(
    horizon: int = Query(4),
    kind: Literal["all", "raw", "packaging", "non_bom", "other"] = "all",
    status: Literal["all", "buy", "covered", "active"] = "all",
    query: str = Query("", max_length=80),
    supplier: str = Query("", max_length=120),
    item_group: str = Query("", max_length=60),
    purchase_filter: Literal["all", "bought_1405", "bought_1404", "bought_1404_1405", "has_price"] = "all",
    sort: Literal[
        "default",
        "last_purchase_date",
        "last_price",
        "bought_1405",
        "bought_1404",
        "used_1405",
        "used_1404",
        "net_buy",
        "required",
        "stock",
    ] = "default",
    sort_dir: Literal["desc", "asc"] = "desc",
    stores: str | None = Query(None, max_length=200),
    scope: Literal["12m", "18m", "all"] = "18m",
):
    mrp_doc, computed = _mrp_computed(horizon, stores=stores, scope=scope, include_all_scope_for_excel=True)
    rows = _filter_mrp_rows(
        computed["rows"],
        kind,
        status,
        query,
        supplier=supplier,
        item_group=item_group,
        purchase_filter=purchase_filter,
        sort_by=sort,
        sort_dir=sort_dir,
    )
    ings_map = mrp_doc.get("ingredients", {})
    sup_needle = norm(supplier)
    supplier_rows = []
    for r in rows:
        ing = ings_map.get(r["code"]) or {}
        for inv in (ing.get("procurement_invoices") or []):
            if sup_needle and sup_needle not in norm(inv.get("supplier") or ""):
                continue
            supplier_rows.append({
                "code": r["code"],
                "name": r["name"],
                "unit": r["unit"],
                "item_group": r.get("item_group") or "",
                "year": inv.get("y") or "",
                "pd": inv.get("pd") or "",
                "supplier": inv.get("supplier") or "",
                "unit_price": float(inv.get("unit_price") or 0.0),
                "net_unit_price": float(inv.get("net_unit_price") or 0.0),
                "qty": float(inv.get("qty") or 0.0),
                "net_price": float(inv.get("net_price") or 0.0),
                "inv_no": inv.get("inv_no") or "",
            })
    return {
        "summary": computed["summary"],
        "total": len(rows),
        "rows": rows,
        "plan_rows": computed.get("plan_rows", []),
        "bom_rows": computed.get("bom_rows", []),
        "supplier_rows": supplier_rows,
        "supplier_proposal": _build_supplier_proposal(mrp_doc, computed["rows"], supplier) if supplier else None,
    }


@router.get("/mrp/skus")
def mrp_skus(
    query: str = Query("", max_length=80),
    horizon: int = Query(4),
    only_forecast_need: bool = False,
    limit: int = Query(25, ge=1, le=100),
):
    if horizon not in service.HORIZONS:
        raise HTTPException(422, "افق باید ۱، ۲، ۳، ۴، ۶ یا ۱۲ ماه باشد.")
    plan, mrp_doc = _mrp_docs()
    eff = service.effective_plan(plan)
    months = sorted(eff["overview"]["months"])
    seasonality = eff["overview"].get("seasonality")
    plan_by_code = {str(p["code"]): p for p in eff["products"]}
    needle = norm(query)
    items = []
    for code, bom in mrp_doc.get("sku_bom", {}).items():
        p = plan_by_code.get(code)
        name = str((p or {}).get("name") or bom.get("bom_title") or code)
        brand = str((p or {}).get("brand") or "")
        category = str((p or {}).get("category") or "")
        if needle:
            hay = norm(" ".join((code, name, brand, category)))
            if needle not in hay:
                continue
        fc_need = 0.0
        stock = 0.0
        if p:
            hz = service.product_horizons(p, months, seasonality=seasonality)
            fc_need = float(hz.get(f"production_need_{horizon}") or 0.0)
            stock = float(p.get("factory_stock_1_4") or 0.0) + float(p.get("branch_stock") or 0.0)
        if only_forecast_need and fc_need <= 0:
            continue
        items.append({
            "code": code,
            "name": name,
            "brand": brand,
            "category": category,
            "stock": round(stock, 1),
            "forecast_need": round(fc_need, 1),
            "bom_title": str(bom.get("bom_title") or ""),
            "leaf_count": len(bom.get("items", [])),
        })
    items.sort(key=lambda x: (x["forecast_need"], x["stock"]), reverse=True)
    return {"total": len(items), "rows": items[:limit]}


@router.post("/mrp/manual")
def mrp_manual(payload: ManualMrpIn):
    plan, mrp_doc = _mrp_docs()
    computed = service.compute_mrp(
        plan,
        mrp_doc,
        4,
        selected_stores=payload.stores,
        manual_items=[{"code": it.code, "qty": it.qty} for it in payload.items],
    )
    rows = _filter_mrp_rows(computed["rows"], payload.kind, payload.status, payload.query)
    return {
        "summary": computed["summary"],
        "total": len(rows),
        "rows": rows,
        "plan_rows": computed.get("plan_rows", []),
        "bom_rows": computed.get("bom_rows", []),
    }


@router.post("/mrp/manual/detail/{code}")
def mrp_manual_detail(code: str, payload: ManualMrpIn):
    plan, mrp_doc = _mrp_docs()
    computed = service.compute_mrp(
        plan,
        mrp_doc,
        4,
        selected_stores=payload.stores,
        manual_items=[{"code": it.code, "qty": it.qty} for it in payload.items],
    )
    row = next((r for r in computed["rows"] if r["code"] == code), None)
    ing = mrp_doc.get("ingredients", {}).get(code)
    if row is None or ing is None:
        raise HTTPException(404, "ماده اولیه یا قلم بسته‌بندی پیدا نشد.")
    sel = set(computed["summary"]["selected_stores"])
    return {
        "mode": "manual",
        "horizon": 4,
        "ingredient": {k: v for k, v in row.items() if not k.startswith("_")},
        "drivers": row.get("_drivers", [])[:40],
        "stores": [{**s, "selected": str(s.get("store")) in sel} for s in ing.get("stores", [])],
        "open_prs": ing.get("open_prs", []),
        "stations_by_year": ing.get("stations_by_year", {"1404": [], "1405": []}),
        "monthly_history": ing.get("monthly_history", []),
        "purchases": ing.get("purchases", []),
        "usages": ing.get("usages", []),
        "procurement_invoices": ing.get("procurement_invoices", []),
    }


@router.get("/mrp/{code}")
def mrp_detail(code: str, horizon: int = Query(4), stores: str | None = Query(None, max_length=200),
               scope: Literal["12m", "18m", "all"] = "18m"):
    mrp_doc, computed = _mrp_computed(horizon, stores=stores, scope=scope)
    row = next((r for r in computed["rows"] if r["code"] == code), None)
    ing = mrp_doc.get("ingredients", {}).get(code)
    if row is None or ing is None:
        raise HTTPException(404, "ماده اولیه یا قلم بسته‌بندی پیدا نشد.")
    sel = set(computed["summary"]["selected_stores"])
    return {
        "mode": "forecast",
        "horizon": horizon,
        "ingredient": {k: v for k, v in row.items() if not k.startswith("_")},
        "drivers": row.get("_drivers", [])[:40],
        "stores": [{**s, "selected": str(s.get("store")) in sel} for s in ing.get("stores", [])],
        "open_prs": ing.get("open_prs", []),
        "stations_by_year": ing.get("stations_by_year", {"1404": [], "1405": []}),
        "monthly_history": ing.get("monthly_history", []),
        "purchases": ing.get("purchases", []),
        "usages": ing.get("usages", []),
        "procurement_invoices": ing.get("procurement_invoices", []),
    }


def _semantic_v2_doc() -> dict:
    doc = service.snapshot("semantic_v2")
    if not doc or "products" not in doc:
        raise HTTPException(503, "داده‌های مدل ماهانه هوشمند (Semantic V2) هنوز آماده نشده است.")
    return doc


def _filter_semantic_v2(
    doc: dict,
    scope: str,
    flt: str,
    brand: str,
    query: str,
    sort: str,
) -> tuple[list[dict], dict]:
    needle = norm(query)
    b_needle = norm(brand)
    rows = []
    tot_cur = tot_v2 = tot_cur_need = tot_v2_need = 0.0
    stk_skus = 0
    for r in doc.get("products", []):
        if scope == "12m" and not r.get("produced_12m"):
            continue
        if scope == "18m" and not r.get("produced_18m"):
            continue
        tot_cur += float(r.get("cur_4m") or 0.0)
        tot_v2 += float(r.get("v2_4m") or 0.0)
        tot_cur_need += float(r.get("cur_need") or 0.0)
        tot_v2_need += float(r.get("v2_need") or 0.0)
        if int(r.get("stockout_months_12m") or 0) > 0:
            stk_skus += 1

        if flt == "lower" and float(r.get("delta_4m") or 0.0) >= 0:
            continue
        if flt == "higher" and float(r.get("delta_4m") or 0.0) <= 0:
            continue
        if flt == "stockout" and int(r.get("stockout_months_12m") or 0) <= 0:
            continue
        if b_needle and norm(r.get("brand") or "") != b_needle:
            continue
        if needle:
            hay = norm(" ".join(str(r.get(k) or "") for k in ("code", "name", "brand", "category")))
            if needle not in hay:
                continue
        rows.append(r)

    key_map = {
        "v2_4m": lambda x: float(x.get("v2_4m") or 0.0),
        "cur_4m": lambda x: float(x.get("cur_4m") or 0.0),
        "delta_abs": lambda x: abs(float(x.get("delta_4m") or 0.0)),
        "stockout": lambda x: (int(x.get("stockout_months_12m") or 0), float(x.get("v2_4m") or 0.0)),
    }
    rows.sort(key=key_map.get(sort, key_map["v2_4m"]), reverse=True)
    scope_totals = {
        "scope": scope,
        "sku_count": len(rows),
        "cur_4m": round(tot_cur, 0),
        "v2_4m": round(tot_v2, 0),
        "delta_4m": round(tot_v2 - tot_cur, 0),
        "cur_need": round(tot_cur_need, 0),
        "v2_need": round(tot_v2_need, 0),
        "stockout_affected_skus": stk_skus,
    }
    return rows, scope_totals


@router.get("/semantic-v2")
def semantic_v2(
    scope: Literal["12m", "18m", "all"] = "18m",
    filter: Literal["all", "lower", "higher", "stockout"] = "all",
    brand: str = Query("", max_length=60),
    query: str = Query("", max_length=80),
    sort: Literal["v2_4m", "delta_abs", "cur_4m", "stockout"] = "v2_4m",
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=100),
):
    doc = _semantic_v2_doc()
    rows, scope_totals = _filter_semantic_v2(doc, scope, filter, brand, query, sort)
    brands = sorted({str(r.get("brand") or "") for r in doc.get("products", []) if str(r.get("brand") or "").strip()})
    return {
        "overview": {**doc.get("overview", {}), "scope_totals": scope_totals},
        "brands": brands,
        "total": len(rows),
        "rows": rows[offset:offset + limit],
    }


@router.get("/semantic-v2/export")
def semantic_v2_export(
    scope: Literal["12m", "18m", "all"] = "18m",
    filter: Literal["all", "lower", "higher", "stockout"] = "all",
    brand: str = Query("", max_length=60),
    query: str = Query("", max_length=80),
    sort: Literal["v2_4m", "delta_abs", "cur_4m", "stockout"] = "v2_4m",
):
    doc = _semantic_v2_doc()
    rows, scope_totals = _filter_semantic_v2(doc, scope, filter, brand, query, sort)
    return {
        "overview": {**doc.get("overview", {}), "scope_totals": scope_totals},
        "total": len(rows),
        "rows": rows,
    }


@router.get("/semantic-v2/{code}")
def semantic_v2_detail(code: str):
    doc = _semantic_v2_doc()
    product = next((p for p in doc.get("products", []) if str(p.get("code")) == code), None)
    if product is None:
        raise HTTPException(404, "کالای موردنظر در خروجی Semantic V2 یافت نشد.")
    ov = doc.get("overview", {})
    return {
        "overview": {"months": ov.get("months", []), "closed_month": ov.get("closed_month")},
        "product": product,
        "history": (doc.get("history") or {}).get(code, []),
    }
