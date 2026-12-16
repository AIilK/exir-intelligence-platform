"""Full-branch factory supply & exit-voucher tracking for P02.

Delegates live queries directly to HybridExitVoucherTrackingService so
«کنترل عملیات هیبرید» and «حواله فروش هیبریدها» share one single source of
truth across all Hybrid branches without duplicating SQL or business rules.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException

_TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
_DEFAULT_DAYS = 30
_MAX_WINDOW_DAYS = 90
_ALL_HYBRID_THRESHOLD = 15

_KARAMAD_SCOPE_REGIONS: dict[str, tuple[str, ...]] = {
    "k:1": ("تهران", "تهران غرب", "تهران شرق"),
    "k:2": ("مازندران",),
    "k:4": ("مرکزی",),
    "k:5": ("یزد",),
    "k:6": ("گیلان",),
    "k:7": ("اصفهان", "سی و سه پل"),
    "k:8": ("اصفهان",),
    "k:9": ("کرمان",),
    "k:10": ("اردبیل",),
    "k:11": ("کردستان",),
    "k:12": ("خراسان", "خراسان رضوی"),
    "k:13": ("قزوین",),
    "k:14": ("قم",),
    "k:15": ("البرز",),
    "k:16": ("کرمانشاه",),
    "k:17": ("بوشهر",),
    "k:18": ("آذربایجان غربی",),
    "k:21": ("آذربایجان شرقی",),
    "k:22": ("خراسان جنوبی",),
    "k:23": ("سمنان",),
}


def _tehran_today() -> date:
    return datetime.now(timezone.utc).astimezone(_TEHRAN_TZ).date()


def _authorized_regions(workspace) -> set[str] | None:
    """Return allowed region names for scoped Karamad users, or None for full access."""
    scopes = workspace.scopes
    if not scopes:
        raise HTTPException(403, detail="P02_FORBIDDEN")

    if workspace.config.mode != "fixture" and not workspace.capability("supply"):
        raise HTTPException(403, detail="P02_FEED_DISABLED")

    k_scopes = [sc for sc in scopes if sc.startswith("k:")]
    if not k_scopes or len(k_scopes) >= _ALL_HYBRID_THRESHOLD:
        return None

    allowed: set[str] = set()
    for sc in k_scopes:
        allowed.update(_KARAMAD_SCOPE_REGIONS.get(sc, ()))
    return allowed


def _row_matches_allowed(row: dict[str, Any], allowed_regions: set[str] | None) -> bool:
    if allowed_regions is None:
        return True
    reg = str(row.get("region") or "").strip()
    kb = str(row.get("karamad_branch") or "").strip()
    if reg in allowed_regions:
        return True
    return any(tok in reg or (kb and tok in kb) for tok in allowed_regions)


def _summarize(rows: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, int]]:
    by_region_map: dict[str, dict[str, Any]] = {}
    all_oi: list[int] = []
    all_ok: list[int] = []
    status_counts = {"complete": 0, "no_karamad": 0, "no_invoice": 0, "pending_both": 0}

    for r in rows:
        st = str(r.get("status") or "")
        if st in status_counts:
            status_counts[st] += 1
        reg = str(r.get("region") or "نامشخص")
        entry = by_region_map.setdefault(
            reg,
            {
                "region": reg,
                "order_count": 0,
                "with_invoice_count": 0,
                "without_invoice_count": 0,
                "with_karamad_count": 0,
                "without_karamad_count": 0,
                "_oi": [],
                "_ok": [],
            },
        )
        entry["order_count"] += 1
        if r.get("has_invoice"):
            entry["with_invoice_count"] += 1
        else:
            entry["without_invoice_count"] += 1
        if r.get("has_karamad"):
            entry["with_karamad_count"] += 1
        else:
            entry["without_karamad_count"] += 1
        if r.get("days_order_to_invoice") is not None:
            entry["_oi"].append(r["days_order_to_invoice"])
            all_oi.append(r["days_order_to_invoice"])
        if r.get("days_order_to_karamad") is not None:
            entry["_ok"].append(r["days_order_to_karamad"])
            all_ok.append(r["days_order_to_karamad"])

    by_region: list[dict[str, Any]] = []
    for entry in by_region_map.values():
        oi = entry.pop("_oi")
        ok = entry.pop("_ok")
        oc = entry["order_count"]
        entry["avg_days_order_to_invoice"] = round(sum(oi) / len(oi), 1) if oi else None
        entry["avg_days_order_to_karamad"] = round(sum(ok) / len(ok), 1) if ok else None
        entry["karamad_percent"] = round((entry["with_karamad_count"] * 100.0) / oc, 1) if oc else 0.0
        by_region.append(entry)
    by_region.sort(key=lambda x: (-x["without_karamad_count"], -x["order_count"], x["region"]))

    total = len(rows)
    with_inv = sum(1 for r in rows if r.get("has_invoice"))
    with_kd = sum(1 for r in rows if r.get("has_karamad"))
    summary = {
        "total_orders": total,
        "with_invoice_count": with_inv,
        "without_invoice_count": total - with_inv,
        "with_karamad_count": with_kd,
        "without_karamad_count": total - with_kd,
        "karamad_percent": round((with_kd * 100.0) / total, 1) if total else 0.0,
        "avg_days_order_to_invoice": round(sum(all_oi) / len(all_oi), 1) if all_oi else None,
        "avg_days_order_to_karamad": round(sum(all_ok) / len(all_ok), 1) if all_ok else None,
    }
    return summary, by_region, status_counts


def _fixture_rows() -> list[dict[str, Any]]:
    return [
        {
            "order_id": 9001,
            "order_no": "33177",
            "order_date_iso": "2026-12-13",
            "order_date_jalali": "1405/09/22",
            "order_state": 2,
            "order_state_label": "تأییدشده",
            "order_desc": "سفارش نمونه اصفهان",
            "region": "اصفهان",
            "customer_name": "شعبه نمونه اصفهان",
            "store_name": "انبار محصول مرکزی",
            "sku_count": 4,
            "ordered_qty": 120.0,
            "voucher_nos": ["45120"],
            "voucher_no_display": "45120",
            "has_invoice": False,
            "invoice_nos": [],
            "invoice_no_display": "",
            "invoice_date_iso": "",
            "invoice_date_jalali": "",
            "invoice_net_rial": 0,
            "has_karamad": False,
            "karamad_id": None,
            "karamad_code": None,
            "karamad_branch": "",
            "karamad_date_iso": "",
            "karamad_date_jalali": "",
            "karamad_net_rial": 0,
            "days_order_to_invoice": None,
            "days_order_to_karamad": None,
            "days_invoice_to_karamad": None,
            "match_method": "",
            "match_label": "—",
            "status": "pending_both",
            "status_label": "بدون فاکتور و کارآمد",
        },
        {
            "order_id": 9002,
            "order_no": "32955",
            "order_date_iso": "2026-12-06",
            "order_date_jalali": "1405/09/15",
            "order_state": 3,
            "order_state_label": "در حال استفاده",
            "order_desc": "ارسال به تهران غرب",
            "region": "تهران غرب",
            "customer_name": "شعبه نمونه تهران غرب",
            "store_name": "انبار محصول مرکزی",
            "sku_count": 6,
            "ordered_qty": 240.0,
            "voucher_nos": ["44810"],
            "voucher_no_display": "44810",
            "has_invoice": True,
            "invoice_nos": ["88120"],
            "invoice_no_display": "88120",
            "invoice_date_iso": "2026-12-08",
            "invoice_date_jalali": "1405/09/17",
            "invoice_net_rial": 640000000,
            "has_karamad": True,
            "karamad_id": 701,
            "karamad_code": 1412,
            "karamad_branch": "هیبرید تهران",
            "karamad_date_iso": "2026-12-09",
            "karamad_date_jalali": "1405/09/18",
            "karamad_net_rial": 640000000,
            "days_order_to_invoice": 2,
            "days_order_to_karamad": 3,
            "days_invoice_to_karamad": 1,
            "match_method": "invoice_no",
            "match_label": "شماره فاکتور فروش",
            "status": "complete",
            "status_label": "تکمیل‌شده",
        },
        {
            "order_id": 9003,
            "order_no": "32990",
            "order_date_iso": "2026-12-10",
            "order_date_jalali": "1405/09/19",
            "order_state": 3,
            "order_state_label": "در حال استفاده",
            "order_desc": "در راه خراسان",
            "region": "خراسان",
            "customer_name": "شعبه نمونه خراسان",
            "store_name": "انبار محصول مرکزی",
            "sku_count": 3,
            "ordered_qty": 90.0,
            "voucher_nos": ["45001"],
            "voucher_no_display": "45001",
            "has_invoice": True,
            "invoice_nos": ["88205"],
            "invoice_no_display": "88205",
            "invoice_date_iso": "2026-12-11",
            "invoice_date_jalali": "1405/09/20",
            "invoice_net_rial": 310000000,
            "has_karamad": False,
            "karamad_id": None,
            "karamad_code": None,
            "karamad_branch": "",
            "karamad_date_iso": "",
            "karamad_date_jalali": "",
            "karamad_net_rial": 0,
            "days_order_to_invoice": 1,
            "days_order_to_karamad": None,
            "days_invoice_to_karamad": None,
            "match_method": "",
            "match_label": "—",
            "status": "no_karamad",
            "status_label": "ثبت‌نشده در کارآمد",
        },
    ]


def _fixture_skus(order_id: int) -> dict[str, Any]:
    by_id = {row["order_id"]: row for row in _fixture_rows()}
    row = by_id.get(order_id)
    if not row:
        raise HTTPException(404, detail="P02_CASE_NOT_FOUND")
    return {
        "order_id": row["order_id"],
        "order_no": row["order_no"],
        "order_date_iso": row["order_date_iso"],
        "order_date_jalali": row["order_date_jalali"],
        "order_state_label": row["order_state_label"],
        "customer_name": row["customer_name"],
        "region": row["region"],
        "store_name": row["store_name"],
        "order_desc": row["order_desc"],
        "sku_count": 2,
        "total_ordered_qty": 120.0,
        "total_issued_qty": 80.0 if row["status"] != "complete" else 120.0,
        "total_remaining_qty": 40.0 if row["status"] != "complete" else 0.0,
        "skus": [
            {
                "row_no": 1,
                "detail_id": 1,
                "part_code": "1601104001",
                "part_name": "محصول نمونه اول",
                "ordered_qty": 60.0,
                "issued_qty": 60.0,
                "remaining_qty": 0.0,
            },
            {
                "row_no": 2,
                "detail_id": 2,
                "part_code": "1601104002",
                "part_name": "محصول نمونه دوم",
                "ordered_qty": 60.0,
                "issued_qty": 20.0 if row["status"] != "complete" else 60.0,
                "remaining_qty": 40.0 if row["status"] != "complete" else 0.0,
            },
        ],
    }


def _apply_filters(
    base_rows: list[dict[str, Any]],
    allowed_regions: set[str] | None,
    *,
    region: str | None,
    status: str | None,
    search: str | None,
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any], list[dict[str, Any]], dict[str, int]]:
    scoped_rows = [r for r in base_rows if _row_matches_allowed(r, allowed_regions)]
    regions = sorted({str(r.get("region") or "") for r in scoped_rows if r.get("region")})

    region_rows = [r for r in scoped_rows if not region or r.get("region") == region]
    summary, by_region, status_counts = _summarize(region_rows)

    filtered = region_rows
    if status:
        filtered = [r for r in filtered if r.get("status") == status]
    if search and search.strip():
        needle = search.strip().replace("ي", "ی").replace("ك", "ک").lower()
        filtered = [
            r
            for r in filtered
            if needle in str(r.get("order_no") or "").lower()
            or needle in str(r.get("voucher_no_display") or "").lower()
            or needle in str(r.get("invoice_no_display") or "").lower()
            or needle in str(r.get("customer_name") or "").replace("ي", "ی").replace("ك", "ک").lower()
            or needle in str(r.get("region") or "").replace("ي", "ی").replace("ك", "ک").lower()
            or needle in str(r.get("karamad_branch") or "").replace("ي", "ی").replace("ك", "ک").lower()
        ]
    return filtered, regions, summary, by_region, status_counts


def get_supply_tracking(
    workspace,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    region: str | None = None,
    status: str | None = None,
    search: str | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Return full Hybrid-branch factory order, permit, voucher, and Karamad receipt report."""
    allowed_regions = _authorized_regions(workspace)
    today = _tehran_today()
    end = date_to or today
    start = date_from or (end - timedelta(days=_DEFAULT_DAYS))
    if start > end or (end - start).days > _MAX_WINDOW_DAYS:
        raise HTTPException(422, detail="P02_SCOPE_OR_WINDOW")

    if workspace.config.mode == "fixture":
        rows, regions, summary, by_region, status_counts = _apply_filters(
            _fixture_rows(),
            allowed_regions,
            region=region,
            status=status,
            search=search,
        )
        return {
            "mode": "fixture",
            "from_date": start.isoformat(),
            "to_date": end.isoformat(),
            "from_date_jalali": "",
            "summary": summary,
            "status_counts": status_counts,
            "regions": regions,
            "by_region": by_region,
            "rows": rows,
            "total_filtered": len(rows),
        }

    from app.services.hybrid_exit_voucher_tracking_service import HybridExitVoucherTrackingService

    try:
        report = HybridExitVoucherTrackingService().report(
            from_date=start.isoformat(),
            to_date=end.isoformat(),
            region=None,
            refresh=refresh,
        )
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, detail="P02_SOURCE_UNAVAILABLE") from exc

    rows, regions, summary, by_region, status_counts = _apply_filters(
        report.get("rows") or [],
        allowed_regions,
        region=region,
        status=status,
        search=search,
    )
    return {
        "mode": workspace.config.mode,
        "from_date": report.get("from_date", start.isoformat()),
        "from_date_jalali": report.get("from_date_jalali", ""),
        "to_date": report.get("to_date", end.isoformat()),
        "generated_at_jalali": report.get("generated_at_jalali", ""),
        "summary": summary,
        "status_counts": status_counts,
        "regions": regions,
        "by_region": by_region,
        "rows": rows[:300],
        "total_filtered": len(rows),
    }


def get_supply_order_skus(workspace, order_id: int) -> dict[str, Any]:
    """Return SKU-by-SKU ordered/issued/remaining breakdown for a Rahkaran Hybrid order."""
    allowed_regions = _authorized_regions(workspace)
    if workspace.config.mode == "fixture":
        skus = _fixture_skus(order_id)
        if not _row_matches_allowed({"region": skus["region"]}, allowed_regions):
            raise HTTPException(403, detail="P02_FORBIDDEN")
        return skus

    from app.services.hybrid_exit_voucher_tracking_service import HybridExitVoucherTrackingService

    try:
        skus = HybridExitVoucherTrackingService().order_skus(order_id)
    except KeyError as exc:
        raise HTTPException(404, detail="P02_CASE_NOT_FOUND") from exc
    except Exception as exc:
        raise HTTPException(503, detail="P02_SOURCE_UNAVAILABLE") from exc

    if not _row_matches_allowed({"region": skus.get("region")}, allowed_regions):
        raise HTTPException(403, detail="P02_FORBIDDEN")
    return skus
