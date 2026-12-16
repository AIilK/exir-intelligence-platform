"""Scoped, PII-free read-only chatbot tools for EXIR P02 Hybrid Operations."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.api.v1 import p02 as p02_api
from app.services.p02.access import Config, authenticated_grant
from app.services.p02.field_visits import get_field_visits
from app.services.p02.morning_brief import _branch_approval_breakdown, _fmt_fa, _toman, build_morning_brief
from app.services.p02.stock_watch import get_stock_watch
from app.services.p02.store import Store
from app.services.p02.workspace import Workspace


def _norm(val: Any) -> str:
    return " ".join(
        str(val or "")
        .replace("ي", "ی")
        .replace("ك", "ک")
        .replace("\u200c", " ")
        .replace("\xa0", " ")
        .lower()
        .split()
    )


def _resolve_workspace(user: dict[str, Any] | None) -> Workspace:
    if not user or not user.get("is_active", True):
        raise PermissionError("کاربر فعال وارد نشده است.")
    try:
        config = Config.from_env()
        if config.mode == "off" or not config.database or not config.database.is_file():
            raise RuntimeError("ماژول عملیات هوشمند هیبرید فعال یا آماده نیست.")
        registry = config.registry()
        grant = authenticated_grant(user, registry)
    except HTTPException as exc:
        if exc.status_code == 403:
            raise PermissionError("کاربر دسترسی یا مجوز دامنهٔ عملیات هوشمند هیبرید را ندارد.") from exc
        raise RuntimeError(f"وضعیت عملیات هوشمند هیبرید در دسترس نیست ({exc.detail}).") from exc
    return Workspace(
        Store(config.database, config.mode),
        config,
        grant,
        registry,
        p02_api.active_ids,
        lambda ids: {},  # Strictly withhold personal names from external LLM prompts
    )


def _match_branch(name: str | None, needle: str | None) -> bool:
    if not needle or not needle.strip():
        return True
    return _norm(needle) in _norm(name)


def _scope_for_branch(ws: Workspace, branch: str | None) -> str | None:
    if not branch or not branch.strip():
        return None
    orders = ws.order_summary(None)
    for row in orders.get("by_branch") or []:
        if _match_branch(row.get("branch_name"), branch):
            return row.get("scope")
    approvals = ws.approval_summary()
    for row in approvals.get("by_branch") or []:
        if _match_branch(row.get("branch_name"), branch):
            return row.get("scope")
    return None


def hybrid_morning_brief(_user: dict[str, Any] | None = None) -> dict[str, Any]:
    """خلاصه مدیریتی صبحگاهی عملیات هوشمند هیبرید بدون داده شخصی مشتریان."""
    ws = _resolve_workspace(_user)
    brief = build_morning_brief(ws, include_live_watch=True, include_live_field=True)
    return {
        "headline": brief["headline"],
        "priorities": brief["priorities"],
        "approvals": brief["approvals"],
        "orders": {k: v for k, v in brief["orders"].items() if not k.endswith("_rial")},
        "shortage": {k: v for k, v in brief["shortage"].items() if not k.endswith("_rial")},
        "expiry": brief["expiry"],
        "field": brief["field"],
        "tasks": brief["tasks"],
        "top_branches": brief["top_branches"][:8],
        "provenance": brief["provenance"],
    }


def hybrid_approval_bottlenecks(branch: str | None = None, _user: dict[str, Any] | None = None) -> dict[str, Any]:
    """گلوگاه‌های صف تأیید درخواست‌ها (تعداد، معطل بالای ۴۸ ساعت، بالای ۲۰۰ میلیون تومان به تفکیک شعبه)."""
    ws = _resolve_workspace(_user)
    summary = ws.approval_summary()
    extras = _branch_approval_breakdown(ws) if summary.get("enabled") else {}
    rows = []
    for item in summary.get("by_branch") or []:
        sc = item.get("scope") or ""
        bname = item.get("branch_name") or f"شعبه کارآمد {sc[2:]}"
        if not _match_branch(bname, branch):
            continue
        ex = extras.get(sc) or {}
        rows.append({
            "scope": sc,
            "branch_name": bname,
            "pending": int(item.get("count") or 0),
            "overdue_48h": int(ex.get("overdue_48h") or 0),
            "over_200m": int(ex.get("over_200m") or 0),
        })
    rows.sort(key=lambda r: (-r["overdue_48h"], -r["over_200m"], -r["pending"], r["branch_name"]))
    return {
        "enabled": bool(summary.get("enabled")),
        "total_pending": int(summary.get("total_pending") or 0),
        "new_24h": int(summary.get("new_24h") or 0),
        "overdue_48h": int(summary.get("overdue_48h") or 0),
        "over_100m": int(summary.get("over_100m") or 0),
        "over_200m": int(summary.get("over_200m") or 0),
        "flagged_risk": summary.get("flagged_risk"),
        "branches": rows[:12],
        "note": "آمار بدون نام مشتریان؛ مبالغ آستانه ۱۰۰ و ۲۰۰ میلیون تومان.",
    }


def hybrid_order_shortages(branch: str | None = None, _user: dict[str, Any] | None = None) -> dict[str, Any]:
    """سفارش‌های ناقص، انتقال به ماه بعد، کسری قبل از فاکتور و کالاهای نزدیک انقضا (بدون نام مشتری)."""
    ws = _resolve_workspace(_user)
    req_scope = _scope_for_branch(ws, branch)
    orders = ws.order_summary(req_scope)
    order_branches = [
        {
            "scope": b.get("scope"),
            "branch_name": b.get("branch_name") or f"شعبه {str(b.get('scope') or '')[2:]}",
            "total": int(b.get("total") or 0),
            "partial": int(b.get("partial") or 0),
            "awaiting_invoice": int(b.get("awaiting_invoice") or 0),
            "cross_month": int(b.get("cross_month") or 0),
        }
        for b in (orders.get("by_branch") or [])
        if _match_branch(b.get("branch_name"), branch)
    ]
    order_branches.sort(key=lambda b: (-(b["partial"] + b["cross_month"]), -b["total"]))

    watch = get_stock_watch(ws, scope=req_scope)
    skpis = watch["shortage"]["kpis"]
    short_branches = [
        {
            "scope": b["scope"],
            "branch_name": b["branch_name"],
            "shortage_skus": b["shortage_skus"],
            "zero_stock_skus": b["zero_stock_skus"],
            "contention_skus": b["contention_skus"],
            "at_risk_orders": b["at_risk_orders"],
            "shortage_value_toman": _toman(b["shortage_value_rial"]),
        }
        for b in (watch["shortage"].get("by_branch") or [])
        if b["shortage_skus"] > 0 and _match_branch(b.get("branch_name"), branch)
    ]
    top_skus = [
        {
            "branch_name": s["branch_name"],
            "goods_code": s["goods_code"],
            "goods_name": s["goods_name"],
            "sellable_stock_qty": s["sellable_stock_qty"],
            "open_demand_qty": s["open_demand_qty"],
            "shortage_qty": s["shortage_qty"],
            "open_order_count": s["open_order_count"],
            "affected_value_toman": _toman(s["affected_value_rial"]),
            "severity": s["severity"],
        }
        for s in (watch["shortage"].get("shortage_skus") or [])[:8]
    ]
    expiry = watch["expiry"]
    return {
        "order_lifecycle": {
            "total_orders": int(orders.get("total_orders") or 0),
            "partial_orders": int(orders.get("partial_orders") or 0),
            "awaiting_invoice": int(orders.get("awaiting_invoice") or 0),
            "cross_month": int(orders.get("cross_month") or 0),
            "long_open": int(orders.get("long_open") or 0),
            "total_remaining_toman": _toman(orders.get("total_remaining_rial")),
            "branches": order_branches[:10],
        },
        "preinvoice_shortage": {
            "shortage_skus": skpis["shortage_skus"],
            "zero_stock_skus": skpis["zero_stock_skus"],
            "contention_skus": skpis["contention_skus"],
            "at_risk_orders": skpis["at_risk_orders"],
            "shortage_value_toman": _toman(skpis["shortage_value_rial"]),
            "branches": short_branches[:10],
            "top_skus": top_skus,
        },
        "factory_expiry": {
            "status": expiry.get("status"),
            "summary": expiry.get("summary"),
            "near_items": (expiry.get("items") or [])[:6],
        },
    }


def hybrid_field_and_tasks(branch: str | None = None, _user: dict[str, Any] | None = None) -> dict[str, Any]:
    """آمار ویزیت میدانی، دلایل عدم خرید و وضعیت پیگیری‌های عملیات هیبرید (بدون PII)."""
    ws = _resolve_workspace(_user)
    req_scope = _scope_for_branch(ws, branch)
    field = get_field_visits(ws, scope=req_scope)
    tasks = ws.task_summary(req_scope)
    task_branches = [
        {
            "scope": b.get("scope"),
            "branch_name": b.get("branch_name") or f"دامنه {b.get('scope')}",
            "active": int(b.get("active") or 0),
            "overdue": int(b.get("overdue") or 0),
        }
        for b in (tasks.get("by_branch") or [])
        if str(b.get("scope") or "").startswith("k:") and _match_branch(b.get("branch_name"), branch)
    ]
    return {
        "field_visits": {
            "kpis": field.get("kpis"),
            "by_reason": field.get("by_reason") or [],
            "branches": (field.get("by_branch") or [])[:8],
        },
        "tasks": {
            "active": int(tasks.get("active") or 0),
            "mine": int(tasks.get("mine") or 0),
            "today": int(tasks.get("today") or 0),
            "due": int(tasks.get("due") or 0),
            "overdue": int(tasks.get("overdue") or 0),
            "with_draft": int(tasks.get("with_draft") or 0),
            "branches": task_branches[:8],
        },
    }


def answer_offline_query(message: str, user: dict[str, Any] | None) -> dict[str, Any] | None:
    """Deterministic Persian answer using live P02 tools when OpenAI is offline/disabled."""
    msg = _norm(message)
    p02_keywords = (
        "هیبرید", "گلوگاه", "صبحگاهی", "تاييد", "تأیید", "معطل", "۲۰۰", "200",
        "سفارش ناقص", "ناقص", "کسری", "انقضا", "عدم خرید", "عدم سفارش",
        "ویزیت میدانی", "نقشه", "پیگیری",
    )
    if not any(k in msg for k in p02_keywords):
        return None
    try:
        if any(k in msg for k in ("عدم خرید", "عدم سفارش", "ویزیت میدانی", "نقشه")):
            data = hybrid_field_and_tasks(_user=user)
            fk = data["field_visits"]["kpis"]
            reasons = data["field_visits"]["by_reason"]
            ts = data["tasks"]
            lines = [
                f"خلاصهٔ ویزیت میدانی و پیگیری‌های هیبرید:",
                f"• پوشش مشتریان یکتای مسیر: {fk.get('visit_coverage_pct') or '—'}٪ ({_fmt_fa(fk.get('visited_total') or 0)} از {_fmt_fa(fk.get('planned_visits') or 0)})",
                f"• موارد عدم خرید ثبت‌شده: {_fmt_fa(fk.get('no_order_total') or 0)}",
                *[f"  - {r['reason']}: {_fmt_fa(r['count'])} مورد ({r['share_pct']}٪)" for r in reasons[:4]],
                f"• پیگیری‌های باز: {_fmt_fa(ts['active'])} (موعدگذشته: {_fmt_fa(ts['overdue'])})",
            ]
            return {
                "answer": "\n".join(lines),
                "go": [],
                "followups": [
                    "کدوم شعب بیشترین سفارش ناقص یا درخواست معطل بالای ۲۰۰ میلیون دارن؟",
                    "خلاصه صبحگاهی گلوگاه‌های امروز هیبرید چیه؟",
                ],
                "mode": "rules-p02",
                "tools": ["hybrid_field_and_tasks"],
            }

        if any(k in msg for k in ("کسری", "سفارش ناقص", "انقضا", "۲۰۰", "200", "معطل", "گلوگاه")):
            brief = hybrid_morning_brief(_user=user)
            top = brief["top_branches"][:4]
            lines = [brief["headline"]]
            if top:
                lines.append("شعب دارای بیشترین گلوگاه:")
                for b in top:
                    lines.append(
                        f"• {b['branch_name']}: {_fmt_fa(b['partial_orders'])} سفارش ناقص، "
                        f"{_fmt_fa(b['pending_approvals'])} در صف تأیید ({_fmt_fa(b['over_200m_approvals'])} بالای ۲۰۰م / {_fmt_fa(b['overdue_48h_approvals'])} معطل +۴۸س)، "
                        f"{_fmt_fa(b['shortage_skus'])} قلم کسری ({_fmt_fa(b['shortage_value_toman'])} تومان)"
                    )
            return {
                "answer": "\n".join(lines),
                "go": [],
                "followups": [
                    "وضعیت کالاهای نزدیک انقضا در انبار محصول چطوره؟",
                    "بیشترین دلایل عدم خرید مشتریان چیه؟",
                ],
                "mode": "rules-p02",
                "tools": ["hybrid_morning_brief"],
            }

        brief = hybrid_morning_brief(_user=user)
        return {
            "answer": "\n".join([brief["headline"]] + [f"• {p['title']} — {p['detail']}" for p in brief["priorities"][:4]]),
            "go": [],
            "followups": [
                "امروز کدوم شعب بیشترین سفارش ناقص یا درخواست معطل بالای ۲۰۰ میلیون دارن؟",
                "بیشترین دلایل عدم خرید مشتریان چیه؟",
            ],
            "mode": "rules-p02",
            "tools": ["hybrid_morning_brief"],
        }
    except (PermissionError, RuntimeError, HTTPException) as exc:
        detail = getattr(exc, "detail", None) or str(exc)
        return {
            "answer": f"دریافت خلاصهٔ عملیات هوشمند هیبرید برای این کاربر ممکن نشد ({detail}).",
            "go": [],
            "followups": [],
            "mode": "rules-p02",
            "tools": [],
        }


_BRANCH_PROP = {"branch": {"type": ["string", "null"], "description": "نام شعبه هیبرید (اختیاری؛ null یعنی همه شعب مجاز)"}}

TOOLS = {
    "hybrid_morning_brief": (
        hybrid_morning_brief,
        "خلاصه صبحگاهی یکپارچه عملیات هوشمند هیبرید: اولویت‌های امروز، گلوگاه شعب، صف تأیید، سفارش ناقص، کسری قبل از فاکتور، انقضای کارخانه، عدم خرید و پیگیری‌ها (بدون نام مشتری).",
        {},
    ),
    "hybrid_approval_bottlenecks": (
        hybrid_approval_bottlenecks,
        "آمار درخواست‌های در انتظار تأیید کارآمد: تعداد کل، جدید ۲۴س، معطل بالای ۴۸ ساعت، بالای ۱۰۰ و ۲۰۰ میلیون تومان و تفکیک شعب هیبرید.",
        _BRANCH_PROP,
    ),
    "hybrid_order_shortages": (
        hybrid_order_shortages,
        "سفارش‌های ناقص و انتقالی به ماه بعد، کسری قبل از صدور فاکتور (اقلام صفر، رقابت چند سفارش و ارزش تومانی) و بچ‌های نزدیک انقضا در انبار محصول کارخانه.",
        _BRANCH_PROP,
    ),
    "hybrid_field_and_tasks": (
        hybrid_field_and_tasks,
        "پوشش ویزیت میدانی (مشتریان یکتا)، آمار دلایل عدم خرید (tblNoOrder) و وضعیت پیگیری‌های باز/موعدگذشته در عملیات هیبرید.",
        _BRANCH_PROP,
    ),
}
