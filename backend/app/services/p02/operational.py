"""Deployment-owned scope and schedule for recurring EXIR P02 reads."""

from datetime import date, timedelta, timezone
import json
import os
from pathlib import Path

from fastapi import HTTPException

from .contracts import Refresh
from .store import utc_now

TEHRAN = timezone(timedelta(hours=3, minutes=30))


def enabled():
    return os.environ.get("P02_OPERATIONAL_SYNC_ENABLED") == "1"


def interval():
    value = int(os.environ.get("P02_SYNC_INTERVAL_SECONDS", "45"))
    if not 30 <= value <= 300:
        raise ValueError("invalid P02 synchronization interval")
    return value


def historical_windows(kind, scope, start, today):
    """Split an approved historical range into bounded windows."""
    if kind not in {"order", "approval", "supply"}:
        raise ValueError("invalid historical feed")

    first = date.fromisoformat(start)

    if first > today:
        raise ValueError("historical start is in the future")

    windows = []

    while first <= today:
        last = min(first + timedelta(days=31), today)

        windows.append(
            Refresh(
                kind=kind,
                scope=scope,
                start=first,
                end=last,
            )
        )

        if len(windows) > 256:
            raise ValueError("historical partition limit")

        first = last + timedelta(days=1)

    return windows


def plan():
    try:
        path = Path(os.environ.get("P02_OPERATIONAL_PLAN", ""))
        if not path.is_absolute():
            raise ValueError
        with path.open("rb") as stream:
            raw = stream.read(16385)
        if len(raw) > 16384:
            raise ValueError
        document = json.loads(raw)
        if set(document) - {"operator_id", "partitions", "reminder_operators"}:
            raise ValueError
        operator = document["operator_id"]
        entries = document["partitions"]
        recipients = document.get("reminder_operators", [])
        if (
            type(operator) is not int or operator < 1 or not isinstance(entries, list) or not 1 <= len(entries) <= 64
            or not isinstance(recipients, list) or len(recipients) > 10
            or any(type(user) is not int or user < 1 for user in recipients)
        ):
            raise ValueError
        today = utc_now().astimezone(TEHRAN).date()
        commands = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("invalid partition")

            if "history_start" in entry:
                if set(entry) != {"kind", "scope", "history_start"}:
                    raise ValueError("invalid historical partition")

                commands.extend(
                    historical_windows(
                        entry["kind"],
                        entry["scope"],
                        entry["history_start"],
                        today,
                    )
                )

                if len(commands) > 256:
                    raise ValueError("operational partition limit")

                continue

            if "lookback_days" in entry:
                days = entry["lookback_days"]
                if set(entry) != {"kind", "scope", "lookback_days"} or type(days) is not int or not 1 <= days <= 32:
                    raise ValueError
                entry = {"kind": entry["kind"], "scope": entry["scope"],
                         "start": today - timedelta(days=days - 1), "end": today}
            command = Refresh.model_validate(entry)
            if command.cursor or command.reference or command.end > today:
                raise ValueError
            commands.append(command)
        if len(commands) > 256:
            raise ValueError("operational partition limit")

        if len({(c.kind, c.scope, c.start, c.end) for c in commands}) != len(commands):
            raise ValueError
        return operator, commands, set(recipients)
    except (OSError, KeyError, ValueError, TypeError):
        raise HTTPException(503, detail="P02_OPERATIONAL_PLAN_INVALID") from None
