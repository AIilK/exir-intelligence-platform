from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.config import BACKEND_DIR, settings


_db_url = settings.DATABASE_URL
for _prefix in ("sqlite:///./", "sqlite:///.\\"):
    if _db_url.startswith(_prefix):
        _rel = _db_url[len(_prefix):]
        _db_url = f"sqlite:///{(BACKEND_DIR / _rel).resolve().as_posix()}"
        break

_is_sqlite = _db_url.startswith("sqlite")
engine = create_engine(
    _db_url,
    connect_args={"check_same_thread": False, "timeout": 30} if _is_sqlite else {},
)


if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=15000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)


def get_db():
    db = SessionLocal()

    try:
        yield db

    finally:
        db.close()