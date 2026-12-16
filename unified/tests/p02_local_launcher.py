"""One-command local preview launcher for EXIR P02 (Sales + Finance + Unified)."""

import argparse
from contextlib import ExitStack, contextmanager
from getpass import getpass
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
ALL_HYBRID_SCOPES = "k:1,k:2,k:4,k:5,k:6,k:7,k:8,k:9,k:10,k:11,k:12,k:13,k:14,k:15,k:16,k:17,k:18,k:21,k:22,k:23"


def _extract_server_address(prefix="KARAMAD_SQLSERVER_"):
    sys.path.insert(0, str(ROOT / "sales" / "backend"))
    import sql_source

    env = sql_source.read_env(ROOT / "sales" / ".env")
    server = str(env.get(f"{prefix}SERVER") or "").strip()
    host = server.partition("\\")[0].partition(",")[0].strip()
    if not host:
        raise SystemExit(f"{prefix}SERVER is not configured in backend/env or sales/.env.")
    return socket.gethostbyname(host)


def _ensure_auth_user(auth_db: Path, username: str) -> int:
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{auth_db.as_posix()}",
        "AUTH_ENABLED": "true",
        "EXIR_P02_CONTROLLED_RUNTIME": "1",
    }
    lookup = """
import json, sys
from app.database.base import Base
from app.database.session import engine, SessionLocal
from app.auth.modules import clean_modules
from app.auth.store import User, _norm_username
Base.metadata.create_all(bind=engine)
uname = _norm_username(sys.argv[1])
with SessionLocal() as db:
    u = db.query(User).filter(User.username == uname).first()
    if u is not None:
        mods = json.loads(u.modules_json or "[]")
        merged = clean_modules([*mods, "hybridOperations", "chatbot"])
        if merged != mods:
            u.modules_json = json.dumps(merged)
            db.commit()
    print(json.dumps({"id": u.id if u else None}))
"""
    res = subprocess.run(
        [str(PYTHON), "-B", "-c", lookup, username],
        cwd=ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    user_id = json.loads(res.stdout.strip().splitlines()[-1])["id"]
    if user_id is not None:
        return int(user_id)

    password = getpass(f"رمز عبور محلی برای کاربر '{username}' (حداقل ۸ کاراکتر): ")
    if not 8 <= len(password) <= 128:
        raise SystemExit("رمز عبور باید بین ۸ تا ۱۲۸ کاراکتر باشد.")

    create = """
import json, sys
from app.auth.store import create_user
pw = sys.stdin.read().strip()
u = create_user(sys.argv[1], "کاربر پیش‌نمایش هیبرید", pw, ["hybridOperations", "chatbot"], is_admin=False)
print(json.dumps({"id": u["id"]}))
"""
    res = subprocess.run(
        [str(PYTHON), "-B", "-c", create, username],
        cwd=ROOT / "backend",
        env=env,
        input=password,
        capture_output=True,
        text=True,
        check=True,
    )
    return int(json.loads(res.stdout.strip().splitlines()[-1])["id"])


def _init_p02_store(p02_db: Path):
    init_code = """
import sys
from pathlib import Path
from app.services.p02.store import Store
s = Store(Path(sys.argv[1]), "pilot")
s.initialize()
"""
    subprocess.run(
        [str(PYTHON), "-B", "-c", init_code, str(p02_db)],
        cwd=ROOT / "backend",
        check=True,
    )


def _write_state_files(state_dir: Path, user_id: int, scopes: list[str], order_days: int, supply_scopes: list[str]):
    all_scopes = [*scopes, *supply_scopes]
    grants = {
        "mode": "pilot",
        "users": {
            str(user_id): {
                "role": "hybrid",
                "scopes": {
                    s: ["read", "work", "assign", "draft", "refresh", "policy"]
                    for s in all_scopes
                },
                "fields": ["customer", "approval_actor", "quantities"],
            }
        },
    }
    partitions = [
        {"kind": "approval", "scope": s, "lookback_days": 30}
        for s in scopes
    ] + [
        {"kind": "order", "scope": s, "lookback_days": order_days}
        for s in scopes
    ] + [
        {"kind": "supply", "scope": s, "lookback_days": 30}
        for s in supply_scopes
    ]
    plan = {
        "operator_id": user_id,
        "reminder_operators": [user_id],
        "partitions": partitions[:64],
    }
    grants_path = state_dir / "grants.json"
    plan_path = state_dir / "plan.json"
    grants_path.write_text(json.dumps(grants, ensure_ascii=False, indent=2), encoding="utf-8")
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return grants_path, plan_path


def _wait_tcp(port: int, proc: subprocess.Popen, name: str, timeout: float = 25.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"سرویس {name} متوقف شد (exit={proc.returncode}).")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1.0):
                return
        except OSError:
            time.sleep(0.25)
    raise SystemExit(f"سرویس {name} روی پورت {port} آماده نشد.")


def _wait_http(url: str, proc: subprocess.Popen, name: str, timeout: float = 25.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"سرویس {name} متوقف شد (exit={proc.returncode}).")
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status < 500:
                    return
        except urllib.error.HTTPError as err:
            if err.code < 500:
                return
        except OSError:
            pass
        time.sleep(0.25)
    raise SystemExit(f"سرویس {name} در آدرس {url} پاسخ نداد.")


@contextmanager
def _managed_process(cmd: list[str], cwd: Path, env: dict[str, str]):
    proc = subprocess.Popen(cmd, cwd=cwd, env=env)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description="Start isolated EXIR P02 local preview with one command.")
    parser.add_argument("--scopes", default=ALL_HYBRID_SCOPES, help="Comma-separated Karamad scopes (default: all 20 Hybrid branches)")
    parser.add_argument("--order-days", type=int, default=14, help="Lookback days (1-31) for order lifecycle feed (default: 14)")
    parser.add_argument("--supply-scopes", default="r:780", help="Comma-separated Rahkaran scopes (default: r:780; pass empty '' to disable)")
    parser.add_argument("--port", type=int, default=5189, help="Unified UI loopback port (default: 5189)")
    parser.add_argument("--username", default="p02-preview", help="Local preview username (default: p02-preview)")
    args = parser.parse_args()

    if not PYTHON.is_file():
        raise SystemExit(f"محیط پایتون یافت نشد: {PYTHON}")
    dist_index = ROOT / "unified" / "dist" / "index.html"
    if not dist_index.is_file():
        raise SystemExit("بیلد unified/dist یافت نشد. ابتدا دستور `npm.cmd --prefix unified run build` را اجرا کنید.")

    scopes = [s.strip() for s in args.scopes.split(",") if s.strip()]
    supply_scopes = [s.strip() for s in args.supply_scopes.split(",") if s.strip()]
    if not scopes:
        raise SystemExit("حداقل یک دامنه مثل k:1 لازم است.")
    if not 1 <= args.order_days <= 31:
        raise SystemExit("--order-days باید بین ۱ تا ۳۱ باشد.")

    ui_port = args.port
    sales_port = ui_port + 2820
    fin_port = ui_port + 2830

    local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    state_dir = local_app / "EXIR" / "P02" / "local-preview"
    state_dir.mkdir(parents=True, exist_ok=True)
    auth_db = state_dir / "auth.sqlite3"
    p02_db = state_dir / "p02.sqlite3"

    karamad_addr = _extract_server_address("KARAMAD_SQLSERVER_")
    rahkaran_addr = _extract_server_address("RAHKARAN_SQLSERVER_") if supply_scopes else ""
    user_id = _ensure_auth_user(auth_db, args.username)
    _init_p02_store(p02_db)
    grants_path, plan_path = _write_state_files(state_dir, user_id, scopes, args.order_days, supply_scopes)

    all_scopes = [*scopes, *supply_scopes]
    env = {
        **os.environ,
        "EXIR_P02_CONTROLLED_RUNTIME": "1",
        "AUTH_ENABLED": "true",
        "SALES_AUTH_ENABLED": "true",
        "DATABASE_URL": f"sqlite:///{auth_db.as_posix()}",
        "P02_MODE": "pilot",
        "P02_PILOT_APPROVED": "1",
        "P02_UI_ENABLED": "1",
        "P02_SOURCE_ENABLED": "1",
        "P02_OPERATIONAL_SYNC_ENABLED": "1",
        "P02_APPROVAL_OPEN_SCAN": "1",
        "P02_APPROVAL_BURST": "1",
        "P02_APPROVAL_DAILY_ENABLED": "1",
        "P02_APPROVAL_EVIDENCE_ENABLED": "1",
        "P02_KARAMAD_ENABLED": "1",
        "P02_RAHKARAN_ENABLED": "1" if supply_scopes else "0",
        "P02_CUSTOMER_ENABLED": "1",
        "P02_WORKFLOW_ENABLED": "1",
        "P02_MANUAL_WORKFLOW_APPROVED": "1",
        "P02_BACKGROUND_ENABLED": "1",
        "P02_SYNC_INTERVAL_SECONDS": "60",
        "P02_SYNC_ONLY_WHEN_ACTIVE": "1",
        "P02_SYNC_IDLE_SECONDS": "420",
        "P02_KARAMAD_ADDRESS": karamad_addr,
        **({"P02_RAHKARAN_ADDRESS": rahkaran_addr} if rahkaran_addr else {}),
        "P02_DATABASE": str(p02_db),
        "P02_GRANTS": str(grants_path),
        "P02_OPERATIONAL_PLAN": str(plan_path),
        "P02_SOURCE_TOKEN": secrets.token_urlsafe(36),
        "P02_SOURCE_SCOPES": ",".join(all_scopes),
        "P02_SOURCE_PORT": str(sales_port),
        "P02_ALLOWED_ORIGINS": f"http://127.0.0.1:{ui_port}",
        "UNIFIED_HOST": "127.0.0.1",
        "UNIFIED_PORT": str(ui_port),
        "FINANCE_API": f"http://127.0.0.1:{fin_port}",
        "FINANCE_API_URL": f"http://127.0.0.1:{fin_port}",
        "SALES_API": f"http://127.0.0.1:{sales_port}",
    }

    print(f"در حال راه‌اندازی پیش‌نمایش P02 روی پورت‌های {sales_port} / {fin_port} / {ui_port} ...")
    with ExitStack() as stack:
        sales = stack.enter_context(_managed_process(
            [str(PYTHON), "-B", "-m", "uvicorn", "app:app", "--host", "127.0.0.1",
             "--port", str(sales_port), "--no-proxy-headers", "--no-access-log"],
            ROOT / "sales" / "backend",
            env,
        ))
        _wait_tcp(sales_port, sales, "Sales")

        finance = stack.enter_context(_managed_process(
            [str(PYTHON), "-B", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(fin_port), "--no-proxy-headers", "--no-access-log"],
            ROOT / "backend",
            env,
        ))
        _wait_http(f"http://127.0.0.1:{fin_port}/api/v1/auth/status", finance, "Finance")

        unified = stack.enter_context(_managed_process(
            ["node", "server.mjs"],
            ROOT / "unified",
            env,
        ))
        _wait_http(f"http://127.0.0.1:{ui_port}/", unified, "Unified")

        print("\n============================================================")
        print(f"آدرس داشبورد: http://127.0.0.1:{ui_port}/operations/hybrid?tab=overview")
        print(f"نام کاربری: {args.username}   |   شعب کارآمد: {len(scopes)}   |   راهکاران: {', '.join(supply_scopes) or 'غیرفعال'}")
        print("همگام‌سازی زنده هر ۳۰ ثانیه انجام می‌شود (یا از تب «سلامت منابع و ارزیابی» روی «تازه‌سازی شواهد» کلیک کنید).")
        print("============================================================\n")
        try:
            input("برای توقف کامل هر ۳ سرویس کلید Enter را بزنید... ")
        except (KeyboardInterrupt, EOFError):
            pass


if __name__ == "__main__":
    main()
