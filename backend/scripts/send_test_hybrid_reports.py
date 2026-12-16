"""اسکریپت ارسال آزمایشی: ساخت و ارسال ۱ گزارش اکسل هیبرید من + ۱ گزارش سرپرست + ۱ گزارش ویزیتور فقط به WHATSAPP_TEST_PHONE.

اجرا از پوشه backend:
  ..\.venv\Scripts\python.exe scripts\send_test_hybrid_reports.py --dry-run
  ..\.venv\Scripts\python.exe scripts\send_test_hybrid_reports.py --set-profile-name exirkadus
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from app.services.whatsapp import runner, store
from app.services.whatsapp.composer import Composer
from app.services.whatsapp.evolution_client import get_client
from app.services.whatsapp.waha_client import normalize_mobile


def main() -> int:
    parser = argparse.ArgumentParser(description="Send 1 hybrid + 1 supervisor + 1 visitor Excel report to WHATSAPP_TEST_PHONE")
    parser.add_argument("--dry-run", action="store_true", help="Build reports and verify sizes without sending")
    parser.add_argument("--set-profile-name", default="", help="Optional WhatsApp profile name to apply (e.g. exirkadus)")
    args = parser.parse_args()

    test_phone = normalize_mobile(settings.whatsapp_test_phone)
    if not args.dry_run:
        if not test_phone:
            print(json.dumps({"error": "WHATSAPP_TEST_PHONE is not set or invalid in backend/.env"}, ensure_ascii=False))
            return 1
        if not settings.whatsapp_enabled:
            print(json.dumps({"error": "WHATSAPP_ENABLED is false in backend/.env"}, ensure_ascii=False))
            return 1

    rules = {r["kind"]: r for r in store.list_rules()}
    comp = Composer()
    results = []
    client = None if args.dry_run else get_client()
    profile_result = None

    if not args.dry_run and client is not None:
        info = client.session_info() or {}
        if info.get("status") != "WORKING":
            print(json.dumps({"error": f"WhatsApp session is not WORKING (status={info.get('status')})"}, ensure_ascii=False))
            return 1
        if args.set_profile_name and hasattr(client, "update_profile_name"):
            try:
                client.update_profile_name(args.set_profile_name)
                profile_result = "updated"
            except Exception as exc:  # noqa: BLE001
                profile_result = f"error: {exc}"

    for kind in ("hybrid_report", "supervisor_report", "visitor_report"):
        rule = rules.get(kind)
        if not rule:
            results.append({"kind": kind, "status": "missing_rule"})
            continue
        composed = comp.compose(rule, dedupe_suffix="#test")
        items = composed["items"]
        if not items:
            results.append({"kind": kind, "status": "no_items", "stats": {k: v for k, v in composed["stats"].items() if k != "no_phone_names"}})
            continue
        sample = max(
            items,
            key=lambda x: ("تارگت فردی ثبت نشده" not in (x.get("message") or ""), float(x.get("amount_rial") or 0)),
        )
        fpath = Path(sample["file_path"]) if sample.get("file_path") else None
        entry = {
            "kind": kind,
            "candidates": composed["stats"]["candidates"],
            "ready": composed["stats"]["ready"],
            "opted_out": composed["stats"]["opted_out"],
            "no_phone": composed["stats"]["no_phone"],
            "phone_sources": composed["stats"].get("phone_sources", {}),
            "sample_file_exists": bool(fpath and fpath.exists()),
            "sample_file_bytes": fpath.stat().st_size if fpath and fpath.exists() else 0,
        }
        if args.dry_run:
            entry["status"] = "dry_run_ok"
        else:
            status, err = runner.send_item(sample, client)
            entry["status"] = status
            if err:
                entry["error"] = err
        results.append(entry)

    out: dict[str, object] = {"provider": settings.whatsapp_provider, "results": results}
    if profile_result is not None:
        out["profile_name_status"] = profile_result
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
