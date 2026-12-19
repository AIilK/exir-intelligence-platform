"""Configuration constants and filesystem paths for EXIR Tasks."""

from pathlib import Path

# tasks/backend/config.py -> parent is tasks/backend, parent.parent is tasks/
BACKEND_DIR: Path = Path(__file__).resolve().parent
BASE_DIR: Path = BACKEND_DIR.parent
PROJECT_ROOT: Path = BASE_DIR.parent
DATA_DIR: Path = BASE_DIR / "data"
DB_PATH: Path = DATA_DIR / "tasks.db"
UPLOAD_DIR: Path = DATA_DIR / "uploads"
CHAT_UPLOAD_DIR: Path = DATA_DIR / "chat_uploads"

PORT: int = 8030
COOKIE_NAME: str = "exir_tasks_session"
SESSION_TTL_DAYS: int = 14

FINANCE_API_URL: str = "http://127.0.0.1:8010"
SALES_API_URL: str = "http://127.0.0.1:8000"
EXIR_COOKIE_NAME: str = "exir_session"


def ensure_dirs() -> None:
    """Create DATA_DIR, UPLOAD_DIR, and CHAT_UPLOAD_DIR if they do not exist."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    CHAT_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
