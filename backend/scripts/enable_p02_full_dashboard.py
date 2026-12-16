"""Configure and activate EXIR P02 (کنترل عملیات هیبرید) for the full unified dashboard (RUN_ALL.bat / port 5180)."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import os
import secrets
import socket
import sys

ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT / "backend"
SALES_BACKEND_DIR = ROOT / "sales" / "backend"
ALL_HYBRID_SCOPES = "k:1,k:2,k:4,k:5,k:6,k:7,k:8,k:9,k:10,k:11,k:12,k:13,k:14,k:15,k:16,k:17,k:18,k:21,k:22,k:23"


def _resolve_sql_address(prefix: str) -> str:
    if str(SALES_BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(SALES_BACKEND_DIR))
    import sql_source  # noqa: E402

    env = sql_source.read_env(ROOT / "sales" / ".env")
    server = str(env.get(f"{prefix}SERVER") or "").strip()
    host = server.partition("\\")[0].partition(",")[0].strip()
    if not host:
        raise SystemExit(f"{prefix}SERVER is not configured in backend/env, backend/.env, or sales/.env.")
    return socket.gethostbyname(host)


def _detect_lan_origins(ui_port: int) -> list[str]:
    origins = [f"http://localhost:{ui_port}", f"http://127.0.0.1:{ui_port}"]
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("10.255.255.255", 1))
            ip = sock.getsockname()[0]
        finally:
            sock.close()
        if ip and not ip.startswith("127."):
            origins.append(f"http://{ip}:{ui_port}")
    except OSError:
        pass
    # Deduplicate preserving order
    return list(dict.fromkeys(origins))


def _grant_users_and_collect_ids(explicit_ids: list[int] | None) -> list[int]:
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from sqlalchemy import select  # noqa: E402
    from app.auth.modules import clean_modules  # noqa: E402
    from app.auth.store import SessionLocal, User  # noqa: E402

    selected: list[int] = []
    with SessionLocal() as db:
        if explicit_ids:
            users = db.scalars(select(User).where(User.id.in_(explicit_ids), User.is_active.is_(True)).order_by(User.id)).all()
            found_ids = {int(u.id) for u in users}
            missing = [uid for uid in explicit_ids if uid not in found_ids]
            if missing:
                raise SystemExit(f"Active users not found for IDs: {missing}")
        else:
            all_active = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.id)).all()
            users = [
                u for u in all_active
                if u.is_admin or "hybridOperations" in json.loads(u.modules_json or "[]")
            ]
        for u in users:
            mods = json.loads(u.modules_json or "[]")
            merged = clean_modules([*mods, "hybridOperations", "chatbot"])
            if merged != mods:
                u.modules_json = json.dumps(merged)
            selected.append(int(u.id))
        db.commit()

    if not selected:
        raise SystemExit("No active admin or hybridOperations users found in backend/exir.db.")
    return selected


def _existing_token(env_path: Path) -> str:
    if env_path.is_file():
        for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if line.startswith("P02_SOURCE_TOKEN="):
                val = line.split("=", 1)[1].strip()
                if len(val) >= 32:
                    return val
    return secrets.token_urlsafe(36)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Enable P02 (کنترل عملیات هیبرید) in the full unified dashboard.")
    parser.add_argument("--scopes", default=ALL_HYBRID_SCOPES, help="Comma-separated Karamad scopes.")
    parser.add_argument("--supply-scopes", default="", help="Optional comma-separated legacy Rahkaran sync scopes (default empty; full-branch supply-tracking uses Rahkaran directly on demand).")
    parser.add_argument("--order-days", type=int, default=14, help="Lookback days (1-31) for order lifecycle sync.")
    parser.add_argument("--user-ids", default="", help="Comma-separated user IDs to authorize (defaults to active admins + existing hybridOperations users).")
    parser.add_argument("--ui-port", type=int, default=5180, help="Full unified dashboard port (default: 5180).")
    parser.add_argument("--sales-port", type=int, default=8000, help="Full sales backend port (default: 8000).")
    args = parser.parse_args(argv)

    os.chdir(BACKEND_DIR)
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    scopes = [s.strip() for s in args.scopes.split(",") if s.strip()]
    supply_scopes = [s.strip() for s in args.supply_scopes.split(",") if s.strip()]
    if not scopes:
        raise SystemExit("At least one Karamad scope (e.g. k:1) is required.")
    if not 1 <= args.order_days <= 31:
        raise SystemExit("--order-days must be between 1 and 31.")

    explicit_ids = [int(x.strip()) for x in args.user_ids.split(",") if x.strip()] if args.user_ids.strip() else None
    user_ids = _grant_users_and_collect_ids(explicit_ids)

    local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    state_dir = local_app / "EXIR" / "P02" / "full"
    state_dir.mkdir(parents=True, exist_ok=True)
    p02_db = state_dir / "p02.sqlite3"
    grants_path = state_dir / "grants.json"
    plan_path = state_dir / "plan.json"
    env_path = state_dir / "p02.env"

    from app.services.p02.store import Store  # noqa: E402
    Store(p02_db, "pilot").initialize()

    all_scopes = [*scopes, *supply_scopes]
    grants = {
        "mode": "pilot",
        "users": {
            str(uid): {
                "role": "hybrid",
                "scopes": {
                    s: ["read", "work", "assign", "draft", "refresh", "policy"]
                    for s in all_scopes
                },
                "fields": ["customer", "approval_actor", "quantities"],
            }
            for uid in user_ids
        },
    }
    partitions = [
        {"kind": "approval", "scope": s, "lookback_days": 30} for s in scopes
    ] + [
        {"kind": "order", "scope": s, "lookback_days": args.order_days} for s in scopes
    ] + [
        {"kind": "supply", "scope": s, "lookback_days": 30} for s in supply_scopes
    ]
    plan = {
        "operator_id": user_ids[0],
        "reminder_operators": user_ids,
        "partitions": partitions[:64],
    }
    grants_path.write_text(json.dumps(grants, ensure_ascii=False, indent=2), encoding="utf-8")
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    karamad_addr = _resolve_sql_address("KARAMAD_SQLSERVER_")
    try:
        rahkaran_addr = _resolve_sql_address("RAHKARAN_SQLSERVER_")
    except SystemExit:
        if supply_scopes:
            raise
        rahkaran_addr = ""
    token = _existing_token(env_path)
    origins = _detect_lan_origins(args.ui_port)

    lines = [
        "# Workstation-local EXIR P02 configuration for the full unified dashboard (RUN_ALL.bat)",
        f"# Updated: {datetime.now().isoformat(timespec='seconds')}",
        "P02_MODE=pilot",
        "P02_PILOT_APPROVED=1",
        "P02_UI_ENABLED=1",
        "P02_SOURCE_ENABLED=1",
        "P02_OPERATIONAL_SYNC_ENABLED=1",
        "P02_APPROVAL_OPEN_SCAN=1",
        "P02_APPROVAL_BURST=1",
        "P02_APPROVAL_DAILY_ENABLED=1",
        "P02_APPROVAL_EVIDENCE_ENABLED=1",
        "P02_KARAMAD_ENABLED=1",
        f"P02_RAHKARAN_ENABLED={'1' if rahkaran_addr else '0'}",
        "P02_CUSTOMER_ENABLED=1",
        "P02_WORKFLOW_ENABLED=1",
        "P02_MANUAL_WORKFLOW_APPROVED=1",
        "P02_BACKGROUND_ENABLED=1",
        "P02_SYNC_INTERVAL_SECONDS=60",
        "P02_SYNC_ONLY_WHEN_ACTIVE=1",
        "P02_SYNC_IDLE_SECONDS=420",
        f"P02_KARAMAD_ADDRESS={karamad_addr}",
        *([f"P02_RAHKARAN_ADDRESS={rahkaran_addr}"] if rahkaran_addr else []),
        f"P02_DATABASE={p02_db}",
        f"P02_GRANTS={grants_path}",
        f"P02_OPERATIONAL_PLAN={plan_path}",
        f"P02_SOURCE_TOKEN={token}",
        f"P02_SOURCE_SCOPES={','.join(all_scopes)}",
        f"P02_SOURCE_PORT={args.sales_port}",
        f"P02_ALLOWED_ORIGINS={','.join(origins)}",
    ]
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({
        "status": "enabled",
        "state_dir": str(state_dir),
        "p02_db_exists": p02_db.is_file(),
        "user_ids_authorized": user_ids,
        "karamad_scopes": len(scopes),
        "rahkaran_scopes": len(supply_scopes),
        "partitions_planned": len(plan["partitions"]),
        "allowed_origins": origins,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
