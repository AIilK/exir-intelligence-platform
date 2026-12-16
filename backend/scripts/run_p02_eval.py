"""One-command Internal Eval, KPI/ROI & Readiness Scorecard for EXIR P02."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT / "backend"
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"

SUITES = [
    {
        "name": "sales_p02_suite",
        "title": "Sales P02 Source, Field Map & Shortage/Expiry Watch",
        "cwd": ROOT / "sales" / "backend",
        "cmd": [str(VENV_PY), "-m", "unittest", "test_p02_source", "test_p02_field", "test_p02_watch"],
    },
    {
        "name": "finance_p02_and_evals",
        "title": "Finance P02 Core, Field, Watch, Supply, Chatbot Evals & KPI/ROI",
        "cwd": BACKEND_DIR,
        "cmd": [str(VENV_PY), "-m", "unittest", "test_p02", "test_p02_field", "test_p02_watch", "test_p02_supply", "test_p02_chatbot", "test_p02_kpi_roi"],
    },
    {
        "name": "unified_proxy_and_shell",
        "title": "Unified Proxy Boundary & Auth Isolation",
        "cwd": ROOT,
        "cmd": ["node", "--test", "unified/tests/p02.test.js"],
    },
]


def _internal_kpi_roi_eval(*, db_path: Path | None, grants_path: Path | None, user_id: int | None, live: bool) -> dict[str, Any]:
    """Evaluate KPI pillars, ROI baseline, and readiness gates strictly internally (not exposed in UI)."""
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    from app.services.p02.access import Config
    from app.services.p02.fixtures import seed
    from app.services.p02.kpi_roi import build_kpi_roi
    from app.services.p02.store import Store
    from app.services.p02.workspace import Workspace

    if db_path and grants_path:
        grants_raw = json.loads(grants_path.read_text(encoding="utf-8"))
        mode = grants_raw.get("mode") or "pilot"
        store = Store(db_path, mode)
        store.initialize()
        cfg = Config(mode=mode, database=db_path, grants=grants_path)
        reg = cfg.registry()
        uid = user_id if user_id is not None else next(iter(reg))
        ws = Workspace(store, cfg, reg[uid], reg, lambda ids: set(ids), lambda ids: {i: f"user:{i}" for i in ids})
        report = build_kpi_roi(ws, include_live=live)
        return {"source": "supplied_store", "mode": mode, "user_id": uid, "include_live": live, **report}

    with TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        fx_db = tmp_dir / "p02.sqlite3"
        fx_grants = tmp_dir / "grants.json"
        fx_grants.write_text(
            json.dumps({
                "mode": "fixture",
                "users": {
                    "10": {
                        "role": "hybrid",
                        "scopes": {
                            "k:1": ["read", "work", "assign", "draft"],
                            "k:8": ["read", "work", "assign", "draft"],
                            "r:780": ["read", "work"],
                        },
                        "fields": ["customer", "approval_actor", "quantities"],
                    }
                },
            }),
            encoding="utf-8",
        )
        env = {
            "P02_UI_ENABLED": "1",
            "P02_FIXTURE_ENABLED": "1",
            "P02_CUSTOMER_ENABLED": "1",
            "P02_WORKFLOW_ENABLED": "1",
        }
        with patch.dict(os.environ, env):
            store = Store(fx_db, "fixture")
            store.initialize()
            seed(store)
            cfg = Config(mode="fixture", database=fx_db, grants=fx_grants)
            reg = cfg.registry()
            ws = Workspace(store, cfg, reg[10], reg, lambda ids: set(ids), lambda ids: {10: "internal-eval"})
            report = build_kpi_roi(ws, include_live=True)
            return {"source": "seeded_fixture", "mode": "fixture", "include_live": True, **report}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="EXIR P02 internal eval, KPI/ROI, and readiness scorecard.")
    parser.add_argument("--db", type=Path, default=None, help="Optional path to a P02 SQLite state database.")
    parser.add_argument("--grants", type=Path, default=None, help="Optional path to a P02 grants.json file.")
    parser.add_argument("--user-id", type=int, default=None, help="User ID inside grants.json (defaults to first entry).")
    parser.add_argument("--live", action="store_true", help="Include live Karamad/Rahkaran queries when --db and --grants are passed.")
    args = parser.parse_args(argv)

    if (args.db is None) != (args.grants is None):
        print(json.dumps({"status": "invalid_args", "detail": "Both --db and --grants must be supplied together."}, ensure_ascii=False))
        return 2

    if not VENV_PY.is_file():
        print(json.dumps({"status": "missing_venv", "path": str(VENV_PY)}, ensure_ascii=False))
        return 1

    results = []
    all_ok = True
    for suite in SUITES:
        started = time.monotonic()
        proc = subprocess.run(
            suite["cmd"],
            cwd=suite["cwd"],
            capture_output=True,
            text=True,
        )
        dur = round(time.monotonic() - started, 2)
        ok = proc.returncode == 0
        if not ok:
            all_ok = False
        results.append({
            "name": suite["name"],
            "title": suite["title"],
            "passed": ok,
            "returncode": proc.returncode,
            "duration_seconds": dur,
            "tail": (proc.stderr or proc.stdout or "").strip().splitlines()[-3:],
        })

    kpi_roi_eval = _internal_kpi_roi_eval(
        db_path=args.db,
        grants_path=args.grants,
        user_id=args.user_id,
        live=args.live,
    )

    scorecard = {
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "overall_status": "PASS" if all_ok else "FAIL",
        "suites_passed": sum(1 for r in results if r["passed"]),
        "suites_total": len(results),
        "suites": results,
        "internal_kpi_roi_eval": kpi_roi_eval,
    }
    print(json.dumps(scorecard, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
