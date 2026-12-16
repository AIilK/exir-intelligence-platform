"""Read-only field visits, route path, and no-order analytics for EXIR P02."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import re
from typing import Any

_DIGIT_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
_SCOPE_RE = re.compile(r"^k:([1-9]\d{0,9})$")
_MAX_DAY_STOPS = 300
_MAX_EVENTS = 100


def clean_text(val: Any) -> str:
    return " ".join(
        str(val or "")
        .replace("ي", "ی")
        .replace("ك", "ک")
        .replace("\u200c", " ")
        .replace("\xa0", " ")
        .split()
    )


def parse_iran_coords(lat: Any, lon: Any, lat2: Any = None, lon2: Any = None) -> tuple[float, float] | None:
    """Parse and validate GPS coordinates within Iran bounding box (lat 24..41, lon 43..64)."""
    for raw_lat, raw_lon in ((lat, lon), (lat2, lon2)):
        if raw_lat is None or raw_lon is None:
            continue
        try:
            s_lat = str(raw_lat).translate(_DIGIT_TRANS).replace(",", ".").strip()
            s_lon = str(raw_lon).translate(_DIGIT_TRANS).replace(",", ".").strip()
            if not s_lat or not s_lon:
                continue
            f_lat = float(s_lat)
            f_lon = float(s_lon)
        except (TypeError, ValueError):
            continue
        if 24.0 <= f_lat <= 41.0 and 43.0 <= f_lon <= 64.0:
            return round(f_lat, 6), round(f_lon, 6)
    return None


def _iso_dt(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, date):
        return val.isoformat()
    return str(val)


def _iso_date(val: Any) -> str:
    if isinstance(val, datetime):
        return val.date().isoformat()
    if isinstance(val, date):
        return val.isoformat()
    return str(val or "")[:10]


def _pct(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round((num / den) * 100.0, 1)


def _float_num(val: Any) -> float:
    try:
        return round(float(val or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def choose_default_day(
    available_days: list[str],
    daily_visited: dict[str, int],
    today_iso: str,
    fallback: date,
) -> date:
    """Pick the newest working day <= today with meaningful visit activity."""
    clean_days = sorted({d for d in available_days if d}, reverse=True)
    past_or_today = [d for d in clean_days if d <= today_iso]
    if not past_or_today:
        return date.fromisoformat(clean_days[0]) if clean_days else fallback
    peak = max((daily_visited.get(d, 0) for d in past_or_today), default=0)
    if peak > 0:
        threshold = max(3, int(peak * 0.25)) if peak >= 4 else 1
        for d in past_or_today:
            if daily_visited.get(d, 0) >= threshold:
                return date.fromisoformat(d)
        best = max(past_or_today, key=lambda d: (daily_visited.get(d, 0), d))
        return date.fromisoformat(best)
    return date.fromisoformat(past_or_today[0])


def build_field_report(
    *,
    scopes: list[str],
    date_from: date,
    date_to: date,
    selected_day: date,
    selected_visitor_id: int | None,
    available_days: list[str],
    branches: dict[int, str],
    visitors: dict[int, dict[str, Any]],
    no_order_types: dict[int, str],
    sched_summary: list[dict[str, Any]],
    customer_gps_summary: list[dict[str, Any]],
    order_events: list[dict[str, Any]],
    no_order_rows: list[dict[str, Any]],
    day_planned_rows: list[dict[str, Any]],
    branch_sched_summary: list[dict[str, Any]] | None = None,
    day_stats: list[dict[str, Any]] | None = None,
    include_customer: bool = False,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Assemble deterministic KPIs, reason breakdowns, visitor table, and single-day route map."""
    obs_at = observed_at or datetime.now(timezone.utc).isoformat()
    allowed_branch_ids = {int(s[2:]) for s in scopes if _SCOPE_RE.match(s)}

    # 1. Deduplicate by unique customer in window per (branch, visitor) AND per branch
    ordered_by_bv: dict[tuple[int, int], set[int]] = defaultdict(set)
    no_order_by_bv: dict[tuple[int, int], set[int]] = defaultdict(set)
    ordered_by_branch: dict[int, set[int]] = defaultdict(set)
    no_order_by_branch: dict[int, set[int]] = defaultdict(set)
    daily_customers: dict[str, set[int]] = defaultdict(set)

    # Map customer-day statuses for the selected day
    day_ordered: dict[tuple[int, int], dict[int, dict[str, Any]]] = defaultdict(dict)
    day_no_order: dict[tuple[int, int], dict[int, dict[str, Any]]] = defaultdict(dict)
    day_str = selected_day.isoformat()

    for ev in order_events:
        bref = int(ev["branch_ref"])
        vref = int(ev["visitor_ref"])
        cref = int(ev["customer_ref"])
        d_iso = _iso_date(ev["date"])
        if bref not in allowed_branch_ids:
            continue
        ordered_by_bv[(bref, vref)].add(cref)
        ordered_by_branch[bref].add(cref)
        if d_iso:
            daily_customers[d_iso].add(cref)
        if d_iso == day_str:
            existing = day_ordered[(vref, bref)].get(cref)
            ts = _iso_dt(ev.get("timestamp"))
            if not existing or (ts and (not existing["timestamp"] or ts < existing["timestamp"])):
                day_ordered[(vref, bref)][cref] = {
                    "customer_ref": cref,
                    "customer_code": ev.get("customer_code"),
                    "customer_name": ev.get("customer_name"),
                    "coords": ev.get("coords"),
                    "timestamp": ts,
                    "order_count": int(ev.get("order_count") or 1),
                    "order_total_rial": _float_num(ev.get("order_total_rial")),
                }
            else:
                existing["order_count"] += int(ev.get("order_count") or 0)
                existing["order_total_rial"] = round(existing["order_total_rial"] + _float_num(ev.get("order_total_rial")), 2)

    reason_counts: dict[str, dict[str, Any]] = {}
    branches_with_no_order: set[int] = set()
    recent_no_orders: list[dict[str, Any]] = []

    for row in no_order_rows:
        bref = int(row["branch_ref"])
        vref = int(row["visitor_ref"])
        cref = int(row["customer_ref"])
        if bref not in allowed_branch_ids:
            continue
        d_iso = _iso_date(row["date"])
        tref = row.get("type_ref")
        reason_label = clean_text(row.get("reason") or (no_order_types.get(int(tref)) if tref else "") or "نامشخص")
        branches_with_no_order.add(bref)

        rc = reason_counts.setdefault(
            reason_label,
            {"type_id": int(tref) if tref is not None else None, "reason": reason_label, "count": 0, "customers": set()},
        )
        rc["count"] += 1
        rc["customers"].add(cref)

        # Ordered takes precedence over no-order for unique-customer conversion in window
        if cref not in ordered_by_bv[(bref, vref)]:
            no_order_by_bv[(bref, vref)].add(cref)
        if cref not in ordered_by_branch[bref]:
            no_order_by_branch[bref].add(cref)
        if d_iso:
            daily_customers[d_iso].add(cref)

        ts = _iso_dt(row.get("timestamp") or row["date"])
        if d_iso == day_str and cref not in day_no_order[(vref, bref)]:
            day_no_order[(vref, bref)][cref] = {
                "customer_ref": cref,
                "customer_code": row.get("customer_code"),
                "customer_name": row.get("customer_name"),
                "coords": row.get("coords"),
                "timestamp": ts,
                "route_name": clean_text(row.get("route_name")) or "—",
                "reason": reason_label,
                "description": clean_text(row.get("description")) or None,
            }

        recent_no_orders.append({
            "date": d_iso,
            "timestamp": ts,
            "scope": f"k:{bref}",
            "branch_name": branches.get(bref, f"شعبه {bref}"),
            "visitor_id": vref,
            "visitor_name": visitors.get(vref, {}).get("name") or f"ویزیتور {vref}",
            "route_name": clean_text(row.get("route_name")) or "—",
            "reason": reason_label,
            "description": clean_text(row.get("description")) or None,
            "customer_code": clean_text(row.get("customer_code")) or None if include_customer else None,
            "customer_name": clean_text(row.get("customer_name")) or None if include_customer else None,
        })

    recent_no_orders.sort(key=lambda x: (x["timestamp"] or x["date"]), reverse=True)
    recent_no_orders = recent_no_orders[:_MAX_EVENTS]

    # 2. Reason breakdown with percentage shares
    total_no_order_events = sum(r["count"] for r in reason_counts.values())
    by_reason = sorted(
        [
            {
                "type_id": r["type_id"],
                "reason": r["reason"],
                "count": r["count"],
                "share_pct": _pct(r["count"], total_no_order_events) or 0.0,
                "distinct_customers": len(r["customers"]),
            }
            for r in reason_counts.values()
        ],
        key=lambda x: (-x["count"], x["reason"]),
    )

    # 3. Schedule + visitor + branch summaries
    planned_by_bv: dict[tuple[int, int], int] = {}
    gps_planned_by_bv: dict[tuple[int, int], int] = {}
    branches_with_schedule: set[int] = set()
    for sr in sched_summary:
        bref = int(sr["branch_ref"])
        vref = int(sr["visitor_ref"])
        if bref not in allowed_branch_ids:
            continue
        planned = int(sr["planned_count"] or 0)
        planned_by_bv[(bref, vref)] = planned
        gps_planned_by_bv[(bref, vref)] = int(sr.get("gps_planned_count") or 0)
        if planned > 0:
            branches_with_schedule.add(bref)

    all_bv_keys = sorted(set(planned_by_bv) | set(ordered_by_bv) | set(no_order_by_bv))
    branch_agg: dict[int, dict[str, Any]] = {
        bref: {
            "scope": f"k:{bref}",
            "branch_name": branches.get(bref, f"شعبه {bref}"),
            "planned": 0,
            "ordered": 0,
            "no_order": 0,
            "unvisited": 0,
            "gps_valid_customers": 0,
            "gps_total_customers": 0,
        }
        for bref in sorted(allowed_branch_ids)
        if bref in branches
    }
    for cg in customer_gps_summary:
        bref = int(cg["branch_ref"])
        if bref in branch_agg:
            branch_agg[bref]["gps_total_customers"] = int(cg["total"] or 0)
            branch_agg[bref]["gps_valid_customers"] = int(cg["with_gps"] or 0)

    branch_planned_map: dict[int, int] = {}
    if branch_sched_summary is not None:
        for bs in branch_sched_summary:
            bref = int(bs["branch_ref"])
            if bref in allowed_branch_ids:
                branch_planned_map[bref] = int(bs["planned_count"] or 0)

    by_visitor: list[dict[str, Any]] = []
    for bref, vref in all_bv_keys:
        planned = planned_by_bv.get((bref, vref), 0)
        ord_cnt = len(ordered_by_bv.get((bref, vref), set()))
        no_cnt = len(no_order_by_bv.get((bref, vref), set()))
        visited = ord_cnt + no_cnt
        effective_planned = max(planned, visited)
        unvisited = max(0, planned - visited)

        b = branch_agg.setdefault(
            bref,
            {
                "scope": f"k:{bref}",
                "branch_name": branches.get(bref, f"شعبه {bref}"),
                "planned": 0,
                "ordered": 0,
                "no_order": 0,
                "unvisited": 0,
                "gps_valid_customers": 0,
                "gps_total_customers": 0,
            },
        )
        if branch_sched_summary is None:
            b["planned"] += planned

        vinfo = visitors.get(vref, {})
        by_visitor.append({
            "visitor_id": vref,
            "visitor_code": vinfo.get("code"),
            "visitor_name": vinfo.get("name") or f"ویزیتور {vref}",
            "scope": f"k:{bref}",
            "branch_name": branches.get(bref, f"شعبه {bref}"),
            "planned": planned,
            "ordered": ord_cnt,
            "no_order": no_cnt,
            "visited": visited,
            "unvisited": unvisited,
            "coverage_pct": _pct(visited, effective_planned) if effective_planned else None,
            "conversion_pct": _pct(ord_cnt, visited),
            "gps_stops": gps_planned_by_bv.get((bref, vref), 0),
        })

    by_visitor.sort(key=lambda x: (-x["visited"], -x["planned"], x["branch_name"], x["visitor_name"]))

    by_branch = []
    total_planned = 0
    total_ordered = 0
    total_no_order = 0
    total_unvisited = 0
    for bref, b in branch_agg.items():
        if branch_sched_summary is not None:
            b["planned"] = branch_planned_map.get(bref, 0)
        b["ordered"] = len(ordered_by_branch.get(bref, set()))
        b["no_order"] = len(no_order_by_branch.get(bref, set()))
        visited = b["ordered"] + b["no_order"]
        eff_planned = max(b["planned"], visited)
        b["unvisited"] = max(0, b["planned"] - visited)
        if b["planned"] == 0 and visited == 0 and b["gps_total_customers"] == 0:
            continue
        total_planned += b["planned"]
        total_ordered += b["ordered"]
        total_no_order += b["no_order"]
        total_unvisited += b["unvisited"]
        by_branch.append({
            **b,
            "visited": visited,
            "coverage_pct": _pct(visited, eff_planned) if eff_planned else None,
            "conversion_pct": _pct(b["ordered"], visited),
            "gps_coverage_pct": _pct(b["gps_valid_customers"], b["gps_total_customers"]),
        })
    by_branch.sort(key=lambda x: (-x["visited"], -x["planned"], x["branch_name"]))

    total_visited = total_ordered + total_no_order
    eff_total_planned = max(total_planned, total_visited)
    gps_valid_customers = sum(b["gps_valid_customers"] for b in branch_agg.values())
    gps_total_customers = sum(b["gps_total_customers"] for b in branch_agg.values())
    resolved_day_stats = day_stats if day_stats is not None else [
        {"date": d, "visited": len(daily_customers.get(d, set()))}
        for d in available_days
    ]

    # 4. Choose visitor for the daily route map if caller did not pick one
    active_day_pair: tuple[int, int] | None = None
    if selected_visitor_id is not None:
        # Match visitor's primary branch in day activity or schedule or visitor table
        cand_pairs = [
            (vref, bref)
            for (vref, bref) in (set(day_ordered) | set(day_no_order))
            if vref == selected_visitor_id and bref in allowed_branch_ids
        ]
        if cand_pairs:
            active_day_pair = cand_pairs[0]
        else:
            for row in day_planned_rows:
                if int(row["visitor_ref"]) == selected_visitor_id and int(row["branch_ref"]) in allowed_branch_ids:
                    active_day_pair = (selected_visitor_id, int(row["branch_ref"]))
                    break
            if active_day_pair is None and selected_visitor_id in visitors:
                vb = int(visitors[selected_visitor_id].get("branch_ref") or 0)
                if vb in allowed_branch_ids:
                    active_day_pair = (selected_visitor_id, vb)
    else:
        # Auto-pick visitor with highest day activity or scheduled stops on selected_day
        day_scores: dict[tuple[int, int], tuple[int, int, int]] = defaultdict(lambda: (0, 0, 0))
        for (vref, bref), items in day_ordered.items():
            o, no, p = day_scores[(vref, bref)]
            day_scores[(vref, bref)] = (o + len(items), no, p)
        for (vref, bref), items in day_no_order.items():
            o, no, p = day_scores[(vref, bref)]
            day_scores[(vref, bref)] = (o, no + len(items), p)
        for row in day_planned_rows:
            key = (int(row["visitor_ref"]), int(row["branch_ref"]))
            if key[1] in allowed_branch_ids:
                o, no, p = day_scores[key]
                day_scores[key] = (o, no, p + 1)
        if day_scores:
            active_day_pair = max(day_scores.items(), key=lambda kv: (kv[1][0] + kv[1][1], kv[1][2], -kv[0][0]))[0]
        elif by_visitor:
            first_v = by_visitor[0]
            active_day_pair = (int(first_v["visitor_id"]), int(first_v["scope"][2:]))

    # 5. Build route stops & chronological GPS path for active_day_pair
    stops_map: dict[int, dict[str, Any]] = {}
    route_names_set: set[str] = set()
    if active_day_pair:
        sel_vref, sel_bref = active_day_pair
        for row in day_planned_rows:
            if int(row["visitor_ref"]) != sel_vref or int(row["branch_ref"]) != sel_bref:
                continue
            cref = int(row["customer_ref"])
            rname = clean_text(row.get("route_name"))
            if rname:
                route_names_set.add(rname)
            coords = row.get("coords")
            if cref not in stops_map:
                stops_map[cref] = {
                    "customer_ref": cref,
                    "customer_code": clean_text(row.get("customer_code")) or None if include_customer else None,
                    "customer_name": clean_text(row.get("customer_name")) or None if include_customer else None,
                    "route_name": rname or "—",
                    "status": "unvisited",
                    "seq": None,
                    "timestamp": None,
                    "lat": coords[0] if coords else None,
                    "lon": coords[1] if coords else None,
                    "has_gps": coords is not None,
                    "order_count": 0,
                    "order_total_rial": 0.0,
                    "no_order_reason": None,
                    "no_order_description": None,
                }

        for cref, no_info in day_no_order.get((sel_vref, sel_bref), {}).items():
            if no_info.get("route_name") and no_info["route_name"] != "—":
                route_names_set.add(no_info["route_name"])
            coords = no_info.get("coords")
            st = stops_map.get(cref)
            if st is None:
                st = {
                    "customer_ref": cref,
                    "customer_code": clean_text(no_info.get("customer_code")) or None if include_customer else None,
                    "customer_name": clean_text(no_info.get("customer_name")) or None if include_customer else None,
                    "route_name": no_info.get("route_name") or "—",
                    "status": "no_order",
                    "seq": None,
                    "timestamp": no_info.get("timestamp"),
                    "lat": coords[0] if coords else None,
                    "lon": coords[1] if coords else None,
                    "has_gps": coords is not None,
                    "order_count": 0,
                    "order_total_rial": 0.0,
                    "no_order_reason": no_info.get("reason"),
                    "no_order_description": no_info.get("description"),
                }
                stops_map[cref] = st
            else:
                st["status"] = "no_order"
                st["timestamp"] = no_info.get("timestamp")
                st["no_order_reason"] = no_info.get("reason")
                st["no_order_description"] = no_info.get("description")
                if not st["has_gps"] and coords:
                    st["lat"], st["lon"], st["has_gps"] = coords[0], coords[1], True

        for cref, o_info in day_ordered.get((sel_vref, sel_bref), {}).items():
            coords = o_info.get("coords")
            st = stops_map.get(cref)
            if st is None:
                st = {
                    "customer_ref": cref,
                    "customer_code": clean_text(o_info.get("customer_code")) or None if include_customer else None,
                    "customer_name": clean_text(o_info.get("customer_name")) or None if include_customer else None,
                    "route_name": "خارج از مسیر برنامه‌ریزی‌شده",
                    "status": "ordered",
                    "seq": None,
                    "timestamp": o_info.get("timestamp"),
                    "lat": coords[0] if coords else None,
                    "lon": coords[1] if coords else None,
                    "has_gps": coords is not None,
                    "order_count": o_info["order_count"],
                    "order_total_rial": o_info["order_total_rial"],
                    "no_order_reason": None,
                    "no_order_description": None,
                }
                stops_map[cref] = st
            else:
                st["status"] = "ordered"
                st["timestamp"] = o_info.get("timestamp")
                st["order_count"] = o_info["order_count"]
                st["order_total_rial"] = o_info["order_total_rial"]
                if not st["has_gps"] and coords:
                    st["lat"], st["lon"], st["has_gps"] = coords[0], coords[1], True

    visited_stops = sorted(
        [s for s in stops_map.values() if s["status"] in ("ordered", "no_order")],
        key=lambda s: (s["timestamp"] or "9999", s["customer_ref"]),
    )
    for idx, st in enumerate(visited_stops, start=1):
        st["seq"] = idx

    unvisited_stops = sorted(
        [s for s in stops_map.values() if s["status"] == "unvisited"],
        key=lambda s: (s["has_gps"] is False, s["customer_ref"]),
    )
    stops = [*visited_stops, *unvisited_stops][:_MAX_DAY_STOPS]
    path = [
        {
            "seq": st["seq"],
            "lat": st["lat"],
            "lon": st["lon"],
            "status": st["status"],
            "timestamp": st["timestamp"],
            "customer_name": st["customer_name"],
        }
        for st in visited_stops
        if st["has_gps"] and st["lat"] is not None and st["lon"] is not None
    ]

    sel_v_info = visitors.get(active_day_pair[0], {}) if active_day_pair else {}
    route_map = {
        "day": day_str,
        "visitor_id": active_day_pair[0] if active_day_pair else None,
        "visitor_name": (sel_v_info.get("name") or f"ویزیتور {active_day_pair[0]}") if active_day_pair else None,
        "scope": f"k:{active_day_pair[1]}" if active_day_pair else None,
        "branch_name": branches.get(active_day_pair[1], f"شعبه {active_day_pair[1]}") if active_day_pair else None,
        "route_names": sorted(route_names_set),
        "total_stops": len(stops_map),
        "mapped_stops": sum(1 for s in stops_map.values() if s["has_gps"]),
        "unmapped_stops": sum(1 for s in stops_map.values() if not s["has_gps"]),
        "ordered_stops": sum(1 for s in stops_map.values() if s["status"] == "ordered"),
        "no_order_stops": sum(1 for s in stops_map.values() if s["status"] == "no_order"),
        "unvisited_stops": sum(1 for s in stops_map.values() if s["status"] == "unvisited"),
        "stops": stops,
        "path": path,
    }

    return {
        "kpis": {
            "planned_visits": total_planned,
            "visited_ordered": total_ordered,
            "visited_no_order": total_no_order,
            "visited_total": total_visited,
            "unvisited": total_unvisited,
            "visit_coverage_pct": _pct(total_visited, eff_total_planned) if eff_total_planned else None,
            "order_conversion_pct": _pct(total_ordered, total_visited),
            "no_order_total": total_no_order_events,
            "gps_valid_customers": gps_valid_customers,
            "gps_total_customers": gps_total_customers,
            "gps_coverage_pct": _pct(gps_valid_customers, gps_total_customers),
            "branches_with_schedule": len(branches_with_schedule),
            "branches_with_no_order": len(branches_with_no_order),
        },
        "by_reason": by_reason,
        "by_branch": by_branch,
        "by_visitor": by_visitor,
        "route_map": route_map,
        "no_order_events": recent_no_orders,
        "provenance": {
            "observed_at": obs_at,
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "day": day_str,
            "available_days": available_days,
            "day_stats": resolved_day_stats,
            "include_customer": include_customer,
            "coverage_note": "پوشش مسیر بر اساس مشتریان یکتای تخصیص‌داده‌شده در بازه محاسبه می‌شود (نه تکرار روزانهٔ مسیرها).",
            "gps_note": (
                "در کارآمد جدول tblVisitorPos مربوط به دستگاه POS است؛ مسیر حرکت از توالی زمانی سفارش و عدم خرید روی مختصات معتبر مشتریان ساخته می‌شود."
            ),
        },
    }


def query_field_visits(
    connection,
    scopes: list[str],
    date_from: date,
    date_to: date,
    *,
    day: date | None = None,
    visitor_id: int | None = None,
    include_customer: bool = False,
) -> dict[str, Any]:
    """Execute bounded read-only Karamad queries and return build_field_report output."""
    branch_ids = sorted({int(s[2:]) for s in scopes if _SCOPE_RE.match(s)})
    if not branch_ids:
        raise ValueError("No valid Karamad scopes supplied")
    marks = ",".join("?" for _ in branch_ids)
    cur = connection.cursor()
    try:
        # 1. Branches
        cur.execute(
            f"SELECT ID, Name FROM dbo.tblBranch WHERE ID IN ({marks}) OPTION(MAXDOP 1)",
            branch_ids,
        )
        branches = {int(r[0]): clean_text(r[1]) for r in cur.fetchall()}

        # 2. Visitors in scope (plus any visitor referenced in no-order/schedule/orders)
        cur.execute(
            f"SELECT ID, BranchRef, Code, Name FROM dbo.tblVisitor WHERE BranchRef IN ({marks}) OPTION(MAXDOP 1)",
            branch_ids,
        )
        visitors = {
            int(r[0]): {"branch_ref": int(r[1]), "code": clean_text(r[2]), "name": clean_text(r[3])}
            for r in cur.fetchall()
        }

        # 3. NoOrder types
        cur.execute("SELECT ID, Name FROM dbo.tblNoOrderType OPTION(MAXDOP 1)")
        no_order_types = {int(r[0]): clean_text(r[1]) for r in cur.fetchall()}

        # 4. Customer GPS coverage per branch
        cur.execute(
            f"""
            SELECT BranchRef,
                   COUNT(*) AS TotalCustomers,
                   SUM(CASE
                       WHEN (TRY_CAST(Latitude AS FLOAT) BETWEEN 24.0 AND 41.0 AND TRY_CAST(Longitude AS FLOAT) BETWEEN 43.0 AND 64.0)
                         OR (Latitude2 BETWEEN 24.0 AND 41.0 AND Longitude2 BETWEEN 43.0 AND 64.0)
                       THEN 1 ELSE 0
                   END) AS WithGps
            FROM dbo.tblCustomer
            WHERE Status = 1 AND BranchRef IN ({marks})
            GROUP BY BranchRef
            OPTION(MAXDOP 1)
            """,
            branch_ids,
        )
        customer_gps_summary = [
            {"branch_ref": int(r[0]), "total": int(r[1] or 0), "with_gps": int(r[2] or 0)}
            for r in cur.fetchall()
        ]

        # 5. Scheduled coverage summary per (BranchRef, VisitorRef) — unique customers in window
        cur.execute(
            f"""
            SELECT s.BranchRef, s.VisitorRef,
                   COUNT(DISTINCT rl.CustomerRef) AS PlannedCount,
                   COUNT(DISTINCT CASE
                       WHEN (TRY_CAST(c.Latitude AS FLOAT) BETWEEN 24.0 AND 41.0 AND TRY_CAST(c.Longitude AS FLOAT) BETWEEN 43.0 AND 64.0)
                         OR (c.Latitude2 BETWEEN 24.0 AND 41.0 AND c.Longitude2 BETWEEN 43.0 AND 64.0)
                       THEN rl.CustomerRef
                   END) AS GpsPlannedCount
            FROM dbo.tblVisitScheduler s
            JOIN dbo.tblRouteVisitLines rl ON rl.RouteRef = s.RouteRef
            JOIN dbo.tblCustomer c ON c.ID = rl.CustomerRef
            WHERE s.BranchRef IN ({marks}) AND s.DateE BETWEEN ? AND ? AND c.Status = 1
            GROUP BY s.BranchRef, s.VisitorRef
            OPTION(MAXDOP 1)
            """,
            (*branch_ids, date_from, date_to),
        )
        sched_summary = [
            {
                "branch_ref": int(r[0]),
                "visitor_ref": int(r[1]),
                "planned_count": int(r[2] or 0),
                "gps_planned_count": int(r[3] or 0),
            }
            for r in cur.fetchall()
            if r[0] is not None and r[1] is not None
        ]

        # Branch-level distinct scheduled customers so overlapping visitor routes don't inflate branch totals
        cur.execute(
            f"""
            SELECT s.BranchRef, COUNT(DISTINCT rl.CustomerRef) AS PlannedCount
            FROM dbo.tblVisitScheduler s
            JOIN dbo.tblRouteVisitLines rl ON rl.RouteRef = s.RouteRef
            JOIN dbo.tblCustomer c ON c.ID = rl.CustomerRef
            WHERE s.BranchRef IN ({marks}) AND s.DateE BETWEEN ? AND ? AND c.Status = 1
            GROUP BY s.BranchRef
            OPTION(MAXDOP 1)
            """,
            (*branch_ids, date_from, date_to),
        )
        branch_sched_summary = [
            {"branch_ref": int(r[0]), "planned_count": int(r[1] or 0)}
            for r in cur.fetchall()
            if r[0] is not None
        ]

        # 6. Available days with activity or schedule in [date_from, date_to]
        cur.execute(
            f"""
            SELECT DISTINCT TOP 31 DateE
            FROM dbo.tblVisitScheduler
            WHERE BranchRef IN ({marks}) AND DateE BETWEEN ? AND ?
            ORDER BY DateE DESC
            OPTION(MAXDOP 1)
            """,
            (*branch_ids, date_from, date_to),
        )
        sched_days = {_iso_date(r[0]) for r in cur.fetchall() if r[0]}

        # 7. Orders (tblFactorD, FactorStatus <> 2) grouped by Branch, Visitor, Customer, DateE
        cur.execute(
            f"""
            SELECT d.BranchRef, d.VisitorRef, d.CustomerRef, d.DateE,
                   MIN(d.CreateDate) AS FirstTime, COUNT(*) AS DocCount, SUM(d.FactorPriceP) AS SumPriceP,
                   c.Code, c.Name, c.Latitude, c.Longitude, c.Latitude2, c.Longitude2
            FROM dbo.tblFactorD d
            LEFT JOIN dbo.tblCustomer c ON c.ID = d.CustomerRef
            WHERE d.BranchRef IN ({marks}) AND d.DateE BETWEEN ? AND ? AND d.FactorStatus <> 2
              AND d.VisitorRef IS NOT NULL AND d.CustomerRef IS NOT NULL
            GROUP BY d.BranchRef, d.VisitorRef, d.CustomerRef, d.DateE,
                     c.Code, c.Name, c.Latitude, c.Longitude, c.Latitude2, c.Longitude2
            OPTION(MAXDOP 1)
            """,
            (*branch_ids, date_from, date_to),
        )
        order_events = []
        order_days = set()
        for r in cur.fetchall():
            d_iso = _iso_date(r[3])
            order_days.add(d_iso)
            order_events.append({
                "branch_ref": int(r[0]),
                "visitor_ref": int(r[1]),
                "customer_ref": int(r[2]),
                "date": d_iso,
                "timestamp": _iso_dt(r[4] or r[3]),
                "order_count": int(r[5] or 1),
                "order_total_rial": _float_num(r[6]),
                "customer_code": clean_text(r[7]),
                "customer_name": clean_text(r[8]),
                "coords": parse_iran_coords(r[9], r[10], r[11], r[12]),
            })

        # 8. NoOrder events
        cur.execute(
            f"""
            SELECT TOP 1000
                   v.BranchRef, n.VisitorRef, n.CustomerRef, CAST(n.DateE AS date) AS DDate,
                   n.DateE AS ExactTime, n.TypeRef, t.Name AS ReasonName,
                   rv.Name AS RouteName, n.Description,
                   c.Code, c.Name, c.Latitude, c.Longitude, c.Latitude2, c.Longitude2
            FROM dbo.tblNoOrder n
            JOIN dbo.tblVisitor v ON v.ID = n.VisitorRef
            LEFT JOIN dbo.tblNoOrderType t ON t.ID = n.TypeRef
            LEFT JOIN dbo.tblRouteVisit rv ON rv.ID = n.RouteRef
            LEFT JOIN dbo.tblCustomer c ON c.ID = n.CustomerRef
            WHERE v.BranchRef IN ({marks}) AND n.DateE >= ? AND n.DateE < DATEADD(day, 1, ?)
            ORDER BY n.DateE DESC
            OPTION(MAXDOP 1)
            """,
            (*branch_ids, date_from, date_to),
        )
        no_order_rows = []
        no_order_days = set()
        for r in cur.fetchall():
            d_iso = _iso_date(r[3])
            no_order_days.add(d_iso)
            no_order_rows.append({
                "branch_ref": int(r[0]),
                "visitor_ref": int(r[1]),
                "customer_ref": int(r[2]),
                "date": d_iso,
                "timestamp": _iso_dt(r[4]),
                "type_ref": int(r[5]) if r[5] is not None else None,
                "reason": clean_text(r[6]),
                "route_name": clean_text(r[7]),
                "description": clean_text(r[8]),
                "customer_code": clean_text(r[9]),
                "customer_name": clean_text(r[10]),
                "coords": parse_iran_coords(r[11], r[12], r[13], r[14]),
            })

        today_tehran = datetime.now(timezone.utc).astimezone(_TEHRAN_TZ).date().isoformat()
        available_days = sorted((sched_days | order_days | no_order_days) - {""}, reverse=True)
        day_custs_all: dict[str, set[int]] = defaultdict(set)
        day_custs_vis: dict[str, set[int]] = defaultdict(set)
        for ev in order_events:
            d_iso = ev["date"]
            cref = int(ev["customer_ref"])
            day_custs_all[d_iso].add(cref)
            if visitor_id is not None and int(ev["visitor_ref"]) == visitor_id:
                day_custs_vis[d_iso].add(cref)
        for nr in no_order_rows:
            d_iso = nr["date"]
            cref = int(nr["customer_ref"])
            day_custs_all[d_iso].add(cref)
            if visitor_id is not None and int(nr["visitor_ref"]) == visitor_id:
                day_custs_vis[d_iso].add(cref)

        daily_visited_for_pick = {
            d: len(day_custs_vis[d] if (visitor_id is not None and day_custs_vis[d]) else day_custs_all[d])
            for d in available_days
        }
        day_stats = [{"date": d, "visited": len(day_custs_all[d])} for d in available_days]

        if day is not None:
            selected_day = day
        else:
            selected_day = choose_default_day(available_days, daily_visited_for_pick, today_tehran, date_to)

        # 9. Day-level scheduled customers (bounded TOP 1200 across the single selected_day)
        day_params: list[Any] = [*branch_ids, selected_day]
        vis_filter = ""
        if visitor_id is not None:
            vis_filter = "AND s.VisitorRef = ?"
            day_params.append(int(visitor_id))
        cur.execute(
            f"""
            SELECT TOP 1200
                   s.BranchRef, s.VisitorRef, rl.CustomerRef, rv.Name AS RouteName,
                   c.Code, c.Name, c.Latitude, c.Longitude, c.Latitude2, c.Longitude2
            FROM dbo.tblVisitScheduler s
            JOIN dbo.tblRouteVisitLines rl ON rl.RouteRef = s.RouteRef
            JOIN dbo.tblCustomer c ON c.ID = rl.CustomerRef
            LEFT JOIN dbo.tblRouteVisit rv ON rv.ID = s.RouteRef
            WHERE s.BranchRef IN ({marks}) AND s.DateE = ? AND c.Status = 1 {vis_filter}
            ORDER BY rl.[Row], rl.CustomerRef
            OPTION(MAXDOP 1)
            """,
            tuple(day_params),
        )
        day_planned_rows = [
            {
                "branch_ref": int(r[0]),
                "visitor_ref": int(r[1]),
                "customer_ref": int(r[2]),
                "route_name": clean_text(r[3]),
                "customer_code": clean_text(r[4]),
                "customer_name": clean_text(r[5]),
                "coords": parse_iran_coords(r[6], r[7], r[8], r[9]),
            }
            for r in cur.fetchall()
            if r[0] is not None and r[1] is not None and r[2] is not None
        ]
    finally:
        cur.close()

    return build_field_report(
        scopes=scopes,
        date_from=date_from,
        date_to=date_to,
        selected_day=selected_day,
        selected_visitor_id=visitor_id,
        available_days=available_days,
        branches=branches,
        visitors=visitors,
        no_order_types=no_order_types,
        sched_summary=sched_summary,
        customer_gps_summary=customer_gps_summary,
        order_events=order_events,
        no_order_rows=no_order_rows,
        day_planned_rows=day_planned_rows,
        branch_sched_summary=branch_sched_summary,
        day_stats=day_stats,
        include_customer=include_customer,
    )
