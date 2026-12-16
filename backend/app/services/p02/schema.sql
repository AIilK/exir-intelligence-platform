BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cases (
    case_key TEXT PRIMARY KEY, scope TEXT NOT NULL, kind TEXT NOT NULL,
    partition_key TEXT NOT NULL, source_json TEXT NOT NULL, observed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS case_scope_list ON cases(scope, kind, case_key);
CREATE TABLE IF NOT EXISTS feeds (
    partition_key TEXT PRIMARY KEY, scope TEXT NOT NULL, kind TEXT NOT NULL,
    attempt_at TEXT, success_at TEXT, status TEXT NOT NULL DEFAULT 'waiting',
    checkpoint INTEGER NOT NULL DEFAULT 0, owner TEXT, lease_until TEXT, retry_at TEXT
);
CREATE INDEX IF NOT EXISTS feeds_scope ON feeds(scope, kind);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, case_key TEXT NOT NULL REFERENCES cases(case_key),
    scope TEXT NOT NULL, purpose TEXT NOT NULL, next_action TEXT NOT NULL,
    priority TEXT NOT NULL, due_at TEXT, snoozed_until TEXT, assignee INTEGER,
    owner_role TEXT NOT NULL, created_by INTEGER NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('open','snoozed','awaiting_evidence','closed_local','resolved_erp')),
    previous_state TEXT, version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS task_active_occurrence ON tasks(case_key,purpose)
    WHERE state IN ('open','snoozed','awaiting_evidence');
CREATE INDEX IF NOT EXISTS task_scope_list ON tasks(scope,id);
CREATE INDEX IF NOT EXISTS task_due ON tasks(assignee,scope,due_at);
CREATE TABLE IF NOT EXISTS task_creations (
    actor INTEGER NOT NULL, command_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
    task_id TEXT NOT NULL REFERENCES tasks(id), PRIMARY KEY(actor,command_id)
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id),
    author INTEGER NOT NULL, at TEXT NOT NULL, category TEXT NOT NULL, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS drafts (
    task_id TEXT NOT NULL REFERENCES tasks(id), revision INTEGER NOT NULL,
    body TEXT NOT NULL, created_by INTEGER NOT NULL, created_at TEXT NOT NULL,
    reviewed_by INTEGER, reviewed_at TEXT, reported_sent_at TEXT,
    PRIMARY KEY(task_id,revision)
);
CREATE TABLE IF NOT EXISTS policies (
    scope TEXT NOT NULL, policy_key TEXT NOT NULL, version INTEGER NOT NULL,
    body TEXT NOT NULL, authored_by INTEGER NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY(scope,policy_key,version)
);
CREATE TABLE IF NOT EXISTS notices (
    id INTEGER PRIMARY KEY, recipient INTEGER NOT NULL, scope TEXT NOT NULL,
    case_key TEXT NOT NULL REFERENCES cases(case_key), task_id TEXT REFERENCES tasks(id),
    occurrence TEXT NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL, seen_at TEXT,
    UNIQUE(recipient,occurrence)
);
CREATE INDEX IF NOT EXISTS notice_recipient ON notices(recipient,id);
CREATE TABLE IF NOT EXISTS approval_episodes (
    case_key TEXT NOT NULL REFERENCES cases(case_key), sequence INTEGER NOT NULL,
    role TEXT NOT NULL, opened_at TEXT NOT NULL, ended_at TEXT, outcome TEXT,
    PRIMARY KEY(case_key,sequence)
);
CREATE UNIQUE INDEX IF NOT EXISTS approval_episode_active ON approval_episodes(case_key) WHERE ended_at IS NULL;
CREATE TABLE IF NOT EXISTS source_events (
    event_key TEXT PRIMARY KEY, case_key TEXT NOT NULL REFERENCES cases(case_key),
    event_type TEXT NOT NULL, role TEXT, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY, scope TEXT NOT NULL, target TEXT NOT NULL,
    actor INTEGER, event TEXT NOT NULL, at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_scope ON audit(scope,target,id);
PRAGMA user_version=1;
COMMIT;

