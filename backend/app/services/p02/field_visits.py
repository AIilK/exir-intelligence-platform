"""Finance service proxy and fixture projection for P02 field visits & route analytics."""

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


def fixture_field_report(
    scopes: list[str],
    date_from: date,
    date_to: date,
    *,
    day: date | None = None,
    visitor_id: int | None = None,
    include_customer: bool = False,
) -> dict:
    """Deterministic Persian synthetic dataset for isolated fixture evaluation."""
    target_day = day or date_to
    primary_scope = scopes[0] if scopes else "k:1"
    secondary_scope = scopes[1] if len(scopes) > 1 else primary_scope
    sel_visitor = visitor_id or 101

    stops = [
        {
            "customer_ref": 5001,
            "customer_code": "1001" if include_customer else None,
            "customer_name": "فروشگاه نمونه بهار" if include_customer else None,
            "route_name": "مسیر شمال تهران",
            "status": "ordered",
            "seq": 1,
            "timestamp": f"{target_day.isoformat()}T09:15:00",
            "lat": 35.7542,
            "lon": 51.4102,
            "has_gps": True,
            "order_count": 1,
            "order_total_rial": 48_000_000.0,
            "no_order_reason": None,
            "no_order_description": None,
        },
        {
            "customer_ref": 5002,
            "customer_code": "1002" if include_customer else None,
            "customer_name": "پخش نمونه کاوه" if include_customer else None,
            "route_name": "مسیر شمال تهران",
            "status": "no_order",
            "seq": 2,
            "timestamp": f"{target_day.isoformat()}T10:05:00",
            "lat": 35.7681,
            "lon": 51.4325,
            "has_gps": True,
            "order_count": 0,
            "order_total_rial": 0.0,
            "no_order_reason": "موجود داشتن کالا",
            "no_order_description": "انبار مشتری تکمیل بود",
        },
        {
            "customer_ref": 5003,
            "customer_code": "1003" if include_customer else None,
            "customer_name": "هایپر نمونه پارس" if include_customer else None,
            "route_name": "مسیر شمال تهران",
            "status": "ordered",
            "seq": 3,
            "timestamp": f"{target_day.isoformat()}T11:20:00",
            "lat": 35.7814,
            "lon": 51.4488,
            "has_gps": True,
            "order_count": 2,
            "order_total_rial": 92_500_000.0,
            "no_order_reason": None,
            "no_order_description": None,
        },
        {
            "customer_ref": 5004,
            "customer_code": "1004" if include_customer else None,
            "customer_name": "فروشگاه نمونه افق" if include_customer else None,
            "route_name": "مسیر شمال تهران",
            "status": "no_order",
            "seq": 4,
            "timestamp": f"{target_day.isoformat()}T12:10:00",
            "lat": 35.7905,
            "lon": 51.4611,
            "has_gps": True,
            "order_count": 0,
            "order_total_rial": 0.0,
            "no_order_reason": "اختلاف حساب یا داشتن مانده باز",
            "no_order_description": "پیگیری تسویه قبل از فاکتور جدید",
        },
        {
            "customer_ref": 5005,
            "customer_code": "1005" if include_customer else None,
            "customer_name": "سوپرمارکت نمونه شرق" if include_customer else None,
            "route_name": "مسیر شمال تهران",
            "status": "unvisited",
            "seq": None,
            "timestamp": None,
            "lat": 35.7430,
            "lon": 51.4720,
            "has_gps": True,
            "order_count": 0,
            "order_total_rial": 0.0,
            "no_order_reason": None,
            "no_order_description": None,
        },
        {
            "customer_ref": 5006,
            "customer_code": "1006" if include_customer else None,
            "customer_name": "مارکت نمونه بدون مختصات" if include_customer else None,
            "route_name": "مسیر شمال تهران",
            "status": "unvisited",
            "seq": None,
            "timestamp": None,
            "lat": None,
            "lon": None,
            "has_gps": False,
            "order_count": 0,
            "order_total_rial": 0.0,
            "no_order_reason": None,
            "no_order_description": None,
        },
    ]

    return {
        "kpis": {
            "planned_visits": 24,
            "visited_ordered": 14,
            "visited_no_order": 5,
            "visited_total": 19,
            "unvisited": 5,
            "visit_coverage_pct": 79.2,
            "order_conversion_pct": 73.7,
            "no_order_total": 5,
            "gps_valid_customers": 18,
            "gps_total_customers": 24,
            "gps_coverage_pct": 75.0,
            "branches_with_schedule": len(set(scopes)),
            "branches_with_no_order": 1,
        },
        "by_reason": [
            {"type_id": 2, "reason": "موجود داشتن کالا", "count": 2, "share_pct": 40.0, "distinct_customers": 2},
            {"type_id": 3, "reason": "اختلاف حساب یا داشتن مانده باز", "count": 2, "share_pct": 40.0, "distinct_customers": 2},
            {"type_id": 4, "reason": "عدم حضور مسئول خرید یا بسته بودن فروشگاه", "count": 1, "share_pct": 20.0, "distinct_customers": 1},
        ],
        "by_branch": [
            {
                "scope": primary_scope,
                "branch_name": f"شعبه نمونه {primary_scope[2:]}",
                "planned": 24,
                "ordered": 14,
                "no_order": 5,
                "visited": 19,
                "unvisited": 5,
                "coverage_pct": 79.2,
                "conversion_pct": 73.7,
                "gps_valid_customers": 18,
                "gps_total_customers": 24,
                "gps_coverage_pct": 75.0,
            },
        ],
        "by_visitor": [
            {
                "visitor_id": 101,
                "visitor_code": "V-101",
                "visitor_name": "ویزیتور نمونه اول",
                "scope": primary_scope,
                "branch_name": f"شعبه نمونه {primary_scope[2:]}",
                "planned": 14,
                "ordered": 9,
                "no_order": 3,
                "visited": 12,
                "unvisited": 2,
                "coverage_pct": 85.7,
                "conversion_pct": 75.0,
                "gps_stops": 11,
            },
            {
                "visitor_id": 102,
                "visitor_code": "V-102",
                "visitor_name": "ویزیتور نمونه دوم",
                "scope": secondary_scope,
                "branch_name": f"شعبه نمونه {secondary_scope[2:]}",
                "planned": 10,
                "ordered": 5,
                "no_order": 2,
                "visited": 7,
                "unvisited": 3,
                "coverage_pct": 70.0,
                "conversion_pct": 71.4,
                "gps_stops": 7,
            },
        ],
        "route_map": {
            "day": target_day.isoformat(),
            "visitor_id": sel_visitor,
            "visitor_name": "ویزیتور نمونه دوم" if sel_visitor == 102 else "ویزیتور نمونه اول",
            "scope": primary_scope,
            "branch_name": f"شعبه نمونه {primary_scope[2:]}",
            "route_names": ["مسیر شمال تهران"],
            "total_stops": len(stops),
            "mapped_stops": 5,
            "unmapped_stops": 1,
            "ordered_stops": 2,
            "no_order_stops": 2,
            "unvisited_stops": 2,
            "stops": stops,
            "path": [
                {
                    "seq": s["seq"],
                    "lat": s["lat"],
                    "lon": s["lon"],
                    "status": s["status"],
                    "timestamp": s["timestamp"],
                    "customer_name": s["customer_name"],
                }
                for s in stops
                if s["seq"] is not None and s["has_gps"]
            ],
        },
        "no_order_events": [
            {
                "date": target_day.isoformat(),
                "timestamp": f"{target_day.isoformat()}T12:10:00",
                "scope": primary_scope,
                "branch_name": f"شعبه نمونه {primary_scope[2:]}",
                "visitor_id": 101,
                "visitor_name": "ویزیتور نمونه اول",
                "route_name": "مسیر شمال تهران",
                "reason": "اختلاف حساب یا داشتن مانده باز",
                "description": "پیگیری تسویه قبل از فاکتور جدید",
                "customer_code": "1004" if include_customer else None,
                "customer_name": "فروشگاه نمونه افق" if include_customer else None,
            },
            {
                "date": target_day.isoformat(),
                "timestamp": f"{target_day.isoformat()}T10:05:00",
                "scope": primary_scope,
                "branch_name": f"شعبه نمونه {primary_scope[2:]}",
                "visitor_id": 101,
                "visitor_name": "ویزیتور نمونه اول",
                "route_name": "مسیر شمال تهران",
                "reason": "موجود داشتن کالا",
                "description": "انبار مشتری تکمیل بود",
                "customer_code": "1002" if include_customer else None,
                "customer_name": "پخش نمونه کاوه" if include_customer else None,
            },
        ],
        "provenance": {
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "day": target_day.isoformat(),
            "available_days": [target_day.isoformat()],
            "day_stats": [{"date": target_day.isoformat(), "visited": 4}],
            "include_customer": include_customer,
            "coverage_note": "پوشش مسیر بر اساس مشتریان یکتای تخصیص‌داده‌شده در بازه محاسبه می‌شود.",
            "gps_note": "دادهٔ آزمایشی مسیر ویزیت و دلایل عدم خرید",
        },
    }


def get_field_visits(
    workspace,
    *,
    scope: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    day: date | None = None,
    visitor_id: int | None = None,
) -> dict:
    """Resolve permitted Karamad scopes and load field-visit analytics."""
    end = date_to or _tehran_today()
    start = date_from or (end - timedelta(days=13))
    if start > end or (end - start).days > 31:
        raise HTTPException(422, detail="P02_INVALID_INPUT")
    if day is not None and not (start <= day <= end):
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

    if workspace.config.mode == "fixture":
        return fixture_field_report(
            target_scopes,
            start,
            end,
            day=day,
            visitor_id=visitor_id,
            include_customer=include_customer,
        )

    if not workspace.config.allows("KARAMAD"):
        raise HTTPException(404, detail="P02_DISABLED")

    token = os.environ.get("P02_SOURCE_TOKEN", "")
    port = int(os.environ.get("P02_SOURCE_PORT", "8000"))
    if len(token) < 32 or not 1 <= port <= 65535:
        raise HTTPException(503, detail="P02_SOURCE_UNAVAILABLE")

    params = {
        "scopes": ",".join(target_scopes),
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "include_customer": "true" if include_customer else "false",
    }
    if day is not None:
        params["day"] = day.isoformat()
    if visitor_id is not None:
        params["visitor_id"] = str(int(visitor_id))

    cache_key = (
        workspace.config.mode,
        port,
        token[:8],
        tuple(target_scopes),
        start.isoformat(),
        end.isoformat(),
        day.isoformat() if day else None,
        visitor_id,
        include_customer,
    )
    now = time.monotonic()
    with _LIVE_CACHE_LOCK:
        hit = _LIVE_CACHE.get(cache_key)
        if hit and (now - hit[0]) < _LIVE_CACHE_TTL:
            return hit[1]

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=25)
    try:
        conn.request(
            "GET",
            f"/api/internal/p02/field-visits?{urlencode(params)}",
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
