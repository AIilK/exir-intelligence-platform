"""اجرای قاعده‌ها و ارسال صف واتساپ (از طریق Evolution API یا WAHA).

- tick(): هر دقیقه از زمان‌بند صدا زده می‌شود؛ قاعده‌ای که روز و ساعتش رسیده و امروز اجرا نشده را اجرا می‌کند
  (اگر سرور سر ساعت خاموش بوده یا داشبورد فروش موقتاً در دسترس نبوده، تا CATCH_UP_HOURS ساعت بعد جبران می‌شود).
- پیام‌های قاعده با «ارسال خودکار» مستقیم در صف ارسال می‌روند؛ بقیه منتظر تأیید در صفحه واتساپ می‌مانند.
- worker: پیام‌های تأییدشده را یکی‌یکی با فاصله تصادفی می‌فرستد، فقط در ساعت مجاز ارسال و تا سقف روزانه.
- حالت آزمایشی (WHATSAPP_TEST_PHONE): همه پیام‌ها فقط به همان شماره آزمایشی می‌رود، نه به همکاران یا مشتریان.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.services.excel_reports_service import SalesUnavailableError
from app.services.whatsapp import store
from app.services.whatsapp.composer import Composer
from app.services.whatsapp.evolution_client import get_client
from app.services.whatsapp.waha_client import WahaError, normalize_mobile

logger = logging.getLogger(__name__)
TZ = ZoneInfo("Asia/Tehran")
CATCH_UP_HOURS = 3
SALES_RETRY_COOLDOWN_SECONDS = 600
FILE_RETENTION_DAYS = 30
MAX_CONSECUTIVE_ERRORS = 3
_SEVERE_ERROR_MARKERS = (
    "401",
    "device_removed",
    "connection closed",
    "not connected",
    "restricted",
    "banned",
    "rate-overlimit",
    "spam",
)
_POLITE_SIGN_OFFS = (
    "در صورت وجود هرگونه سوال، همین‌جا پاسخ دهید — اکسیر کادوس",
    "با احترام — واحد هوش تجاری اکسیر کادوس",
    "با تشکر از همراهی شما — اکسیر کادوس",
    "موفق باشید — تیم گزارش‌گیری اکسیر کادوس",
)
DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]  # datetime.weekday() order

_worker_lock = threading.Lock()
_run_lock = threading.Lock()
_worker: threading.Thread | None = None
_sales_retry_after: dict[int, float] = {}
state: dict[str, Any] = {"running": False, "last_error": None, "last_sent_at": None, "stopped_reason": None}


def now() -> datetime:
    return datetime.now(TZ)


def in_send_window(at: datetime | None = None) -> bool:
    h = (at or now()).hour
    return settings.whatsapp_send_from_hour <= h < settings.whatsapp_send_to_hour


def pause_until_active(at: datetime | None = None) -> datetime | None:
    raw = (settings.whatsapp_pause_until or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt if (at or now()) < dt else None


def _is_severe_gateway_error(err: str | None) -> bool:
    low = (err or "").lower()
    return any(marker in low for marker in _SEVERE_ERROR_MARKERS)


def _apply_polite_variation(text: str, seed: int | None = None) -> str:
    if any(s in text for s in _POLITE_SIGN_OFFS):
        return text
    idx = (seed % len(_POLITE_SIGN_OFFS)) if seed is not None else random.randrange(len(_POLITE_SIGN_OFFS))
    return f"{text.rstrip()}\n{_POLITE_SIGN_OFFS[idx]}"


# ---------------------------------------------------------------- rules
def run_rule(
    rule_id: int,
    *,
    trigger: str = "manual",
    force: bool = False,
    composer: Composer | None = None,
    run_date: str | None = None,
) -> dict[str, Any]:
    """قاعده را اجرا و پیام‌ها را در صف می‌گذارد. force: حتی اگر امروز برای همین گیرنده‌ها پیام ساخته شده."""
    rule = store.get_rule(rule_id)
    with _run_lock:
        t0 = time.monotonic()
        composed = (composer or Composer()).compose(rule, dedupe_suffix=f"#{int(time.time())}" if force else "")
        auto = rule["auto_send"] and trigger == "scheduled"
        res = store.enqueue(composed["items"], "approved" if auto else "pending")
        result = {**composed["stats"], **res, "trigger": trigger, "queued_as": "approved" if auto else "pending",
                  "seconds": round(time.monotonic() - t0, 1)}
        store.mark_rule_run(rule_id, run_date or now().date().isoformat(), result)
    if auto and res["added"]:
        ensure_worker()
    return result


def preview_rule(rule_id: int, limit: int = 30, composer: Composer | None = None) -> dict[str, Any]:
    rule = store.get_rule(rule_id)
    composed = (composer or Composer()).compose(rule)
    for it in composed["items"]:
        if it.get("file_path"):
            Path(it["file_path"]).unlink(missing_ok=True)  # پیش‌نمایش فایل نگه نمی‌دارد
    return {"stats": composed["stats"],
            "items": [{k: v for k, v in it.items() if k not in ("file_path", "dedupe_key")} for it in composed["items"][:limit]]}


def due_rules(at: datetime) -> list[dict[str, Any]]:
    today = at.date().isoformat()
    day = DAY_KEYS[at.weekday()]
    out = []
    for r in store.list_rules():
        if not r["enabled"] or day not in r["days"] or r.get("last_run_date") == today:
            continue
        scheduled = at.replace(hour=r["hour"], minute=r["minute"], second=0, microsecond=0)
        if scheduled <= at < scheduled + timedelta(hours=CATCH_UP_HOURS):
            out.append(r)
    return out


def tick(*, composer: Composer | None = None, at: datetime | None = None) -> None:
    """هر دقیقه: اجرای قاعده‌های سررسیده و راه انداختن ارسال صف."""
    if not settings.whatsapp_enabled:
        return
    current = at or now()
    mono = time.monotonic()
    for r in due_rules(current):
        rid = r["id"]
        if _sales_retry_after.get(rid, 0) > mono:
            continue
        try:
            run_rule(rid, trigger="scheduled", composer=composer, run_date=current.date().isoformat())
            _sales_retry_after.pop(rid, None)
        except SalesUnavailableError as exc:
            # خطای موقت سرویس فروش: last_run_date را قفل نمی‌کنیم تا در پنجره جبران دوباره تلاش شود
            logger.warning("whatsapp rule %s waiting for Sales API: %s", rid, exc)
            _sales_retry_after[rid] = mono + SALES_RETRY_COOLDOWN_SECONDS
            store.mark_rule_transient_error(rid, {"error": str(exc), "transient": True, "trigger": "scheduled"})
        except Exception as exc:  # یک قاعده خراب جلوی بقیه را نگیرد
            logger.exception("whatsapp rule %s failed", rid)
            _sales_retry_after.pop(rid, None)
            store.mark_rule_run(rid, current.date().isoformat(), {"error": str(exc), "trigger": "scheduled"})
    if store.outbox_counts().get("approved") and not pause_until_active(current):
        ensure_worker()


# ---------------------------------------------------------------- sending
def _target(item: dict[str, Any]) -> tuple[str | None, str]:
    """(شماره مقصد، متن). در حالت آزمایشی پیام به شماره آزمایشی می‌رود با یک سرخط توضیحی."""
    test = normalize_mobile(settings.whatsapp_test_phone) if settings.whatsapp_test_phone else None
    if test:
        return test, f"[آزمایشی ← {item.get('recipient_name') or ''} {item.get('phone') or ''}]\n{item['message']}"
    return item.get("phone"), item["message"]


def send_item(item: dict[str, Any], client: Any) -> tuple[str, str | None]:
    phone, text = _target(item)
    text = _apply_polite_variation(text, item.get("id"))
    if not phone:
        return "failed", "شماره معتبر ندارد."
    if getattr(client, "can_skip_exists_for_known", False) and store.has_prior_sent(phone):
        chat = client.known_chat_id(phone)
    else:
        chat = client.check_exists(phone)
    if not chat:
        return "no_whatsapp", f"شماره {phone} واتساپ ندارد."
    if item.get("file_path") and Path(item["file_path"]).exists():
        try:
            client.send_file(chat, Path(item["file_path"]).read_bytes(), item.get("file_name") or "report.xlsx", caption=text)
            return "sent", None
        except WahaError as exc:
            # فقط در نسخه WAHA Core (خطای 422) که ارسال فایل ندارد به متن تنزل می‌دهیم؛ در Evolution API ارسال فایل الزامی است
            if getattr(client, "supports_file_fallback", True):
                client.send_text(chat, text)
                return "sent", f"متن ارسال شد ولی فایل نه: {exc}"
            return "failed", f"ارسال فایل ناموفق بود: {exc}"
    client.send_text(chat, text)
    return "sent", None


def _work() -> None:
    client = get_client()
    state.update(running=True, stopped_reason=None)
    sent_in_run = 0
    consecutive_errors = 0
    try:
        while True:
            if not settings.whatsapp_enabled:
                state["stopped_reason"] = "ارسال واتساپ در تنظیمات خاموش است (WHATSAPP_ENABLED)."
                return
            until = pause_until_active()
            if until:
                state["stopped_reason"] = f"ارسال تا {until.strftime('%Y-%m-%d %H:%M')} به وقت تهران متوقف موقت است (WHATSAPP_PAUSE_UNTIL)."
                return
            if not in_send_window():
                state["stopped_reason"] = "خارج از ساعت مجاز ارسال؛ ادامه در ساعت مجاز بعدی."
                return
            if store.sent_today() >= settings.whatsapp_daily_limit:
                state["stopped_reason"] = "سقف ارسال روزانه پر شد؛ بقیه فردا ارسال می‌شود."
                return
            if settings.whatsapp_hourly_limit > 0 and store.sent_last_hour() >= settings.whatsapp_hourly_limit:
                state["stopped_reason"] = (
                    f"سقف ایمن ارسال ساعتی ({settings.whatsapp_hourly_limit} پیام در ساعت) پر شد؛ "
                    "در ساعت بعدی خودکار ادامه می‌یابد."
                )
                return
            try:
                info = client.session_info() or {}
            except WahaError as exc:
                state.update(last_error=str(exc), stopped_reason="درگاه واتساپ در دسترس نیست.")
                return
            if info.get("status") != "WORKING":
                state["stopped_reason"] = f"نشست واتساپ وصل نیست (وضعیت: {info.get('status') or 'ساخته نشده'})."
                return
            new_cap_reached = (
                not settings.whatsapp_test_phone
                and settings.whatsapp_new_chat_daily_limit > 0
                and store.new_chats_sent_today() >= settings.whatsapp_new_chat_daily_limit
            )
            item = store.next_approved(exclude_new_chats=new_cap_reached)
            if not item:
                if new_cap_reached and store.outbox_counts().get("approved"):
                    state["stopped_reason"] = (
                        f"سقف ایمن شروع چت جدید روزانه ({settings.whatsapp_new_chat_daily_limit} مخاطب جدید) "
                        "پر شد؛ بقیه فردا خودکار ادامه می‌یابد."
                    )
                else:
                    state["stopped_reason"] = None
                return
            try:
                status, err = send_item(item, client)
            except WahaError as exc:
                status, err = "failed", str(exc)
            except Exception as exc:  # noqa: BLE001
                logger.exception("whatsapp send failed")
                status, err = "failed", str(exc)
            store.finish(item["id"], status, err)
            if status == "sent":
                sent_in_run += 1
                consecutive_errors = 0
                state["last_sent_at"] = now().isoformat(timespec="seconds")
            elif status == "failed":
                consecutive_errors += 1
            if err:
                state["last_error"] = err
            if status == "failed" and _is_severe_gateway_error(err):
                state["stopped_reason"] = "توقف فوری به دلیل خطای محدودیت یا قطع نشست واتساپ؛ قبل از ادامه وضعیت اکانت را بررسی کنید."
                return
            if status == "failed" and consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                state["stopped_reason"] = "توقف ایمن به دلیل ۳ خطای پیاپی ارسال؛ اتصال واتساپ را بررسی کنید."
                return
            if not store.outbox_counts().get("approved"):
                state["stopped_reason"] = None
                return
            if (
                status == "sent"
                and settings.whatsapp_batch_size > 0
                and sent_in_run % settings.whatsapp_batch_size == 0
            ):
                pause = random.uniform(
                    settings.whatsapp_batch_pause_min_seconds,
                    settings.whatsapp_batch_pause_max_seconds,
                )
                state["stopped_reason"] = f"استراحت ایمن بین دسته‌ها ({int(pause)} ثانیه) برای جلوگیری از محدودیت واتساپ..."
                time.sleep(pause)
                state["stopped_reason"] = None
            else:
                time.sleep(random.uniform(settings.whatsapp_min_delay_seconds, settings.whatsapp_max_delay_seconds))
    finally:
        state["running"] = False


def ensure_worker() -> bool:
    global _worker
    with _worker_lock:
        if _worker is not None and _worker.is_alive():
            return False
        _worker = threading.Thread(target=_work, name="whatsapp-sender", daemon=True)
        _worker.start()
        return True


def send_test(phone: str, text: str) -> dict[str, Any]:
    if not settings.whatsapp_enabled:
        raise RuntimeError("ارسال واتساپ خاموش است؛ در فایل .env مقدار WHATSAPP_ENABLED=true را بگذارید.")
    target = normalize_mobile(phone)
    if not target:
        raise ValueError("شماره موبایل نامعتبر است.")
    client = get_client()
    chat = client.check_exists(target)
    if not chat:
        raise ValueError(f"شماره {target} واتساپ ندارد.")
    client.send_text(chat, text)
    return {"status": "sent", "to": target}


def cleanup_old_files(max_age_days: int = FILE_RETENTION_DAYS) -> int:
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    for f in store.files_dir().glob("*.xlsx"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)
                removed += 1
        except OSError:
            pass
    return removed


def startup() -> None:
    store.reset_stuck_sending()
    cleanup_old_files()
