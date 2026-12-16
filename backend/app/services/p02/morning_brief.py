"""Deterministic Morning Brief service for EXIR P02 Hybrid Operations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException
import jdatetime

_TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))


def _toman(rial_val: Any) -> int:
    try:
        dec = Decimal(str(rial_val or 0))
    except (InvalidOperation, TypeError, ValueError):
        return 0
    return int(round(float(dec) / 10.0))


def _rial(rial_val: Any) -> int:
    try:
        return int(round(float(Decimal(str(rial_val or 0)))))
    except (InvalidOperation, TypeError, ValueError):
        return 0


def _fmt_fa(num: int | float) -> str:
    return f"{int(round(num)):,}".translate(str.maketrans("0123456789,", "۰۱۲۳۴۵۶۷۸۹٬"))


def _branch_approval_breakdown(workspace) -> dict[str, dict[str, int]]:
    import json
    from app.services.p02.store import utc_now
    from app.services.p02.workspace import TEHRAN, _parse_tehran_dt, placeholders

    k_scopes = [s for s in workspace.scopes if s.startswith("k:")]
    if not k_scopes:
        return {}
    overdue_cutoff = utc_now().astimezone(TEHRAN) - timedelta(hours=48)
    predicate, args = workspace._case_focus("candidate")
    out: dict[str, dict[str, int]] = {}
    with workspace.store.transaction() as db:
        rows = db.execute(
            f"""SELECT c.scope, c.source_json
                FROM cases c LEFT JOIN feeds f USING(partition_key)
                WHERE c.scope IN ({placeholders(k_scopes)}) AND c.kind='approval' {predicate}""",
            (*k_scopes, *args),
        ).fetchall()
    for row in rows:
        sc = row["scope"]
        slot = out.setdefault(sc, {"over_200m": 0, "overdue_48h": 0})
        data = json.loads(row["source_json"])
        snap = data.get("approval_snapshot") or {}
        if Decimal(str(snap.get("total") or "0")) >= Decimal("2000000000"):
            slot["over_200m"] += 1
        created_dt = _parse_tehran_dt(data.get("created_at") or data.get("business_date"))
        stage_dt = _parse_tehran_dt(snap.get("last_confirmation_at")) or created_dt
        if stage_dt and stage_dt <= overdue_cutoff:
            slot["overdue_48h"] += 1
    return out


def _safe_branch_label(scope: str, raw_name: str | None) -> str:
    if scope.startswith("r:"):
        return f"تأمین کارخانه ({scope})"
    return (raw_name or "").strip() or f"شعبه کارآمد {scope[2:]}"


def build_morning_brief(
    workspace,
    *,
    include_live_watch: bool = True,
    include_live_field: bool = True,
) -> dict[str, Any]:
    """Assemble a PII-free, ranked morning operational brief from P02 services."""
    overview = workspace.overview()
    ov_metrics = overview.get("metrics") or {}
    approvals = workspace.approval_summary()
    orders = workspace.order_summary(None)
    tasks = workspace.task_summary(None)
    approval_branch_extras = _branch_approval_breakdown(workspace) if approvals.get("enabled") else {}

    partial_sources: list[str] = []
    watch_data: dict[str, Any] | None = None
    field_data: dict[str, Any] | None = None

    k_scopes = [s for s in workspace.scopes if s.startswith("k:") and workspace.grant.permits("read", s)]

    if include_live_watch and k_scopes:
        from app.services.p02.stock_watch import get_stock_watch

        try:
            watch_data = get_stock_watch(workspace)
        except HTTPException as exc:
            partial_sources.append(f"stock_watch:{exc.status_code}")

    if include_live_field and k_scopes:
        from app.services.p02.field_visits import get_field_visits

        try:
            field_data = get_field_visits(workspace)
        except HTTPException as exc:
            partial_sources.append(f"field_visits:{exc.status_code}")

    shortage = (watch_data or {}).get("shortage") or {}
    shortage_kpis = shortage.get("kpis") or {}
    expiry = (watch_data or {}).get("expiry") or {}
    expiry_summary = expiry.get("summary") if expiry.get("status") == "ok" else None
    field_kpis = (field_data or {}).get("kpis") or {}
    field_reasons = (field_data or {}).get("by_reason") or []

    # Merge branch bottlenecks across approvals, orders, pre-invoice shortage, and follow-up tasks (k:* scopes only, zero PII)
    branch_map: dict[str, dict[str, Any]] = {}

    def ensure_branch(scope: str, bname: str | None = None) -> dict[str, Any]:
        entry = branch_map.get(scope)
        label = _safe_branch_label(scope, bname)
        if entry is None:
            entry = {
                "scope": scope,
                "branch_name": label,
                "pending_approvals": 0,
                "overdue_48h_approvals": 0,
                "over_200m_approvals": 0,
                "partial_orders": 0,
                "cross_month_orders": 0,
                "awaiting_invoice": 0,
                "shortage_skus": 0,
                "at_risk_orders": 0,
                "shortage_value_toman": 0,
                "active_tasks": 0,
                "overdue_tasks": 0,
                "score": 0,
            }
            branch_map[scope] = entry
        elif label and entry["branch_name"].startswith("شعبه کارآمد"):
            entry["branch_name"] = label
        return entry

    for row in approvals.get("by_branch") or []:
        sc = row.get("scope") or ""
        if not sc.startswith("k:"):
            continue
        b = ensure_branch(sc, row.get("branch_name"))
        b["pending_approvals"] = int(row.get("count") or 0)
        ex = approval_branch_extras.get(sc) or {}
        b["overdue_48h_approvals"] = int(ex.get("overdue_48h") or 0)
        b["over_200m_approvals"] = int(ex.get("over_200m") or 0)

    for row in orders.get("by_branch") or []:
        sc = row.get("scope") or ""
        if not sc.startswith("k:"):
            continue
        b = ensure_branch(sc, row.get("branch_name"))
        b["partial_orders"] = int(row.get("partial") or 0)
        b["cross_month_orders"] = int(row.get("cross_month") or 0)
        b["awaiting_invoice"] = int(row.get("awaiting_invoice") or 0)

    for row in shortage.get("by_branch") or []:
        sc = row.get("scope") or ""
        if not sc.startswith("k:"):
            continue
        b = ensure_branch(sc, row.get("branch_name"))
        b["shortage_skus"] = int(row.get("shortage_skus") or 0)
        b["at_risk_orders"] = int(row.get("at_risk_orders") or 0)
        b["shortage_value_toman"] = _toman(row.get("shortage_value_rial"))

    for row in tasks.get("by_branch") or []:
        sc = row.get("scope") or ""
        if not sc.startswith("k:"):
            continue
        b = ensure_branch(sc, row.get("branch_name"))
        b["active_tasks"] = int(row.get("active") or 0)
        b["overdue_tasks"] = int(row.get("overdue") or 0)

    for b in branch_map.values():
        b["score"] = (
            b["overdue_tasks"] * 5
            + b["shortage_skus"] * 3
            + b["partial_orders"] * 3
            + b["cross_month_orders"] * 3
            + b["pending_approvals"] * 2
            + b["active_tasks"]
        )

    top_branches = sorted(
        [b for b in branch_map.values() if b["score"] > 0],
        key=lambda b: (-b["score"], -b["shortage_value_toman"], b["branch_name"]),
    )[:10]

    # Build normalized blocks (with explicit Rial + Toman where monetary)
    pending_total = (
        int(approvals.get("total_pending") or 0)
        if approvals.get("enabled")
        else int(ov_metrics.get("pending") or ov_metrics.get("candidate") or 0)
    )
    approvals_block = {
        "enabled": bool(approvals.get("enabled")),
        "total_pending": pending_total,
        "new_24h": int(approvals.get("new_24h") or 0),
        "overdue_48h": int(approvals.get("overdue_48h") or 0),
        "over_100m": int(approvals.get("over_100m") or 0),
        "over_200m": int(approvals.get("over_200m") or 0),
        "flagged_risk": approvals.get("flagged_risk"),
    }

    orders_block = {
        "enabled": bool(orders.get("enabled")),
        "total_orders": int(orders.get("total_orders") or 0),
        "partial_orders": int(orders.get("partial_orders") or ov_metrics.get("partial_orders") or 0),
        "awaiting_invoice": int(orders.get("awaiting_invoice") or ov_metrics.get("awaiting_invoice") or 0),
        "pending_approval": int(orders.get("pending_approval") or 0),
        "cross_month": int(orders.get("cross_month") or ov_metrics.get("cross_month") or 0),
        "long_open": int(orders.get("long_open") or 0),
        "invoiced_complete": int(orders.get("invoiced_complete") or 0),
        "total_remaining_rial": _rial(orders.get("total_remaining_rial")),
        "total_remaining_toman": _toman(orders.get("total_remaining_rial")),
    }

    shortage_block = {
        "available": watch_data is not None,
        "shortage_skus": int(shortage_kpis.get("shortage_skus") or 0),
        "zero_stock_skus": int(shortage_kpis.get("zero_stock_skus") or 0),
        "contention_skus": int(shortage_kpis.get("contention_skus") or 0),
        "at_risk_orders": int(shortage_kpis.get("at_risk_orders") or 0),
        "branches_with_shortage": int(shortage_kpis.get("branches_with_shortage") or 0),
        "shortage_value_rial": _rial(shortage_kpis.get("shortage_value_rial")),
        "shortage_value_toman": _toman(shortage_kpis.get("shortage_value_rial")),
    }

    expiry_block = {
        "available": expiry_summary is not None,
        "expired": int((expiry_summary or {}).get("expired") or 0),
        "expiring_30d": int((expiry_summary or {}).get("expiring_30d") or 0),
        "expiring_90d": int((expiry_summary or {}).get("expiring_90d") or 0),
        "near_90d_total": int((expiry_summary or {}).get("near_90d_total") or 0),
    }

    top_reason = field_reasons[0] if field_reasons else None
    field_block = {
        "available": field_data is not None,
        "planned_visits": int(field_kpis.get("planned_visits") or 0),
        "visited_total": int(field_kpis.get("visited_total") or 0),
        "visit_coverage_pct": field_kpis.get("visit_coverage_pct"),
        "order_conversion_pct": field_kpis.get("order_conversion_pct"),
        "no_order_total": int(field_kpis.get("no_order_total") or 0),
        "top_no_order_reason": (
            {"reason": top_reason["reason"], "count": top_reason["count"], "share_pct": top_reason["share_pct"]}
            if top_reason
            else None
        ),
    }

    tasks_block = {
        "active": int(tasks.get("active") or ov_metrics.get("active") or 0),
        "mine": int(tasks.get("mine") or ov_metrics.get("mine") or 0),
        "today": int(tasks.get("today") or ov_metrics.get("today") or 0),
        "due": int(tasks.get("due") or ov_metrics.get("due") or 0),
        "overdue": int(tasks.get("overdue") or ov_metrics.get("overdue") or 0),
        "unassigned": int(tasks.get("unassigned") or ov_metrics.get("unassigned") or 0),
        "with_draft": int(tasks.get("with_draft") or ov_metrics.get("with_draft") or 0),
    }

    # Ranked operational priorities
    priorities: list[dict[str, Any]] = []

    if approvals_block["overdue_48h"] or approvals_block["over_200m"] or approvals_block["total_pending"]:
        sev = "critical" if (approvals_block["overdue_48h"] or approvals_block["over_200m"]) else "warning"
        priorities.append({
            "code": "approvals_pending",
            "severity": sev,
            "title": f"{_fmt_fa(approvals_block['total_pending'])} درخواست در صف انتظار تأیید",
            "detail": (
                f"{_fmt_fa(approvals_block['overdue_48h'])} معطل بالای ۴۸ ساعت · "
                f"{_fmt_fa(approvals_block['over_200m'])} مورد بالای ۲۰۰ میلیون تومان · "
                f"{_fmt_fa(approvals_block['new_24h'])} جدید"
            ),
            "count": approvals_block["total_pending"],
            "tab": "approval",
            "focus": "candidate",
        })

    if shortage_block["shortage_skus"]:
        sev = "critical" if shortage_block["zero_stock_skus"] else "warning"
        priorities.append({
            "code": "preinvoice_shortage",
            "severity": sev,
            "title": f"{_fmt_fa(shortage_block['shortage_skus'])} قلم با کسری قبل از صدور فاکتور",
            "detail": (
                f"{_fmt_fa(shortage_block['at_risk_orders'])} سفارش باز در معرض کسری "
                f"({_fmt_fa(shortage_block['zero_stock_skus'])} موجودی صفر · {_fmt_fa(shortage_block['contention_skus'])} رقابت چند سفارش) · "
                f"حدود {_fmt_fa(shortage_block['shortage_value_toman'])} تومان"
            ),
            "count": shortage_block["shortage_skus"],
            "tab": "watch",
            "focus": None,
        })

    if orders_block["partial_orders"] or orders_block["cross_month"]:
        priorities.append({
            "code": "incomplete_orders",
            "severity": "warning",
            "title": f"{_fmt_fa(orders_block['partial_orders'])} سفارش ناقص و {_fmt_fa(orders_block['cross_month'])} انتقال به ماه بعد",
            "detail": (
                f"{_fmt_fa(orders_block['awaiting_invoice'])} تأییدشده آماده فاکتور · "
                f"ماندهٔ باز {_fmt_fa(orders_block['total_remaining_toman'])} تومان"
            ),
            "count": orders_block["partial_orders"] + orders_block["cross_month"],
            "tab": "order",
            "focus": None,
        })

    if tasks_block["overdue"] or tasks_block["today"]:
        sev = "critical" if tasks_block["overdue"] else "warning"
        priorities.append({
            "code": "followup_tasks",
            "severity": sev,
            "title": f"{_fmt_fa(tasks_block['overdue'])} پیگیری موعدگذشته و {_fmt_fa(tasks_block['today'])} کار امروز",
            "detail": (
                f"کل پیگیری‌های باز: {_fmt_fa(tasks_block['active'])} · "
                f"دارای پیش‌نویس نامه: {_fmt_fa(tasks_block['with_draft'])}"
            ),
            "count": tasks_block["overdue"] + tasks_block["today"],
            "tab": "tasks",
            "focus": "overdue" if tasks_block["overdue"] else "today",
        })

    if expiry_block["available"] and (expiry_block["expired"] or expiry_block["near_90d_total"]):
        priorities.append({
            "code": "factory_expiry",
            "severity": "warning" if expiry_block["expiring_30d"] == 0 and expiry_block["expired"] == 0 else "critical",
            "title": f"{_fmt_fa(expiry_block['near_90d_total'])} بچ زیر ۹۰ روز انقضا در انبار محصول",
            "detail": (
                f"{_fmt_fa(expiry_block['expiring_30d'])} مورد زیر ۳۰ روز · "
                f"{_fmt_fa(expiry_block['expired'])} بچ منقضی (راهکاران)"
            ),
            "count": expiry_block["near_90d_total"] + expiry_block["expired"],
            "tab": "watch",
            "focus": None,
        })

    if field_block["available"] and field_block["no_order_total"] and top_reason:
        priorities.append({
            "code": "field_no_order",
            "severity": "info",
            "title": f"{_fmt_fa(field_block['no_order_total'])} ثبت عدم خرید در ویزیت‌های میدانی",
            "detail": f"شایع‌ترین علت: «{top_reason['reason']}» ({_fmt_fa(top_reason['count'])} مورد)",
            "count": field_block["no_order_total"],
            "tab": "field",
            "focus": None,
        })

    sev_rank = {"critical": 0, "warning": 1, "info": 2}
    priorities.sort(key=lambda p: (sev_rank.get(p["severity"], 9), -p["count"]))
    priorities = priorities[:6]

    now_tehran = datetime.now(timezone.utc).astimezone(_TEHRAN_TZ)
    jtoday = jdatetime.date.fromgregorian(date=now_tehran.date()).strftime("%Y/%m/%d")
    headline = (
        f"خلاصه صبحگاهی هیبرید ({jtoday}): "
        f"{_fmt_fa(approvals_block['total_pending'])} تأیید در انتظار، "
        f"{_fmt_fa(shortage_block['shortage_skus'])} قلم کسری قبل از فاکتور، "
        f"{_fmt_fa(orders_block['partial_orders'])} سفارش ناقص، "
        f"{_fmt_fa(tasks_block['overdue'])} پیگیری موعدگذشته."
    )
    summary_lines = [headline] + [f"• {p['title']} — {p['detail']}" for p in priorities]
    if top_branches:
        top3 = "، ".join(f"{b['branch_name']}" for b in top_branches[:3])
        summary_lines.append(f"• شعب دارای بیشترین گلوگاه: {top3}")

    return {
        "headline": headline,
        "plain_summary": "\n".join(summary_lines),
        "priorities": priorities,
        "approvals": approvals_block,
        "orders": orders_block,
        "shortage": shortage_block,
        "expiry": expiry_block,
        "field": field_block,
        "tasks": tasks_block,
        "top_branches": top_branches,
        "provenance": {
            "observed_at": now_tehran.isoformat(),
            "jalali_date": jtoday,
            "mode": workspace.config.mode,
            "scope_count": len(k_scopes),
            "partial_sources": partial_sources,
        },
    }
