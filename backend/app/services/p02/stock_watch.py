"""Finance service proxy and fixture projection for P02 pre-invoice shortage & expiry watch."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import http.client
import json
import os
import threading
import time
from urllib.parse import urlencode

from fastapi import HTTPException

_TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
_LIVE_CACHE: dict[tuple, tuple[float, dict]] = {}
_LIVE_CACHE_LOCK = threading.Lock()
_LIVE_CACHE_TTL = 300.0
_LIVE_STALE_FALLBACK_TTL = 900.0


def _tehran_today() -> date:
    return datetime.now(timezone.utc).astimezone(_TEHRAN_TZ).date()


def fixture_watch_report(
    scopes: list[str],
    date_from: date,
    date_to: date,
    *,
    horizon_days: int = 180,
    include_customer: bool = False,
    include_expiry: bool = True,
) -> dict:
    """Deterministic Persian synthetic dataset for isolated fixture evaluation."""
    today = _tehran_today()
    primary_scope = scopes[0] if scopes else "k:1"
    secondary_scope = scopes[1] if len(scopes) > 1 else primary_scope

    shortage = {
        "kpis": {
            "open_sku_pairs": 18,
            "shortage_skus": 3,
            "zero_stock_skus": 1,
            "contention_skus": 2,
            "at_risk_orders": 3,
            "branches_with_shortage": 2 if secondary_scope != primary_scope else 1,
            "shortage_value_rial": 146_000_000.0,
            "reserved_qty_total": 12.0,
        },
        "by_branch": [
            {
                "scope": primary_scope,
                "branch_name": f"شعبه نمونه {primary_scope[2:]}",
                "open_sku_pairs": 12,
                "shortage_skus": 2,
                "zero_stock_skus": 1,
                "contention_skus": 1,
                "at_risk_orders": 2,
                "shortage_value_rial": 96_000_000.0,
            },
            *(
                [{
                    "scope": secondary_scope,
                    "branch_name": f"شعبه نمونه {secondary_scope[2:]}",
                    "open_sku_pairs": 6,
                    "shortage_skus": 1,
                    "zero_stock_skus": 0,
                    "contention_skus": 1,
                    "at_risk_orders": 1,
                    "shortage_value_rial": 50_000_000.0,
                }]
                if secondary_scope != primary_scope
                else []
            ),
        ],
        "shortage_skus": [
            {
                "scope": primary_scope,
                "branch_name": f"شعبه نمونه {primary_scope[2:]}",
                "goods_ref": 3001,
                "goods_code": "10101",
                "goods_name": "شامپو نمونه کافئین ۲۵۰ میل",
                "brand_name": "اکسیر",
                "category_name": "مراقبت مو",
                "sellable_stock_qty": 0.0,
                "open_demand_qty": 48.0,
                "reserved_qty": 0.0,
                "shortage_qty": 48.0,
                "coverage_pct": 0.0,
                "open_order_count": 2,
                "is_zero_stock": True,
                "is_multi_order_contention": True,
                "affected_value_rial": 64_000_000.0,
                "severity": "critical",
            },
            {
                "scope": primary_scope,
                "branch_name": f"شعبه نمونه {primary_scope[2:]}",
                "goods_ref": 3002,
                "goods_code": "10102",
                "goods_name": "کرم مرطوب‌کننده نمونه ۱۰۰ میل",
                "brand_name": "کادوس",
                "category_name": "مراقبت پوست",
                "sellable_stock_qty": 24.0,
                "open_demand_qty": 60.0,
                "reserved_qty": 12.0,
                "shortage_qty": 36.0,
                "coverage_pct": 40.0,
                "open_order_count": 1,
                "is_zero_stock": False,
                "is_multi_order_contention": False,
                "affected_value_rial": 32_000_000.0,
                "severity": "critical",
            },
            {
                "scope": secondary_scope,
                "branch_name": f"شعبه نمونه {secondary_scope[2:]}",
                "goods_ref": 3003,
                "goods_code": "10103",
                "goods_name": "بادی اسپلش نمونه ۲۰۰ میل",
                "brand_name": "پادینا",
                "category_name": "خوشبوکننده",
                "sellable_stock_qty": 40.0,
                "open_demand_qty": 55.0,
                "reserved_qty": 0.0,
                "shortage_qty": 15.0,
                "coverage_pct": 72.7,
                "open_order_count": 2,
                "is_zero_stock": False,
                "is_multi_order_contention": True,
                "affected_value_rial": 50_000_000.0,
                "severity": "warning",
            },
        ],
        "at_risk_orders": [
            {
                "order_id": 9101,
                "case_key": "order:9101",
                "order_number": "9101",
                "scope": primary_scope,
                "branch_name": f"شعبه نمونه {primary_scope[2:]}",
                "date": date_to.isoformat(),
                "customer_code": "C-101" if include_customer else None,
                "customer_name": "فروشگاه نمونه اول" if include_customer else None,
                "shortage_lines": 2,
                "total_lines": 4,
                "has_contention": True,
                "order_total_rial": 120_000_000.0,
                "at_risk_rial": 78_000_000.0,
            },
            {
                "order_id": 9102,
                "case_key": "order:9102",
                "order_number": "9102",
                "scope": secondary_scope,
                "branch_name": f"شعبه نمونه {secondary_scope[2:]}",
                "date": date_to.isoformat(),
                "customer_code": "C-102" if include_customer else None,
                "customer_name": "پخش نمونه دوم" if include_customer else None,
                "shortage_lines": 1,
                "total_lines": 3,
                "has_contention": True,
                "order_total_rial": 85_000_000.0,
                "at_risk_rial": 50_000_000.0,
            },
        ],
    }

    if include_expiry:
        expiry = {
            "status": "ok",
            "horizon_days": horizon_days,
            "summary": {
                "total_positive_batches": 42,
                "total_parts": 19,
                "invalid_date_batches": 1,
                "expired": 1,
                "expired_qty": 120.0,
                "expiring_30d": 1,
                "expiring_30d_qty": 450.0,
                "expiring_90d": 1,
                "expiring_90d_qty": 800.0,
                "expiring_180d": 1,
                "expiring_180d_qty": 600.0,
                "healthy": 37,
                "near_90d_total": 2,
            },
            "by_store": [
                {"store_name": "انبار یک محصول", "batches": 25, "expired": 1, "near_90d": 2, "near_180d": 1},
            ],
            "items": [
                {
                    "store_name": "انبار یک محصول",
                    "part_code": "10102",
                    "part_name": "کرم مرطوب‌کننده نمونه ۱۰۰ میل",
                    "batch_number": "B-0412",
                    "qty": 120.0,
                    "expiry_date": (today - timedelta(days=10)).isoformat(),
                    "production_date": (today - timedelta(days=740)).isoformat(),
                    "days_left": -10,
                    "bucket": "expired",
                    "severity": "critical",
                },
                {
                    "store_name": "انبار یک محصول",
                    "part_code": "10101",
                    "part_name": "شامپو نمونه کافئین ۲۵۰ میل",
                    "batch_number": "B-0501",
                    "qty": 450.0,
                    "expiry_date": (today + timedelta(days=22)).isoformat(),
                    "production_date": (today - timedelta(days=708)).isoformat(),
                    "days_left": 22,
                    "bucket": "expiring_30d",
                    "severity": "critical",
                },
                {
                    "store_name": "انبار یک محصول",
                    "part_code": "10103",
                    "part_name": "بادی اسپلش نمونه ۲۰۰ میل",
                    "batch_number": "B-0506",
                    "qty": 800.0,
                    "expiry_date": (today + timedelta(days=68)).isoformat(),
                    "production_date": (today - timedelta(days=662)).isoformat(),
                    "days_left": 68,
                    "bucket": "expiring_90d",
                    "severity": "warning",
                },
            ],
        }
    else:
        expiry = {"status": "disabled", "horizon_days": horizon_days, "summary": None, "by_store": [], "items": []}

    return {
        "shortage": shortage,
        "expiry": expiry,
        "provenance": {
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "horizon_days": horizon_days,
            "include_customer": include_customer,
            "karamad_expiry_note": "دادهٔ آزمایشی انقضا و کسری قبل از فاکتور",
            "shortage_note": "دادهٔ آزمایشی تقاضای تجمیعی درخواست‌های باز",
        },
    }


def get_stock_watch(
    workspace,
    *,
    scope: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    horizon_days: int = 180,
) -> dict:
    """Resolve authorized Karamad/Rahkaran access and load shortage & expiry watch."""
    end = date_to or _tehran_today()
    start = date_from or (end - timedelta(days=13))
    if start > end or (end - start).days > 31 or not 30 <= horizon_days <= 365:
        raise HTTPException(422, detail="P02_INVALID_INPUT")

    allowed = [
        sc
        for sc in workspace.scopes
        if sc.startswith("k:") and workspace.grant.permits("read", sc)
    ]
    if not allowed:
        raise HTTPException(403, detail="P02_FORBIDDEN")

    if scope is not None:
        if scope not in allowed:
            raise HTTPException(403, detail="P02_FORBIDDEN")
        target_scopes = [scope]
    else:
        target_scopes = allowed[:30]

    include_customer = "customer" in workspace.grant.fields
    has_supply = any(sc.startswith("r:") and workspace.grant.permits("read", sc) for sc in workspace.scopes)

    if workspace.config.mode == "fixture":
        return fixture_watch_report(
            target_scopes,
            start,
            end,
            horizon_days=horizon_days,
            include_customer=include_customer,
            include_expiry=has_supply or workspace.config.allows("RAHKARAN"),
        )

    if not workspace.config.allows("KARAMAD"):
        raise HTTPException(404, detail="P02_DISABLED")

    include_expiry = workspace.config.allows("RAHKARAN") and has_supply

    token = os.environ.get("P02_SOURCE_TOKEN", "")
    port = int(os.environ.get("P02_SOURCE_PORT", "8000"))
    if len(token) < 32 or not 1 <= port <= 65535:
        raise HTTPException(503, detail="P02_SOURCE_UNAVAILABLE")

    params = {
        "scopes": ",".join(target_scopes),
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "horizon_days": str(int(horizon_days)),
        "include_customer": "true" if include_customer else "false",
        "include_expiry": "true" if include_expiry else "false",
    }

    cache_key = (
        workspace.config.mode,
        port,
        token[:8],
        tuple(target_scopes),
        start.isoformat(),
        end.isoformat(),
        horizon_days,
        include_customer,
        include_expiry,
    )
    now = time.monotonic()
    with _LIVE_CACHE_LOCK:
        hit = _LIVE_CACHE.get(cache_key)
        if hit and (now - hit[0]) < _LIVE_CACHE_TTL:
            return hit[1]

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request(
            "GET",
            f"/api/internal/p02/stock-watch?{urlencode(params)}",
            headers={"X-Exir-P02-Source": token, "Accept": "application/json"},
        )
        resp = conn.getresponse()
        if resp.status != 200:
            raise HTTPException(503, detail="P02_SOURCE_UNAVAILABLE")
        raw = resp.read(2_097_153)
        if len(raw) > 2_097_152:
            raise HTTPException(503, detail="P02_SOURCE_UNAVAILABLE")
        data = json.loads(raw)
        with _LIVE_CACHE_LOCK:
            if len(_LIVE_CACHE) > 64:
                _LIVE_CACHE.clear()
            _LIVE_CACHE[cache_key] = (time.monotonic(), data)
        return data
    except HTTPException as exc:
        if exc.status_code == 503 and hit and (now - hit[0]) < _LIVE_STALE_FALLBACK_TTL:
            return hit[1]
        raise
    except (OSError, ValueError) as exc:
        if hit and (now - hit[0]) < _LIVE_STALE_FALLBACK_TTL:
            return hit[1]
        raise HTTPException(503, detail="P02_SOURCE_UNAVAILABLE") from exc
    finally:
        conn.close()
