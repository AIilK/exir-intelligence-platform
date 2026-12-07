"""Transactional store for EXIR-owned P02 state."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

SCHEMA = Path(__file__).with_name("schema.sql")
CASE_LINKS_MIGRATION = Path(__file__).with_name("002_case_links.sql")
VERSION = 2


def utc_now():
    return datetime.now(timezone.utc)


def timestamp(value=None):
    value = value if value is not None else utc_now()
    if value.utcoffset() is None:
        raise ValueError("timestamp requires an offset")
    return value.astimezone(timezone.utc).isoformat()


def at_offset(seconds):
    return timestamp(utc_now() + timedelta(seconds=seconds))


class Store:
    def __init__(self, path, mode):
        self.path = Path(path)
        self.mode = mode

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=3)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=3000")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            if db.in_transaction:
                db.rollback()
            raise
        finally:
            db.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                tables = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
                if tables:
                    raise RuntimeError("refusing to initialize P02 in an existing database")
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript(SCHEMA.read_text(encoding="utf-8"))
            elif version not in {1, VERSION}:
                raise RuntimeError("unsupported P02 schema")
            elif not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata'").fetchone():
                raise RuntimeError("database is not a P02 store")
        with self.connect(write=True) as db:
            db.execute("INSERT OR IGNORE INTO metadata VALUES('mode',?)", (self.mode,))
            self.check(db)
        with self.connect() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] == 1:
                db.executescript(CASE_LINKS_MIGRATION.read_text(encoding="utf-8"))

    def check(self, db):
        mode = db.execute("SELECT value FROM metadata WHERE key='mode'").fetchone()
        if not mode or mode[0] != self.mode:
            raise RuntimeError("P02 state belongs to another mode")

    @contextmanager
    def transaction(self, write=False):
        with self.connect(write) as db:
            self.check(db)
            yield db

    @staticmethod
    def observe(db, case, partition):
        db.execute(
            """INSERT INTO cases VALUES(?,?,?,?,?,?)
            ON CONFLICT(case_key) DO UPDATE SET partition_key=excluded.partition_key,
                source_json=excluded.source_json, observed_at=excluded.observed_at
            WHERE cases.scope=excluded.scope AND cases.observed_at<=excluded.observed_at""",
            (case.key, case.scope, case.kind, partition, case.model_dump_json(), timestamp(case.observed_at)),
        )

    @staticmethod
    def audit(db, scope, target, actor, event):
        db.execute(
            "INSERT INTO audit(scope,target,actor,event,at) VALUES (?,?,?,?,?)",
            (scope, target, actor, event, timestamp()),
        )

    @staticmethod
    def notice(db, recipient, scope, case, occurrence, kind, task=None):
        db.execute(
            """INSERT INTO notices(recipient,scope,case_key,task_id,occurrence,kind,created_at)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(recipient,occurrence) DO NOTHING""",
            (recipient, scope, case, task, occurrence, kind, timestamp()),
        )

