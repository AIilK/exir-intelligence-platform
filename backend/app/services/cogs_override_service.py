"""سرویس بازنویسی دستی قیمت‌ها و تاریخچه کامل تغییرات بهای تمام شده کالا (COGS).

این سرویس هیچ تغییری در دیتابیس راهکاران/کارآمد ایجاد نمی‌کند و تمام قیمت‌های دستی
و تاریخچه تغییرات آن‌ها را در دیتابیس محلی اپلیکیشن (DATABASE_URL) ذخیره می‌کند.
"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import Boolean, Column, Date, DateTime, Float, Integer, String, Text, UniqueConstraint, create_engine, event, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import BACKEND_DIR
from app.database.base import Base
from app.database.session import SessionLocal, engine
from app.utils.jalali import format_jalali_date

VALID_SCOPES = ("material", "sku", "semi_finished")
VALID_PROFILES = ("cogs", "cogs2")
DEFAULT_PROFILE = "cogs"
USD_RATE_KEY = "usd_rate_rial"
COGS2_DB_PATH = BACKEND_DIR / "data" / "cogs_v2.db"
COGS2_BACKUP_DIR = BACKEND_DIR / "data" / "backups" / "cogs_v2"
MAX_AUTO_BACKUPS = 30
_tables_lock = threading.Lock()
_backup_lock = threading.Lock()
_last_auto_backup_ts: dict[str, float] = {}
_initialized_binds: set[int] = set()
_cogs2_engine: Any = None
_cogs2_session_local: Any = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def _jalali_dt(value: datetime | None) -> str:
    if value is None:
        return ""
    dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    local_dt = dt.astimezone()
    d_str = format_jalali_date(local_dt.date()) or ""
    return f"{d_str} {local_dt.strftime('%H:%M')}" if d_str else local_dt.strftime("%Y-%m-%d %H:%M")


class CogsManualOverride(Base):
    """آخرین قیمت دستی فعال برای هر ماده اولیه/قلم خریدنی یا هر SKU."""

    __tablename__ = "cogs_manual_overrides"
    __table_args__ = (UniqueConstraint("scope", "part_code", name="uq_cogs_override_scope_part"),)

    id = Column(Integer, primary_key=True)
    scope = Column(String(20), nullable=False)  # "material" | "sku" | "semi_finished"
    part_code = Column(String(80), nullable=False, index=True)
    part_name = Column(String(255), nullable=True)
    override_price = Column(Float, nullable=False)
    usd_price = Column(Float, nullable=True)
    usd_rate_rial = Column(Float, nullable=True)
    effective_date = Column(Date, nullable=False)
    note = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    updated_by_user_id = Column(Integer, nullable=True)
    updated_by_username = Column(String(60), nullable=True)
    updated_by_full_name = Column(String(120), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now, onupdate=_now)


class CogsPriceHistory(Base):
    """تاریخچه کامل همه قیمت‌های ثبت‌شده، تسهیم نیمه‌ساخته و بازگشت به قیمت راهکاران."""

    __tablename__ = "cogs_price_history"

    id = Column(Integer, primary_key=True)
    scope = Column(String(20), nullable=False)
    part_code = Column(String(80), nullable=False, index=True)
    part_name = Column(String(255), nullable=True)
    action = Column(String(32), nullable=False)  # "set" | "allocate_semi_finished" | "reset"
    old_price = Column(Float, nullable=True)
    new_price = Column(Float, nullable=True)
    system_price = Column(Float, nullable=True)
    usd_price = Column(Float, nullable=True)
    usd_rate_rial = Column(Float, nullable=True)
    batch_id = Column(String(36), nullable=True, index=True)
    source_sku = Column(String(80), nullable=True, index=True)
    target_total_rial = Column(Float, nullable=True)
    note = Column(Text, nullable=True)
    user_id = Column(Integer, nullable=True)
    username = Column(String(60), nullable=True)
    full_name = Column(String(120), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now, index=True)


class CogsSetting(Base):
    """تنظیمات کلیدی بهای تمام شده کالا (از جمله نرخ دلار مرجع)."""

    __tablename__ = "cogs_settings"

    key = Column(String(60), primary_key=True)
    value_float = Column(Float, nullable=False)
    note = Column(Text, nullable=True)
    updated_by_user_id = Column(Integer, nullable=True)
    updated_by_username = Column(String(60), nullable=True)
    updated_by_full_name = Column(String(120), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now, onupdate=_now)


def _ensure_optional_columns(target: Any) -> None:
    """افزودن ستون‌های usd_price و usd_rate_rial به جدول‌های قدیمی‌تر در صورت نبود."""
    insp = inspect(target)
    for table_name in ("cogs_manual_overrides", "cogs_price_history"):
        if not insp.has_table(table_name):
            continue
        existing = {col["name"] for col in insp.get_columns(table_name)}
        missing = [c for c in ("usd_price", "usd_rate_rial") if c not in existing]
        if missing:
            with target.begin() as conn:
                for col in missing:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col} FLOAT"))


def init_tables(bind: Any = None) -> None:
    target = bind or engine
    key = id(target)
    with _tables_lock:
        Base.metadata.create_all(
            bind=target,
            tables=[CogsManualOverride.__table__, CogsPriceHistory.__table__, CogsSetting.__table__],
        )
        _ensure_optional_columns(target)
        _initialized_binds.add(key)


def _ensure_tables(db: Session | None = None) -> None:
    target = db.get_bind() if db is not None else engine
    key = id(target)
    if key in _initialized_binds:
        return
    init_tables(target)


def _normalize_profile(profile: str | None) -> str:
    p = (profile or DEFAULT_PROFILE).strip() or DEFAULT_PROFILE
    if p not in VALID_PROFILES:
        raise ValueError(f"پروفایل بهای تمام شده نامعتبر است: {profile}")
    return p


def _attach_sqlite_pragmas(eng: Any) -> None:
    @event.listens_for(eng, "connect")
    def _set_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=15000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def backup_cogs2_db(reason: str = "auto", *, min_interval_seconds: int = 0) -> str | None:
    """ایجاد بکاپ آنلاین و امن از دیتابیس COGS v2 با استفاده از SQLite backup API."""
    if not COGS2_DB_PATH.exists():
        return None
    db_key = str(COGS2_DB_PATH)
    now_ts = time.time()
    with _backup_lock:
        if min_interval_seconds > 0 and now_ts - _last_auto_backup_ts.get(db_key, 0.0) < min_interval_seconds:
            return None
        try:
            COGS2_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_reason = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in (reason or "auto"))[:32]
            backup_path = COGS2_BACKUP_DIR / f"cogs_v2_{stamp}_{safe_reason}.db"
            suffix = 1
            while backup_path.exists():
                backup_path = COGS2_BACKUP_DIR / f"cogs_v2_{stamp}_{safe_reason}_{suffix}.db"
                suffix += 1
            src = sqlite3.connect(str(COGS2_DB_PATH), timeout=15)
            dst = sqlite3.connect(str(backup_path), timeout=15)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            _last_auto_backup_ts[db_key] = now_ts
            backups = sorted(COGS2_BACKUP_DIR.glob("cogs_v2_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in backups[MAX_AUTO_BACKUPS:]:
                try:
                    old.unlink()
                except OSError:
                    pass
            return str(backup_path)
        except Exception:  # noqa: BLE001
            return None


def _get_cogs2_session_factory() -> Any:
    global _cogs2_engine, _cogs2_session_local
    with _tables_lock:
        if _cogs2_session_local is None:
            COGS2_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            _cogs2_engine = create_engine(
                f"sqlite:///{COGS2_DB_PATH}",
                connect_args={"check_same_thread": False, "timeout": 30},
            )
            _attach_sqlite_pragmas(_cogs2_engine)
            _cogs2_session_local = sessionmaker(autocommit=False, autoflush=False, bind=_cogs2_engine)
    if id(_cogs2_engine) not in _initialized_binds:
        init_tables(_cogs2_engine)
    return _cogs2_session_local


def _open_session(profile: str | None = DEFAULT_PROFILE, db: Session | None = None) -> tuple[Session, bool]:
    """باز کردن نشست دیتابیس متناسب با تب اصلی (cogs) یا نسخه دوم (cogs2)."""
    if db is not None:
        _ensure_tables(db)
        return db, False
    prof = _normalize_profile(profile)
    if prof == "cogs2":
        factory = _get_cogs2_session_factory()
        return factory(), True
    _ensure_tables(None)
    return SessionLocal(), True


def _user_fields(user: dict[str, Any] | None) -> tuple[int | None, str | None, str | None]:
    if not user:
        return None, None, None
    uid = user.get("id")
    return (
        int(uid) if uid is not None else None,
        str(user.get("username") or "").strip() or None,
        str(user.get("full_name") or "").strip() or None,
    )


def _override_dict(row: CogsManualOverride) -> dict[str, Any]:
    return {
        "id": row.id,
        "scope": row.scope,
        "part_code": row.part_code,
        "part_name": row.part_name or "",
        "override_price": float(row.override_price),
        "usd_price": float(row.usd_price) if row.usd_price is not None else None,
        "usd_rate_rial": float(row.usd_rate_rial) if row.usd_rate_rial is not None else None,
        "effective_date": row.effective_date.isoformat() if row.effective_date else None,
        "effective_date_jalali": format_jalali_date(row.effective_date) or "",
        "note": row.note or "",
        "is_active": bool(row.is_active),
        "updated_by_user_id": row.updated_by_user_id,
        "updated_by_username": row.updated_by_username or "",
        "updated_by_full_name": row.updated_by_full_name or "",
        "updated_by": row.updated_by_full_name or row.updated_by_username or "",
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "updated_at_jalali": _jalali_dt(row.updated_at),
    }


def _history_dict(row: CogsPriceHistory) -> dict[str, Any]:
    return {
        "id": row.id,
        "scope": row.scope,
        "part_code": row.part_code,
        "part_name": row.part_name or "",
        "action": row.action,
        "old_price": float(row.old_price) if row.old_price is not None else None,
        "new_price": float(row.new_price) if row.new_price is not None else None,
        "system_price": float(row.system_price) if row.system_price is not None else None,
        "usd_price": float(row.usd_price) if row.usd_price is not None else None,
        "usd_rate_rial": float(row.usd_rate_rial) if row.usd_rate_rial is not None else None,
        "batch_id": row.batch_id or "",
        "source_sku": row.source_sku or "",
        "target_total_rial": float(row.target_total_rial) if row.target_total_rial is not None else None,
        "note": row.note or "",
        "user_id": row.user_id,
        "username": row.username or "",
        "full_name": row.full_name or "",
        "user_display": row.full_name or row.username or "سیستم",
        "created_at": _iso(row.created_at),
        "created_at_jalali": _jalali_dt(row.created_at),
    }


def _upsert_override_and_history(
    session: Session,
    *,
    scope: str,
    part_code: str,
    price_rial: float,
    part_name: str = "",
    system_price: float | None = None,
    old_price: float | None = None,
    note: str = "",
    effective_date: date | None = None,
    user: dict[str, Any] | None = None,
    action: str = "set",
    batch_id: str | None = None,
    source_sku: str | None = None,
    target_total_rial: float | None = None,
    usd_price: float | None = None,
    usd_rate_rial: float | None = None,
) -> CogsManualOverride:
    now = _now()
    eff_date = effective_date or date.today()
    uid, uname, fname = _user_fields(user)
    clean_note = (note or "").strip() or None
    clean_name = (part_name or "").strip() or None
    clean_usd = float(usd_price) if usd_price is not None else None
    clean_rate = float(usd_rate_rial) if usd_rate_rial is not None else None

    existing = session.execute(
        select(CogsManualOverride).where(
            CogsManualOverride.scope == scope,
            CogsManualOverride.part_code == part_code,
        )
    ).scalar_one_or_none()

    if existing and existing.is_active:
        prev_price: float | None = float(existing.override_price)
    elif old_price is not None:
        prev_price = float(old_price)
    else:
        prev_price = float(system_price) if system_price is not None else None

    if existing is None:
        existing = CogsManualOverride(
            scope=scope,
            part_code=part_code,
            part_name=clean_name,
            override_price=float(price_rial),
            usd_price=clean_usd,
            usd_rate_rial=clean_rate,
            effective_date=eff_date,
            note=clean_note,
            is_active=True,
            updated_by_user_id=uid,
            updated_by_username=uname,
            updated_by_full_name=fname,
            created_at=now,
            updated_at=now,
        )
        session.add(existing)
    else:
        if clean_name:
            existing.part_name = clean_name
        existing.override_price = float(price_rial)
        existing.usd_price = clean_usd
        existing.usd_rate_rial = clean_rate
        existing.effective_date = eff_date
        existing.note = clean_note
        existing.is_active = True
        existing.updated_by_user_id = uid
        existing.updated_by_username = uname
        existing.updated_by_full_name = fname
        existing.updated_at = now

    session.add(
        CogsPriceHistory(
            scope=scope,
            part_code=part_code,
            part_name=clean_name or (existing.part_name if existing else None),
            action=action,
            old_price=prev_price,
            new_price=float(price_rial),
            system_price=float(system_price) if system_price is not None else None,
            usd_price=clean_usd,
            usd_rate_rial=clean_rate,
            batch_id=batch_id,
            source_sku=(source_sku or "").strip() or None,
            target_total_rial=float(target_total_rial) if target_total_rial is not None else None,
            note=clean_note,
            user_id=uid,
            username=uname,
            full_name=fname,
            created_at=now,
        )
    )
    return existing


def list_active_overrides(
    db: Session | None = None,
    *,
    profile: str = DEFAULT_PROFILE,
) -> dict[str, dict[str, dict[str, Any]]]:
    """برگرداندن تمام قیمت‌های دستی فعال به تفکیک مواد اولیه، SKU و نیمه‌ساخته."""
    session, own = _open_session(profile, db)
    try:
        rows = (
            session.execute(select(CogsManualOverride).where(CogsManualOverride.is_active.is_(True)))
            .scalars()
            .all()
        )
        materials: dict[str, dict[str, Any]] = {}
        skus: dict[str, dict[str, Any]] = {}
        semi_finished: dict[str, dict[str, Any]] = {}
        for row in rows:
            data = _override_dict(row)
            if row.scope == "material":
                materials[row.part_code] = data
            elif row.scope == "sku":
                skus[row.part_code] = data
            elif row.scope == "semi_finished":
                semi_finished[row.part_code] = data
        return {"materials": materials, "skus": skus, "semi_finished": semi_finished}
    finally:
        if own:
            session.close()


def _usd_rate_dict(row: CogsSetting | None) -> dict[str, Any]:
    if row is None or row.value_float is None or row.value_float <= 0:
        return {
            "usd_rate_rial": None,
            "usd_rate_toman": None,
            "updated_by": "",
            "updated_at": None,
            "updated_at_jalali": "",
        }
    rate = float(row.value_float)
    return {
        "usd_rate_rial": rate,
        "usd_rate_toman": round(rate / 10.0, 2),
        "updated_by": row.updated_by_full_name or row.updated_by_username or "",
        "updated_at": _iso(row.updated_at),
        "updated_at_jalali": _jalali_dt(row.updated_at),
    }


def fetch_live_usd_rate(force: bool = False) -> dict[str, Any]:
    """دریافت نرخ روزانه و لایو دلار آزاد از TGJU (با پشتیبان فایل external.json)."""
    empty = {
        "live_usd_rate_rial": None,
        "live_usd_rate_toman": None,
        "live_date": "",
        "live_time_fa": "",
        "live_is_realtime": False,
        "live_source": "TGJU",
    }
    try:
        from app.services import production_forecast as pf

        quote = pf.live_usd(force=force)
        if not quote:
            snap = (pf.snapshot("external", {}) or {}).get("usd")
            if isinstance(snap, dict) and snap.get("rial"):
                quote = {
                    "rial": float(snap["rial"]),
                    "date": str(snap.get("date") or ""),
                    "time_fa": "",
                    "live": False,
                }
        if not quote or not quote.get("rial") or float(quote["rial"]) <= 0:
            return empty
        rial = float(quote["rial"])
        return {
            "live_usd_rate_rial": rial,
            "live_usd_rate_toman": round(rial / 10.0, 2),
            "live_date": str(quote.get("date") or ""),
            "live_time_fa": str(quote.get("time_fa") or ""),
            "live_is_realtime": bool(quote.get("live")),
            "live_source": "TGJU",
        }
    except Exception:  # noqa: BLE001
        return empty


def get_usd_rate(
    db: Session | None = None,
    *,
    include_live: bool = True,
    force_live: bool = False,
    profile: str = DEFAULT_PROFILE,
) -> dict[str, Any]:
    """خواندن نرخ دلار مرجع ذخیره‌شده همراه با نرخ لحظه‌ای روزانه TGJU."""
    session, own = _open_session(profile, db)
    try:
        row = session.execute(select(CogsSetting).where(CogsSetting.key == USD_RATE_KEY)).scalar_one_or_none()
        out = _usd_rate_dict(row)
        out["saved_usd_rate_rial"] = out["usd_rate_rial"]
        out["saved_usd_rate_toman"] = out["usd_rate_toman"]
        if include_live:
            live = fetch_live_usd_rate(force=force_live)
            out.update(live)
            if out["usd_rate_rial"] is None and live["live_usd_rate_rial"] is not None:
                out["usd_rate_rial"] = live["live_usd_rate_rial"]
                out["usd_rate_toman"] = live["live_usd_rate_toman"]
        return out
    finally:
        if own:
            session.close()


def _upsert_usd_rate_row(
    session: Session,
    rate_rial: float,
    *,
    note: str = "",
    user: dict[str, Any] | None = None,
) -> tuple[CogsSetting, float | None]:
    now = _now()
    uid, uname, fname = _user_fields(user)
    clean_note = (note or "").strip() or None
    row = session.execute(select(CogsSetting).where(CogsSetting.key == USD_RATE_KEY)).scalar_one_or_none()
    prev_rate = float(row.value_float) if row is not None else None
    if row is None:
        row = CogsSetting(
            key=USD_RATE_KEY,
            value_float=float(rate_rial),
            note=clean_note,
            updated_by_user_id=uid,
            updated_by_username=uname,
            updated_by_full_name=fname,
            updated_at=now,
        )
        session.add(row)
    else:
        row.value_float = float(rate_rial)
        if clean_note:
            row.note = clean_note
        row.updated_by_user_id = uid
        row.updated_by_username = uname
        row.updated_by_full_name = fname
        row.updated_at = now

    session.add(
        CogsPriceHistory(
            scope="setting",
            part_code=USD_RATE_KEY,
            part_name="نرخ دلار",
            action="set_usd_rate",
            old_price=prev_rate,
            new_price=float(rate_rial),
            usd_rate_rial=float(rate_rial),
            note=clean_note or "بروزرسانی نرخ دلار",
            user_id=uid,
            username=uname,
            full_name=fname,
            created_at=now,
        )
    )
    return row, prev_rate


def set_usd_rate(
    usd_rate_rial: float,
    *,
    apply_to_usd_overrides: bool = False,
    note: str = "",
    user: dict[str, Any] | None = None,
    profile: str = DEFAULT_PROFILE,
    db: Session | None = None,
) -> dict[str, Any]:
    """ذخیره نرخ دلار و در صورت درخواست بازمحاسبه همه نیمه‌ساخته‌های قیمت‌گذاری‌شده با دلار."""
    rate = float(usd_rate_rial)
    if rate <= 0:
        raise ValueError("نرخ دلار باید بزرگ‌تر از صفر باشد.")

    if db is None and _normalize_profile(profile) == "cogs2" and apply_to_usd_overrides:
        backup_cogs2_db("usd_reprice", min_interval_seconds=0)

    session, own = _open_session(profile, db)
    try:
        row, _ = _upsert_usd_rate_row(session, rate, note=note, user=user)
        recalculated_count = 0
        if apply_to_usd_overrides:
            batch_id = str(uuid.uuid4())
            sf_rows = (
                session.execute(
                    select(CogsManualOverride).where(
                        CogsManualOverride.scope.in_(("semi_finished", "material")),
                        CogsManualOverride.is_active.is_(True),
                        CogsManualOverride.usd_price.is_not(None),
                    )
                )
                .scalars()
                .all()
            )
            eff_date = date.today()
            recalc_note = (note or "").strip() or f"بروزرسانی با نرخ دلار {round(rate / 10):,} تومان"
            for sf in sf_rows:
                if sf.usd_price is None or sf.usd_price <= 0:
                    continue
                new_price = round(float(sf.usd_price) * rate, 4 if sf.scope == "material" else 2)
                _upsert_override_and_history(
                    session,
                    scope=sf.scope,
                    part_code=sf.part_code,
                    price_rial=new_price,
                    part_name=sf.part_name or "",
                    old_price=float(sf.override_price),
                    note=recalc_note,
                    effective_date=eff_date,
                    user=user,
                    action="reprice_usd_rate",
                    batch_id=batch_id,
                    usd_price=float(sf.usd_price),
                    usd_rate_rial=rate,
                )
                recalculated_count += 1

        session.commit()
        session.refresh(row)
        out = _usd_rate_dict(row)
        out["recalculated_count"] = recalculated_count
        return out
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            session.close()


def set_semi_finished_override(
    sf_code: str,
    *,
    price_per_kg_rial: float | None = None,
    usd_price_per_kg: float | None = None,
    usd_rate_rial: float | None = None,
    part_name: str = "",
    system_price_per_kg: float | None = None,
    old_price_per_kg: float | None = None,
    note: str = "",
    save_usd_rate: bool = True,
    effective_date: date | None = None,
    user: dict[str, Any] | None = None,
    profile: str = DEFAULT_PROFILE,
    db: Session | None = None,
) -> dict[str, Any]:
    """ثبت قیمت کیلویی کد نیمه‌ساخته (دلاری × نرخ دلار یا مستقیم ریالی/تومانی) با ثبت تاریخچه."""
    code = str(sf_code or "").strip()
    if not code:
        raise ValueError("کد نیمه‌ساخته الزامی است.")

    session, own = _open_session(profile, db)
    try:
        usd_val: float | None = None
        rate_val: float | None = float(usd_rate_rial) if usd_rate_rial and usd_rate_rial > 0 else None

        if usd_price_per_kg is not None and float(usd_price_per_kg) > 0:
            usd_val = float(usd_price_per_kg)
            saved_row = session.execute(select(CogsSetting).where(CogsSetting.key == USD_RATE_KEY)).scalar_one_or_none()
            saved_rate = float(saved_row.value_float) if saved_row is not None else None
            if rate_val is None:
                rate_val = saved_rate
            if rate_val is None or rate_val <= 0:
                raise ValueError("نرخ دلار الزامی است.")
            if save_usd_rate and (saved_rate is None or abs(saved_rate - rate_val) > 1e-6):
                _upsert_usd_rate_row(
                    session,
                    rate_val,
                    note=f"ثبت همزمان با قیمت‌گذاری کد {code}",
                    user=user,
                )
            final_price = round(usd_val * rate_val, 2)
        else:
            if price_per_kg_rial is None or float(price_per_kg_rial) <= 0:
                raise ValueError("قیمت هر کیلوگرم باید بزرگ‌تر از صفر باشد.")
            final_price = round(float(price_per_kg_rial), 2)

        row = _upsert_override_and_history(
            session,
            scope="semi_finished",
            part_code=code,
            price_rial=final_price,
            part_name=part_name,
            system_price=system_price_per_kg,
            old_price=old_price_per_kg,
            note=note,
            effective_date=effective_date,
            user=user,
            action="set_semi_finished",
            usd_price=usd_val,
            usd_rate_rial=rate_val,
        )
        session.commit()
        session.refresh(row)
        return _override_dict(row)
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            session.close()


def set_override(
    scope: str,
    part_code: str,
    price_rial: float,
    *,
    part_name: str = "",
    system_price: float | None = None,
    old_price: float | None = None,
    note: str = "",
    effective_date: date | None = None,
    user: dict[str, Any] | None = None,
    source_sku: str | None = None,
    profile: str = DEFAULT_PROFILE,
    db: Session | None = None,
) -> dict[str, Any]:
    """ثبت یا ویرایش قیمت دستی یک ماده اولیه یا SKU همراه با ثبت در تاریخچه."""
    if scope not in VALID_SCOPES:
        raise ValueError(f"سطح تغییر نامعتبر است: {scope}")
    code = str(part_code or "").strip()
    if not code:
        raise ValueError("کد کالا یا ماده اولیه الزامی است.")
    price = float(price_rial)
    if price <= 0:
        raise ValueError("قیمت جدید باید بزرگ‌تر از صفر باشد.")

    if db is None and _normalize_profile(profile) == "cogs2":
        backup_cogs2_db("set", min_interval_seconds=600)

    session, own = _open_session(profile, db)
    try:
        row = _upsert_override_and_history(
            session,
            scope=scope,
            part_code=code,
            price_rial=price,
            part_name=part_name,
            system_price=system_price,
            old_price=old_price,
            note=note,
            effective_date=effective_date,
            user=user,
            action="set",
            source_sku=source_sku,
        )
        session.commit()
        session.refresh(row)
        return _override_dict(row)
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            session.close()


def set_overrides_batch(
    items: list[dict[str, Any]],
    price_rial: float,
    *,
    note: str = "",
    effective_date: date | None = None,
    user: dict[str, Any] | None = None,
    source_sku: str | None = None,
    profile: str = DEFAULT_PROFILE,
    db: Session | None = None,
) -> dict[str, Any]:
    """ثبت گروهی یک قیمت جدید روی چند قلم پکیجینگ/ماده اولیه به صورت اتمیک همراه با batch_id مشترک."""
    price = float(price_rial)
    if price <= 0:
        raise ValueError("قیمت جدید باید بزرگ‌تر از صفر باشد.")

    deduped: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    for it in items or []:
        code = str(it.get("part_code") or "").strip()
        if not code or code in seen_codes:
            continue
        seen_codes.add(code)
        deduped.append(
            {
                "part_code": code,
                "part_name": str(it.get("part_name") or ""),
                "system_price": it.get("system_price"),
                "old_price": it.get("old_price"),
            }
        )

    if not deduped:
        raise ValueError("حداقل یک کد قلم الزامی است.")

    batch_id = str(uuid.uuid4()) if len(deduped) > 1 else None
    action = "batch_packaging" if len(deduped) > 1 else "set"

    if db is None and _normalize_profile(profile) == "cogs2":
        backup_cogs2_db("batch_pkg", min_interval_seconds=0)

    session, own = _open_session(profile, db)
    try:
        rows: list[CogsManualOverride] = []
        for it in deduped:
            row = _upsert_override_and_history(
                session,
                scope="material",
                part_code=it["part_code"],
                price_rial=price,
                part_name=it["part_name"],
                system_price=it["system_price"],
                old_price=it["old_price"],
                note=note,
                effective_date=effective_date,
                user=user,
                action=action,
                batch_id=batch_id,
                source_sku=source_sku,
            )
            rows.append(row)
        session.commit()
        updated = []
        for row in rows:
            session.refresh(row)
            updated.append(_override_dict(row))
        return {
            "batch_id": batch_id or "",
            "updated_count": len(updated),
            "items": updated,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            session.close()


def import_raw_materials_usd_kg(
    items: list[dict[str, Any]],
    *,
    usd_rate_rial: float,
    note: str = "",
    save_usd_rate: bool = True,
    effective_date: date | None = None,
    user: dict[str, Any] | None = None,
    profile: str = DEFAULT_PROFILE,
    db: Session | None = None,
) -> dict[str, Any]:
    """ثبت گروهی قیمت دلاری هر کیلوگرم مواد اولیه (اکسل) با تبدیل خودکار به واحد راهکاران (گرم/کیلوگرم)."""
    rate = float(usd_rate_rial)
    if rate <= 0:
        raise ValueError("نرخ دلار باید بزرگ‌تر از صفر باشد.")

    deduped: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    for it in items or []:
        code = str(it.get("part_code") or "").strip()
        if not code or code in seen_codes:
            continue
        usd_per_kg = float(it.get("usd_per_kg") or 0)
        if usd_per_kg <= 0:
            continue
        seen_codes.add(code)
        deduped.append(
            {
                "part_code": code,
                "part_name": str(it.get("part_name") or ""),
                "unit": str(it.get("unit") or "").strip(),
                "usd_per_kg": usd_per_kg,
                "system_price": it.get("system_price"),
                "old_price": it.get("old_price"),
                "note": str(it.get("note") or "").strip(),
            }
        )

    if not deduped:
        raise ValueError("حداقل یک ماده اولیه با قیمت دلاری معتبر الزامی است.")

    clean_note = (note or "").strip() or "آپلود اکسل مواد اولیه (دلاری/کیلوگرم)"
    batch_id = str(uuid.uuid4())
    if db is None and _normalize_profile(profile) == "cogs2":
        backup_cogs2_db("excel_import", min_interval_seconds=0)
    session, own = _open_session(profile, db)
    try:
        if save_usd_rate:
            saved_row = session.execute(select(CogsSetting).where(CogsSetting.key == USD_RATE_KEY)).scalar_one_or_none()
            saved_rate = float(saved_row.value_float) if saved_row is not None else None
            if saved_rate is None or abs(saved_rate - rate) > 1e-6:
                _upsert_usd_rate_row(
                    session,
                    rate,
                    note="ثبت همزمان با آپلود اکسل مواد اولیه",
                    user=user,
                )

        rows: list[CogsManualOverride] = []
        for it in deduped:
            unit = it["unit"]
            divisor = 1000.0 if ("گرم" in unit and "کیلو" not in unit) else 1.0
            usd_per_unit = round(it["usd_per_kg"] / divisor, 6)
            price_rial = round((it["usd_per_kg"] * rate) / divisor, 4)
            row = _upsert_override_and_history(
                session,
                scope="material",
                part_code=it["part_code"],
                price_rial=price_rial,
                part_name=it["part_name"],
                system_price=it["system_price"],
                old_price=it["old_price"],
                note=it["note"] or clean_note,
                effective_date=effective_date,
                user=user,
                action="import_raw_materials_excel",
                batch_id=batch_id,
                usd_price=usd_per_unit,
                usd_rate_rial=rate,
            )
            rows.append(row)

        session.commit()
        updated = []
        for row in rows:
            session.refresh(row)
            updated.append(_override_dict(row))
        return {
            "batch_id": batch_id,
            "usd_rate_rial": rate,
            "updated_count": len(updated),
            "items": updated,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            session.close()


def reset_override(
    scope: str,
    part_code: str,
    *,
    system_price: float | None = None,
    note: str = "",
    user: dict[str, Any] | None = None,
    profile: str = DEFAULT_PROFILE,
    db: Session | None = None,
) -> dict[str, Any]:
    """غیرفعال‌کردن قیمت دستی و بازگشت به قیمت راهکاران (با ثبت در تاریخچه)."""
    if scope not in VALID_SCOPES:
        raise ValueError(f"سطح تغییر نامعتبر است: {scope}")
    code = str(part_code or "").strip()
    if not code:
        raise ValueError("کد کالا یا ماده اولیه الزامی است.")

    if db is None and _normalize_profile(profile) == "cogs2":
        backup_cogs2_db("reset", min_interval_seconds=600)

    session, own = _open_session(profile, db)
    try:
        existing = session.execute(
            select(CogsManualOverride).where(
                CogsManualOverride.scope == scope,
                CogsManualOverride.part_code == code,
                CogsManualOverride.is_active.is_(True),
            )
        ).scalar_one_or_none()
        if existing is None:
            return {"reset": False, "scope": scope, "part_code": code}

        now = _now()
        uid, uname, fname = _user_fields(user)
        prev_price = float(existing.override_price)
        existing.is_active = False
        existing.updated_by_user_id = uid
        existing.updated_by_username = uname
        existing.updated_by_full_name = fname
        existing.updated_at = now

        session.add(
            CogsPriceHistory(
                scope=scope,
                part_code=code,
                part_name=existing.part_name,
                action="reset",
                old_price=prev_price,
                new_price=None,
                system_price=float(system_price) if system_price is not None else None,
                note=(note or "").strip() or "بازگشت به قیمت راهکاران",
                user_id=uid,
                username=uname,
                full_name=fname,
                created_at=now,
            )
        )
        session.commit()
        return {"reset": True, "scope": scope, "part_code": code, "previous_price": prev_price}
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            session.close()


def allocate_semi_finished_total(
    sku_code: str,
    target_total_rial: float,
    components: list[dict[str, Any]],
    *,
    note: str = "",
    effective_date: date | None = None,
    user: dict[str, Any] | None = None,
    profile: str = DEFAULT_PROFILE,
    db: Session | None = None,
) -> dict[str, Any]:
    """تسهیم متناسب مبلغ هدف کل مواد نیمه‌ساخته روی تک‌تک متریال‌های نیمه‌ساخته یک SKU."""
    sku = str(sku_code or "").strip()
    if not sku:
        raise ValueError("کد SKU الزامی است.")
    target = float(target_total_rial)
    if target <= 0:
        raise ValueError("جمع هدف مواد نیمه‌ساخته باید بزرگ‌تر از صفر باشد.")

    semi_comps = [
        c
        for c in components
        if c.get("category") == "semi_finished" and float(c.get("qty_per_unit") or 0) > 0
    ]
    if not semi_comps:
        raise ValueError("این کالا هیچ متریال نیمه‌ساخته‌ای در روش ساخت ندارد.")

    current_total = sum(
        float(c["qty_per_unit"]) * float(c.get("unit_price") or 0) for c in semi_comps
    )
    total_qty = sum(float(c["qty_per_unit"]) for c in semi_comps)

    if current_total > 0:
        ratio: float | None = target / current_total
    else:
        ratio = None

    batch_id = str(uuid.uuid4())
    eff_date = effective_date or date.today()
    clean_note = (note or "").strip() or f"تسهیم جمع نیمه‌ساخته برای SKU {sku}"

    session, own = _open_session(profile, db)
    try:
        items: list[dict[str, Any]] = []
        for comp in semi_comps:
            code = str(comp.get("code") or "").strip()
            if not code:
                continue
            qty = float(comp["qty_per_unit"])
            old_price = float(comp.get("unit_price") or 0)
            sys_price = comp.get("system_unit_price")
            if ratio is not None:
                if old_price <= 0:
                    continue
                new_price = round(old_price * ratio, 2)
            else:
                new_price = round(target / total_qty, 2)

            if new_price <= 0:
                continue

            _upsert_override_and_history(
                session,
                scope="material",
                part_code=code,
                price_rial=new_price,
                part_name=str(comp.get("name") or ""),
                system_price=float(sys_price) if sys_price is not None else old_price,
                old_price=old_price,
                note=clean_note,
                effective_date=eff_date,
                user=user,
                action="allocate_semi_finished",
                batch_id=batch_id,
                source_sku=sku,
                target_total_rial=target,
            )
            items.append(
                {
                    "code": code,
                    "name": str(comp.get("name") or ""),
                    "qty_per_unit": qty,
                    "old_price": round(old_price, 2),
                    "new_price": new_price,
                    "new_cost_per_unit": round(qty * new_price, 2),
                }
            )

        if not items:
            raise ValueError("هیچ متریال نیمه‌ساخته قابل به‌روزرسانی یافت نشد.")

        session.commit()
        return {
            "batch_id": batch_id,
            "sku_code": sku,
            "target_total_rial": round(target, 2),
            "previous_total_rial": round(current_total, 2),
            "ratio": round(ratio, 6) if ratio is not None else None,
            "updated_count": len(items),
            "items": items,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            session.close()


def list_price_history(
    part_code: str | None = None,
    scope: str | None = None,
    source_sku: str | None = None,
    action: str | None = None,
    limit: int = 200,
    profile: str = DEFAULT_PROFILE,
    db: Session | None = None,
) -> list[dict[str, Any]]:
    """دریافت تاریخچه قیمت‌های ثبت‌شده (جدیدترین به قدیمی‌ترین)."""
    session, own = _open_session(profile, db)
    try:
        stmt = select(CogsPriceHistory)
        if part_code and part_code.strip():
            stmt = stmt.where(CogsPriceHistory.part_code == part_code.strip())
        if scope and scope.strip():
            stmt = stmt.where(CogsPriceHistory.scope == scope.strip())
        if source_sku and source_sku.strip():
            stmt = stmt.where(CogsPriceHistory.source_sku == source_sku.strip())
        if action and action.strip():
            stmt = stmt.where(CogsPriceHistory.action == action.strip())
        safe_limit = min(max(int(limit), 1), 500)
        stmt = stmt.order_by(CogsPriceHistory.id.desc()).limit(safe_limit)
        rows = session.execute(stmt).scalars().all()
        return [_history_dict(r) for r in rows]
    finally:
        if own:
            session.close()
