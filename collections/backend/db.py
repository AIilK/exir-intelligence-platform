"""SQLite schema, connection management, and system outcome seeding for Collections."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2

SYSTEM_OUTCOMES: list[dict[str, Any]] = [
    {
        "code": "goods_returned",
        "label": "کالا مرجوع شد",
        "category": "return",
        "default_workflow_status": "pending_finance_review",
        "sort_order": 1,
        "fields": [
            {"key": "invoice_no", "label": "شماره فاکتور", "type": "text", "required": False},
            {
                "key": "return_scope",
                "label": "نوع مرجوعی",
                "type": "select",
                "options": ["کامل", "جزئی"],
                "required": True,
            },
            {"key": "event_date", "label": "تاریخ مرجوعی", "type": "date", "required": False},
            {"key": "reference_no", "label": "شماره مرجع / رسید", "type": "text", "required": False},
        ],
    },
    {
        "code": "goods_returning",
        "label": "کالا در حال مرجوعی میباشد",
        "category": "return",
        "default_workflow_status": "in_progress",
        "sort_order": 2,
        "fields": [
            {"key": "invoice_no", "label": "شماره فاکتور", "type": "text", "required": False},
            {"key": "amount_rial", "label": "مبلغ احتمالی (ریال)", "type": "money", "required": False},
            {"key": "responsible_person", "label": "مسئول پیگیری مرجوعی", "type": "text", "required": False},
            {"key": "followup_date", "label": "موعد پیگیری بعدی", "type": "date", "required": False},
        ],
    },
    {
        "code": "delivered_unpaid",
        "label": "فاکتور تحویل شده اما تسویه نشد",
        "category": "followup",
        "default_workflow_status": "in_progress",
        "sort_order": 3,
        "fields": [
            {"key": "invoice_no", "label": "شماره فاکتور", "type": "text", "required": False},
            {"key": "delivery_date", "label": "تاریخ تحویل", "type": "date", "required": False},
            {"key": "delivery_proof", "label": "مدرک / توضیح تحویل", "type": "text", "required": False},
            {"key": "followup_date", "label": "موعد تماس بعدی", "type": "date", "required": False},
        ],
    },
    {
        "code": "transfer_hybrid_account",
        "label": "حواله تسویه شده به حساب هیبرید من",
        "category": "payment",
        "default_workflow_status": "pending_finance_review",
        "sort_order": 4,
        "fields": [
            {"key": "amount_rial", "label": "مبلغ حواله (ریال)", "type": "money", "required": False},
            {"key": "transfer_date", "label": "تاریخ حواله", "type": "date", "required": False},
            {"key": "recipient_name", "label": "نام گیرنده / حساب هیبرید", "type": "text", "required": False},
            {"key": "reference_no", "label": "شماره مرجع / پیگیری", "type": "text", "required": False},
        ],
    },
    {
        "code": "transfer_visitor_account",
        "label": "حواله به حساب ویزیتور واریز شد",
        "category": "payment",
        "default_workflow_status": "pending_finance_review",
        "sort_order": 5,
        "fields": [
            {"key": "amount_rial", "label": "مبلغ حواله (ریال)", "type": "money", "required": False},
            {"key": "transfer_date", "label": "تاریخ واریز", "type": "date", "required": False},
            {"key": "visitor_name", "label": "نام ویزیتور", "type": "text", "required": False},
            {"key": "reference_no", "label": "شماره مرجع / پیگیری", "type": "text", "required": False},
        ],
    },
    {
        "code": "settled_with_driver",
        "label": "با راننده تسویه شد",
        "category": "payment",
        "default_workflow_status": "pending_finance_review",
        "sort_order": 6,
        "fields": [
            {"key": "amount_rial", "label": "مبلغ تسویه (ریال)", "type": "money", "required": False},
            {"key": "event_date", "label": "تاریخ تحویل وجه", "type": "date", "required": False},
            {"key": "driver_name", "label": "نام راننده / شماره توزیع", "type": "text", "required": False},
            {"key": "reference_no", "label": "شماره رسید", "type": "text", "required": False},
        ],
    },
    {
        "code": "cheque_no_sayadi",
        "label": "چک داده شد اما ثبت صیادی نشد",
        "category": "cheque",
        "default_workflow_status": "in_progress",
        "sort_order": 7,
        "fields": [
            {"key": "cheque_no", "label": "شماره / مرجع چک", "type": "text", "required": False},
            {"key": "amount_rial", "label": "مبلغ چک (ریال)", "type": "money", "required": False},
            {"key": "cheque_due_date", "label": "سررسید چک", "type": "date", "required": False},
            {"key": "followup_date", "label": "موعد پیگیری ثبت صیادی", "type": "date", "required": False},
        ],
    },
    {
        "code": "cheque_branch_unregistered",
        "label": "چک تحویل شعبه شد اما ثبت سیستم نشد",
        "category": "cheque",
        "default_workflow_status": "pending_finance_review",
        "sort_order": 8,
        "fields": [
            {"key": "cheque_no", "label": "شماره / مرجع چک", "type": "text", "required": False},
            {"key": "branch_name", "label": "نام شعبه تحویل‌گیرنده", "type": "text", "required": False},
            {"key": "event_date", "label": "تاریخ تحویل چک", "type": "date", "required": False},
            {"key": "responsible_person", "label": "مسئول پیگیری ثبت سیستم", "type": "text", "required": False},
        ],
    },
    {
        "code": "other",
        "label": "سایر (مورد جدید)",
        "category": "other",
        "default_workflow_status": "in_progress",
        "sort_order": 999,
        "fields": [
            {"key": "custom_title", "label": "عنوان کوتاه مورد جدید", "type": "text", "required": True},
            {"key": "custom_description", "label": "شرح کامل وضعیت", "type": "textarea", "required": True},
        ],
    },
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def init_db(db_path: Path | str) -> None:
    now = utc_now_iso()
    conn = connect(db_path)
    try:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS outcome_definitions (
                    code TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    category TEXT NOT NULL,
                    fields_json TEXT NOT NULL,
                    default_workflow_status TEXT,
                    is_system INTEGER NOT NULL DEFAULT 0,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    sort_order INTEGER NOT NULL DEFAULT 100,
                    created_by TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS collection_cases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_system TEXT NOT NULL,
                    external_ref TEXT NOT NULL,
                    customer_code TEXT,
                    customer_name TEXT NOT NULL,
                    branch_id INTEGER,
                    branch_name TEXT,
                    visitor_name TEXT,
                    workflow_status TEXT NOT NULL DEFAULT 'open',
                    priority TEXT NOT NULL DEFAULT 'normal',
                    assignee_username TEXT,
                    assignee_name TEXT,
                    next_action_at TEXT,
                    next_action_note TEXT,
                    last_debt_rial REAL NOT NULL DEFAULT 0,
                    last_returned_rial REAL NOT NULL DEFAULT 0,
                    last_debt_at TEXT,
                    version INTEGER NOT NULL DEFAULT 1,
                    created_by TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(source_system, external_ref)
                );

                CREATE INDEX IF NOT EXISTS idx_cases_status ON collection_cases(workflow_status);
                CREATE INDEX IF NOT EXISTS idx_cases_assignee ON collection_cases(assignee_username);
                CREATE INDEX IF NOT EXISTS idx_cases_branch ON collection_cases(source_system, branch_id);

                CREATE TABLE IF NOT EXISTS followup_actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id INTEGER NOT NULL REFERENCES collection_cases(id) ON DELETE CASCADE,
                    idempotency_key TEXT UNIQUE,
                    channel TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    created_by_username TEXT NOT NULL,
                    created_by_name TEXT NOT NULL,
                    note TEXT,
                    observed_debt_rial REAL,
                    observed_returned_rial REAL,
                    observed_data_at TEXT,
                    workflow_status_after TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_actions_case ON followup_actions(case_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS action_outcomes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action_id INTEGER NOT NULL REFERENCES followup_actions(id) ON DELETE CASCADE,
                    case_id INTEGER NOT NULL REFERENCES collection_cases(id) ON DELETE CASCADE,
                    outcome_code TEXT NOT NULL,
                    outcome_label_snapshot TEXT NOT NULL,
                    custom_title TEXT,
                    custom_description TEXT,
                    details_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE INDEX IF NOT EXISTS idx_action_outcomes_case ON action_outcomes(case_id);
                CREATE INDEX IF NOT EXISTS idx_action_outcomes_code ON action_outcomes(outcome_code);

                CREATE TABLE IF NOT EXISTS payment_promises (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id INTEGER NOT NULL REFERENCES collection_cases(id) ON DELETE CASCADE,
                    action_id INTEGER REFERENCES followup_actions(id) ON DELETE SET NULL,
                    promise_type TEXT NOT NULL DEFAULT 'cash_transfer',
                    amount_rial REAL NOT NULL DEFAULT 0,
                    due_date TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    fulfilled_amount_rial REAL NOT NULL DEFAULT 0,
                    note TEXT,
                    created_by_username TEXT NOT NULL,
                    created_by_name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_promises_case ON payment_promises(case_id);
                CREATE INDEX IF NOT EXISTS idx_promises_due ON payment_promises(status, due_date);

                CREATE TABLE IF NOT EXISTS worklist_tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id INTEGER NOT NULL REFERENCES collection_cases(id) ON DELETE CASCADE,
                    action_id INTEGER REFERENCES followup_actions(id) ON DELETE SET NULL,
                    title TEXT NOT NULL,
                    due_date TEXT NOT NULL,
                    assignee_username TEXT,
                    assignee_name TEXT,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_by_username TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_tasks_status_due ON worklist_tasks(status, due_date);

                CREATE TABLE IF NOT EXISTS case_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id INTEGER NOT NULL REFERENCES collection_cases(id) ON DELETE CASCADE,
                    event_type TEXT NOT NULL,
                    actor_username TEXT NOT NULL,
                    actor_name TEXT NOT NULL,
                    old_value_json TEXT,
                    new_value_json TEXT,
                    reason TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_audit_case ON case_audit_log(case_id, id DESC);

                CREATE TABLE IF NOT EXISTS financial_snapshots (
                    snapshot_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    fetched_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS collection_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL,
                    password_hash TEXT,
                    role TEXT NOT NULL DEFAULT 'officer',
                    auth_source TEXT NOT NULL DEFAULT 'local',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_by TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_collection_users_role ON collection_users(role, is_active);

                CREATE TABLE IF NOT EXISTS collection_sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES collection_users(id) ON DELETE CASCADE,
                    exir_token TEXT,
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_collection_sessions_user ON collection_sessions(user_id);

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (SCHEMA_VERSION, now),
            )
            _apply_v2_migrations(conn)
            for item in SYSTEM_OUTCOMES:
                conn.execute(
                    """
                    INSERT INTO outcome_definitions(
                        code, label, category, fields_json, default_workflow_status,
                        is_system, is_active, sort_order, created_by, created_at
                    ) VALUES (?, ?, ?, ?, ?, 1, 1, ?, 'system', ?)
                    ON CONFLICT(code) DO UPDATE SET
                        label = excluded.label,
                        category = excluded.category,
                        fields_json = excluded.fields_json,
                        default_workflow_status = excluded.default_workflow_status,
                        is_system = 1,
                        sort_order = excluded.sort_order
                    """,
                    (
                        item["code"],
                        item["label"],
                        item["category"],
                        json.dumps(item["fields"], ensure_ascii=False),
                        item["default_workflow_status"],
                        item["sort_order"],
                        now,
                    ),
                )
    finally:
        conn.close()


def _apply_v2_migrations(conn: sqlite3.Connection) -> None:
    """Idempotently add soft-delete and edit metadata columns for existing DBs."""
    migrations: dict[str, list[tuple[str, str]]] = {
        "collection_cases": [
            ("is_deleted", "INTEGER NOT NULL DEFAULT 0"),
            ("deleted_at", "TEXT"),
            ("deleted_by_username", "TEXT"),
            ("deleted_by_name", "TEXT"),
            ("delete_reason", "TEXT"),
        ],
        "followup_actions": [
            ("is_deleted", "INTEGER NOT NULL DEFAULT 0"),
            ("deleted_at", "TEXT"),
            ("deleted_by_username", "TEXT"),
            ("deleted_by_name", "TEXT"),
            ("delete_reason", "TEXT"),
            ("edited_at", "TEXT"),
            ("edited_by_username", "TEXT"),
            ("edited_by_name", "TEXT"),
        ],
        "payment_promises": [
            ("is_deleted", "INTEGER NOT NULL DEFAULT 0"),
        ],
        "worklist_tasks": [
            ("is_deleted", "INTEGER NOT NULL DEFAULT 0"),
        ],
    }
    for table, cols in migrations.items():
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for col_name, col_def in cols:
            if col_name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")
