"""اسکریپت CLI برای ایمپورت شماره‌های تکمیل‌شده از اکسل (reports/missing_hybrid_phones.xlsx) به whatsapp.db.

استفاده از پوشه backend:
  ..\.venv\Scripts\python.exe scripts\import_hybrid_phones.py --dry-run
  ..\.venv\Scripts\python.exe scripts\import_hybrid_phones.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.whatsapp.composer import KaramadSource
from app.services.whatsapp.phone_importer import import_phones_excel


def main() -> int:
    parser = argparse.ArgumentParser(description="Import hybrid supervisor/visitor phones from Excel into whatsapp.db")
    parser.add_argument(
        "--file",
        default=str(BACKEND_DIR.parent / "reports" / "missing_hybrid_phones.xlsx"),
        help="Path to completed Excel file",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate and print sanitized counts without writing DB")
    parser.add_argument("--no-db-lookup", action="store_true", help="Skip live Karamad visitor lookup for role changes")
    args = parser.parse_args()

    path = Path(args.file)
    if not path.exists():
        print(json.dumps({"error": "Excel file not found", "path": str(path)}, ensure_ascii=False))
        return 1

    lookup = None
    if not args.no_db_lookup:
        try:
            src = KaramadSource()
            visitors = src.visitors()
            from app.services.whatsapp.phone_importer import _bkey, _pname

            by_branch_name: dict[tuple[str, str], list[str]] = {}
            for v in visitors:
                by_branch_name.setdefault((_bkey(v.get("branch")), _pname(v.get("name"))), []).append(str(v["id"]))

            def _lookup(branch: str, name: str) -> str | None:
                hits = by_branch_name.get((_bkey(branch), _pname(name)), [])
                return hits[0] if len(hits) == 1 else None

            lookup = _lookup
        except Exception:
            lookup = None

    res = import_phones_excel(path, dry_run=args.dry_run, visitor_lookup=lookup)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 1 if res["invalid_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
