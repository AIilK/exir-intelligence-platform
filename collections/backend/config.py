"""Configuration for the standalone Receivables Collections backend."""

from __future__ import annotations

import os
from pathlib import Path

COLLECTIONS_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = Path(__file__).resolve().parent

FINANCE_API_URL = os.environ.get("FINANCE_API_URL", "http://127.0.0.1:8010").rstrip("/")
COLLECTIONS_DB_PATH = Path(
    os.environ.get("COLLECTIONS_DB_PATH", str(COLLECTIONS_ROOT / "data" / "collections.db"))
)
COLLECTIONS_BACKEND_HOST = os.environ.get("COLLECTIONS_BACKEND_HOST", "127.0.0.1")
COLLECTIONS_BACKEND_PORT = int(os.environ.get("COLLECTIONS_BACKEND_PORT", "8020"))
COOKIE_NAME = os.environ.get("COLLECTIONS_COOKIE_NAME", "exir_session")
COLLECTIONS_SESSION_COOKIE = os.environ.get("COLLECTIONS_SESSION_COOKIE", "collections_session")
SESSION_CACHE_TTL = int(os.environ.get("COLLECTIONS_SESSION_CACHE_TTL", "20"))
FINANCE_TIMEOUT_SECONDS = float(os.environ.get("FINANCE_TIMEOUT_SECONDS", "25"))
