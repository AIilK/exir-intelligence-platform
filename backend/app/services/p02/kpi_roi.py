"""Operational KPI pillars, transparent ROI model, and production readiness checks for P02."""

from __future__ import annotations

from datetime import datetime
import os
from typing import Any

from app.core.config import settings
from app.services.p02.morning_brief import build_morning_brief
from app.services.p02.workspace import placeholders


def _pct(num: float, den: float) -> float | None:
    if den <= 0:
        return None
    return round((num / den) * 100.0, 1)


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _store_activity(workspace) -> dict[str, Any]:
    scopes = list(workspace.scopes)
    kinds = workspace.enabled_kinds()
    if not scopes or not kinds:
        return {
            "tasks_total": 0, "tasks_closed": 0, "avg_resolution_hours": None,
            "notes_count": 0, "drafts_created": 0, "drafts_reviewed": 0, "drafts_sent": 0,
            "audit_events_count": 0, "feeds_total": 0, "feeds_ok": 0, "feeds_failed": 0,
        }

    scope_ph = placeholders(scopes)
    kind_ph = placeholders(kinds)
    with workspace.store.transaction() as db:
        task_rows = db.execute(
            f"""SELECT t.state, t.created_at, t.updated_at
                FROM tasks t JOIN cases c USING(case_key)
                WHERE t.scope IN ({scope_ph}) AND c.kind IN ({kind_ph})""",
            (*scopes, *kinds),
        ).fetchall()

        notes_count = db.execute(
            f"""SELECT COUNT(*)
                FROM notes n JOIN tasks t ON t.id = n.task_id JOIN cases c USING(case_key)
                WHERE t.scope IN ({scope_ph}) AND c.kind IN ({kind_ph})""",
            (*scopes, *kinds),
        ).fetchone()[0]

        draft_row = db.execute(
            f"""SELECT COUNT(*),
                       SUM(CASE WHEN d.reviewed_at IS NOT NULL THEN 1 ELSE 0 END),
                       SUM(CASE WHEN d.reported_sent_at IS NOT NULL THEN 1 ELSE 0 END)
                FROM drafts d JOIN tasks t ON t.id = d.task_id JOIN cases c USING(case_key)
                WHERE t.scope IN ({scope_ph}) AND c.kind IN ({kind_ph})""",
            (*scopes, *kinds),
        ).fetchone()

        audit_count = db.execute(
            f"SELECT COUNT(*) FROM audit WHERE scope IN ({scope_ph})",
            (*scopes,),
        ).fetchone()[0]

        feed_rows = db.execute(
            f"SELECT status FROM feeds WHERE scope IN ({scope_ph}) AND kind IN ({kind_ph})",
            (*scopes, *kinds),
        ).fetchall()

    tasks_total = len(task_rows)
    closed_hours: list[float] = []
    for r in task_rows:
        if r["state"] in ("closed_local", "resolved_erp"):
            dt1 = _parse_iso(r["created_at"])
            dt2 = _parse_iso(r["updated_at"])
            if dt1 and dt2 and dt2 >= dt1:
                closed_hours.append((dt2 - dt1).total_seconds() / 3600.0)

    feeds_total = len(feed_rows)
    feeds_ok = sum(1 for r in feed_rows if r["status"] in ("ok", "complete", "recorded", "fresh"))
    feeds_failed = sum(1 for r in feed_rows if r["status"] == "failed")

    return {
        "tasks_total": tasks_total,
        "tasks_closed": len(closed_hours),
        "avg_resolution_hours": round(sum(closed_hours) / len(closed_hours), 1) if closed_hours else None,
        "notes_count": int(notes_count or 0),
        "drafts_created": int((draft_row[0] if draft_row else 0) or 0),
        "drafts_reviewed": int((draft_row[1] if draft_row else 0) or 0),
        "drafts_sent": int((draft_row[2] if draft_row else 0) or 0),
        "audit_events_count": int(audit_count or 0),
        "feeds_total": feeds_total,
        "feeds_ok": feeds_ok,
        "feeds_failed": feeds_failed,
    }


def _readiness_checks(workspace, activity: dict[str, Any], brief: dict[str, Any]) -> dict[str, Any]:
    from app.chatbot import p02_tools

    mode = workspace.config.mode
    partial = set(brief["provenance"].get("partial_sources") or [])
    checks = []

    checks.append({
        "key": "auth_enforced",
        "status": "pass" if settings.auth_enabled else "fail",
        "title": "احراز هویت و کنترل دسترسی",
        "detail": "ورود اجباری و مجوز P02 فعال است." if settings.auth_enabled else "AUTH_ENABLED خاموش است.",
    })
    checks.append({
        "key": "p02_state_db",
        "status": "pass" if mode in ("pilot", "live") else "warn",
        "title": "پایگاه‌داده ماندگار عملیات هوشمند",
        "detail": f"حالت فعلی: {mode} (ذخیره‌سازی SQLite محلی فعال)." if mode in ("pilot", "live") else "حالت fixture (فقط دادهٔ آزمایشی).",
    })

    k_ok = workspace.config.allows("KARAMAD") and "stock_watch:503" not in partial and "field_visits:503" not in partial
    checks.append({
        "key": "karamad_connection",
        "status": "pass" if k_ok else ("warn" if mode == "fixture" else "fail"),
        "title": "اتصال خواندنی کارآمد",
        "detail": "خوانش فروش، درخواست، موجودی شعبه و ویزیت میدانی سالم است." if k_ok else "منبع کارآمد غیرفعال یا با خطای جزئی مواجه است.",
    })

    r_enabled = workspace.config.allows("RAHKARAN")
    r_expiry_ok = bool(brief["expiry"].get("available"))
    checks.append({
        "key": "rahkaran_connection",
        "status": "pass" if (r_enabled and r_expiry_ok) else "warn",
        "title": "اتصال خواندنی راهکاران",
        "detail": "تأمین کارخانه و پایش انقضای بچ‌ها متصل است." if (r_enabled and r_expiry_ok) else "دسترسی راهکاران یا انقضای بچ‌ها در این نشست فعال نیست.",
    })

    bg_ok = os.environ.get("P02_BACKGROUND_ENABLED") == "1" and os.environ.get("P02_OPERATIONAL_SYNC_ENABLED") == "1"
    checks.append({
        "key": "background_scheduler",
        "status": "pass" if bg_ok else "warn",
        "title": "همگام‌سازی خودکار دوره‌ای",
        "detail": "جاب پس‌زمینه برای همگام‌سازی خودکار روشن است." if bg_ok else "همگام‌سازی پس‌زمینه خاموش است (فقط تازه‌سازی دستی/دستی در پیش‌نمایش).",
    })

    llm_ready = bool(settings.openai_api_key)
    tools_count = len(p02_tools.TOOLS)
    checks.append({
        "key": "chatbot_integration",
        "status": "pass" if (tools_count >= 4 and llm_ready) else "warn",
        "title": "دستیار پرسش‌گر و خلاصه صبحگاهی",
        "detail": (
            f"{tools_count} ابزار خواندنی P02 ثبت شده (حالت کامل LLM فعال)."
            if llm_ready
            else f"{tools_count} ابزار خواندنی P02 ثبت شده (فعلاً حالت قطعی آفلاین rules-p02 فعال است؛ کلید OpenAI تنظیم نشده)."
        ),
    })

    ctrl_runtime = os.environ.get("EXIR_P02_CONTROLLED_RUNTIME") == "1"
    checks.append({
        "key": "production_host_mode",
        "status": "warn" if ctrl_runtime else "pass",
        "title": "حالت استقرار (پیش‌نمایش در برابر پروداکشن کامل)",
        "detail": (
            "در حالت پیش‌نمایش ایزوله اجرا می‌شود (مناسب تست با کارشناس فروش)."
            if ctrl_runtime
            else "در سرویس کامل یکپارچه آمادهٔ بهره‌برداری است."
        ),
    })

    passed = sum(1 for c in checks if c["status"] == "pass")
    warnings = sum(1 for c in checks if c["status"] == "warn")
    failed = sum(1 for c in checks if c["status"] == "fail")
    return {
        "passed": passed,
        "warnings": warnings,
        "failed": failed,
        "total": len(checks),
        "ready_for_pilot": failed == 0,
        "checks": checks,
    }


def build_kpi_roi(
    workspace,
    *,
    include_live: bool = True,
    minutes_per_approval: float = 6.0,
    minutes_per_followup: float = 12.0,
    minutes_per_draft: float = 15.0,
    hourly_cost_toman: int = 250_000,
    shortage_recovery_pct: float = 20.0,
) -> dict[str, Any]:
    """Compute operational KPIs, conservative real-activity ROI, and readiness gates."""
    brief = build_morning_brief(
        workspace,
        include_live_watch=include_live,
        include_live_field=include_live,
    )
    activity = _store_activity(workspace)

    ap = brief["approvals"]
    ord_b = brief["orders"]
    sh = brief["shortage"]
    ex = brief["expiry"]
    fd = brief["field"]
    tk = brief["tasks"]

    if ap["enabled"]:
        approval_sla_pct = 100.0 if ap["total_pending"] == 0 else _pct(
            max(0, ap["total_pending"] - ap["overdue_48h"]),
            ap["total_pending"],
        )
    else:
        approval_sla_pct = None

    kpis = {
        "approval_sla_pct": approval_sla_pct,
        "approval_pending": ap["total_pending"],
        "approval_overdue_48h": ap["overdue_48h"],
        "order_fill_rate_pct": _pct(ord_b["invoiced_complete"], ord_b["total_orders"]),
        "partial_orders": ord_b["partial_orders"],
        "cross_month_orders": ord_b["cross_month"],
        "field_coverage_pct": fd["visit_coverage_pct"],
        "field_conversion_pct": fd["order_conversion_pct"],
        "no_order_total": fd["no_order_total"],
        "task_closure_rate_pct": _pct(activity["tasks_closed"], activity["tasks_total"]),
        "tasks_total": activity["tasks_total"],
        "tasks_closed": activity["tasks_closed"],
        "tasks_active": tk["active"],
        "avg_resolution_hours": activity["avg_resolution_hours"],
        "feed_health_pct": _pct(activity["feeds_ok"], activity["feeds_total"]),
        "shortage_sku_count": sh["shortage_skus"],
        "at_risk_orders": sh["at_risk_orders"],
        "shortage_value_toman": sh["shortage_value_toman"],
        "near_expiry_90d": ex["near_90d_total"] if ex["available"] else None,
        "expired_batches": ex["expired"] if ex["available"] else None,
    }

    monitored_approvals = int(ap["total_pending"])
    tracked_tasks = int(activity["tasks_total"])
    generated_drafts = int(activity["drafts_created"])

    est_minutes = round(
        monitored_approvals * float(minutes_per_approval)
        + tracked_tasks * float(minutes_per_followup)
        + generated_drafts * float(minutes_per_draft),
        1,
    )
    est_hours = round(est_minutes / 60.0, 2)
    labor_saving_toman = int(round(est_hours * int(hourly_cost_toman)))
    recoverable_shortage_toman = int(round(sh["shortage_value_toman"] * (float(shortage_recovery_pct) / 100.0)))
    total_impact_toman = labor_saving_toman + recoverable_shortage_toman

    roi = {
        "assumptions": {
            "minutes_per_approval": minutes_per_approval,
            "minutes_per_followup": minutes_per_followup,
            "minutes_per_draft": minutes_per_draft,
            "hourly_cost_toman": hourly_cost_toman,
            "shortage_recovery_pct": shortage_recovery_pct,
        },
        "measured_activity": {
            "monitored_approvals": monitored_approvals,
            "tracked_tasks": tracked_tasks,
            "logged_notes": activity["notes_count"],
            "generated_drafts": generated_drafts,
            "audit_events": activity["audit_events_count"],
            "identified_shortage_toman": sh["shortage_value_toman"],
            "identified_remaining_order_toman": ord_b["total_remaining_toman"],
        },
        "estimated_minutes_saved": est_minutes,
        "estimated_hours_saved": est_hours,
        "estimated_labor_saving_toman": labor_saving_toman,
        "estimated_recoverable_shortage_toman": recoverable_shortage_toman,
        "estimated_total_impact_toman": total_impact_toman,
        "methodology_note": (
            "تعداد درخواست‌ها، پیگیری‌ها، پیش‌نویس‌های نامه و مبلغ کسری کشف‌شده از داده‌های واقعی سیستم خوانده می‌شود؛ "
            "ساعت صرفه‌جویی و ارزش قابل‌نجات بر اساس مفروضات قابل‌تنظیم بالای جدول محاسبه می‌شوند."
        ),
    }

    return {
        "kpis": kpis,
        "roi": roi,
        "readiness": _readiness_checks(workspace, activity, brief),
        "provenance": brief["provenance"],
    }
