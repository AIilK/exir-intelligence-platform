"""CLI wrapper for HybridInvoiceReconciliationService (read-only Excel export)."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.hybrid_invoice_reconciliation_service import (  # noqa: E402
    DEFAULT_FROM_DATE,
    HybridInvoiceReconciliationService,
)

DEFAULT_OUTPUT = REPO_ROOT / "reports" / "Hybrid_Sales_vs_Purchase_Reconciliation_1405.xlsx"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export Rahkaran Hybrid Sales vs Karamad Hybrid Purchase reconciliation Excel."
    )
    parser.add_argument("--from-date", default=DEFAULT_FROM_DATE, help="Gregorian start date (YYYY-MM-DD)")
    parser.add_argument("--to-date", default=None, help="Optional Gregorian end date (YYYY-MM-DD)")
    parser.add_argument("--mapping-xlsx", type=Path, default=None, help="Optional external mapping Excel")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output Excel file path")
    parser.add_argument(
        "--include-transfers",
        action="store_true",
        help="Include warehouse transfer and voided/error Karamad purchase invoices",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    exclude_transfers = not args.include_transfers
    svc = HybridInvoiceReconciliationService()
    buf = svc.workbook(
        from_date=args.from_date,
        to_date=args.to_date,
        external_mapping_path=args.mapping_xlsx,
        exclude_transfers=exclude_transfers,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(buf.getvalue())

    rep = svc.report(from_date=args.from_date, to_date=args.to_date, exclude_transfers=exclude_transfers)
    s = rep["summary"]
    khorasan = next((r for r in rep["branches"] if r["region"] == "خراسان"), None)
    print(f"Output saved: {args.output}")
    print(f"Branches: {s['branch_count']} | Applied product mappings: {s['mapping_count']}")
    print(f"Excluded transfer/voided Karamad invoices: {s['excluded_invoice_count']} ({s['excluded_qty']:,.0f} units)")
    print(
        f"SKU exact match (before mapping): {s['raw_sku_exact']}/{s['raw_sku_total']} ({s['raw_sku_match_pct']}%)"
    )
    print(
        f"SKU exact match (after mapping):  {s['mapped_sku_exact']}/{s['mapped_sku_total']} ({s['mapped_sku_match_pct']}%)"
    )
    print(f"Total RK Qty: {s['rk_qty']:,.0f} | Total KD Qty: {s['kd_qty']:,.0f} | Diff: {s['qty_diff']:+,.0f}")
    print(f"Zero-price purchase lines in Karamad: {s['zero_price_count']}")
    if khorasan:
        print(
            f"Khorasan check: {khorasan['sku_exact']}/{khorasan['sku_total']} SKUs matched "
            f"({khorasan['sku_match_pct']}%), qty diff = {khorasan['qty_diff']:+,.0f}"
        )


if __name__ == "__main__":
    main()
