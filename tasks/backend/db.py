"""SQLite database connection helper and schema initialization for EXIR Tasks."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from config import DB_PATH, ensure_dirs


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format (seconds precision)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_connection(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with foreign_keys=ON, WAL mode, and sqlite3.Row factory."""
    target = Path(db_path) if db_path is not None else DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def db_session(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager yielding an auto-committing/rolling-back SQLite connection."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS departments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    name_fa TEXT NOT NULL,
    description TEXT DEFAULT '',
    color TEXT DEFAULT '#2563EB',
    icon TEXT DEFAULT 'building',
    sla_default_hours INTEGER NOT NULL DEFAULT 48,
    manager_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    email TEXT DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member'
        CHECK (role IN ('admin', 'executive', 'dept_manager', 'member', 'viewer')),
    department_id INTEGER REFERENCES departments(id) ON DELETE SET NULL,
    avatar_color TEXT DEFAULT '#2563EB',
    password_hash TEXT NOT NULL,
    auth_source TEXT NOT NULL DEFAULT 'local',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
    name_fa TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS workflow_statuses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    name_fa TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'todo'
        CHECK (category IN ('todo', 'in_progress', 'approval', 'done')),
    color TEXT DEFAULT '#64748B',
    wip_limit INTEGER DEFAULT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    is_initial INTEGER NOT NULL DEFAULT 0,
    is_final INTEGER NOT NULL DEFAULT 0,
    UNIQUE (workflow_id, key)
);

CREATE TABLE IF NOT EXISTS workflow_transitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
    from_status_id INTEGER NOT NULL REFERENCES workflow_statuses(id) ON DELETE CASCADE,
    to_status_id INTEGER NOT NULL REFERENCES workflow_statuses(id) ON DELETE CASCADE,
    name_fa TEXT NOT NULL,
    required_role TEXT DEFAULT NULL,
    requires_approval INTEGER NOT NULL DEFAULT 0,
    requires_comment INTEGER NOT NULL DEFAULT 0,
    UNIQUE (workflow_id, from_status_id, to_status_id)
);

CREATE TABLE IF NOT EXISTS work_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
    source_department_id INTEGER REFERENCES departments(id) ON DELETE SET NULL,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id) ON DELETE RESTRICT,
    status_id INTEGER NOT NULL REFERENCES workflow_statuses(id) ON DELETE RESTRICT,
    item_type TEXT NOT NULL DEFAULT 'task'
        CHECK (item_type IN ('epic', 'task', 'bug', 'request', 'approval', 'subtask')),
    parent_id INTEGER REFERENCES work_items(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'medium'
        CHECK (priority IN ('critical', 'high', 'medium', 'low')),
    assignee_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reporter_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    current_approver_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    route_steps_json TEXT NOT NULL DEFAULT '[]',
    current_route_index INTEGER NOT NULL DEFAULT 0,
    due_date_jalali TEXT DEFAULT NULL,
    due_date_iso TEXT DEFAULT NULL,
    start_date_jalali TEXT DEFAULT NULL,
    start_date_iso TEXT DEFAULT NULL,
    sla_hours INTEGER DEFAULT NULL,
    sla_due_at TEXT DEFAULT NULL,
    sla_status TEXT NOT NULL DEFAULT 'ok'
        CHECK (sla_status IN ('ok', 'warning', 'breached', 'paused')),
    escalated_to_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    escalated_at TEXT DEFAULT NULL,
    approval_status TEXT NOT NULL DEFAULT 'none'
        CHECK (approval_status IN ('none', 'pending', 'approved', 'rejected')),
    approved_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    approved_at TEXT DEFAULT NULL,
    labels_json TEXT NOT NULL DEFAULT '[]',
    entity_type TEXT DEFAULT NULL,
    entity_id TEXT DEFAULT NULL,
    entity_title TEXT DEFAULT NULL,
    entity_meta_json TEXT NOT NULL DEFAULT '{}',
    entity_url TEXT DEFAULT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    completed_at TEXT DEFAULT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_item_watchers (
    work_item_id INTEGER NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (work_item_id, user_id)
);

CREATE TABLE IF NOT EXISTS work_item_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_item_id INTEGER NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    body TEXT NOT NULL,
    mentions_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_item_checklists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_item_id INTEGER NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    is_done INTEGER NOT NULL DEFAULT 0,
    position INTEGER NOT NULL DEFAULT 0,
    assignee_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    due_date_jalali TEXT DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS work_item_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_item_id INTEGER NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    content_type TEXT DEFAULT 'application/octet-stream',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    uploaded_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_item_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_item_id INTEGER NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    field_name TEXT DEFAULT NULL,
    old_value TEXT DEFAULT NULL,
    new_value TEXT DEFAULT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_item_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    target_id INTEGER NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    link_type TEXT NOT NULL DEFAULT 'relates_to'
        CHECK (link_type IN ('blocks', 'relates_to', 'duplicates')),
    UNIQUE (source_id, target_id, link_type)
);

CREATE TABLE IF NOT EXISTS recurring_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    item_type TEXT NOT NULL DEFAULT 'task',
    priority TEXT NOT NULL DEFAULT 'medium',
    assignee_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    cadence TEXT NOT NULL DEFAULT 'monthly_jalali'
        CHECK (cadence IN ('daily', 'weekly', 'monthly_jalali')),
    day_of_month INTEGER DEFAULT NULL,
    checklist_json TEXT NOT NULL DEFAULT '[]',
    sla_hours INTEGER NOT NULL DEFAULT 48,
    is_active INTEGER NOT NULL DEFAULT 1,
    last_run_at TEXT DEFAULT NULL,
    next_run_jalali TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    work_item_id INTEGER REFERENCES work_items(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    body TEXT DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'info',
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS routing_graphs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name_fa TEXT NOT NULL,
    source_department_id INTEGER REFERENCES departments(id) ON DELETE CASCADE,
    target_department_id INTEGER REFERENCES departments(id) ON DELETE CASCADE,
    nodes_json TEXT NOT NULL DEFAULT '[]',
    is_active INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    msg_type TEXT NOT NULL DEFAULT 'text',
    body TEXT NOT NULL DEFAULT '',
    file_name TEXT,
    stored_name TEXT,
    content_type TEXT,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_work_items_dept ON work_items(department_id);
CREATE INDEX IF NOT EXISTS idx_work_items_src_dept ON work_items(source_department_id);
CREATE INDEX IF NOT EXISTS idx_work_items_approver ON work_items(current_approver_id);
CREATE INDEX IF NOT EXISTS idx_work_items_status ON work_items(status_id);
CREATE INDEX IF NOT EXISTS idx_work_items_assignee ON work_items(assignee_id);
CREATE INDEX IF NOT EXISTS idx_work_items_parent ON work_items(parent_id);
CREATE INDEX IF NOT EXISTS idx_work_items_sla ON work_items(sla_status);
CREATE INDEX IF NOT EXISTS idx_work_items_approval ON work_items(approval_status);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, is_read);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_routing_graphs_pair ON routing_graphs(source_department_id, target_department_id);
CREATE INDEX IF NOT EXISTS idx_chat_messages_pair ON chat_messages(sender_id, recipient_id, created_at);
"""


def init_db(db_path: Path | str | None = None) -> Path:
    """Initialize SQLite schema and ensure required data directories exist."""
    ensure_dirs()
    target = Path(db_path) if db_path is not None else DB_PATH
    with db_session(target) as conn:
        conn.executescript(SCHEMA_SQL)
    return target
