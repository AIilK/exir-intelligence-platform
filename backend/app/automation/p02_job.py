"""Controlled job for an explicitly approved pilot partition list."""

from datetime import datetime, timedelta, timezone
import json
import os
import threading
from time import monotonic
from pathlib import Path

from fastapi import HTTPException

from app.services.p02.access import Config
from app.services.p02 import operational
from app.services.p02.contracts import Refresh
from app.services.p02.store import Store
from app.services.p02.sync import Synchronizer
from app.services.p02.workspace import Workspace


_ACTIVITY_LOCK = threading.Lock()
_LAST_UI_ACTIVITY_MONO: float | None = None
_WAKE_IN_PROGRESS = False
_LAST_WAKE_MONO: float = 0.0


def _require_active_ui() -> bool:
    return os.environ.get("P02_SYNC_ONLY_WHEN_ACTIVE", "1") == "1"


def _idle_timeout_seconds() -> int:
    try:
        return max(60, int(os.environ.get("P02_SYNC_IDLE_SECONDS", "420")))
    except ValueError:
        return 420


def reset_ui_activity() -> None:
    global _LAST_UI_ACTIVITY_MONO, _WAKE_IN_PROGRESS, _LAST_WAKE_MONO
    with _ACTIVITY_LOCK:
        _LAST_UI_ACTIVITY_MONO = None
        _WAKE_IN_PROGRESS = False
        _LAST_WAKE_MONO = 0.0


def is_ui_active(now: float | None = None) -> bool:
    cur = monotonic() if now is None else now
    timeout = _idle_timeout_seconds()
    with _ACTIVITY_LOCK:
        return _LAST_UI_ACTIVITY_MONO is not None and (cur - _LAST_UI_ACTIVITY_MONO) < timeout


def _wake_operational_worker() -> None:
    global _WAKE_IN_PROGRESS
    try:
        run_operational()
    except Exception:
        pass
    finally:
        with _ACTIVITY_LOCK:
            _WAKE_IN_PROGRESS = False


def mark_ui_active(trigger_wakeup: bool = True) -> bool:
    """Record live user presence inside P02 and wake operational sync if returning from idle."""
    global _LAST_UI_ACTIVITY_MONO, _WAKE_IN_PROGRESS, _LAST_WAKE_MONO
    now = monotonic()
    timeout = _idle_timeout_seconds()
    should_wake = False
    with _ACTIVITY_LOCK:
        was_idle = _LAST_UI_ACTIVITY_MONO is None or (now - _LAST_UI_ACTIVITY_MONO) >= timeout
        _LAST_UI_ACTIVITY_MONO = now
        if (
            trigger_wakeup
            and was_idle
            and _require_active_ui()
            and operational.enabled()
            and os.environ.get("P02_BACKGROUND_ENABLED") == "1"
            and os.environ.get("EXIR_P02_CONTROLLED_RUNTIME") != "1"
            and not _WAKE_IN_PROGRESS
            and (now - _LAST_WAKE_MONO) >= 15.0
        ):
            _WAKE_IN_PROGRESS = True
            _LAST_WAKE_MONO = now
            should_wake = True
    if should_wake:
        threading.Thread(target=_wake_operational_worker, name="p02-active-wake", daemon=True).start()
    return was_idle


def start_operational_scheduler():
    config = Config.from_env()
    if not config.allows("BACKGROUND") or not operational.enabled():
        return None
    operational.plan()
    with Store(config.database, config.mode).transaction():
        pass
    from apscheduler.schedulers.background import BackgroundScheduler
    scheduler = BackgroundScheduler(timezone="Asia/Tehran")
    extra = (
        {"next_run_time": datetime.now(timezone.utc) + timedelta(seconds=30)}
        if (os.environ.get("EXIR_P02_CONTROLLED_RUNTIME") != "1" and not _require_active_ui())
        else {}
    )
    scheduler.add_job(run_operational, "interval", seconds=operational.interval(),
                      id="p02_operational", max_instances=1, coalesce=True, **extra)
    scheduler.start()
    return scheduler


def approval_pages(commands, start, refresh, clock=monotonic, max_attempts=12):
    deadline = clock() + 25
    offset = start % len(commands)
    blocked = set()
    attempts = 0
    pages = 0

    while attempts < max_attempts and clock() < deadline:
        if len(blocked) == len(commands):
            break

        index = offset
        offset = (offset + 1) % len(commands)

        if index in blocked:
            continue

        attempts += 1

        try:
            result = refresh(commands[index])
            pages += 1

            # Do not revisit completed or partial feeds in this burst.
            if result.get("cycle_status") != "syncing":
                blocked.add(index)

        except HTTPException:
            blocked.add(index)

    return pages, offset


def run_operational():
    from app.api.v1.p02 import active_ids

    config = Config.from_env()
    if not operational.enabled() or not config.allows("BACKGROUND"):
        return {"status": "disabled"}
    if _require_active_ui() and not is_ui_active():
        return {"status": "idle", "pages_committed": 0}
    operator, commands, recipients = operational.plan()
    registry = config.registry()
    grant = registry.get(operator)
    active = active_ids([operator, *recipients])
    if not grant or operator not in active:
        return {"status": "operator_unavailable"}
    store = Store(config.database, config.mode)
    workspace = Workspace(store, config, grant, registry, active_ids)
    with store.transaction(write=True) as db:
        row = db.execute("SELECT value FROM metadata WHERE key='operational_schedule_offset'").fetchone()
        start = int(row[0]) % len(commands) if row else 0
        count = min(3, len(commands))
        approval_cmds = [command for command in commands if command.kind == "approval"]
        other_cmds = [command for command in commands if command.kind != "approval"]
        burst = os.environ.get("P02_APPROVAL_BURST") == "1" and bool(approval_cmds)

        if not burst:
            db.execute(
                "INSERT OR REPLACE INTO metadata VALUES('operational_schedule_offset',?)",
                (str((start + count) % len(commands)),),
            )

    pages = 0

    if burst:
        sync = Synchronizer(workspace)
        app_start = start % len(approval_cmds)

        pages, next_offset = approval_pages(
            approval_cmds,
            app_start,
            lambda command: sync.refresh(command, resume=True),
            max_attempts=6,
        )

        if other_cmds:
            with store.transaction(write=True) as db:
                orow = db.execute("SELECT value FROM metadata WHERE key='operational_other_offset'").fetchone()
                ostart = int(orow[0]) % len(other_cmds) if orow else 0
            ocount = min(3, len(other_cmds))
            other_deadline = monotonic() + 12
            attempted = 0
            for i in range(ocount):
                if i > 0 and monotonic() >= other_deadline:
                    break
                attempted += 1
                try:
                    sync.refresh(other_cmds[(ostart + i) % len(other_cmds)], resume=True)
                    pages += 1
                except HTTPException:
                    continue
            with store.transaction(write=True) as db:
                db.execute(
                    "INSERT OR REPLACE INTO metadata VALUES('operational_other_offset',?)",
                    (str((ostart + max(attempted, 1)) % len(other_cmds)),),
                )

        with store.transaction(write=True) as db:
            db.execute(
                "INSERT OR REPLACE INTO metadata VALUES('operational_schedule_offset',?)",
                (str(next_offset),),
            )

    else:
        for i in range(count):
            try:
                Synchronizer(workspace).refresh(
                    commands[(start + i) % len(commands)],
                    resume=True,
                )
                pages += 1
            except HTTPException:
                continue
    if os.environ.get("P02_APPROVAL_DAILY_ENABLED") == "1":
        for recipient in sorted(recipients & active & registry.keys()):
            member = Workspace(
                store, config, registry[recipient], registry, active_ids
            )
            member.daily_approval_reminders()

    if config.allows("REMINDERS"):
        for recipient in sorted(recipients & active & registry.keys()):
            member = Workspace(store, config, registry[recipient], registry, active_ids)
            if member.workflow_enabled():
                member.reminders()
    return {"status": "complete", "pages_committed": pages}


def run_p02_pilot():
    config = Config.from_env()
    if not config.allows("BACKGROUND"):
        return {"status": "disabled"}
    from app.api.v1.p02 import active_ids

    # The plan is deployment-owned and is never editable by a browser or returned to a caller.
    plan_path = Path(os.environ.get("P02_PILOT_PLAN", ""))
    if not plan_path.is_absolute():
        return {"status": "plan_unavailable"}
    try:
        with plan_path.open("rb") as stream:
            raw = stream.read(8193)
        if len(raw) > 8192:
            raise ValueError
        plan = json.loads(raw)
        entries = plan.get("partitions", [])
        recipients = plan.get("reminder_operators", [])
        if (
            not isinstance(entries, list) or len(entries) > 3 or not isinstance(recipients, list)
            or len(recipients) > 10 or any(type(actor) is not int or actor <= 0 for actor in recipients)
            or not (entries or recipients)
        ):
            raise ValueError
        commands = [Refresh.model_validate(entry) for entry in entries]
        if any(command.cursor or command.reference for command in commands):
            raise ValueError
        registry = config.registry()
        grant = registry[int(plan["operator_id"])] if commands else None
        active = active_ids(list({*recipients, *([grant.user_id] if grant else [])}))
        if grant and grant.user_id not in active:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, HTTPException):
        return {"status": "plan_unavailable"}
    if not config.database.is_file():
        return {"status": "state_unavailable"}
    store = Store(config.database, config.mode)
    w = Workspace(store, config, grant, registry, active_ids) if grant else None
    completed = 0
    for command in commands:
        try:
            Synchronizer(w).refresh(command, resume=True)
            completed += 1
        except HTTPException:
            continue
    reminders = 0
    for recipient in sorted(set(recipients) & active & registry.keys()):
        workspace = Workspace(store, config, registry[recipient], registry, active_ids)
        if config.allows("REMINDERS") and workspace.workflow_enabled():
            reminders += workspace.reminders()["created"]
    return {"status": "complete", "pages_attempted": len(commands), "pages_committed": completed, "reminders": reminders}

