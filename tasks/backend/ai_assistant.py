"""Natural-language Persian/English AI Assistant for EXIR Tasks."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from config import DB_PATH
from db import db_session
from jalali_util import (
    IRAN_TZ,
    add_days_jalali,
    gregorian_to_jalali,
    jalali_to_gregorian,
    today_jalali,
)
import service


_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

_DEPT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "FIN": ("مالی", "خزانه", "چک", "بانک", "حسابداری", "نوروزی", "fin", "finance"),
    "HYB": ("هیبرید", "hyb", "hybrid"),
    "B2B": ("b2b", "راهکاران", "صادرات", "عمده", "فروش سازمانی"),
    "MKT": ("فروش آنلاین", "مارکتینگ", "اینستاگرام", "آنلاین", "کمپین", "دیجیتال", "mkt", "marketing"),
    "COL": ("وصول", "مطالبات", "معوق مشتری", "بدهکار", "col", "collection"),
    "MRP": ("تولید", "mrp", "مواد اولیه", "بسته‌بندی", "بسته بندی", "کارخانه"),
    "AI": ("هوش مصنوعی", "ai", "دستیار هوشمند", "مدل", "خانم مظاهری", "مظاهری"),
    "HR": ("منابع انسانی", "اداری", "قرارداد", "پرسنل", "صابری", "hr"),
}

# Python datetime.weekday(): Mon=0..Sun=6. Persian week: Sat=5, Sun=6, Mon=0, Tue=1, Wed=2, Thu=3, Fri=4
_WEEKDAY_MAP: list[tuple[str, int]] = [
    ("پنج‌شنبه", 3),
    ("پنجشنبه", 3),
    ("پنج شنبه", 3),
    ("چهارشنبه", 2),
    ("سه‌شنبه", 1),
    ("سه شنبه", 1),
    ("دوشنبه", 0),
    ("یکشنبه", 6),
    ("یک‌شنبه", 6),
    ("شنبه", 5),
    ("جمعه", 4),
    ("thursday", 3),
    ("wednesday", 2),
    ("tuesday", 1),
    ("monday", 0),
    ("sunday", 6),
    ("saturday", 5),
    ("friday", 4),
]

_CREATE_VERBS = (
    "ایجاد تسک",
    "ایجاد کار",
    "تسک جدید",
    "بساز",
    "ثبت کن",
    "اضافه کن",
    "ایجاد کن",
    "create task",
    "new task",
    "add task",
)


def _normalize(text: str) -> str:
    return text.translate(_PERSIAN_DIGITS).strip()


def _detect_departments(text_lower: str) -> list[str]:
    found: list[str] = []
    for dept_key, kws in _DEPT_KEYWORDS.items():
        if any(kw in text_lower for kw in kws):
            found.append(dept_key)
    return found


_PRIORITY_LABELS_FA: dict[str, str] = {
    "critical": "بحرانی",
    "high": "بالا",
    "medium": "متوسط",
    "low": "پایین",
}


def _extract_priority(text_lower: str) -> str:
    if any(w in text_lower for w in ("بحرانی", "فوری", "اضطراری", "خیلی مهم", "critical", "urgent")):
        return "critical"
    if any(w in text_lower for w in ("بالا", "مهم", "high")):
        return "high"
    if any(w in text_lower for w in ("کم", "عادی", "پایین", "low")):
        return "low"
    return "medium"


def _extract_due_date_jalali(norm_text: str) -> str | None:
    m = re.search(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", norm_text)
    if m:
        jy, jm, jd = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            jalali_to_gregorian(jy, jm, jd)
            return f"{jy:04d}/{jm:02d}/{jd:02d}"
        except ValueError:
            pass

    lower = norm_text.lower()
    today_j = today_jalali()
    if "پس‌فردا" in lower or "پس فردا" in lower:
        return add_days_jalali(today_j, 2)
    if "فردا" in lower or "tomorrow" in lower:
        return add_days_jalali(today_j, 1)
    if "امروز" in lower or "today" in lower:
        return today_j
    if "هفته آینده" in lower or "هفته بعد" in lower or "next week" in lower:
        return add_days_jalali(today_j, 7)

    for wname, target_wd in _WEEKDAY_MAP:
        if wname in lower:
            now_ir = datetime.now(IRAN_TZ).date()
            delta = (target_wd - now_ir.weekday()) % 7
            if delta == 0:
                delta = 7
            target_g = now_ir + timedelta(days=delta)
            jy, jm, jd = gregorian_to_jalali(target_g.year, target_g.month, target_g.day)
            return f"{jy:04d}/{jm:02d}/{jd:02d}"

    return None


def _extract_assignee(conn: sqlite3.Connection, text_lower: str) -> int | None:
    users = conn.execute("SELECT id, username, full_name FROM users WHERE is_active = 1").fetchall()
    for u in users:
        uname = u["username"].lower()
        if uname in text_lower:
            return int(u["id"])
        first_name = u["full_name"].split()[0].lower() if u["full_name"] else ""
        if len(first_name) >= 3 and first_name in text_lower:
            return int(u["id"])
    return None


def _extract_task_title(raw_prompt: str) -> str:
    quoted = re.search(r"[«\"']([^»\"']{3,})[»\"']", raw_prompt)
    if quoted:
        return re.sub(r"\s+", " ", quoted.group(1)).strip()

    cleaned = raw_prompt.strip()
    # Strip natural-language command boilerplate such as "یک تسک فوری برای مالی بساز تا ..."
    cleaned = re.sub(
        r"^(?:یک\s+)?(?:تسک|کار)(?:\s+(?:فوری|بحرانی|اضطراری|مهم|جدید))?(?:\s+(?:جدید|فوری))?(?:\s+برای\s+\S+(?:\s+و\s+\S+)?)?\s*(?:بساز|ایجاد\s*کن|ثبت\s*کن|اضافه\s*کن)\s*(?:تا|که|برای)?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()

    for prefix in (
        "ایجاد تسک",
        "تسک جدید",
        "ایجاد کار",
        "create task",
        "new task",
        "add task",
    ):
        cleaned = re.sub(rf"^{re.escape(prefix)}(?:\s+(?:فوری|بحرانی|اضطراری|مهم|جدید))?(?:\s+برای\s+\S+)?", "", cleaned, flags=re.IGNORECASE).strip()

    # Remove date phrases like "تا پنجشنبه", "تا فردا", or "تا 1405/10/05"
    cleaned = re.sub(
        r"(?:^|\s)تا\s+(?:پنج‌?شنبه|چهارشنبه|سه‌?شنبه|دوشنبه|یک‌?شنبه|شنبه|جمعه|فردا|امروز|پس‌?فردا|هفته\s+(?:آینده|بعد)|\d{4}[/-]\d{1,2}[/-]\d{1,2})(?=\s|$)",
        " ",
        cleaned,
    ).strip()
    for suffix in ("بساز", "ثبت کن", "اضافه کن", "ایجاد کن"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].strip()

    cleaned = re.sub(r"\s+", " ", cleaned).strip(" :-،.")
    return cleaned if len(cleaned) >= 3 else re.sub(r"\s+", " ", raw_prompt).strip()


def _compact_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["id"],
        "key": item["key"],
        "title": item["title"],
        "priority": item["priority"],
        "status_name_fa": item.get("status_name_fa"),
        "status_category": item.get("status_category"),
        "department_key": item.get("department_key"),
        "department_name_fa": item.get("department_name_fa"),
        "sla_status": item.get("sla_status"),
        "due_date_jalali": item.get("due_date_jalali"),
        "assignee_name": item.get("assignee_name"),
        "approval_status": item.get("approval_status"),
    }


def _try_llm_polish(prompt: str, deterministic_answer: str) -> str:
    """Optionally polish or answer using OpenAI/Gemini if API key is configured; safe fallback."""
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not openai_key:
        return deterministic_answer
    try:
        payload = json.dumps(
            {
                "model": os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
                "messages": [
                    {
                        "role": "system",
                        "content": "You are EXIR Tasks Persian operational assistant. Keep all facts, item keys, and numbers exact. Respond concisely in Persian.",
                    },
                    {
                        "role": "user",
                        "content": f"User query: {prompt}\n\nVerified DB Result:\n{deterministic_answer}",
                    },
                ],
                "temperature": 0.2,
                "max_tokens": 350,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {openai_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"].strip()
            return content or deterministic_answer
    except (urllib.error.URLError, urllib.error.HTTPError, KeyError, IndexError, TimeoutError, ValueError, OSError):
        return deterministic_answer


def handle_ai_query(
    prompt: str,
    user: dict[str, Any],
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Process a Persian/English natural-language operational query or task-creation command."""
    raw = (prompt or "").strip()
    if not raw:
        return {
            "answer": "لطفاً سوال یا دستور خود را وارد کنید؛ مثلاً «تسک‌های معوق مالی چیه؟» یا «ایجاد تسک فوری برای مالی تا پنجشنبه».",
            "intent": "help",
            "created_item": None,
            "items": [],
            "suggested_actions": [
                "کارهای معوق وصول و MRP چیه؟",
                "تاییدیه‌های منتظر من",
                "گزارش وضعیت SLA",
                "ایجاد تسک فوری برای مالی تا پنجشنبه",
            ],
        }

    norm = _normalize(raw)
    lower = norm.lower()

    with db_session(db_path or DB_PATH) as conn:
        # 1. Task Creation Intent
        if any(v in lower for v in _CREATE_VERBS):
            dept_keys = _detect_departments(lower)
            dept_id = None
            if dept_keys:
                drow = conn.execute("SELECT id FROM departments WHERE key = ?", (dept_keys[0],)).fetchone()
                if drow:
                    dept_id = int(drow["id"])
            if not dept_id:
                dept_id = user.get("department_id")

            priority = _extract_priority(lower)
            due_j = _extract_due_date_jalali(norm) or add_days_jalali(today_jalali(), 2)
            assignee_id = _extract_assignee(conn, lower)
            title = _extract_task_title(norm)

            created = service.create_work_item(
                conn,
                {
                    "department_id": dept_id,
                    "title": title,
                    "priority": priority,
                    "due_date_jalali": due_j,
                    "assignee_id": assignee_id,
                    "item_type": "task",
                },
                user,
            )
            compact = _compact_item(created)
            priority_fa = _PRIORITY_LABELS_FA.get(created["priority"], created["priority"])
            answer = (
                f"تسک **{created['key']}** با عنوان «{created['title']}» "
                f"در دپارتمان **{created['department_name_fa']}** با اولویت {priority_fa} "
                f"و سررسید {created['due_date_jalali']} ثبت شد."
            )
            return {
                "answer": answer,
                "intent": "create_task",
                "created_item": compact,
                "items": [compact],
                "suggested_actions": ["مشاهده جزئیات تسک", "تغییر مسئول یا افزودن چک‌لیست"],
            }

        # 2. Approvals Queue Intent
        if any(k in lower for k in ("تاییدیه", "تایید", "منتظر من", "approval", "approve")):
            pending = service.list_approvals(conn, status_filter="pending")
            compact_list = [_compact_item(it) for it in pending[:8]]
            if not compact_list:
                answer = "در حال حاضر هیچ موردی در انتظار تایید مدیر نیست."
            else:
                lines = [f"تعداد **{len(pending)}** مورد در انتظار تایید است:"]
                for it in compact_list[:5]:
                    lines.append(f"- **{it['key']}**: {it['title']} ({it['department_name_fa']})")
                answer = "\n".join(lines)
            return {
                "answer": _try_llm_polish(raw, answer),
                "intent": "approvals_query",
                "created_item": None,
                "items": compact_list,
                "suggested_actions": ["باز کردن صف تاییدیه‌ها", "تایید یا رد سریع درخواست‌ها"],
            }

        # 3. SLA Report Intent
        if any(k in lower for k in ("sla", "نقض", "تشدید", "مهلت")):
            sla_stats = service.evaluate_slas(conn)
            breached = service.list_work_items(conn, {"sla_status": "breached"}, user=user)
            warning = service.list_work_items(conn, {"sla_status": "warning"}, user=user)
            open_breached = [it for it in breached if it.get("status_category") != "done"]
            open_warning = [it for it in warning if it.get("status_category") != "done"]
            combined = [_compact_item(it) for it in (open_breached + open_warning)[:10]]
            answer = (
                f"گزارش SLA ({sla_stats['checked']} تسک باز بررسی شد):\n"
                f"- **نقض SLA (بحرانی):** {len(open_breached)} مورد\n"
                f"- **در آستانه هشدار:** {len(open_warning)} مورد\n"
                f"- **تشدید خودکار جدید:** {sla_stats['escalated']} مورد"
            )
            return {
                "answer": _try_llm_polish(raw, answer),
                "intent": "sla_query",
                "created_item": None,
                "items": combined,
                "suggested_actions": ["بررسی تسک‌های نقض SLA", "باز کردن داشبورد مدیریت"],
            }

        # 4. Overdue Items Intent
        if any(k in lower for k in ("معوق", "عقب افتاده", "سررسید گذشته", "overdue", "تاخیر")):
            dept_keys = _detect_departments(lower)
            overdue_items = service.list_work_items(conn, {"overdue_only": True, "sort_by": "due_date_iso"}, user=user)
            if dept_keys:
                overdue_items = [it for it in overdue_items if it.get("department_key") in dept_keys]
            compact_list = [_compact_item(it) for it in overdue_items[:10]]
            if not compact_list:
                answer = "هیچ تسک معوقی در این محدوده یافت نشد."
            else:
                lines = [f"تعداد **{len(overdue_items)}** تسک سررسید گذشته یافت شد:"]
                for it in compact_list[:6]:
                    lines.append(f"- **{it['key']}** ({it['department_name_fa']}): {it['title']} — سررسید {it['due_date_jalali']}")
                answer = "\n".join(lines)
            return {
                "answer": _try_llm_polish(raw, answer),
                "intent": "overdue_query",
                "created_item": None,
                "items": compact_list,
                "suggested_actions": ["باز کردن نمای لیست معوقات", "پیگیری با مسئولان دپارتمان"],
            }

        # 5. Summary / Dashboard Intent
        if any(k in lower for k in ("خلاصه", "گزارش", "عملکرد", "وضعیت", "امروز", "summary", "dashboard", "status")):
            dash = service.get_dashboard(conn)
            kpis = dash["kpis"]
            urgent = service.list_work_items(
                conn,
                {"priority": "critical", "sort_by": "due_date_iso"},
                user=user,
            )
            urgent_open = [_compact_item(it) for it in urgent if it.get("status_category") != "done"][:6]
            answer = (
                f"**خلاصه وضعیت عملیاتی اکسیر:**\n"
                f"- کل کارهای باز: **{kpis['open']}** از {kpis['total']}\n"
                f"- سررسید گذشته: **{kpis['overdue']}** مورد\n"
                f"- نقض SLA: **{kpis['sla_breached']}** مورد\n"
                f"- در انتظار تایید مدیر: **{kpis['pending_approvals']}** مورد\n"
                f"- تکمیل‌شده ۷ روز اخیر: **{kpis['completed_7d']}** مورد"
            )
            return {
                "answer": _try_llm_polish(raw, answer),
                "intent": "summary_query",
                "created_item": None,
                "items": urgent_open,
                "suggested_actions": ["مشاهده داشبورد کامل", "بررسی گلوگاه‌های دپارتمان‌ها"],
            }

        # 6. Fallback Search
        tokens = [t for t in re.split(r"\s+", norm) if len(t) >= 2]
        matched: list[dict[str, Any]] = []
        if tokens:
            for tok in tokens[:3]:
                found = service.list_work_items(conn, {"search": tok}, user=user)
                for it in found:
                    if all(m["id"] != it["id"] for m in matched):
                        matched.append(it)
        compact_list = [_compact_item(it) for it in matched[:8]]
        if compact_list:
            answer = f"تعداد **{len(compact_list)}** تسک مرتبط با جستجوی شما یافت شد:"
        else:
            answer = (
                "می‌توانم در موارد زیر کمکتان کنم:\n"
                "- **ایجاد تسک با زبان طبیعی**: «ایجاد تسک فوری برای مالی تا پنجشنبه»\n"
                "- **پیگیری معوقات**: «کارهای معوق وصول و MRP چیه؟»\n"
                "- **تاییدیه‌ها و SLA**: «تاییدیه‌های منتظر من» یا «گزارش وضعیت SLA»"
            )
        return {
            "answer": answer,
            "intent": "search_query" if compact_list else "help",
            "created_item": None,
            "items": compact_list,
            "suggested_actions": [
                "کارهای معوق وصول و MRP چیه؟",
                "تاییدیه‌های منتظر من",
                "گزارش وضعیت SLA",
            ],
        }
