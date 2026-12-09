"""سرویس بازنویسی دستی قیمت‌ها و تاریخچه کامل تغییرات بهای تمام شده کالا (COGS).

این سرویس هیچ تغییری در دیتابیس راهکاران/کارآمد ایجاد نمی‌کند و تمام قیمت‌های دستی
و تاریخچه تغییرات آن‌ها را در دیتابیس محلی اپلیکیشن (DATABASE_URL) ذخیره می‌کند.
"""

from __future__ import annotations

import threading
import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import Boolean, Column, Date, DateTime, Float, Integer, String, Text, UniqueConstraint, select
from sqlalchemy.orm import Session

from app.database.base import Base
from app.database.session import SessionLocal, engine
from app.utils.jalali import format_jalali_date

VALID_SCOPES = ("material", "sku")
_tables_lock = threading.Lock()
_initialized_binds: set[int] = set()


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
    scope = Column(String(20), nullable=False)  # "material" | "sku"
    part_code = Column(String(80), nullable=False, index=True)
    part_name = Column(String(255), nullable=True)
    override_price = Column(Float, nullable=False)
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
    batch_id = Column(String(36), nullable=True, index=True)
    source_sku = Column(String(80), nullable=True, index=True)
    target_total_rial = Column(Float, nullable=True)
    note = Column(Text, nullable=True)
    user_id = Column(Integer, nullable=True)
    username = Column(String(60), nullable=True)
    full_name = Column(String(120), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now, index=True)


def init_tables(bind: Any = None) -> None:
    target = bind or engine
    key = id(target)
    with _tables_lock:
        Base.metadata.create_all(
            bind=target,
            tables=[CogsManualOverride.__table__, CogsPriceHistory.__table__],
        )
        _initialized_binds.add(key)


def _ensure_tables(db: Session | None = None) -> None:
    target = db.get_bind() if db is not None else engine
    key = id(target)
    if key in _initialized_binds:
        return
    init_tables(target)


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
) -> CogsManualOverride:
    now = _now()
    eff_date = effective_date or date.today()
    uid, uname, fname = _user_fields(user)
    clean_note = (note or "").strip() or None
    clean_name = (part_name or "").strip() or None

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


def list_active_overrides(db: Session | None = None) -> dict[str, dict[str, dict[str, Any]]]:
    """برگرداندن تمام قیمت‌های دستی فعال به تفکیک مواد اولیه و SKU."""
    _ensure_tables(db)
    own = db is None
    session = SessionLocal() if own else db
    try:
        rows = (
            session.execute(select(CogsManualOverride).where(CogsManualOverride.is_active.is_(True)))
            .scalars()
            .all()
        )
        materials: dict[str, dict[str, Any]] = {}
        skus: dict[str, dict[str, Any]] = {}
        for row in rows:
            data = _override_dict(row)
            if row.scope == "material":
                materials[row.part_code] = data
            elif row.scope == "sku":
                skus[row.part_code] = data
        return {"materials": materials, "skus": skus}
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

    _ensure_tables(db)
    own = db is None
    session = SessionLocal() if own else db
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


def reset_override(
    scope: str,
    part_code: str,
    *,
    system_price: float | None = None,
    note: str = "",
    user: dict[str, Any] | None = None,
    db: Session | None = None,
) -> dict[str, Any]:
    """غیرفعال‌کردن قیمت دستی و بازگشت به قیمت راهکاران (با ثبت در تاریخچه)."""
    if scope not in VALID_SCOPES:
        raise ValueError(f"سطح تغییر نامعتبر است: {scope}")
    code = str(part_code or "").strip()
    if not code:
        raise ValueError("کد کالا یا ماده اولیه الزامی است.")

    _ensure_tables(db)
    own = db is None
    session = SessionLocal() if own else db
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

    _ensure_tables(db)
    own = db is None
    session = SessionLocal() if own else db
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
    db: Session | None = None,
) -> list[dict[str, Any]]:
    """دریافت تاریخچه قیمت‌های ثبت‌شده (جدیدترین به قدیمی‌ترین)."""
    _ensure_tables(db)
    own = db is None
    session = SessionLocal() if own else db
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
