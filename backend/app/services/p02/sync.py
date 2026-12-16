"""Explicit, fenced refresh. ERP I/O occurs between local transactions."""

from datetime import datetime
import http.client
import json
import os
from time import monotonic
from typing import Literal
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field

from . import operational
from .access import cursor, cursor_value
from .contracts import Case, Model
from .store import at_offset, timestamp, utc_now


def manual_limit():
    raw = os.environ.get("P02_MANUAL_PILOT_LIMIT")
    if raw is None:
        return None
    if raw not in {str(n) for n in range(2, 11)} or not os.environ.get("P02_LIVE_KIND"):
        raise HTTPException(503, detail="P02_MANUAL_PROFILE_INVALID")
    return int(raw)


def manual_remaining(db, limit):
    used = db.execute("SELECT COUNT(*) FROM metadata WHERE key GLOB 'manual_pilot_attempt:*'").fetchone()[0]
    return max(0, limit - used)


class Feed(Model):
    items: list[Case] = Field(max_length=20)
    after: int | None = Field(gt=0)
    coverage: Literal["complete", "partial"]
    observed_at: datetime


def load_feed(command, after, page_size=20):
    token = os.environ.get("P02_SOURCE_TOKEN", "")
    port = int(os.environ.get("P02_SOURCE_PORT", "8000"))
    if len(token) < 32 or not 1 <= port <= 65535:
        raise ValueError("P02 source service is not configured")
    params = {"scope": command.scope, "start": command.start, "end": command.end, "after": after}
    if page_size != 20:
        params["page_size"] = page_size
    if command.reference is not None:
        params["reference"] = command.reference
    timeout = int(os.environ.get("P02_LIVE_SECONDS", "40")) if os.environ.get("P02_LIVE_KIND") else 40
    if not 1 <= timeout <= 40:
        raise ValueError("invalid transport deadline")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        headers = {"X-Exir-P02-Source": token, "Accept": "application/json"}
        if (limit := manual_limit()) is not None:
            headers["X-Exir-P02-Manual-Limit"] = str(limit)
        conn.request("GET", f"/api/internal/p02/{command.kind}?{urlencode(params)}",
                     headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("source projection unavailable")
        raw = response.read(1_048_577)
        if len(raw) > 1_048_576:
            raise ValueError("source projection limit")
        return Feed.model_validate_json(raw)
    finally:
        conn.close()


class Synchronizer:
    def __init__(self, workspace, reader=load_feed):
        self.workspace = workspace
        self.store = workspace.store
        self.reader = reader

    def refresh(self, command, resume=False):
        w = self.workspace
        w.grant.require("refresh", command.scope)
        if (
            w.config.mode not in {"live", "pilot"} or not w.capability(command.kind)
            or (resume and not w.config.allows("BACKGROUND"))
        ):
            raise HTTPException(403, detail="P02_FEED_DISABLED")
        live = w.config.live_window()
        recurring = w.config.mode == "pilot" and operational.enabled()
        if recurring:
            _, commands, _ = operational.plan()
            if command not in commands:
                raise HTTPException(403, detail="P02_OPERATIONAL_SCOPE_DENIED")
        limit = manual_limit()
        if limit is not None and not live:
            raise HTTPException(403, detail="P02_MANUAL_PROFILE_INVALID")
        if live and (live != (command.kind, command.scope, command.start, command.end)
                     or command.cursor or command.reference or resume):
            raise HTTPException(403, detail="P02_LIVE_PROFILE_DENIED")
        partition = json.dumps([
            command.scope, command.kind, command.start.isoformat(), command.end.isoformat(), command.reference,
        ], separators=(",", ":"))
        open_scan = (
            recurring
            and command.kind == "approval"
            and not live
            and os.environ.get("P02_APPROVAL_OPEN_SCAN") == "1"
        )

        if open_scan:
            partition = json.dumps([
                command.scope, "approval", "open", "open", None
            ], separators=(",", ":"))

        binding = [w.config.mode, w.grant.user_id, "refresh", partition]
        after = int(cursor_value(binding, command.cursor) or 0)
        owner = uuid4().hex
        now = timestamp()
        with self.store.transaction(write=True) as db:
            if live and limit is None and not db.execute(
                "INSERT OR IGNORE INTO metadata VALUES('controlled_live_refresh','used')",
            ).rowcount:
                raise HTTPException(429, detail="P02_LIVE_BUDGET_EXHAUSTED")
            db.execute(
                "INSERT OR IGNORE INTO feeds(partition_key,scope,kind) VALUES(?,?,?)",
                (partition, command.scope, command.kind),
            )
            state = db.execute("SELECT * FROM feeds WHERE partition_key=?", (partition,)).fetchone()
            progress = self._progress(db, partition) if recurring else {}
            if db.execute(
                "SELECT 1 FROM feeds WHERE (kind='supply')=? AND lease_until>? LIMIT 1",
                (command.kind == "supply", now),
            ).fetchone():
                raise HTTPException(409, detail="P02_REFRESH_BUSY")
            if state["retry_at"] and state["retry_at"] > now:
                raise HTTPException(429, detail="P02_REFRESH_BACKOFF")
            if limit is not None:
                if db.execute("SELECT 1 FROM metadata WHERE key='controlled_live_refresh'").fetchone():
                    raise HTTPException(403, detail="P02_MANUAL_PROFILE_INVALID")
                remaining = manual_remaining(db, limit)
                if not remaining:
                    raise HTTPException(429, detail="P02_LIVE_BUDGET_EXHAUSTED")
                if state["attempt_at"] and state["attempt_at"] > at_offset(-30):
                    raise HTTPException(429, detail="P02_REFRESH_BACKOFF")
                db.execute("INSERT INTO metadata VALUES(?, 'used')", (f"manual_pilot_attempt:{limit - remaining + 1}",))
            if resume or recurring:
                after = state["checkpoint"]
            if open_scan and after == 0:
                db.execute(
                    "INSERT OR REPLACE INTO metadata VALUES(?,?)",
                    ("approval-scan-start:" + partition, now),
                )

            db.execute(
                "UPDATE feeds SET owner=?,lease_until=?,attempt_at=? WHERE partition_key=?",
                (owner, at_offset(90), now, partition),
            )
        try:
            source_started = monotonic()
            page_size = 1 if progress.get("narrow") else 20
            page = self.reader(command, after, page_size) if page_size == 1 else self.reader(command, after)
            validate_started = monotonic()
            self._verify(command, after, page, open_scan=open_scan)
            if len(page.items) > page_size:
                raise ValueError("source page size conflict")
            if any(
                case.customer is not None
                or case.request_finance is not None
                or case.customer_finance is not None
                or bool(case.prior_orders)
                for case in page.items
            ) and (
                not recurring or not w.config.allows("CUSTOMER") or command.kind == "supply"
            ):
                raise ValueError("customer data outside configured projection")
            if any(case.approval_snapshot is not None for case in page.items) and (
                not recurring or live or command.kind != "approval"
            ):
                raise ValueError("approval snapshot outside operational projection")
            if any(case.order_snapshot is not None for case in page.items) and (
                not recurring or live or command.kind != "order"
            ):
                raise ValueError("order snapshot outside operational projection")
            if any(case.supply_snapshot is not None for case in page.items) and (
                not recurring or live or command.kind != "supply"
            ):
                raise ValueError("supply snapshot outside operational projection")
            if live:
                self._verify_controlled(page)
        except Exception:
            self._commit(partition, owner, None, w.grant.user_id, recurring)
            raise HTTPException(503, detail="P02_SOURCE_UNAVAILABLE") from None
        commit_started = monotonic()
        status = self._commit(partition, owner, page, w.grant.user_id, recurring)
        complete = page.coverage == "complete" and status in {"fresh", "syncing"}
        return {
            "count": len(page.items), "coverage": "complete" if complete else "partial", "observed_at": page.observed_at,
            "next_cursor": cursor(binding, str(page.after)) if page.after and complete and not live and not recurring else None,
            **({"cycle_status": status} if recurring else {}),
            **({"finance_timings": {
                "source_transport_and_decode_ms": round((validate_started - source_started) * 1000),
                "validation_ms": round((commit_started - validate_started) * 1000),
                "persistence_ms": round((monotonic() - commit_started) * 1000),
            }} if live else {}),
        }

    @staticmethod
    def _verify_controlled(page):
        max_roots = int(os.environ["P02_LIVE_ROOTS"])
        max_related = int(os.environ["P02_LIVE_RELATED"])
        fields = set(os.environ["P02_LIVE_FIELDS"].split(","))
        if not 1 <= max_roots <= 20 or not 1 <= max_related <= 200 or page.after or len(page.items) > max_roots:
            raise ValueError("invalid controlled root coverage")
        count = 0
        for case in page.items:
            if (
                case.approval_snapshot is not None
                or case.order_snapshot is not None
                or case.supply_snapshot is not None
            ):
                raise ValueError("snapshot outside controlled fields")
            lines = len(case.request_lines) + len(case.invoice_lines)
            if "quantities" not in fields and lines:
                raise ValueError("lines outside controlled fields")
            if "approval_actor" not in fields and any(record.actor_ref is not None for record in case.evidence):
                raise ValueError("actors outside controlled fields")
            # Each typed bridge row can project a permit and a voucher.
            count += lines + len(case.evidence) * (1 if case.kind != "supply" else 0)
            if case.kind == "supply":
                count += max(sum(ev.kind == kind for ev in case.evidence) for kind in ("permit", "outbound_voucher"))
        if count > max_related or (len(page.items) == max_roots and page.coverage == "complete"):
            raise ValueError("invalid controlled related coverage")

    @staticmethod
    def _verify(command, after, page, open_scan=False):
        seen = []
        if page.observed_at.utcoffset() is None or timestamp(page.observed_at) > at_offset(120):
            raise ValueError("invalid feed observation time")
        for item in page.items:
            if (
                item.scope != command.scope or item.kind != command.kind
                or item.coverage != page.coverage or item.observed_at != page.observed_at
            ):
                raise ValueError("source scope or coverage conflict")
            number = int(item.key.split(":")[1])
            if command.reference is not None and number != command.reference:
                raise ValueError("source reference conflict")
            if open_scan:
                if (
                    item.kind != "approval"
                    or item.raw_status != 0
                    or item.approval_snapshot is None
                ):
                    raise ValueError("open approval source conflict")
            elif not command.start <= item.business_date <= command.end:
                raise ValueError("source window conflict")
            seen.append(number)
        if seen != sorted(set(seen)) or any(item <= after for item in seen):
            raise ValueError("source order conflict")
        if page.after is not None and (command.reference or not seen or page.after != seen[-1]):
            raise ValueError("source pagination conflict")

    @staticmethod
    def _progress(db, partition):
        row = db.execute("SELECT value FROM metadata WHERE key=?", ("operational:" + partition,)).fetchone()
        return json.loads(row[0]) if row else {}

    def _commit(self, partition, owner, page, actor, recurring=False):
        with self.store.transaction(write=True) as db:
            feed = db.execute("SELECT * FROM feeds WHERE partition_key=?", (partition,)).fetchone()
            if feed["owner"] != owner or feed["lease_until"] <= timestamp():
                raise HTTPException(409, detail="P02_REFRESH_FENCED")
            status = "failed" if page is None else "partial" if page.coverage == "partial" else "fresh"
            scope_changed = False
            scope, kind, window_start, _, reference = json.loads(partition)
            if status != "fresh" and reference is not None:
                db.execute(
                    """UPDATE feeds SET status=? WHERE partition_key IN
                       (SELECT partition_key FROM cases WHERE case_key=? AND scope=?)""",
                    (status, f"{kind}:{reference}", scope),
                )
            if page:
                for case in page.items:
                    previous = db.execute(
                        "SELECT scope,partition_key FROM cases WHERE case_key=?", (case.key,),
                    ).fetchone()
                    if previous and previous["scope"] != case.scope:
                        # Keep the older evidence dated and invalidated without publishing the other scope.
                        db.execute("UPDATE feeds SET status='partial' WHERE partition_key=?", (previous["partition_key"],))
                        status = "partial"
                        scope_changed = True
                        continue
                    if previous and page.coverage == "partial":
                        # Preserve the last known document set instead of replacing it with a truncated page.
                        db.execute("UPDATE feeds SET status='partial' WHERE partition_key=?", (previous["partition_key"],))
                        continue
                    self.store.observe(db, case, partition)
            checkpoint = (page.after or 0) if status == "fresh" else feed["checkpoint"]
            success_at = timestamp() if status == "fresh" else feed["success_at"]
            retry_at = at_offset(30) if status != "fresh" else None
            if recurring:
                progress = self._progress(db, partition)
                checkpoint = feed["checkpoint"]
                success_at = feed["success_at"]
                retry_at = None
                if page is None or scope_changed or (status == "partial" and not page.items):
                    failures = min(6, progress.get("failures", 0) + 1)
                    progress["failures"] = failures
                    retry_at = at_offset(30 * 2 ** (failures - 1))
                    if (
                        page is None
                        and not scope_changed
                        and failures < 3
                        and feed["status"] in ("fresh", "syncing")
                        and feed["success_at"]
                        and feed["success_at"] >= at_offset(-900)
                    ):
                        status = feed["status"]
                elif status == "partial":
                    # Preserve the checkpoint until the clipped root
                    # has been read completely.
                    failures = (
                        min(6, progress.get("failures", 0) + 1)
                        if progress.get("narrow") else 1
                    )
                    progress.update(narrow=True, failures=failures)
                    retry_at = at_offset(30 * 2 ** (failures - 1))
                else:
                    incomplete = progress.get("incomplete", False) or status == "partial"
                    checkpoint = page.after or 0
                    progress = {"incomplete": incomplete} if checkpoint else {}
                    if checkpoint:
                        status = "partial" if incomplete else "syncing"
                    else:
                        status = "partial" if incomplete else "fresh"
                        success_at = timestamp() if status == "fresh" else success_at
                        retry_at = at_offset(300 if kind == "approval" else 600)
                db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)",
                           ("operational:" + partition, json.dumps(progress, separators=(",", ":"))))
            db.execute(
                """UPDATE feeds SET status=?, checkpoint=?, success_at=?, retry_at=?, owner=NULL, lease_until=NULL
                   WHERE partition_key=?""",
                (status, checkpoint, success_at, retry_at, partition),
            )
            if (
                recurring
                and page is not None
                and kind == "approval"
                and window_start == "open"
                and status == "fresh"
                and checkpoint == 0
            ):
                started = db.execute(
                    "SELECT value FROM metadata WHERE key=?",
                    ("approval-scan-start:" + partition,),
                ).fetchone()

                if not started:
                    raise ValueError("open approval cycle start missing")

                db.execute(
                    "INSERT OR REPLACE INTO metadata VALUES(?,?)",
                    ("approval-scan-complete:" + scope, started[0]),
                )

            audit_event = (
                "source_transient_failed"
                if (page is None and status in ("fresh", "syncing"))
                else f"source_{status}"
            )
            self.store.audit(db, feed["scope"], feed["kind"], actor, audit_event)
            return status

