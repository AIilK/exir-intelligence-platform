"""Core business logic for EXIR Tasks: workflows, work items, approvals, SLA, recurring, dashboard."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from auth_store import (
    ROLE_LABELS_FA,
    can_approve_item,
    can_create_or_edit_items,
    can_edit_workflow,
    has_role_at_least,
)
from config import CHAT_UPLOAD_DIR, UPLOAD_DIR, ensure_dirs
from db import utc_now_iso
from exir_client import DEFAULT_DEPT_BY_CATEGORY, get_record
from jalali_util import (
    add_days_jalali,
    jalali_to_iso,
    next_jalali_occurrence,
    today_iso,
    today_jalali,
    iso_to_jalali,
)


class ServiceError(Exception):
    """Domain error carrying an HTTP status code and localized message."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


PRIORITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}
VALID_ITEM_TYPES = {"epic", "task", "bug", "request", "approval", "subtask"}
VALID_PRIORITIES = {"critical", "high", "medium", "low"}
VALID_LINK_TYPES = {"blocks", "relates_to", "duplicates"}
VALID_STATUS_CATEGORIES = {"todo", "in_progress", "approval", "done"}
VALID_CADENCES = {"daily", "weekly", "monthly_jalali"}


def _parse_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


def _parse_iso_dt(iso_str: str | None) -> datetime | None:
    if not iso_str:
        return None
    try:
        s = iso_str.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _record_history(
    conn: sqlite3.Connection,
    work_item_id: int,
    actor_id: int | None,
    action: str,
    field_name: str | None = None,
    old_value: Any = None,
    new_value: Any = None,
) -> None:
    conn.execute(
        """
        INSERT INTO work_item_history (work_item_id, actor_id, action, field_name, old_value, new_value, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            work_item_id,
            actor_id,
            action,
            field_name,
            None if old_value is None else str(old_value),
            None if new_value is None else str(new_value),
            utc_now_iso(),
        ),
    )


def _create_notification(
    conn: sqlite3.Connection,
    user_id: int | None,
    work_item_id: int | None,
    title: str,
    body: str = "",
    kind: str = "info",
) -> None:
    if not user_id:
        return
    conn.execute(
        """
        INSERT INTO notifications (user_id, work_item_id, title, body, kind, is_read, created_at)
        VALUES (?, ?, ?, ?, ?, 0, ?)
        """,
        (user_id, work_item_id, title, body, kind, utc_now_iso()),
    )


def _notify_watchers_and_stakeholders(
    conn: sqlite3.Connection,
    item_row: sqlite3.Row | dict[str, Any],
    actor_id: int | None,
    title: str,
    body: str = "",
    kind: str = "info",
) -> None:
    recipients: set[int] = set()
    if item_row["assignee_id"]:
        recipients.add(int(item_row["assignee_id"]))
    if item_row["reporter_id"]:
        recipients.add(int(item_row["reporter_id"]))
    watcher_rows = conn.execute(
        "SELECT user_id FROM work_item_watchers WHERE work_item_id = ?",
        (item_row["id"],),
    ).fetchall()
    for wr in watcher_rows:
        recipients.add(int(wr["user_id"]))
    if actor_id:
        recipients.discard(int(actor_id))
    for uid in recipients:
        _create_notification(conn, uid, int(item_row["id"]), title, body, kind)


# ---------------------------------------------------------------------------
# Departments & Workflow Editor
# ---------------------------------------------------------------------------

def list_departments(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all departments with workflow id and open/overdue item counts."""
    today = today_iso()
    rows = conn.execute(
        """
        SELECT d.*,
               (SELECT w.id FROM workflows w WHERE w.department_id = d.id AND w.is_default = 1 LIMIT 1) AS workflow_id,
               (SELECT COUNT(*) FROM work_items wi
                JOIN workflow_statuses ws ON ws.id = wi.status_id
                WHERE wi.department_id = d.id AND ws.category != 'done') AS open_count,
               (SELECT COUNT(*) FROM work_items wi
                JOIN workflow_statuses ws ON ws.id = wi.status_id
                WHERE wi.department_id = d.id AND ws.category != 'done'
                  AND wi.due_date_iso IS NOT NULL AND wi.due_date_iso < ?) AS overdue_count,
               (SELECT COUNT(*) FROM work_items wi WHERE wi.department_id = d.id) AS total_count
        FROM departments d
        ORDER BY d.id ASC
        """,
        (today,),
    ).fetchall()
    return [dict(r) for r in rows]


def update_department(
    conn: sqlite3.Connection,
    dept_id: int,
    sla_default_hours: int,
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_edit_workflow(user):
        raise ServiceError(403, "شما مجوز ویرایش تنظیمات دپارتمان را ندارید")
    if sla_default_hours < 1 or sla_default_hours > 720:
        raise ServiceError(400, "مقدار SLA باید بین ۱ تا ۷۲۰ ساعت باشد")
    row = conn.execute("SELECT * FROM departments WHERE id = ?", (dept_id,)).fetchone()
    if not row:
        raise ServiceError(404, "دپارتمان یافت نشد")
    conn.execute(
        "UPDATE departments SET sla_default_hours = ? WHERE id = ?",
        (int(sla_default_hours), dept_id),
    )
    updated = conn.execute("SELECT * FROM departments WHERE id = ?", (dept_id,)).fetchone()
    return dict(updated)


def get_workflow_by_department(conn: sqlite3.Connection, department_id: int) -> dict[str, Any]:
    wf = conn.execute(
        "SELECT * FROM workflows WHERE department_id = ? ORDER BY is_default DESC, id ASC LIMIT 1",
        (department_id,),
    ).fetchone()
    if not wf:
        raise ServiceError(404, "گردش‌کار برای این دپارتمان یافت نشد")
    statuses = conn.execute(
        "SELECT * FROM workflow_statuses WHERE workflow_id = ? ORDER BY position ASC, id ASC",
        (wf["id"],),
    ).fetchall()
    transitions = conn.execute(
        """
        SELECT t.*,
               fs.key AS from_status_key, fs.name_fa AS from_status_name_fa,
               ts.key AS to_status_key, ts.name_fa AS to_status_name_fa
        FROM workflow_transitions t
        JOIN workflow_statuses fs ON fs.id = t.from_status_id
        JOIN workflow_statuses ts ON ts.id = t.to_status_id
        WHERE t.workflow_id = ?
        ORDER BY t.id ASC
        """,
        (wf["id"],),
    ).fetchall()
    d = dict(wf)
    d["statuses"] = [dict(s) for s in statuses]
    d["transitions"] = [dict(t) for t in transitions]
    return d


def add_workflow_status(
    conn: sqlite3.Connection,
    workflow_id: int,
    payload: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_edit_workflow(user):
        raise ServiceError(403, "شما مجوز ویرایش گردش‌کار را ندارید")
    wf = conn.execute("SELECT * FROM workflows WHERE id = ?", (workflow_id,)).fetchone()
    if not wf:
        raise ServiceError(404, "گردش‌کار یافت نشد")
    name_fa = (payload.get("name_fa") or "").strip()
    if not name_fa:
        raise ServiceError(400, "عنوان وضعیت الزامی است")
    category = payload.get("category") or "todo"
    if category not in VALID_STATUS_CATEGORIES:
        raise ServiceError(400, "دسته‌بندی وضعیت نامعتبر است")
    key = (payload.get("key") or "").strip()
    if not key:
        key = f"st_{uuid.uuid4().hex[:6]}"
    existing = conn.execute(
        "SELECT id FROM workflow_statuses WHERE workflow_id = ? AND key = ?",
        (workflow_id, key),
    ).fetchone()
    if existing:
        raise ServiceError(409, "کلید وضعیت تکراری است")
    max_pos = conn.execute(
        "SELECT COALESCE(MAX(position), -1) AS m FROM workflow_statuses WHERE workflow_id = ?",
        (workflow_id,),
    ).fetchone()["m"]
    pos = payload.get("position")
    if pos is None:
        pos = int(max_pos) + 1
    wip_limit = payload.get("wip_limit")
    if wip_limit is not None and wip_limit != "":
        wip_limit = int(wip_limit)
    else:
        wip_limit = None
    cur = conn.execute(
        """
        INSERT INTO workflow_statuses
            (workflow_id, key, name_fa, category, color, wip_limit, position, is_initial, is_final)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            workflow_id,
            key,
            name_fa,
            category,
            payload.get("color") or "#64748B",
            wip_limit,
            int(pos),
            1 if payload.get("is_initial") else 0,
            1 if payload.get("is_final") else 0,
        ),
    )
    row = conn.execute("SELECT * FROM workflow_statuses WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def update_workflow_status(
    conn: sqlite3.Connection,
    status_id: int,
    payload: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_edit_workflow(user):
        raise ServiceError(403, "شما مجوز ویرایش گردش‌کار را ندارید")
    row = conn.execute("SELECT * FROM workflow_statuses WHERE id = ?", (status_id,)).fetchone()
    if not row:
        raise ServiceError(404, "وضعیت یافت نشد")

    fields: list[str] = []
    values: list[Any] = []
    for col in ("name_fa", "category", "color", "wip_limit", "position", "is_initial", "is_final"):
        if col in payload:
            val = payload[col]
            if col == "category" and val not in VALID_STATUS_CATEGORIES:
                raise ServiceError(400, "دسته‌بندی وضعیت نامعتبر است")
            if col == "wip_limit":
                val = int(val) if val not in (None, "") else None
            elif col in ("is_initial", "is_final"):
                val = 1 if val else 0
            elif col == "position" and val is not None:
                val = int(val)
            fields.append(f"{col} = ?")
            values.append(val)

    if fields:
        values.append(status_id)
        conn.execute(f"UPDATE workflow_statuses SET {', '.join(fields)} WHERE id = ?", values)

    updated = conn.execute("SELECT * FROM workflow_statuses WHERE id = ?", (status_id,)).fetchone()
    return dict(updated)


def delete_workflow_status(conn: sqlite3.Connection, status_id: int, user: dict[str, Any]) -> None:
    if not can_edit_workflow(user):
        raise ServiceError(403, "شما مجوز حذف وضعیت را ندارید")
    row = conn.execute("SELECT * FROM workflow_statuses WHERE id = ?", (status_id,)).fetchone()
    if not row:
        raise ServiceError(404, "وضعیت یافت نشد")
    in_use = conn.execute(
        "SELECT COUNT(*) AS c FROM work_items WHERE status_id = ?", (status_id,)
    ).fetchone()["c"]
    if in_use > 0:
        raise ServiceError(409, "این وضعیت دارای تسک فعال است؛ ابتدا تسک‌ها را منتقل کنید")
    conn.execute("DELETE FROM workflow_statuses WHERE id = ?", (status_id,))


def add_workflow_transition(
    conn: sqlite3.Connection,
    workflow_id: int,
    payload: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_edit_workflow(user):
        raise ServiceError(403, "شما مجوز ویرایش انتقال‌های گردش‌کار را ندارید")
    wf = conn.execute("SELECT * FROM workflows WHERE id = ?", (workflow_id,)).fetchone()
    if not wf:
        raise ServiceError(404, "گردش‌کار یافت نشد")
    from_id = payload.get("from_status_id")
    to_id = payload.get("to_status_id")
    if not from_id or not to_id:
        raise ServiceError(400, "وضعیت مبدا و مقصد الزامی است")
    if int(from_id) == int(to_id):
        raise ServiceError(400, "وضعیت مبدا و مقصد نمی‌توانند یکسان باشند")

    from_st = conn.execute(
        "SELECT * FROM workflow_statuses WHERE id = ? AND workflow_id = ?",
        (int(from_id), workflow_id),
    ).fetchone()
    to_st = conn.execute(
        "SELECT * FROM workflow_statuses WHERE id = ? AND workflow_id = ?",
        (int(to_id), workflow_id),
    ).fetchone()
    if not from_st or not to_st:
        raise ServiceError(400, "وضعیت مبدا یا مقصد متعلق به این گردش‌کار نیست")

    name_fa = (payload.get("name_fa") or f"انتقال به {to_st['name_fa']}").strip()
    required_role = payload.get("required_role") or None
    requires_approval = 1 if payload.get("requires_approval") else 0
    requires_comment = 1 if payload.get("requires_comment") else 0

    try:
        cur = conn.execute(
            """
            INSERT INTO workflow_transitions
                (workflow_id, from_status_id, to_status_id, name_fa, required_role, requires_approval, requires_comment)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (workflow_id, int(from_id), int(to_id), name_fa, required_role, requires_approval, requires_comment),
        )
    except sqlite3.IntegrityError:
        raise ServiceError(409, "این انتقال قبلاً تعریف شده است")

    row = conn.execute(
        """
        SELECT t.*,
               fs.key AS from_status_key, fs.name_fa AS from_status_name_fa,
               ts.key AS to_status_key, ts.name_fa AS to_status_name_fa
        FROM workflow_transitions t
        JOIN workflow_statuses fs ON fs.id = t.from_status_id
        JOIN workflow_statuses ts ON ts.id = t.to_status_id
        WHERE t.id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    return dict(row)


def delete_workflow_transition(conn: sqlite3.Connection, transition_id: int, user: dict[str, Any]) -> None:
    if not can_edit_workflow(user):
        raise ServiceError(403, "شما مجوز حذف انتقال گردش‌کار را ندارید")
    row = conn.execute("SELECT id FROM workflow_transitions WHERE id = ?", (transition_id,)).fetchone()
    if not row:
        raise ServiceError(404, "انتقال یافت نشد")
    conn.execute("DELETE FROM workflow_transitions WHERE id = ?", (transition_id,))


# ---------------------------------------------------------------------------
# Work Items CRUD, Filtering, Hierarchy
# ---------------------------------------------------------------------------

_WORK_ITEM_BASE_SELECT = """
SELECT wi.*,
       d.key AS department_key,
       d.name_fa AS department_name_fa,
       d.color AS department_color,
       d.manager_user_id AS department_manager_id,
       sd.key AS source_department_key,
       sd.name_fa AS source_department_name_fa,
       sd.manager_user_id AS source_department_manager_id,
       ws.key AS status_key,
       ws.name_fa AS status_name_fa,
       ws.category AS status_category,
       ws.color AS status_color,
       ws.is_final AS status_is_final,
       au.full_name AS assignee_name,
       au.username AS assignee_username,
       au.avatar_color AS assignee_avatar_color,
       ru.full_name AS reporter_name,
       ru.username AS reporter_username,
       apu.full_name AS approved_by_name,
       esu.full_name AS escalated_to_name,
       cap.full_name AS current_approver_name,
       cap.username AS current_approver_username,
       (SELECT COUNT(*) FROM work_item_checklists wc WHERE wc.work_item_id = wi.id) AS checklist_total,
       (SELECT COUNT(*) FROM work_item_checklists wc WHERE wc.work_item_id = wi.id AND wc.is_done = 1) AS checklist_done,
       (SELECT COUNT(*) FROM work_items sub WHERE sub.parent_id = wi.id) AS subtasks_count,
       (SELECT COUNT(*) FROM work_item_comments cm WHERE cm.work_item_id = wi.id) AS comments_count,
       (SELECT COUNT(*) FROM work_item_attachments at WHERE at.work_item_id = wi.id) AS attachments_count
FROM work_items wi
JOIN departments d ON d.id = wi.department_id
LEFT JOIN departments sd ON sd.id = wi.source_department_id
JOIN workflow_statuses ws ON ws.id = wi.status_id
LEFT JOIN users au ON au.id = wi.assignee_id
LEFT JOIN users ru ON ru.id = wi.reporter_id
LEFT JOIN users apu ON apu.id = wi.approved_by_id
LEFT JOIN users esu ON esu.id = wi.escalated_to_id
LEFT JOIN users cap ON cap.id = wi.current_approver_id
"""


def _enrich_work_item(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    include_details: bool = False,
    user: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item = dict(row)
    item["labels"] = _parse_json(item.get("labels_json"), [])
    item["entity_meta"] = _parse_json(item.get("entity_meta_json"), {})
    item["route_steps"] = _parse_json(item.get("route_steps_json"), [])
    today = today_iso()
    item["is_overdue"] = bool(
        item.get("due_date_iso")
        and item["due_date_iso"] < today
        and item.get("status_category") != "done"
    )
    if not include_details:
        return item

    item_id = int(item["id"])

    # Parent summary
    item["parent"] = None
    if item.get("parent_id"):
        prow = conn.execute(
            """
            SELECT wi.id, wi.key, wi.title, wi.item_type, ws.name_fa AS status_name_fa
            FROM work_items wi
            JOIN workflow_statuses ws ON ws.id = wi.status_id
            WHERE wi.id = ?
            """,
            (item["parent_id"],),
        ).fetchone()
        if prow:
            item["parent"] = dict(prow)

    # Subtasks
    sub_rows = conn.execute(
        f"{_WORK_ITEM_BASE_SELECT} WHERE wi.parent_id = ? ORDER BY wi.position ASC, wi.id ASC",
        (item_id,),
    ).fetchall()
    item["subtasks"] = [_enrich_work_item(conn, sr, include_details=False) for sr in sub_rows]

    # Checklists
    chk_rows = conn.execute(
        """
        SELECT wc.*, u.full_name AS assignee_name
        FROM work_item_checklists wc
        LEFT JOIN users u ON u.id = wc.assignee_id
        WHERE wc.work_item_id = ?
        ORDER BY wc.position ASC, wc.id ASC
        """,
        (item_id,),
    ).fetchall()
    checklists = []
    for cr in chk_rows:
        cd = dict(cr)
        cd["is_done"] = bool(cd["is_done"])
        checklists.append(cd)
    item["checklists"] = checklists

    # Comments
    cmt_rows = conn.execute(
        """
        SELECT c.*, u.username, u.full_name AS author_name, u.avatar_color AS author_avatar_color
        FROM work_item_comments c
        LEFT JOIN users u ON u.id = c.user_id
        WHERE c.work_item_id = ?
        ORDER BY c.created_at ASC, c.id ASC
        """,
        (item_id,),
    ).fetchall()
    comments = []
    for cr in cmt_rows:
        cd = dict(cr)
        cd["mentions"] = _parse_json(cd.get("mentions_json"), [])
        comments.append(cd)
    item["comments"] = comments

    # Attachments
    att_rows = conn.execute(
        """
        SELECT a.*, u.full_name AS uploaded_by_name
        FROM work_item_attachments a
        LEFT JOIN users u ON u.id = a.uploaded_by_id
        WHERE a.work_item_id = ?
        ORDER BY a.created_at DESC, a.id DESC
        """,
        (item_id,),
    ).fetchall()
    item["attachments"] = [dict(ar) for ar in att_rows]

    # Watchers
    wat_rows = conn.execute(
        """
        SELECT u.id, u.username, u.full_name, u.avatar_color
        FROM work_item_watchers w
        JOIN users u ON u.id = w.user_id
        WHERE w.work_item_id = ?
        ORDER BY u.full_name ASC
        """,
        (item_id,),
    ).fetchall()
    item["watchers"] = [dict(wr) for wr in wat_rows]
    item["is_watching"] = bool(
        user and any(w["id"] == user.get("id") for w in item["watchers"])
    )

    # Links (both outgoing and incoming)
    link_rows = conn.execute(
        """
        SELECT l.id, l.source_id, l.target_id, l.link_type,
               sw.key AS source_key, sw.title AS source_title, sws.name_fa AS source_status_name_fa,
               tw.key AS target_key, tw.title AS target_title, tws.name_fa AS target_status_name_fa
        FROM work_item_links l
        JOIN work_items sw ON sw.id = l.source_id
        JOIN workflow_statuses sws ON sws.id = sw.status_id
        JOIN work_items tw ON tw.id = l.target_id
        JOIN workflow_statuses tws ON tws.id = tw.status_id
        WHERE l.source_id = ? OR l.target_id = ?
        ORDER BY l.id ASC
        """,
        (item_id, item_id),
    ).fetchall()
    links = []
    for lr in link_rows:
        ld = dict(lr)
        if lr["source_id"] == item_id:
            ld["direction"] = "outgoing"
            ld["related_item"] = {
                "id": lr["target_id"],
                "key": lr["target_key"],
                "title": lr["target_title"],
                "status_name_fa": lr["target_status_name_fa"],
            }
        else:
            ld["direction"] = "incoming"
            ld["related_item"] = {
                "id": lr["source_id"],
                "key": lr["source_key"],
                "title": lr["source_title"],
                "status_name_fa": lr["source_status_name_fa"],
            }
        links.append(ld)
    item["links"] = links

    # History
    hist_rows = conn.execute(
        """
        SELECT h.*, u.full_name AS actor_name, u.username AS actor_username
        FROM work_item_history h
        LEFT JOIN users u ON u.id = h.actor_id
        WHERE h.work_item_id = ?
        ORDER BY h.created_at DESC, h.id DESC
        """,
        (item_id,),
    ).fetchall()
    item["history"] = [dict(hr) for hr in hist_rows]

    # Allowed transitions from current status
    trans_rows = conn.execute(
        """
        SELECT t.*,
               ts.key AS to_status_key,
               ts.name_fa AS to_status_name_fa,
               ts.category AS to_status_category,
               ts.color AS to_status_color
        FROM workflow_transitions t
        JOIN workflow_statuses ts ON ts.id = t.to_status_id
        WHERE t.workflow_id = ? AND t.from_status_id = ?
        ORDER BY ts.position ASC, t.id ASC
        """,
        (item["workflow_id"], item["status_id"]),
    ).fetchall()
    allowed = []
    for tr in trans_rows:
        td = dict(tr)
        can_exec = True
        if user is not None:
            if td.get("required_role") and not has_role_at_least(user, td["required_role"]):
                can_exec = False
            if td.get("requires_approval") and item.get("approval_status") != "approved" and not can_approve_item(user, item):
                can_exec = False
        td["can_execute"] = can_exec
        allowed.append(td)
    item["allowed_transitions"] = allowed

    return item


def list_work_items(
    conn: sqlite3.Connection,
    filters: dict[str, Any] | None = None,
    user: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    f = filters or {}
    where: list[str] = ["1=1"]
    params: list[Any] = []

    if f.get("department_id"):
        where.append("wi.department_id = ?")
        params.append(int(f["department_id"]))
    if f.get("status_id"):
        where.append("wi.status_id = ?")
        params.append(int(f["status_id"]))
    if f.get("status_key"):
        where.append("ws.key = ?")
        params.append(str(f["status_key"]))
    if f.get("item_type"):
        where.append("wi.item_type = ?")
        params.append(str(f["item_type"]))
    if f.get("priority"):
        where.append("wi.priority = ?")
        params.append(str(f["priority"]))
    if f.get("assignee_id"):
        where.append("wi.assignee_id = ?")
        params.append(int(f["assignee_id"]))
    if f.get("parent_id"):
        where.append("wi.parent_id = ?")
        params.append(int(f["parent_id"]))
    if f.get("epic_id"):
        where.append("wi.parent_id = ?")
        params.append(int(f["epic_id"]))
    if f.get("sla_status"):
        where.append("wi.sla_status = ?")
        params.append(str(f["sla_status"]))
    if f.get("approval_status"):
        where.append("wi.approval_status = ?")
        params.append(str(f["approval_status"]))
    if f.get("label"):
        where.append("wi.labels_json LIKE ?")
        params.append(f'%"{f["label"]}"%')
    if f.get("search"):
        q = f"%{str(f['search']).strip()}%"
        where.append(
            "(wi.key LIKE ? OR wi.title LIKE ? OR wi.description LIKE ? OR wi.entity_title LIKE ? OR wi.entity_id LIKE ?)"
        )
        params.extend([q, q, q, q, q])
    if f.get("overdue_only"):
        where.append("ws.category != 'done' AND wi.due_date_iso IS NOT NULL AND wi.due_date_iso < ?")
        params.append(today_iso())

    sort_by = f.get("sort_by") or "position"
    sort_dir = "DESC" if str(f.get("sort_dir") or "asc").lower() == "desc" else "ASC"

    sort_map = {
        "position": f"wi.position {sort_dir}, wi.id DESC",
        "created_at": f"wi.created_at {sort_dir}, wi.id DESC",
        "updated_at": f"wi.updated_at {sort_dir}, wi.id DESC",
        "due_date_iso": f"COALESCE(wi.due_date_iso, '9999-12-31') {sort_dir}, wi.id DESC",
        "key": f"wi.key {sort_dir}",
        "priority": f"""CASE wi.priority
            WHEN 'critical' THEN 4
            WHEN 'high' THEN 3
            WHEN 'medium' THEN 2
            ELSE 1 END {sort_dir}, wi.id DESC""",
    }
    order_clause = sort_map.get(sort_by, sort_map["position"])

    sql = f"{_WORK_ITEM_BASE_SELECT} WHERE {' AND '.join(where)} ORDER BY {order_clause}"
    rows = conn.execute(sql, params).fetchall()
    return [_enrich_work_item(conn, r, include_details=False, user=user) for r in rows]


def get_work_item(
    conn: sqlite3.Connection,
    item_id: int,
    user: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row = conn.execute(f"{_WORK_ITEM_BASE_SELECT} WHERE wi.id = ?", (item_id,)).fetchone()
    if not row:
        raise ServiceError(404, "آیتم کاری یافت نشد")
    return _enrich_work_item(conn, row, include_details=True, user=user)


def _next_item_key(conn: sqlite3.Connection, dept_key: str) -> str:
    rows = conn.execute(
        "SELECT key FROM work_items WHERE key LIKE ?",
        (f"{dept_key}-%",),
    ).fetchall()
    max_num = 100
    prefix = f"{dept_key}-"
    for r in rows:
        k = r["key"]
        if k.startswith(prefix):
            suffix = k[len(prefix):]
            if suffix.isdigit():
                max_num = max(max_num, int(suffix))
    return f"{dept_key}-{max_num + 1}"


def _resolve_dates(payload: dict[str, Any]) -> tuple[str | None, str | None, str | None, str | None]:
    due_j = payload.get("due_date_jalali")
    due_i = payload.get("due_date_iso")
    if due_j and not due_i:
        due_i = jalali_to_iso(due_j)
    elif due_i and not due_j:
        due_j = iso_to_jalali(due_i)

    start_j = payload.get("start_date_jalali")
    start_i = payload.get("start_date_iso")
    if start_j and not start_i:
        start_i = jalali_to_iso(start_j)
    elif start_i and not start_j:
        start_j = iso_to_jalali(start_i)

    return due_j, due_i, start_j, start_i


def create_work_item(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "کاربر مشاهده‌گر مجوز ایجاد تسک ندارد")

    title = (payload.get("title") or "").strip()
    if not title:
        raise ServiceError(400, "عنوان کار الزامی است")

    item_type = payload.get("item_type") or "task"
    if item_type not in VALID_ITEM_TYPES:
        raise ServiceError(400, "نوع آیتم کاری نامعتبر است")

    priority = payload.get("priority") or "medium"
    if priority not in VALID_PRIORITIES:
        raise ServiceError(400, "اولویت نامعتبر است")

    parent_id = payload.get("parent_id")
    dept_id = payload.get("department_id")
    if parent_id is not None:
        parent_row = conn.execute("SELECT id, department_id FROM work_items WHERE id = ?", (int(parent_id),)).fetchone()
        if not parent_row:
            raise ServiceError(404, "آیتم والد یافت نشد")
        if not dept_id:
            dept_id = parent_row["department_id"]

    if not dept_id:
        dept_id = user.get("department_id")
    if not dept_id:
        first_dept = conn.execute("SELECT id FROM departments ORDER BY id ASC LIMIT 1").fetchone()
        if not first_dept:
            raise ServiceError(400, "دپارتمانی در سیستم تعریف نشده است")
        dept_id = first_dept["id"]

    dept = conn.execute("SELECT * FROM departments WHERE id = ?", (int(dept_id),)).fetchone()
    if not dept:
        raise ServiceError(404, "دپارتمان یافت نشد")

    wf = conn.execute(
        "SELECT * FROM workflows WHERE department_id = ? ORDER BY is_default DESC, id ASC LIMIT 1",
        (dept["id"],),
    ).fetchone()
    if not wf:
        raise ServiceError(400, "گردش‌کار برای دپارتمان یافت نشد")

    source_dept_id = payload.get("source_department_id") or user.get("department_id") or dept["id"]
    source_dept_id = int(source_dept_id)

    # Resolve matching routing graph (exact source+target first, then NULL+target)
    route_steps = _resolve_routing_steps(conn, source_dept_id, int(dept["id"]))
    current_route_index = 0
    current_approver_id: int | None = None

    # Ignore client-supplied initial status_id; always enter via workflow start / routing node 1
    initial_st = conn.execute(
        "SELECT * FROM workflow_statuses WHERE workflow_id = ? ORDER BY is_initial DESC, position ASC, id ASC LIMIT 1",
        (wf["id"],),
    ).fetchone()
    if not initial_st:
        raise ServiceError(400, "وضعیتی در گردش‌کار تعریف نشده است")

    approval_st = conn.execute(
        "SELECT * FROM workflow_statuses WHERE workflow_id = ? AND category = 'approval' ORDER BY position ASC, id ASC LIMIT 1",
        (wf["id"],),
    ).fetchone()

    st = initial_st
    if len(route_steps) >= 2 and str(route_steps[1].get("role_type") or "").startswith("approve") and approval_st:
        st = approval_st
        current_route_index = 1
        uid = route_steps[1].get("user_id")
        current_approver_id = int(uid) if uid else None

    try:
        due_j, due_i, start_j, start_i = _resolve_dates(payload)
    except ValueError as exc:
        raise ServiceError(400, f"فرمت تاریخ جلالی نامعتبر است: {exc}")

    if not start_j:
        start_j = today_jalali()
        start_i = today_iso()

    sla_hours = payload.get("sla_hours")
    if sla_hours is None or sla_hours == "":
        sla_hours = int(dept["sla_default_hours"])
    else:
        sla_hours = int(sla_hours)

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    sla_due_at = (now_dt + timedelta(hours=sla_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

    approval_status = payload.get("approval_status") or "none"
    if st["category"] == "approval" or item_type == "approval":
        if approval_status == "none":
            approval_status = "pending"

    labels = payload.get("labels") or []
    labels_json = json.dumps(labels, ensure_ascii=False) if isinstance(labels, list) else "[]"

    entity_meta = payload.get("entity_meta") or payload.get("entity_meta_json") or {}
    if isinstance(entity_meta, str):
        entity_meta_json = entity_meta
    else:
        entity_meta_json = json.dumps(entity_meta, ensure_ascii=False)

    is_target_mgr_or_admin = user.get("role") in ("admin", "executive") or (
        dept["manager_user_id"] is not None and int(dept["manager_user_id"]) == int(user["id"])
    )
    assignee_id = int(payload["assignee_id"]) if (payload.get("assignee_id") and is_target_mgr_or_admin) else None
    reporter_id = int(payload["reporter_id"]) if payload.get("reporter_id") else int(user["id"])

    key = _next_item_key(conn, dept["key"])
    max_pos = conn.execute(
        "SELECT COALESCE(MAX(position), -1) AS m FROM work_items WHERE status_id = ?",
        (st["id"],),
    ).fetchone()["m"]

    cur = conn.execute(
        """
        INSERT INTO work_items (
            key, department_id, source_department_id, workflow_id, status_id, item_type, parent_id,
            title, description, priority, assignee_id, reporter_id,
            current_approver_id, route_steps_json, current_route_index,
            due_date_jalali, due_date_iso, start_date_jalali, start_date_iso,
            sla_hours, sla_due_at, sla_status, approval_status,
            labels_json, entity_type, entity_id, entity_title, entity_meta_json, entity_url,
            position, completed_at, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ok', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            key,
            dept["id"],
            source_dept_id,
            wf["id"],
            st["id"],
            item_type,
            int(parent_id) if parent_id else None,
            title,
            (payload.get("description") or "").strip(),
            priority,
            assignee_id,
            reporter_id,
            current_approver_id,
            json.dumps(route_steps, ensure_ascii=False),
            current_route_index,
            due_j,
            due_i,
            start_j,
            start_i,
            sla_hours,
            sla_due_at,
            approval_status,
            labels_json,
            payload.get("entity_type"),
            payload.get("entity_id"),
            payload.get("entity_title"),
            entity_meta_json,
            payload.get("entity_url"),
            int(max_pos) + 1,
            now_iso if st["category"] == "done" else None,
            now_iso,
            now_iso,
        ),
    )
    item_id = int(cur.lastrowid)
    _record_history(conn, item_id, user["id"], "created", None, None, title)

    if current_approver_id and current_approver_id != user["id"]:
        _create_notification(
            conn,
            current_approver_id,
            item_id,
            f"درخواست جدید {key} در انتظار تایید شماست",
            title,
            "approval",
        )
    if assignee_id and assignee_id != user["id"]:
        _create_notification(
            conn,
            assignee_id,
            item_id,
            f"تسک جدید {key} به شما اختصاص یافت",
            title,
            "assignment",
        )

    return get_work_item(conn, item_id, user=user)


def update_work_item(
    conn: sqlite3.Connection,
    item_id: int,
    payload: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "کاربر مشاهده‌گر مجوز ویرایش ندارد")

    existing = conn.execute("SELECT * FROM work_items WHERE id = ?", (item_id,)).fetchone()
    if not existing:
        raise ServiceError(404, "آیتم کاری یافت نشد")

    is_admin_exec = user.get("role") in ("admin", "executive")
    source_dept_id = existing["source_department_id"] or existing["department_id"]
    src_dept = conn.execute("SELECT manager_user_id FROM departments WHERE id = ?", (source_dept_id,)).fetchone()
    tgt_dept = conn.execute("SELECT manager_user_id FROM departments WHERE id = ?", (existing["department_id"],)).fetchone()
    source_mgr_id = src_dept["manager_user_id"] if src_dept else None
    target_mgr_id = tgt_dept["manager_user_id"] if tgt_dept else None

    updates: dict[str, Any] = {}
    if "title" in payload:
        t = (payload["title"] or "").strip()
        if not t:
            raise ServiceError(400, "عنوان کار نمی‌تواند خالی باشد")
        updates["title"] = t
    if "description" in payload:
        updates["description"] = (payload["description"] or "").strip()
    if "priority" in payload:
        if payload["priority"] not in VALID_PRIORITIES:
            raise ServiceError(400, "اولویت نامعتبر است")
        if payload["priority"] != existing["priority"]:
            if not is_admin_exec and (source_mgr_id is None or int(user["id"]) != int(source_mgr_id)):
                raise ServiceError(403, "تغییر اولویت فقط توسط مدیر دپارتمان مبدا، مدیرعامل یا مدیر سیستم مجاز است")
        updates["priority"] = payload["priority"]
    if "item_type" in payload:
        if payload["item_type"] not in VALID_ITEM_TYPES:
            raise ServiceError(400, "نوع آیتم کاری نامعتبر است")
        updates["item_type"] = payload["item_type"]
    if "assignee_id" in payload:
        new_assignee = int(payload["assignee_id"]) if payload["assignee_id"] else None
        if new_assignee != existing["assignee_id"]:
            if not is_admin_exec and (target_mgr_id is None or int(user["id"]) != int(target_mgr_id)):
                raise ServiceError(403, "تعیین یا تغییر انجام‌دهنده فقط توسط مدیر دپارتمان انجام‌دهنده مجاز است")
            if new_assignee is not None:
                au = conn.execute("SELECT id, role, department_id FROM users WHERE id = ? AND is_active = 1", (new_assignee,)).fetchone()
                if not au:
                    raise ServiceError(404, "کاربر انجام‌دهنده یافت نشد")
                if au["role"] not in ("admin", "executive") and au["department_id"] != existing["department_id"]:
                    raise ServiceError(400, "انجام‌دهنده باید عضو دپارتمان انجام‌دهنده باشد")
        updates["assignee_id"] = new_assignee
    if "parent_id" in payload:
        pid = int(payload["parent_id"]) if payload["parent_id"] else None
        if pid == item_id:
            raise ServiceError(400, "آیتم نمی‌تواند والد خودش باشد")
        updates["parent_id"] = pid
    if "labels" in payload:
        updates["labels_json"] = json.dumps(payload["labels"] or [], ensure_ascii=False)
    if "sla_hours" in payload and payload["sla_hours"] is not None:
        sla_h = int(payload["sla_hours"])
        updates["sla_hours"] = sla_h
        created_dt = _parse_iso_dt(existing["created_at"]) or datetime.now(timezone.utc)
        updates["sla_due_at"] = (created_dt + timedelta(hours=sla_h)).strftime("%Y-%m-%dT%H:%M:%SZ")
    if "position" in payload and payload["position"] is not None:
        updates["position"] = int(payload["position"])

    try:
        if "due_date_jalali" in payload or "due_date_iso" in payload:
            dj = payload.get("due_date_jalali")
            di = payload.get("due_date_iso")
            new_dj, new_di = existing["due_date_jalali"], existing["due_date_iso"]
            if dj == "" and di in (None, ""):
                new_dj, new_di = None, None
            elif dj:
                new_dj, new_di = dj, jalali_to_iso(dj)
            elif di:
                new_di, new_dj = di, iso_to_jalali(di)
            if new_dj != existing["due_date_jalali"] or new_di != existing["due_date_iso"]:
                if not is_admin_exec and (target_mgr_id is None or int(user["id"]) != int(target_mgr_id)):
                    raise ServiceError(403, "تعیین یا تغییر ددلاین فقط توسط مدیر دپارتمان انجام‌دهنده، مدیرعامل یا مدیر سیستم مجاز است")
            updates["due_date_jalali"] = new_dj
            updates["due_date_iso"] = new_di
        if "start_date_jalali" in payload or "start_date_iso" in payload:
            sj = payload.get("start_date_jalali")
            si = payload.get("start_date_iso")
            if sj == "" and si in (None, ""):
                updates["start_date_jalali"] = None
                updates["start_date_iso"] = None
            elif sj:
                updates["start_date_jalali"] = sj
                updates["start_date_iso"] = jalali_to_iso(sj)
            elif si:
                updates["start_date_iso"] = si
                updates["start_date_jalali"] = iso_to_jalali(si)
    except ValueError as exc:
        raise ServiceError(400, f"فرمت تاریخ نامعتبر است: {exc}")

    if updates:
        now_iso = utc_now_iso()
        updates["updated_at"] = now_iso
        cols = [f"{k} = ?" for k in updates]
        vals = list(updates.values()) + [item_id]
        conn.execute(f"UPDATE work_items SET {', '.join(cols)} WHERE id = ?", vals)

        for k, v in updates.items():
            if k == "updated_at":
                continue
            if str(existing[k]) != str(v):
                _record_history(conn, item_id, user["id"], "updated", k, existing[k], v)

        if "assignee_id" in updates and updates["assignee_id"] and updates["assignee_id"] != existing["assignee_id"]:
            if updates["assignee_id"] != user["id"]:
                _create_notification(
                    conn,
                    updates["assignee_id"],
                    item_id,
                    f"تسک {existing['key']} به شما ارجاع شد",
                    updates.get("title") or existing["title"],
                    "assignment",
                )

    return get_work_item(conn, item_id, user=user)


def delete_work_item(conn: sqlite3.Connection, item_id: int, user: dict[str, Any]) -> None:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "شما مجوز حذف تسک را ندارید")
    existing = conn.execute("SELECT id FROM work_items WHERE id = ?", (item_id,)).fetchone()
    if not existing:
        raise ServiceError(404, "آیتم کاری یافت نشد")
    conn.execute("DELETE FROM work_items WHERE id = ?", (item_id,))


def reorder_work_items(
    conn: sqlite3.Connection,
    items: list[dict[str, Any]],
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "کاربر مشاهده‌گر مجوز مرتب‌سازی ندارد")
    now_iso = utc_now_iso()
    updated_count = 0
    for entry in items:
        iid = entry.get("id")
        pos = entry.get("position")
        if iid is None or pos is None:
            continue
        conn.execute(
            "UPDATE work_items SET position = ?, updated_at = ? WHERE id = ?",
            (int(pos), now_iso, int(iid)),
        )
        updated_count += 1
    return {"updated": updated_count}


# ---------------------------------------------------------------------------
# Workflow Transitions & Approvals
# ---------------------------------------------------------------------------

def transition_work_item(
    conn: sqlite3.Connection,
    item_id: int,
    to_status_id: int,
    comment: str,
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "کاربر مشاهده‌گر مجوز تغییر وضعیت ندارد")

    item = conn.execute("SELECT * FROM work_items WHERE id = ?", (item_id,)).fetchone()
    if not item:
        raise ServiceError(404, "آیتم کاری یافت نشد")

    if int(item["status_id"]) == int(to_status_id):
        return get_work_item(conn, item_id, user=user)

    from_st = conn.execute("SELECT * FROM workflow_statuses WHERE id = ?", (item["status_id"],)).fetchone()
    to_st = conn.execute(
        "SELECT * FROM workflow_statuses WHERE id = ? AND workflow_id = ?",
        (int(to_status_id), item["workflow_id"]),
    ).fetchone()
    if not to_st:
        raise ServiceError(400, "وضعیت مقصد متعلق به گردش‌کار این دپارتمان نیست")

    trans = conn.execute(
        """
        SELECT * FROM workflow_transitions
        WHERE workflow_id = ? AND from_status_id = ? AND to_status_id = ?
        """,
        (item["workflow_id"], item["status_id"], int(to_status_id)),
    ).fetchone()
    if not trans:
        raise ServiceError(
            400,
            f"انتقال از «{from_st['name_fa']}» به «{to_st['name_fa']}» در گردش‌کار مجاز نیست",
        )

    if trans["required_role"] and not has_role_at_least(user, trans["required_role"]):
        role_fa = ROLE_LABELS_FA.get(trans["required_role"], trans["required_role"])
        raise ServiceError(403, f"این انتقال نیازمند سطح دسترسی «{role_fa}» است")

    clean_comment = (comment or "").strip()
    if trans["requires_comment"] and not clean_comment:
        raise ServiceError(400, "برای این تغییر وضعیت، ثبت توضیح (کامنت) الزامی است")

    now_iso = utc_now_iso()
    new_approval_status = item["approval_status"]
    approved_by_id = item["approved_by_id"]
    approved_at = item["approved_at"]

    if to_st["category"] == "approval":
        new_approval_status = "pending"
        approved_by_id = None
        approved_at = None
    elif trans["requires_approval"]:
        if item["approval_status"] != "approved":
            if can_approve_item(user, dict(item)):
                new_approval_status = "approved"
                approved_by_id = user["id"]
                approved_at = now_iso
            else:
                raise ServiceError(403, "این انتقال نیازمند تایید مدیر دپارتمان یا مدیرعامل است")

    completed_at = now_iso if (to_st["is_final"] or to_st["category"] == "done") else None

    conn.execute(
        """
        UPDATE work_items
        SET status_id = ?, approval_status = ?, approved_by_id = ?, approved_at = ?,
            completed_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            to_st["id"],
            new_approval_status,
            approved_by_id,
            approved_at,
            completed_at,
            now_iso,
            item_id,
        ),
    )

    if clean_comment:
        add_comment(conn, item_id, clean_comment, user)

    _record_history(
        conn,
        item_id,
        user["id"],
        "status_changed",
        "status_id",
        from_st["name_fa"],
        to_st["name_fa"],
    )

    _notify_watchers_and_stakeholders(
        conn,
        item,
        user["id"],
        f"تغییر وضعیت {item['key']} به «{to_st['name_fa']}»",
        item["title"],
        "transition",
    )

    return get_work_item(conn, item_id, user=user)


def list_approvals(conn: sqlite3.Connection, status_filter: str | None = None) -> list[dict[str, Any]]:
    where = ["wi.approval_status != 'none'"]
    params: list[Any] = []
    if status_filter:
        where.append("wi.approval_status = ?")
        params.append(status_filter)
    rows = conn.execute(
        f"""
        {_WORK_ITEM_BASE_SELECT}
        WHERE {' AND '.join(where)}
        ORDER BY CASE wi.approval_status WHEN 'pending' THEN 0 ELSE 1 END, wi.created_at DESC
        """,
        params,
    ).fetchall()
    return [_enrich_work_item(conn, r, include_details=False) for r in rows]


def approve_work_item(
    conn: sqlite3.Connection,
    item_id: int,
    note: str,
    user: dict[str, Any],
) -> dict[str, Any]:
    item = conn.execute("SELECT * FROM work_items WHERE id = ?", (item_id,)).fetchone()
    if not item:
        raise ServiceError(404, "آیتم کاری یافت نشد")
    if not can_approve_item(user, dict(item)):
        raise ServiceError(403, "شما مجوز تایید این درخواست را ندارید")

    now_iso = utc_now_iso()
    conn.execute(
        """
        UPDATE work_items
        SET approval_status = 'approved', approved_by_id = ?, approved_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (user["id"], now_iso, now_iso, item_id),
    )
    if (note or "").strip():
        add_comment(conn, item_id, f"[تایید شد] {note.strip()}", user)
    _record_history(conn, item_id, user["id"], "approved", "approval_status", item["approval_status"], "approved")
    _notify_watchers_and_stakeholders(
        conn,
        item,
        user["id"],
        f"آیتم {item['key']} تایید شد",
        note or item["title"],
        "approval",
    )
    return get_work_item(conn, item_id, user=user)


def reject_work_item(
    conn: sqlite3.Connection,
    item_id: int,
    note: str,
    user: dict[str, Any],
) -> dict[str, Any]:
    item = conn.execute("SELECT * FROM work_items WHERE id = ?", (item_id,)).fetchone()
    if not item:
        raise ServiceError(404, "آیتم کاری یافت نشد")
    if not can_approve_item(user, dict(item)):
        raise ServiceError(403, "شما مجوز رد این درخواست را ندارید")

    now_iso = utc_now_iso()
    conn.execute(
        """
        UPDATE work_items
        SET approval_status = 'rejected', approved_by_id = ?, approved_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (user["id"], now_iso, now_iso, item_id),
    )
    if (note or "").strip():
        add_comment(conn, item_id, f"[رد شد] {note.strip()}", user)
    _record_history(conn, item_id, user["id"], "rejected", "approval_status", item["approval_status"], "rejected")
    _notify_watchers_and_stakeholders(
        conn,
        item,
        user["id"],
        f"آیتم {item['key']} رد شد",
        note or item["title"],
        "approval",
    )
    return get_work_item(conn, item_id, user=user)


# ---------------------------------------------------------------------------
# Sub-resources: Checklists, Comments, Watchers, Attachments, Links
# ---------------------------------------------------------------------------

def add_checklist_item(
    conn: sqlite3.Connection,
    item_id: int,
    payload: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "مجوز افزودن چک‌لیست ندارید")
    item = conn.execute("SELECT id FROM work_items WHERE id = ?", (item_id,)).fetchone()
    if not item:
        raise ServiceError(404, "آیتم کاری یافت نشد")
    title = (payload.get("title") or "").strip()
    if not title:
        raise ServiceError(400, "عنوان مورد چک‌لیست الزامی است")
    max_pos = conn.execute(
        "SELECT COALESCE(MAX(position), -1) AS m FROM work_item_checklists WHERE work_item_id = ?",
        (item_id,),
    ).fetchone()["m"]
    cur = conn.execute(
        """
        INSERT INTO work_item_checklists (work_item_id, title, is_done, position, assignee_id, due_date_jalali)
        VALUES (?, ?, 0, ?, ?, ?)
        """,
        (
            item_id,
            title,
            int(max_pos) + 1,
            int(payload["assignee_id"]) if payload.get("assignee_id") else None,
            payload.get("due_date_jalali"),
        ),
    )
    row = conn.execute("SELECT * FROM work_item_checklists WHERE id = ?", (cur.lastrowid,)).fetchone()
    d = dict(row)
    d["is_done"] = bool(d["is_done"])
    return d


def toggle_checklist_item(
    conn: sqlite3.Connection,
    checklist_id: int,
    is_done: bool,
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "مجوز تغییر چک‌لیست ندارید")
    row = conn.execute("SELECT * FROM work_item_checklists WHERE id = ?", (checklist_id,)).fetchone()
    if not row:
        raise ServiceError(404, "مورد چک‌لیست یافت نشد")
    conn.execute(
        "UPDATE work_item_checklists SET is_done = ? WHERE id = ?",
        (1 if is_done else 0, checklist_id),
    )
    updated = conn.execute("SELECT * FROM work_item_checklists WHERE id = ?", (checklist_id,)).fetchone()
    d = dict(updated)
    d["is_done"] = bool(d["is_done"])
    return d


def delete_checklist_item(conn: sqlite3.Connection, checklist_id: int, user: dict[str, Any]) -> None:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "مجوز حذف چک‌لیست ندارید")
    row = conn.execute("SELECT id FROM work_item_checklists WHERE id = ?", (checklist_id,)).fetchone()
    if not row:
        raise ServiceError(404, "مورد چک‌لیست یافت نشد")
    conn.execute("DELETE FROM work_item_checklists WHERE id = ?", (checklist_id,))


_MENTION_RE = re.compile(r"@([a-zA-Z0-9_.-]+)")


def add_comment(
    conn: sqlite3.Connection,
    item_id: int,
    body: str,
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "کاربر مشاهده‌گر مجوز ثبت نظر ندارد")
    item = conn.execute("SELECT * FROM work_items WHERE id = ?", (item_id,)).fetchone()
    if not item:
        raise ServiceError(404, "آیتم کاری یافت نشد")
    clean_body = (body or "").strip()
    if not clean_body:
        raise ServiceError(400, "متن نظر نمی‌تواند خالی باشد")

    mentioned_usernames = list(dict.fromkeys(_MENTION_RE.findall(clean_body)))
    valid_mentions: list[str] = []
    mentioned_user_ids: list[int] = []
    for uname in mentioned_usernames:
        urow = conn.execute(
            "SELECT id, username FROM users WHERE username = ? AND is_active = 1",
            (uname,),
        ).fetchone()
        if urow:
            valid_mentions.append(urow["username"])
            mentioned_user_ids.append(int(urow["id"]))

    now_iso = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO work_item_comments (work_item_id, user_id, body, mentions_json, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (item_id, user["id"], clean_body, json.dumps(valid_mentions), now_iso),
    )
    _record_history(conn, item_id, user["id"], "commented", "comment", None, clean_body[:120])

    for uid in mentioned_user_ids:
        if uid != user["id"]:
            _create_notification(
                conn,
                uid,
                item_id,
                f"اشاره به شما در {item['key']}",
                clean_body[:160],
                "mention",
            )
    _notify_watchers_and_stakeholders(
        conn,
        item,
        user["id"],
        f"نظر جدید در {item['key']}",
        clean_body[:160],
        "comment",
    )

    row = conn.execute(
        """
        SELECT c.*, u.username, u.full_name AS author_name, u.avatar_color AS author_avatar_color
        FROM work_item_comments c
        LEFT JOIN users u ON u.id = c.user_id
        WHERE c.id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    d = dict(row)
    d["mentions"] = valid_mentions
    return d


def toggle_watcher(conn: sqlite3.Connection, item_id: int, user: dict[str, Any]) -> dict[str, Any]:
    item = conn.execute("SELECT id FROM work_items WHERE id = ?", (item_id,)).fetchone()
    if not item:
        raise ServiceError(404, "آیتم کاری یافت نشد")
    existing = conn.execute(
        "SELECT 1 FROM work_item_watchers WHERE work_item_id = ? AND user_id = ?",
        (item_id, user["id"]),
    ).fetchone()
    if existing:
        conn.execute(
            "DELETE FROM work_item_watchers WHERE work_item_id = ? AND user_id = ?",
            (item_id, user["id"]),
        )
        return {"watching": False}
    conn.execute(
        "INSERT INTO work_item_watchers (work_item_id, user_id) VALUES (?, ?)",
        (item_id, user["id"]),
    )
    return {"watching": True}


def save_attachment(
    conn: sqlite3.Connection,
    item_id: int,
    filename: str,
    content_type: str | None,
    data: bytes,
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "مجوز بارگذاری فایل ندارید")
    item = conn.execute("SELECT id FROM work_items WHERE id = ?", (item_id,)).fetchone()
    if not item:
        raise ServiceError(404, "آیتم کاری یافت نشد")
    ensure_dirs()
    safe_orig = Path(filename or "file.bin").name
    stored_name = f"{item_id}_{uuid.uuid4().hex[:12]}_{safe_orig}"
    dest = UPLOAD_DIR / stored_name
    dest.write_bytes(data)

    now_iso = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO work_item_attachments
            (work_item_id, filename, stored_name, content_type, size_bytes, uploaded_by_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (item_id, safe_orig, stored_name, content_type or "application/octet-stream", len(data), user["id"], now_iso),
    )
    _record_history(conn, item_id, user["id"], "attachment_added", "attachment", None, safe_orig)
    row = conn.execute(
        """
        SELECT a.*, u.full_name AS uploaded_by_name
        FROM work_item_attachments a
        LEFT JOIN users u ON u.id = a.uploaded_by_id
        WHERE a.id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    return dict(row)


def get_attachment(conn: sqlite3.Connection, attachment_id: int) -> tuple[dict[str, Any], Path]:
    row = conn.execute("SELECT * FROM work_item_attachments WHERE id = ?", (attachment_id,)).fetchone()
    if not row:
        raise ServiceError(404, "فایل پیوست یافت نشد")
    path = UPLOAD_DIR / row["stored_name"]
    if not path.exists():
        raise ServiceError(404, "فایل روی دیسک یافت نشد")
    return dict(row), path


def add_link(
    conn: sqlite3.Connection,
    source_id: int,
    target_id: int,
    link_type: str,
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "مجوز ایجاد ارتباط بین تسک‌ها ندارید")
    if source_id == target_id:
        raise ServiceError(400, "تسک نمی‌تواند به خودش مرتبط شود")
    if link_type not in VALID_LINK_TYPES:
        raise ServiceError(400, "نوع ارتباط نامعتبر است")
    s_row = conn.execute("SELECT id FROM work_items WHERE id = ?", (source_id,)).fetchone()
    t_row = conn.execute("SELECT id FROM work_items WHERE id = ?", (target_id,)).fetchone()
    if not s_row or not t_row:
        raise ServiceError(404, "تسک مبدا یا مقصد یافت نشد")
    try:
        cur = conn.execute(
            "INSERT INTO work_item_links (source_id, target_id, link_type) VALUES (?, ?, ?)",
            (source_id, target_id, link_type),
        )
    except sqlite3.IntegrityError:
        raise ServiceError(409, "این ارتباط قبلاً ثبت شده است")
    row = conn.execute("SELECT * FROM work_item_links WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def delete_link(conn: sqlite3.Connection, link_id: int, user: dict[str, Any]) -> None:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "مجوز حذف ارتباط ندارید")
    row = conn.execute("SELECT id FROM work_item_links WHERE id = ?", (link_id,)).fetchone()
    if not row:
        raise ServiceError(404, "ارتباط یافت نشد")
    conn.execute("DELETE FROM work_item_links WHERE id = ?", (link_id,))


# ---------------------------------------------------------------------------
# SLA Evaluator & Auto-Escalation
# ---------------------------------------------------------------------------

def evaluate_slas(conn: sqlite3.Connection) -> dict[str, int]:
    """Recompute SLA status (ok/warning/breached) and auto-escalate breached critical/high items."""
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    rows = conn.execute(
        """
        SELECT wi.*, ws.category AS status_category
        FROM work_items wi
        JOIN workflow_statuses ws ON ws.id = wi.status_id
        WHERE ws.category != 'done' AND wi.sla_due_at IS NOT NULL AND wi.sla_status != 'paused'
        """
    ).fetchall()

    checked = 0
    warning_count = 0
    breached_count = 0
    escalated_count = 0

    for row in rows:
        checked += 1
        due_dt = _parse_iso_dt(row["sla_due_at"])
        if not due_dt:
            continue
        remaining_sec = (due_dt - now_dt).total_seconds()
        sla_hours = row["sla_hours"] or 48
        warn_threshold_sec = min(sla_hours * 3600 * 0.25, 4 * 3600)

        if remaining_sec <= 0:
            new_status = "breached"
            breached_count += 1
        elif remaining_sec <= warn_threshold_sec:
            new_status = "warning"
            warning_count += 1
        else:
            new_status = "ok"

        if new_status != row["sla_status"]:
            conn.execute(
                "UPDATE work_items SET sla_status = ?, updated_at = ? WHERE id = ?",
                (new_status, now_iso, row["id"]),
            )
            _record_history(conn, row["id"], None, "sla_updated", "sla_status", row["sla_status"], new_status)

        if new_status == "breached" and row["priority"] in ("critical", "high") and not row["escalated_to_id"]:
            # Find dept_manager in same department, fallback to executive or admin
            esc_user = conn.execute(
                """
                SELECT id FROM users
                WHERE is_active = 1 AND department_id = ? AND role = 'dept_manager'
                ORDER BY id ASC LIMIT 1
                """,
                (row["department_id"],),
            ).fetchone()
            if not esc_user:
                esc_user = conn.execute(
                    """
                    SELECT id FROM users
                    WHERE is_active = 1 AND role IN ('executive', 'admin')
                    ORDER BY CASE role WHEN 'executive' THEN 0 ELSE 1 END, id ASC LIMIT 1
                    """
                ).fetchone()
            if esc_user:
                esc_id = int(esc_user["id"])
                conn.execute(
                    "UPDATE work_items SET escalated_to_id = ?, escalated_at = ?, updated_at = ? WHERE id = ?",
                    (esc_id, now_iso, now_iso, row["id"]),
                )
                _record_history(conn, row["id"], None, "sla_escalated", "escalated_to_id", None, esc_id)
                _create_notification(
                    conn,
                    esc_id,
                    row["id"],
                    f"تشدید SLA برای {row['key']}",
                    f"مهلت SLA تسک «{row['title']}» منقضی شده و به شما ارجاع گردید.",
                    "sla_breach",
                )
                escalated_count += 1

    return {
        "checked": checked,
        "warning": warning_count,
        "breached": breached_count,
        "escalated": escalated_count,
    }


# ---------------------------------------------------------------------------
# Live EXIR Record Quick Create
# ---------------------------------------------------------------------------

def quick_create_from_record(
    conn: sqlite3.Connection,
    entity_type: str,
    entity_id: str,
    overrides: dict[str, Any] | None,
    user: dict[str, Any],
) -> dict[str, Any]:
    rec = get_record(entity_type, entity_id)
    if not rec:
        raise ServiceError(404, "رکورد عملیاتی در سیستم اکسیر یافت نشد")

    ov = dict(overrides or {})
    dept_key = rec.get("department_key") or DEFAULT_DEPT_BY_CATEGORY.get(entity_type, "FIN")
    dept = conn.execute("SELECT id FROM departments WHERE key = ?", (dept_key,)).fetchone()

    severity = rec.get("severity") or "medium"
    if severity not in VALID_PRIORITIES:
        severity = "medium"

    payload: dict[str, Any] = {
        "department_id": ov.get("department_id") or (dept["id"] if dept else None),
        "title": ov.get("title") or rec.get("title") or f"پیگیری {entity_id}",
        "description": ov.get("description") or rec.get("subtitle") or "",
        "priority": ov.get("priority") or severity,
        "item_type": ov.get("item_type") or ("bug" if severity in ("critical", "high") else "task"),
        "due_date_jalali": ov.get("due_date_jalali") or rec.get("jalali_date") or add_days_jalali(today_jalali(), 2),
        "assignee_id": ov.get("assignee_id"),
        "labels": ov.get("labels") or [entity_type, dept_key],
        "entity_type": rec.get("entity_type") or entity_type,
        "entity_id": rec.get("entity_id") or entity_id,
        "entity_title": rec.get("title"),
        "entity_meta": rec.get("meta") or {},
        "entity_url": rec.get("entity_url"),
    }
    return create_work_item(conn, payload, user)


# ---------------------------------------------------------------------------
# Recurring Templates & Jalali Runner
# ---------------------------------------------------------------------------

def _serialize_recurring(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["is_active"] = bool(d["is_active"])
    d["checklist"] = _parse_json(d.get("checklist_json"), [])
    return d


def list_recurring_templates(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT rt.*, d.key AS department_key, d.name_fa AS department_name_fa,
               u.full_name AS assignee_name
        FROM recurring_templates rt
        JOIN departments d ON d.id = rt.department_id
        LEFT JOIN users u ON u.id = rt.assignee_id
        ORDER BY rt.id ASC
        """
    ).fetchall()
    return [_serialize_recurring(r) for r in rows]


def create_recurring_template(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "مجوز ایجاد الگوی تکرارشونده ندارید")
    title = (payload.get("title") or "").strip()
    if not title:
        raise ServiceError(400, "عنوان الگوی تکرارشونده الزامی است")
    dept_id = payload.get("department_id") or user.get("department_id")
    if not dept_id:
        raise ServiceError(400, "دپارتمان الزامی است")
    cadence = payload.get("cadence") or "monthly_jalali"
    if cadence not in VALID_CADENCES:
        raise ServiceError(400, "دوره تکرار نامعتبر است")
    day_of_month = payload.get("day_of_month")
    day_int = int(day_of_month) if day_of_month not in (None, "") else None
    next_run = payload.get("next_run_jalali") or next_jalali_occurrence(cadence, day_int)
    checklist = payload.get("checklist") or payload.get("checklist_json") or []
    checklist_json = checklist if isinstance(checklist, str) else json.dumps(checklist, ensure_ascii=False)
    now_iso = utc_now_iso()

    cur = conn.execute(
        """
        INSERT INTO recurring_templates (
            department_id, title, description, item_type, priority, assignee_id,
            cadence, day_of_month, checklist_json, sla_hours, is_active, next_run_jalali, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(dept_id),
            title,
            (payload.get("description") or "").strip(),
            payload.get("item_type") or "task",
            payload.get("priority") or "medium",
            int(payload["assignee_id"]) if payload.get("assignee_id") else None,
            cadence,
            day_int,
            checklist_json,
            int(payload.get("sla_hours") or 48),
            1 if payload.get("is_active", True) else 0,
            next_run,
            now_iso,
        ),
    )
    row = conn.execute(
        """
        SELECT rt.*, d.key AS department_key, d.name_fa AS department_name_fa,
               u.full_name AS assignee_name
        FROM recurring_templates rt
        JOIN departments d ON d.id = rt.department_id
        LEFT JOIN users u ON u.id = rt.assignee_id
        WHERE rt.id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    return _serialize_recurring(row)


def update_recurring_template(
    conn: sqlite3.Connection,
    template_id: int,
    payload: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_create_or_edit_items(user):
        raise ServiceError(403, "مجوز ویرایش الگوی تکرارشونده ندارید")
    existing = conn.execute("SELECT * FROM recurring_templates WHERE id = ?", (template_id,)).fetchone()
    if not existing:
        raise ServiceError(404, "الگوی تکرارشونده یافت نشد")

    fields: list[str] = []
    vals: list[Any] = []
    for col in ("department_id", "title", "description", "item_type", "priority", "assignee_id", "cadence", "day_of_month", "sla_hours", "next_run_jalali"):
        if col in payload:
            val = payload[col]
            if col in ("department_id", "assignee_id", "day_of_month", "sla_hours"):
                val = int(val) if val not in (None, "") else None
            fields.append(f"{col} = ?")
            vals.append(val)
    if "is_active" in payload:
        fields.append("is_active = ?")
        vals.append(1 if payload["is_active"] else 0)
    if "checklist" in payload:
        fields.append("checklist_json = ?")
        vals.append(json.dumps(payload["checklist"] or [], ensure_ascii=False))

    if fields:
        vals.append(template_id)
        conn.execute(f"UPDATE recurring_templates SET {', '.join(fields)} WHERE id = ?", vals)

    row = conn.execute(
        """
        SELECT rt.*, d.key AS department_key, d.name_fa AS department_name_fa,
               u.full_name AS assignee_name
        FROM recurring_templates rt
        JOIN departments d ON d.id = rt.department_id
        LEFT JOIN users u ON u.id = rt.assignee_id
        WHERE rt.id = ?
        """,
        (template_id,),
    ).fetchone()
    return _serialize_recurring(row)


def run_recurring_template(
    conn: sqlite3.Connection,
    template_id: int,
    user: dict[str, Any],
) -> dict[str, Any]:
    tpl = conn.execute("SELECT * FROM recurring_templates WHERE id = ?", (template_id,)).fetchone()
    if not tpl:
        raise ServiceError(404, "الگوی تکرارشونده یافت نشد")

    today_j = today_jalali()
    item_payload = {
        "department_id": tpl["department_id"],
        "title": f"{tpl['title']} ({today_j})",
        "description": tpl["description"],
        "item_type": tpl["item_type"],
        "priority": tpl["priority"],
        "assignee_id": tpl["assignee_id"],
        "due_date_jalali": add_days_jalali(today_j, 2),
        "sla_hours": tpl["sla_hours"],
        "labels": ["تکرارشونده", tpl["cadence"]],
    }
    created_item = create_work_item(conn, item_payload, user)

    checklist_items = _parse_json(tpl["checklist_json"], [])
    for idx, chk_title in enumerate(checklist_items):
        if str(chk_title).strip():
            conn.execute(
                """
                INSERT INTO work_item_checklists (work_item_id, title, is_done, position)
                VALUES (?, ?, 0, ?)
                """,
                (created_item["id"], str(chk_title).strip(), idx),
            )

    next_j = next_jalali_occurrence(tpl["cadence"], tpl["day_of_month"], from_jdate=today_j)
    conn.execute(
        "UPDATE recurring_templates SET last_run_at = ?, next_run_jalali = ? WHERE id = ?",
        (utc_now_iso(), next_j, template_id),
    )

    return get_work_item(conn, created_item["id"], user=user)


def run_due_recurring_templates(conn: sqlite3.Connection, user: dict[str, Any]) -> list[dict[str, Any]]:
    today_j = today_jalali()
    due_rows = conn.execute(
        "SELECT id FROM recurring_templates WHERE is_active = 1 AND next_run_jalali <= ?",
        (today_j,),
    ).fetchall()
    created: list[dict[str, Any]] = []
    for r in due_rows:
        created.append(run_recurring_template(conn, int(r["id"]), user))
    return created


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------

def list_notifications(conn: sqlite3.Connection, user_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT n.*, wi.key AS work_item_key
        FROM notifications n
        LEFT JOIN work_items wi ON wi.id = n.work_item_id
        WHERE n.user_id = ?
        ORDER BY n.is_read ASC, n.created_at DESC, n.id DESC
        LIMIT 50
        """,
        (user_id,),
    ).fetchall()
    res = []
    for r in rows:
        d = dict(r)
        d["is_read"] = bool(d["is_read"])
        res.append(d)
    return res


def mark_notification_read(conn: sqlite3.Connection, notif_id: int, user_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM notifications WHERE id = ? AND user_id = ?",
        (notif_id, user_id),
    ).fetchone()
    if not row:
        raise ServiceError(404, "اعلان یافت نشد")
    conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notif_id,))
    return {"id": notif_id, "is_read": True}


def mark_all_notifications_read(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    cur = conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ? AND is_read = 0", (user_id,))
    return {"marked": cur.rowcount}


# ---------------------------------------------------------------------------
# Executive Dashboard
# ---------------------------------------------------------------------------

def get_dashboard(conn: sqlite3.Connection, department_id: int | None = None) -> dict[str, Any]:
    evaluate_slas(conn)

    today = today_iso()
    seven_days_ago = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")

    dept_filter_sql = "WHERE wi.department_id = ?" if department_id else ""
    dept_params: tuple[Any, ...] = (int(department_id),) if department_id else ()

    kpi_row = conn.execute(
        f"""
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN ws.category != 'done' THEN 1 ELSE 0 END) AS open_count,
            SUM(CASE WHEN ws.category != 'done' AND wi.due_date_iso IS NOT NULL AND wi.due_date_iso < ? THEN 1 ELSE 0 END) AS overdue,
            SUM(CASE WHEN ws.category != 'done' AND wi.sla_status = 'breached' THEN 1 ELSE 0 END) AS sla_breached,
            SUM(CASE WHEN wi.approval_status = 'pending' THEN 1 ELSE 0 END) AS pending_approvals,
            SUM(CASE WHEN ws.category = 'done' AND wi.completed_at IS NOT NULL AND wi.completed_at >= ? THEN 1 ELSE 0 END) AS completed_7d
        FROM work_items wi
        JOIN workflow_statuses ws ON ws.id = wi.status_id
        {dept_filter_sql}
        """,
        (today, seven_days_ago, *dept_params),
    ).fetchone()

    kpis = {
        "total": int(kpi_row["total"] or 0),
        "open": int(kpi_row["open_count"] or 0),
        "overdue": int(kpi_row["overdue"] or 0),
        "sla_breached": int(kpi_row["sla_breached"] or 0),
        "pending_approvals": int(kpi_row["pending_approvals"] or 0),
        "completed_7d": int(kpi_row["completed_7d"] or 0),
    }

    by_dept_rows = conn.execute(
        """
        SELECT d.id AS department_id, d.key, d.name_fa, d.color,
               COUNT(wi.id) AS total,
               SUM(CASE WHEN ws.category != 'done' THEN 1 ELSE 0 END) AS open,
               SUM(CASE WHEN ws.category != 'done' AND wi.due_date_iso IS NOT NULL AND wi.due_date_iso < ? THEN 1 ELSE 0 END) AS overdue,
               SUM(CASE WHEN ws.category != 'done' AND wi.sla_status = 'breached' THEN 1 ELSE 0 END) AS sla_breached
        FROM departments d
        LEFT JOIN work_items wi ON wi.department_id = d.id
        LEFT JOIN workflow_statuses ws ON ws.id = wi.status_id
        GROUP BY d.id
        ORDER BY d.id ASC
        """,
        (today,),
    ).fetchall()
    by_department = [
        {
            "department_id": r["department_id"],
            "key": r["key"],
            "name_fa": r["name_fa"],
            "color": r["color"],
            "total": int(r["total"] or 0),
            "open": int(r["open"] or 0),
            "overdue": int(r["overdue"] or 0),
            "sla_breached": int(r["sla_breached"] or 0),
        }
        for r in by_dept_rows
    ]

    status_cat_labels = {
        "todo": "در صف انجام",
        "in_progress": "در حال اجرا",
        "approval": "در انتظار تایید",
        "done": "تکمیل‌شده",
    }
    by_status_rows = conn.execute(
        f"""
        SELECT ws.category, COUNT(wi.id) AS count
        FROM work_items wi
        JOIN workflow_statuses ws ON ws.id = wi.status_id
        {dept_filter_sql}
        GROUP BY ws.category
        """,
        dept_params,
    ).fetchall()
    by_status = [
        {
            "category": r["category"],
            "name_fa": status_cat_labels.get(r["category"], r["category"]),
            "count": int(r["count"] or 0),
        }
        for r in by_status_rows
    ]

    workload_rows = conn.execute(
        """
        SELECT u.id AS user_id, u.username, u.full_name, u.avatar_color,
               d.name_fa AS department_name_fa,
               SUM(CASE WHEN wi.id IS NOT NULL AND ws.category != 'done' THEN 1 ELSE 0 END) AS open_count,
               SUM(CASE WHEN wi.id IS NOT NULL AND ws.category != 'done' AND wi.due_date_iso IS NOT NULL AND wi.due_date_iso < ? THEN 1 ELSE 0 END) AS overdue_count,
               SUM(CASE WHEN wi.id IS NOT NULL AND ws.category != 'done' AND wi.sla_status = 'breached' THEN 1 ELSE 0 END) AS breached_count
        FROM users u
        LEFT JOIN departments d ON d.id = u.department_id
        LEFT JOIN work_items wi ON wi.assignee_id = u.id
        LEFT JOIN workflow_statuses ws ON ws.id = wi.status_id
        WHERE u.is_active = 1
        GROUP BY u.id
        ORDER BY open_count DESC, u.id ASC
        """,
        (today,),
    ).fetchall()
    team_workload = [
        {
            "user_id": r["user_id"],
            "username": r["username"],
            "full_name": r["full_name"],
            "avatar_color": r["avatar_color"],
            "department_name_fa": r["department_name_fa"] or "مدیریت کل",
            "open_count": int(r["open_count"] or 0),
            "overdue_count": int(r["overdue_count"] or 0),
            "breached_count": int(r["breached_count"] or 0),
        }
        for r in workload_rows
    ]

    bottleneck_rows = conn.execute(
        """
        SELECT d.key AS department_key, d.name_fa AS department_name_fa,
               ws.id AS status_id, ws.name_fa AS status_name_fa, ws.category, ws.wip_limit,
               COUNT(wi.id) AS count
        FROM workflow_statuses ws
        JOIN workflows w ON w.id = ws.workflow_id
        JOIN departments d ON d.id = w.department_id
        LEFT JOIN work_items wi ON wi.status_id = ws.id
        WHERE ws.category IN ('in_progress', 'approval')
        GROUP BY ws.id
        HAVING count > 0
        ORDER BY count DESC
        LIMIT 8
        """
    ).fetchall()
    bottleneck_stages = [
        {
            "department_key": r["department_key"],
            "department_name_fa": r["department_name_fa"],
            "status_id": r["status_id"],
            "status_name_fa": r["status_name_fa"],
            "category": r["category"],
            "wip_limit": r["wip_limit"],
            "count": int(r["count"] or 0),
            "over_wip": bool(r["wip_limit"] is not None and int(r["count"] or 0) > int(r["wip_limit"])),
        }
        for r in bottleneck_rows
    ]

    pending_approvals_list = list_approvals(conn, status_filter="pending")[:10]

    activity_rows = conn.execute(
        """
        SELECT h.*, wi.key AS item_key, wi.title AS item_title,
               u.full_name AS actor_name, u.username AS actor_username
        FROM work_item_history h
        JOIN work_items wi ON wi.id = h.work_item_id
        LEFT JOIN users u ON u.id = h.actor_id
        ORDER BY h.created_at DESC, h.id DESC
        LIMIT 15
        """
    ).fetchall()
    recent_activity = [dict(r) for r in activity_rows]

    return {
        "kpis": kpis,
        "by_department": by_department,
        "by_status": by_status,
        "team_workload": team_workload,
        "bottleneck_stages": bottleneck_stages,
        "pending_approvals_list": pending_approvals_list,
        "recent_activity": recent_activity,
    }


# ---------------------------------------------------------------------------
# Routing Graphs & Cross-Department Approval Loop
# ---------------------------------------------------------------------------

def _resolve_routing_steps(
    conn: sqlite3.Connection,
    source_dept_id: int | None,
    target_dept_id: int,
) -> list[dict[str, Any]]:
    row = None
    if source_dept_id:
        row = conn.execute(
            """
            SELECT nodes_json FROM routing_graphs
            WHERE source_department_id = ? AND target_department_id = ? AND is_active = 1
            ORDER BY id ASC LIMIT 1
            """,
            (int(source_dept_id), int(target_dept_id)),
        ).fetchone()
    if not row:
        row = conn.execute(
            """
            SELECT nodes_json FROM routing_graphs
            WHERE source_department_id IS NULL AND target_department_id = ? AND is_active = 1
            ORDER BY id ASC LIMIT 1
            """,
            (int(target_dept_id),),
        ).fetchone()

    if row:
        nodes = _parse_json(row["nodes_json"], [])
        return [n for n in nodes if n.get("enabled", True)]

    dept = conn.execute(
        """
        SELECT d.name_fa, d.manager_user_id, u.full_name AS manager_name
        FROM departments d
        LEFT JOIN users u ON u.id = d.manager_user_id
        WHERE d.id = ?
        """,
        (int(target_dept_id),),
    ).fetchone()
    steps: list[dict[str, Any]] = [
        {
            "step_key": "requester",
            "role_type": "requester",
            "label_fa": "کارشناس درخواست‌کننده",
            "user_id": None,
            "user_name": None,
            "enabled": True,
            "optional": False,
            "can_set_priority": False,
            "can_set_deadline": False,
            "can_assign_executor": False,
        }
    ]
    if dept and dept["manager_user_id"]:
        steps.append(
            {
                "step_key": "approve_target",
                "role_type": "approve_target",
                "label_fa": f"تایید مدیر {dept['name_fa']}",
                "user_id": int(dept["manager_user_id"]),
                "user_name": dept["manager_name"],
                "enabled": True,
                "optional": False,
                "can_set_priority": True,
                "can_set_deadline": True,
                "can_assign_executor": True,
            }
        )
    steps.append(
        {
            "step_key": "execute",
            "role_type": "execute",
            "label_fa": f"انجام‌دهنده {dept['name_fa'] if dept else 'دپارتمان'}",
            "user_id": None,
            "user_name": None,
            "enabled": True,
            "optional": False,
            "can_set_priority": False,
            "can_set_deadline": False,
            "can_assign_executor": False,
        }
    )
    return steps


def _serialize_routing_graph(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["is_active"] = bool(d["is_active"])
    d["nodes"] = _parse_json(d.get("nodes_json"), [])
    return d


def list_routing_graphs(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT rg.*,
               sd.key AS source_department_key, sd.name_fa AS source_department_name_fa,
               td.key AS target_department_key, td.name_fa AS target_department_name_fa
        FROM routing_graphs rg
        LEFT JOIN departments sd ON sd.id = rg.source_department_id
        LEFT JOIN departments td ON td.id = rg.target_department_id
        ORDER BY rg.source_department_id IS NOT NULL DESC, rg.id ASC
        """
    ).fetchall()
    return [_serialize_routing_graph(r) for r in rows]


def create_routing_graph(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_edit_workflow(user):
        raise ServiceError(403, "شما مجوز ایجاد گراف مسیر ارجاع را ندارید")
    name_fa = (payload.get("name_fa") or "").strip()
    if not name_fa:
        raise ServiceError(400, "نام گراف مسیر الزامی است")
    target_dept_id = payload.get("target_department_id")
    if not target_dept_id:
        raise ServiceError(400, "دپارتمان مقصد الزامی است")
    source_dept_id = payload.get("source_department_id") or None
    nodes = payload.get("nodes") or []
    now_iso = utc_now_iso()

    cur = conn.execute(
        """
        INSERT INTO routing_graphs (name_fa, source_department_id, target_department_id, nodes_json, is_active, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            name_fa,
            int(source_dept_id) if source_dept_id else None,
            int(target_dept_id),
            json.dumps(nodes, ensure_ascii=False),
            1 if payload.get("is_active", True) else 0,
            now_iso,
        ),
    )
    row = conn.execute(
        """
        SELECT rg.*,
               sd.key AS source_department_key, sd.name_fa AS source_department_name_fa,
               td.key AS target_department_key, td.name_fa AS target_department_name_fa
        FROM routing_graphs rg
        LEFT JOIN departments sd ON sd.id = rg.source_department_id
        LEFT JOIN departments td ON td.id = rg.target_department_id
        WHERE rg.id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    return _serialize_routing_graph(row)


def update_routing_graph(
    conn: sqlite3.Connection,
    graph_id: int,
    payload: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    if not can_edit_workflow(user):
        raise ServiceError(403, "شما مجوز ویرایش گراف مسیر ارجاع را ندارید")
    existing = conn.execute("SELECT * FROM routing_graphs WHERE id = ?", (graph_id,)).fetchone()
    if not existing:
        raise ServiceError(404, "گراف مسیر یافت نشد")

    fields: list[str] = []
    vals: list[Any] = []
    if "name_fa" in payload and payload["name_fa"] is not None:
        fields.append("name_fa = ?")
        vals.append(str(payload["name_fa"]).strip())
    if "source_department_id" in payload:
        fields.append("source_department_id = ?")
        vals.append(int(payload["source_department_id"]) if payload["source_department_id"] else None)
    if "target_department_id" in payload and payload["target_department_id"] is not None:
        fields.append("target_department_id = ?")
        vals.append(int(payload["target_department_id"]))
    if "nodes" in payload and payload["nodes"] is not None:
        fields.append("nodes_json = ?")
        vals.append(json.dumps(payload["nodes"], ensure_ascii=False))
    if "is_active" in payload and payload["is_active"] is not None:
        fields.append("is_active = ?")
        vals.append(1 if payload["is_active"] else 0)

    if fields:
        fields.append("updated_at = ?")
        vals.append(utc_now_iso())
        vals.append(graph_id)
        conn.execute(f"UPDATE routing_graphs SET {', '.join(fields)} WHERE id = ?", vals)

    row = conn.execute(
        """
        SELECT rg.*,
               sd.key AS source_department_key, sd.name_fa AS source_department_name_fa,
               td.key AS target_department_key, td.name_fa AS target_department_name_fa
        FROM routing_graphs rg
        LEFT JOIN departments sd ON sd.id = rg.source_department_id
        LEFT JOIN departments td ON td.id = rg.target_department_id
        WHERE rg.id = ?
        """,
        (graph_id,),
    ).fetchone()
    return _serialize_routing_graph(row)


def delete_routing_graph(conn: sqlite3.Connection, graph_id: int, user: dict[str, Any]) -> None:
    if not can_edit_workflow(user):
        raise ServiceError(403, "شما مجوز حذف گراف مسیر ارجاع را ندارید")
    row = conn.execute("SELECT id FROM routing_graphs WHERE id = ?", (graph_id,)).fetchone()
    if not row:
        raise ServiceError(404, "گراف مسیر یافت نشد")
    conn.execute("DELETE FROM routing_graphs WHERE id = ?", (graph_id,))


def route_advance_item(
    conn: sqlite3.Connection,
    item_id: int,
    payload: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    item = conn.execute("SELECT * FROM work_items WHERE id = ?", (item_id,)).fetchone()
    if not item:
        raise ServiceError(404, "آیتم کاری یافت نشد")

    is_admin_exec = user.get("role") in ("admin", "executive")
    cur_approver = item["current_approver_id"]
    if not is_admin_exec and (cur_approver is None or int(cur_approver) != int(user["id"])):
        raise ServiceError(403, "شما تاییدکننده فعلی این مرحله نیستید")

    action = (payload.get("action") or "").strip().lower()
    if action not in ("approve", "reject"):
        raise ServiceError(400, "عملیات باید approve یا reject باشد")

    comment = (payload.get("comment") or "").strip()
    now_iso = utc_now_iso()

    todo_st = conn.execute(
        "SELECT * FROM workflow_statuses WHERE workflow_id = ? AND category = 'todo' ORDER BY position ASC LIMIT 1",
        (item["workflow_id"],),
    ).fetchone()
    approval_st = conn.execute(
        "SELECT * FROM workflow_statuses WHERE workflow_id = ? AND category = 'approval' ORDER BY position ASC LIMIT 1",
        (item["workflow_id"],),
    ).fetchone()
    prog_st = conn.execute(
        "SELECT * FROM workflow_statuses WHERE workflow_id = ? AND category = 'in_progress' ORDER BY position ASC LIMIT 1",
        (item["workflow_id"],),
    ).fetchone()

    if action == "reject":
        target_st_id = todo_st["id"] if todo_st else item["status_id"]
        conn.execute(
            """
            UPDATE work_items
            SET status_id = ?, approval_status = 'rejected', approved_by_id = ?, approved_at = ?,
                current_approver_id = NULL, current_route_index = 0, updated_at = ?
            WHERE id = ?
            """,
            (target_st_id, user["id"], now_iso, now_iso, item_id),
        )
        if comment:
            add_comment(conn, item_id, f"[رد شد] {comment}", user)
        _record_history(conn, item_id, user["id"], "route_rejected", "approval_status", item["approval_status"], "rejected")
        _notify_watchers_and_stakeholders(
            conn,
            item,
            user["id"],
            f"درخواست {item['key']} برگشت داده شد",
            comment or item["title"],
            "approval",
        )
        return get_work_item(conn, item_id, user=user)

    # Approve path
    route_steps = _parse_json(item["route_steps_json"], [])
    idx = int(item["current_route_index"] or 0)
    current_node = route_steps[idx] if 0 <= idx < len(route_steps) else {}

    new_priority = item["priority"]
    if current_node.get("can_set_priority") and payload.get("priority"):
        p = str(payload["priority"])
        if p not in VALID_PRIORITIES:
            raise ServiceError(400, "اولویت نامعتبر است")
        new_priority = p

    new_due_j = item["due_date_jalali"]
    new_due_i = item["due_date_iso"]
    if current_node.get("can_set_deadline") and payload.get("due_date_jalali"):
        new_due_j = str(payload["due_date_jalali"]).strip()
        try:
            new_due_i = jalali_to_iso(new_due_j)
        except ValueError as exc:
            raise ServiceError(400, f"فرمت تاریخ جلالی نامعتبر است: {exc}")

    new_assignee_id = item["assignee_id"]
    assigned_now = False
    if current_node.get("can_assign_executor") and payload.get("assignee_id"):
        aid = int(payload["assignee_id"])
        au = conn.execute("SELECT id, role, department_id FROM users WHERE id = ? AND is_active = 1", (aid,)).fetchone()
        if not au:
            raise ServiceError(404, "کاربر انجام‌دهنده یافت نشد")
        if au["role"] not in ("admin", "executive") and au["department_id"] != item["department_id"]:
            raise ServiceError(400, "انجام‌دهنده باید عضو دپارتمان مقصد باشد")
        new_assignee_id = aid
        assigned_now = True

    next_idx = idx + 1
    new_status_id = item["status_id"]
    new_approver_id: int | None = None
    new_approval_status = item["approval_status"]
    approved_by_id = item["approved_by_id"]
    approved_at = item["approved_at"]

    if assigned_now:
        new_status_id = prog_st["id"] if prog_st else item["status_id"]
        new_approver_id = None
        new_approval_status = "approved"
        approved_by_id = user["id"]
        approved_at = now_iso
        # Advance index to execute node if present
        exec_idx = next((i for i, n in enumerate(route_steps) if n.get("role_type") == "execute"), next_idx)
        next_idx = min(exec_idx, max(len(route_steps) - 1, 0))
    elif next_idx < len(route_steps):
        next_node = route_steps[next_idx]
        if next_node.get("role_type") == "execute":
            new_status_id = prog_st["id"] if prog_st else item["status_id"]
            new_approver_id = None
            new_approval_status = "approved"
            approved_by_id = user["id"]
            approved_at = now_iso
        else:
            new_status_id = approval_st["id"] if approval_st else item["status_id"]
            uid = next_node.get("user_id")
            new_approver_id = int(uid) if uid else None
            new_approval_status = "pending"
    else:
        new_status_id = prog_st["id"] if prog_st else item["status_id"]
        new_approver_id = None
        new_approval_status = "approved"
        approved_by_id = user["id"]
        approved_at = now_iso
        next_idx = idx

    conn.execute(
        """
        UPDATE work_items
        SET status_id = ?, priority = ?, due_date_jalali = ?, due_date_iso = ?,
            assignee_id = ?, approval_status = ?, approved_by_id = ?, approved_at = ?,
            current_approver_id = ?, current_route_index = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            new_status_id,
            new_priority,
            new_due_j,
            new_due_i,
            new_assignee_id,
            new_approval_status,
            approved_by_id,
            approved_at,
            new_approver_id,
            next_idx,
            now_iso,
            item_id,
        ),
    )

    if comment:
        add_comment(conn, item_id, f"[تایید مرحله] {comment}", user)
    _record_history(
        conn,
        item_id,
        user["id"],
        "route_approved",
        "current_route_index",
        idx,
        next_idx,
    )

    if new_approver_id and new_approver_id != user["id"]:
        _create_notification(
            conn,
            new_approver_id,
            item_id,
            f"آیتم {item['key']} جهت تایید به شما ارجاع شد",
            item["title"],
            "approval",
        )
    if assigned_now and new_assignee_id and new_assignee_id != user["id"]:
        _create_notification(
            conn,
            new_assignee_id,
            item_id,
            f"تسک {item['key']} برای اجرا به شما محول شد",
            item["title"],
            "assignment",
        )

    return get_work_item(conn, item_id, user=user)


# ---------------------------------------------------------------------------
# Team Chat (Text, Voice, Image, File)
# ---------------------------------------------------------------------------

def list_chat_contacts(conn: sqlite3.Connection, current_user_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT u.id, u.username, u.full_name, u.role, u.department_id, u.avatar_color,
               d.key AS department_key, d.name_fa AS department_name_fa,
               (SELECT COUNT(*) FROM chat_messages cm
                WHERE cm.sender_id = u.id AND cm.recipient_id = ? AND cm.is_read = 0) AS unread_count,
               (SELECT cm.body FROM chat_messages cm
                WHERE (cm.sender_id = u.id AND cm.recipient_id = ?) OR (cm.sender_id = ? AND cm.recipient_id = u.id)
                ORDER BY cm.created_at DESC, cm.id DESC LIMIT 1) AS last_message_body,
               (SELECT cm.msg_type FROM chat_messages cm
                WHERE (cm.sender_id = u.id AND cm.recipient_id = ?) OR (cm.sender_id = ? AND cm.recipient_id = u.id)
                ORDER BY cm.created_at DESC, cm.id DESC LIMIT 1) AS last_message_type,
               (SELECT cm.created_at FROM chat_messages cm
                WHERE (cm.sender_id = u.id AND cm.recipient_id = ?) OR (cm.sender_id = ? AND cm.recipient_id = u.id)
                ORDER BY cm.created_at DESC, cm.id DESC LIMIT 1) AS last_message_at
        FROM users u
        LEFT JOIN departments d ON d.id = u.department_id
        WHERE u.is_active = 1 AND u.id != ?
        ORDER BY last_message_at IS NULL ASC, last_message_at DESC, u.id ASC
        """,
        (
            current_user_id,
            current_user_id,
            current_user_id,
            current_user_id,
            current_user_id,
            current_user_id,
            current_user_id,
            current_user_id,
        ),
    ).fetchall()
    return [dict(r) for r in rows]


def list_chat_messages(
    conn: sqlite3.Connection,
    current_user_id: int,
    peer_id: int,
) -> list[dict[str, Any]]:
    conn.execute(
        "UPDATE chat_messages SET is_read = 1 WHERE sender_id = ? AND recipient_id = ? AND is_read = 0",
        (peer_id, current_user_id),
    )
    rows = conn.execute(
        """
        SELECT cm.*,
               su.full_name AS sender_name, su.avatar_color AS sender_avatar_color
        FROM chat_messages cm
        JOIN users su ON su.id = cm.sender_id
        WHERE (cm.sender_id = ? AND cm.recipient_id = ?)
           OR (cm.sender_id = ? AND cm.recipient_id = ?)
        ORDER BY cm.created_at ASC, cm.id ASC
        """,
        (current_user_id, peer_id, peer_id, current_user_id),
    ).fetchall()
    res = []
    for r in rows:
        d = dict(r)
        d["is_read"] = bool(d["is_read"])
        res.append(d)
    return res


def send_chat_message(
    conn: sqlite3.Connection,
    sender_id: int,
    recipient_id: int,
    msg_type: str,
    body: str,
    filename: str | None = None,
    content_type: str | None = None,
    data: bytes | None = None,
) -> dict[str, Any]:
    if msg_type not in ("text", "voice", "image", "file"):
        raise ServiceError(400, "نوع پیام نامعتبر است")
    rec = conn.execute("SELECT id FROM users WHERE id = ? AND is_active = 1", (recipient_id,)).fetchone()
    if not rec:
        raise ServiceError(404, "گیرنده پیام یافت نشد")

    clean_body = (body or "").strip()
    if msg_type == "text" and not clean_body:
        raise ServiceError(400, "متن پیام نمی‌تواند خالی باشد")

    stored_name = None
    safe_orig = None
    size_bytes = 0
    if data is not None and len(data) > 0:
        ensure_dirs()
        safe_orig = Path(filename or f"{msg_type}.bin").name
        stored_name = f"chat_{sender_id}_{uuid.uuid4().hex[:12]}_{safe_orig}"
        dest = CHAT_UPLOAD_DIR / stored_name
        dest.write_bytes(data)
        size_bytes = len(data)

    now_iso = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO chat_messages (
            sender_id, recipient_id, msg_type, body, file_name, stored_name,
            content_type, size_bytes, is_read, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (
            sender_id,
            recipient_id,
            msg_type,
            clean_body,
            safe_orig,
            stored_name,
            content_type or "application/octet-stream",
            size_bytes,
            now_iso,
        ),
    )
    row = conn.execute(
        """
        SELECT cm.*, su.full_name AS sender_name, su.avatar_color AS sender_avatar_color
        FROM chat_messages cm
        JOIN users su ON su.id = cm.sender_id
        WHERE cm.id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    d = dict(row)
    d["is_read"] = bool(d["is_read"])
    return d


def get_chat_file(conn: sqlite3.Connection, msg_id: int, current_user_id: int) -> tuple[dict[str, Any], Path]:
    row = conn.execute("SELECT * FROM chat_messages WHERE id = ?", (msg_id,)).fetchone()
    if not row:
        raise ServiceError(404, "پیام یافت نشد")
    if current_user_id not in (row["sender_id"], row["recipient_id"]):
        raise ServiceError(403, "شما مجوز دسترسی به این فایل را ندارید")
    if not row["stored_name"]:
        raise ServiceError(404, "فایلی برای این پیام ثبت نشده است")
    path = CHAT_UPLOAD_DIR / row["stored_name"]
    if not path.exists():
        raise ServiceError(404, "فایل روی دیسک یافت نشد")
    return dict(row), path


def get_chat_unread_count(conn: sqlite3.Connection, current_user_id: int) -> dict[str, int]:
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM chat_messages WHERE recipient_id = ? AND is_read = 0",
        (current_user_id,),
    ).fetchone()
    return {"unread": int(row["c"] or 0)}
