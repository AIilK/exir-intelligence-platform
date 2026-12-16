"""Read-only pre-invoice shortage watch (Karamad) and near-expiry watch (Rahkaran)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import re
from typing import Any

_DIGIT_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))
_SCOPE_RE = re.compile(r"^k:([1-9]\d{0,9})$")
_MAX_SHORTAGE_SKUS = 200
_MAX_AT_RISK_ORDERS = 200
_MAX_EXPIRY_ITEMS = 250


def clean_text(val: Any) -> str:
    return " ".join(
        str(val or "")
        .replace("ي", "ی")
        .replace("ك", "ک")
        .replace("\u200c", " ")
        .replace("\xa0", " ")
        .split()
    )


def _float_num(val: Any) -> float:
    try:
        return round(float(val or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _pct(num: float, den: float) -> float | None:
    if den <= 0:
        return None
    return round((num / den) * 100.0, 1)


def parse_batch_expiry(raw: Any) -> date | None:
    """Parse Rahkaran CharacteristicValue ('YYYY/MM/DD,YYYY/MM/DD') Gregorian part safely."""
    if raw is None:
        return None
    txt = str(raw).translate(_DIGIT_TRANS).strip()
    if not txt:
        return None
    left = txt.split(",", 1)[0].strip().replace("-", "/")
    m = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})$", left)
    if not m:
        return None
    try:
        parsed = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    if not (date(2020, 1, 1) <= parsed <= date(2035, 12, 31)):
        return None
    return parsed


def build_shortage_report(
    *,
    scopes: list[str],
    date_from: date,
    date_to: date,
    branches: dict[int, str],
    stock_rows: list[dict[str, Any]],
    open_line_rows: list[dict[str, Any]],
    include_customer: bool = False,
) -> dict[str, Any]:
    """Compare cumulative open request demand against branch sellable stock before invoicing."""
    allowed_branch_ids = {int(s[2:]) for s in scopes if _SCOPE_RE.match(s)}

    stock_by_pair: dict[tuple[int, int], float] = {}
    for sr in stock_rows:
        bref = int(sr["branch_ref"])
        gref = int(sr["goods_ref"])
        if bref in allowed_branch_ids:
            stock_by_pair[(bref, gref)] = _float_num(sr.get("sellable_qty"))

    demand_by_pair: dict[tuple[int, int], dict[str, Any]] = {}
    orders_map: dict[int, dict[str, Any]] = {}
    reserved_qty_total = 0.0

    for row in open_line_rows:
        bref = int(row["branch_ref"])
        gref = int(row["goods_ref"])
        oid = int(row["order_id"])
        if bref not in allowed_branch_ids:
            continue
        qty = max(0.0, _float_num(row.get("qty")))
        res_qty = max(0.0, _float_num(row.get("reserved_qty")))
        line_rial = max(0.0, _float_num(row.get("line_total_rial")))
        reserved_qty_total += res_qty

        pair = (bref, gref)
        agg = demand_by_pair.get(pair)
        if agg is None:
            agg = {
                "branch_ref": bref,
                "goods_ref": gref,
                "goods_code": clean_text(row.get("goods_code")) or str(gref),
                "goods_name": clean_text(row.get("goods_name")) or f"کالا {gref}",
                "brand_name": clean_text(row.get("brand_name")) or "—",
                "category_name": clean_text(row.get("category_name")) or "—",
                "demand_qty": 0.0,
                "reserved_qty": 0.0,
                "demand_rial": 0.0,
                "order_ids": set(),
            }
            demand_by_pair[pair] = agg
        agg["demand_qty"] += qty
        agg["reserved_qty"] += res_qty
        agg["demand_rial"] += line_rial
        agg["order_ids"].add(oid)

        ord_entry = orders_map.get(oid)
        if ord_entry is None:
            ord_entry = {
                "order_id": oid,
                "case_key": f"order:{oid}",
                "order_number": clean_text(row.get("order_number")) or str(oid),
                "branch_ref": bref,
                "scope": f"k:{bref}",
                "branch_name": branches.get(bref, f"شعبه {bref}"),
                "date": str(row.get("date") or "")[:10],
                "order_total_rial": _float_num(row.get("order_total_rial")),
                "customer_code": clean_text(row.get("customer_code")) or None if include_customer else None,
                "customer_name": clean_text(row.get("customer_name")) or None if include_customer else None,
                "lines": [],
            }
            orders_map[oid] = ord_entry
        ord_entry["lines"].append({"goods_ref": gref, "qty": qty, "line_rial": line_rial})

    branch_stats: dict[int, dict[str, Any]] = {
        bref: {
            "scope": f"k:{bref}",
            "branch_name": branches.get(bref, f"شعبه {bref}"),
            "open_sku_pairs": 0,
            "shortage_skus": 0,
            "zero_stock_skus": 0,
            "contention_skus": 0,
            "at_risk_orders": 0,
            "shortage_value_rial": 0.0,
        }
        for bref in sorted(allowed_branch_ids)
        if bref in branches
    }

    shortage_pairs: set[tuple[int, int]] = set()
    contention_pairs: set[tuple[int, int]] = set()
    shortage_skus: list[dict[str, Any]] = []
    shortage_value_total = 0.0
    zero_stock_total = 0
    contention_total = 0

    for pair, agg in demand_by_pair.items():
        bref = agg["branch_ref"]
        bs = branch_stats.setdefault(
            bref,
            {
                "scope": f"k:{bref}",
                "branch_name": branches.get(bref, f"شعبه {bref}"),
                "open_sku_pairs": 0,
                "shortage_skus": 0,
                "zero_stock_skus": 0,
                "contention_skus": 0,
                "at_risk_orders": 0,
                "shortage_value_rial": 0.0,
            },
        )
        bs["open_sku_pairs"] += 1

        demand_qty = round(agg["demand_qty"], 2)
        stock_qty = round(max(0.0, stock_by_pair.get(pair, 0.0)), 2)
        if demand_qty <= stock_qty:
            continue

        shortage_qty = round(demand_qty - stock_qty, 2)
        cov_pct = round(min(100.0, (stock_qty / demand_qty) * 100.0), 1) if demand_qty > 0 else 0.0
        affected_rial = round(agg["demand_rial"] * (shortage_qty / demand_qty), 0) if demand_qty > 0 else 0.0
        open_order_count = len(agg["order_ids"])
        is_zero = stock_qty <= 0
        is_contention = open_order_count >= 2
        severity = "critical" if (is_zero or cov_pct < 50.0) else "warning"

        shortage_pairs.add(pair)
        if is_contention:
            contention_pairs.add(pair)
            contention_total += 1
            bs["contention_skus"] += 1
        if is_zero:
            zero_stock_total += 1
            bs["zero_stock_skus"] += 1

        bs["shortage_skus"] += 1
        bs["shortage_value_rial"] = round(bs["shortage_value_rial"] + affected_rial, 0)
        shortage_value_total = round(shortage_value_total + affected_rial, 0)

        shortage_skus.append({
            "scope": f"k:{bref}",
            "branch_name": branches.get(bref, f"شعبه {bref}"),
            "goods_ref": agg["goods_ref"],
            "goods_code": agg["goods_code"],
            "goods_name": agg["goods_name"],
            "brand_name": agg["brand_name"],
            "category_name": agg["category_name"],
            "sellable_stock_qty": stock_qty,
            "open_demand_qty": demand_qty,
            "reserved_qty": round(agg["reserved_qty"], 2),
            "shortage_qty": shortage_qty,
            "coverage_pct": cov_pct,
            "open_order_count": open_order_count,
            "is_zero_stock": is_zero,
            "is_multi_order_contention": is_contention,
            "affected_value_rial": affected_rial,
            "severity": severity,
        })

    shortage_skus.sort(key=lambda x: (x["severity"] != "critical", -x["affected_value_rial"], -x["shortage_qty"]))
    shortage_skus = shortage_skus[:_MAX_SHORTAGE_SKUS]

    at_risk_orders: list[dict[str, Any]] = []
    for ord_entry in orders_map.values():
        bref = ord_entry["branch_ref"]
        total_lines = len(ord_entry["lines"])
        short_lines = 0
        at_risk_rial = 0.0
        has_contention = False
        for ln in ord_entry["lines"]:
            pair = (bref, ln["goods_ref"])
            if pair in shortage_pairs:
                short_lines += 1
                at_risk_rial += ln["line_rial"]
                if pair in contention_pairs:
                    has_contention = True
        if short_lines == 0:
            continue
        if bref in branch_stats:
            branch_stats[bref]["at_risk_orders"] += 1
        at_risk_orders.append({
            "order_id": ord_entry["order_id"],
            "case_key": ord_entry["case_key"],
            "order_number": ord_entry["order_number"],
            "scope": ord_entry["scope"],
            "branch_name": ord_entry["branch_name"],
            "date": ord_entry["date"],
            "customer_code": ord_entry["customer_code"],
            "customer_name": ord_entry["customer_name"],
            "shortage_lines": short_lines,
            "total_lines": total_lines,
            "has_contention": has_contention,
            "order_total_rial": ord_entry["order_total_rial"],
            "at_risk_rial": round(at_risk_rial, 0),
        })

    at_risk_orders.sort(key=lambda x: (-x["at_risk_rial"], -x["shortage_lines"], -x["order_id"]))
    at_risk_orders = at_risk_orders[:_MAX_AT_RISK_ORDERS]

    by_branch = sorted(
        [b for b in branch_stats.values() if b["open_sku_pairs"] > 0],
        key=lambda b: (-b["shortage_skus"], -b["shortage_value_rial"], b["branch_name"]),
    )

    return {
        "kpis": {
            "open_sku_pairs": len(demand_by_pair),
            "shortage_skus": len(shortage_pairs),
            "zero_stock_skus": zero_stock_total,
            "contention_skus": contention_total,
            "at_risk_orders": sum(b["at_risk_orders"] for b in branch_stats.values()),
            "branches_with_shortage": sum(1 for b in branch_stats.values() if b["shortage_skus"] > 0),
            "shortage_value_rial": shortage_value_total,
            "reserved_qty_total": round(reserved_qty_total, 2),
        },
        "by_branch": by_branch,
        "shortage_skus": shortage_skus,
        "at_risk_orders": at_risk_orders,
    }


def build_expiry_report(
    *,
    batch_rows: list[dict[str, Any]],
    today: date,
    horizon_days: int = 180,
) -> dict[str, Any]:
    """Classify positive finished-goods batches by expiry horizon."""
    buckets = {
        "expired": {"count": 0, "qty": 0.0},
        "expiring_30d": {"count": 0, "qty": 0.0},
        "expiring_90d": {"count": 0, "qty": 0.0},
        "expiring_180d": {"count": 0, "qty": 0.0},
        "healthy": {"count": 0, "qty": 0.0},
    }
    store_stats: dict[str, dict[str, Any]] = {}
    parts_seen: set[int] = set()
    invalid_date_batches = 0
    positive_batches = 0
    items: list[dict[str, Any]] = []

    for row in batch_rows:
        qty = round(_float_num(row.get("qty")), 2)
        if qty <= 0:
            continue
        positive_batches += 1
        pref = int(row.get("part_ref") or 0)
        if pref > 0:
            parts_seen.add(pref)

        sname = clean_text(row.get("store_name")) or "انبار محصول"
        st = store_stats.setdefault(
            sname,
            {"store_name": sname, "batches": 0, "expired": 0, "near_90d": 0, "near_180d": 0},
        )
        st["batches"] += 1

        exp_date = parse_batch_expiry(row.get("expiry_raw"))
        if exp_date is None:
            invalid_date_batches += 1
            continue

        days_left = (exp_date - today).days
        if days_left < 0:
            bucket, severity = "expired", "critical"
            st["expired"] += 1
        elif days_left <= 30:
            bucket, severity = "expiring_30d", "critical"
            st["near_90d"] += 1
        elif days_left <= 90:
            bucket, severity = "expiring_90d", "warning"
            st["near_90d"] += 1
        elif days_left <= 180:
            bucket, severity = "expiring_180d", "info"
            st["near_180d"] += 1
        else:
            bucket, severity = "healthy", "ok"

        buckets[bucket]["count"] += 1
        buckets[bucket]["qty"] = round(buckets[bucket]["qty"] + qty, 2)

        if days_left <= horizon_days:
            prod_date = parse_batch_expiry(row.get("prod_raw"))
            items.append({
                "store_name": sname,
                "part_code": clean_text(row.get("part_code")) or str(pref),
                "part_name": clean_text(row.get("part_name")) or f"کالا {pref}",
                "batch_number": clean_text(row.get("batch_number")) or "—",
                "qty": qty,
                "expiry_date": exp_date.isoformat(),
                "production_date": prod_date.isoformat() if prod_date else None,
                "days_left": days_left,
                "bucket": bucket,
                "severity": severity,
            })

    items.sort(key=lambda x: (x["days_left"], -x["qty"], x["part_code"]))
    return {
        "status": "ok",
        "horizon_days": horizon_days,
        "summary": {
            "total_positive_batches": positive_batches,
            "total_parts": len(parts_seen),
            "invalid_date_batches": invalid_date_batches,
            "expired": buckets["expired"]["count"],
            "expired_qty": buckets["expired"]["qty"],
            "expiring_30d": buckets["expiring_30d"]["count"],
            "expiring_30d_qty": buckets["expiring_30d"]["qty"],
            "expiring_90d": buckets["expiring_90d"]["count"],
            "expiring_90d_qty": buckets["expiring_90d"]["qty"],
            "expiring_180d": buckets["expiring_180d"]["count"],
            "expiring_180d_qty": buckets["expiring_180d"]["qty"],
            "healthy": buckets["healthy"]["count"],
            "near_90d_total": buckets["expiring_30d"]["count"] + buckets["expiring_90d"]["count"],
        },
        "by_store": sorted(store_stats.values(), key=lambda x: (-(x["expired"] + x["near_90d"]), x["store_name"])),
        "items": items[:_MAX_EXPIRY_ITEMS],
    }


def query_preinvoice_shortage(
    connection,
    scopes: list[str],
    date_from: date,
    date_to: date,
    *,
    include_customer: bool = False,
) -> dict[str, Any]:
    """Read-only Karamad query comparing open requests against current sellable branch stock."""
    branch_ids = sorted({int(s[2:]) for s in scopes if _SCOPE_RE.match(s)})
    if not branch_ids:
        raise ValueError("No valid Karamad scopes supplied")
    marks = ",".join("?" for _ in branch_ids)
    cur = connection.cursor()
    try:
        cur.execute(
            f"SELECT ID, Name FROM dbo.tblBranch WHERE ID IN ({marks}) OPTION(MAXDOP 1)",
            branch_ids,
        )
        branches = {int(r[0]): clean_text(r[1]) for r in cur.fetchall()}

        cur.execute(
            f"""
            SELECT s.BranchRef, s.GoodsRef, SUM(s.TotalT) AS Qty
            FROM dbo.vwStockFull s WITH (NOLOCK)
            JOIN dbo.tblStore st WITH (NOLOCK) ON st.ID = s.StoreRef
            WHERE s.BranchRef IN ({marks})
              AND s.FiscalYear = (
                  SELECT TOP (1) ID FROM dbo.tblFiscalYear
                  WHERE CAST(GETDATE() AS date) BETWEEN DateStart AND DateEnd
                  ORDER BY DateStart DESC
              )
              AND ISNULL(st.IsWastage, 0) = 0
              AND st.Name NOT LIKE N'%ضایعات%' AND st.Name NOT LIKE N'%مغایرت%'
            GROUP BY s.BranchRef, s.GoodsRef
            OPTION(MAXDOP 1)
            """,
            branch_ids,
        )
        stock_rows = [
            {"branch_ref": int(r[0]), "goods_ref": int(r[1]), "sellable_qty": _float_num(r[2])}
            for r in cur.fetchall()
            if r[0] is not None and r[1] is not None
        ]

        cur.execute(
            f"""
            SELECT d.BranchRef, d.ID AS OrderID, d.Code AS OrderNo, d.DateE, d.FactorPriceP,
                   l.GoodsRef, l.TotalT, l.ReservedTotalT, l.PriceP,
                   g.Code AS GoodsCode, g.Name AS GoodsName,
                   gb.Name AS BrandName, gc.Name AS CategoryName,
                   c.Code AS CustCode, c.Name AS CustName
            FROM dbo.tblFactorD d WITH (NOLOCK)
            JOIN dbo.tblFactorDLines l WITH (NOLOCK) ON l.FactorRef = d.ID
            LEFT JOIN dbo.tblGoods g WITH (NOLOCK) ON g.ID = l.GoodsRef
            LEFT JOIN dbo.tblGoodsBrand gb WITH (NOLOCK) ON gb.ID = g.BrandRef
            LEFT JOIN dbo.tblGoodsCategory gc WITH (NOLOCK) ON gc.ID = g.CategoryRef
            LEFT JOIN dbo.tblCustomer c WITH (NOLOCK) ON c.ID = d.CustomerRef
            WHERE d.BranchRef IN ({marks})
              AND d.FactorStatus = 0
              AND d.DateE BETWEEN ? AND ?
              AND l.GoodsRef IS NOT NULL
              AND ISNULL(l.TotalT, 0) > 0
            OPTION(MAXDOP 1)
            """,
            (*branch_ids, date_from, date_to),
        )
        open_line_rows = [
            {
                "branch_ref": int(r[0]),
                "order_id": int(r[1]),
                "order_number": clean_text(r[2]),
                "date": r[3].isoformat()[:10] if hasattr(r[3], "isoformat") else str(r[3] or "")[:10],
                "order_total_rial": _float_num(r[4]),
                "goods_ref": int(r[5]),
                "qty": _float_num(r[6]),
                "reserved_qty": _float_num(r[7]),
                "line_total_rial": _float_num(r[8]),
                "goods_code": clean_text(r[9]),
                "goods_name": clean_text(r[10]),
                "brand_name": clean_text(r[11]),
                "category_name": clean_text(r[12]),
                "customer_code": clean_text(r[13]),
                "customer_name": clean_text(r[14]),
            }
            for r in cur.fetchall()
            if r[0] is not None and r[1] is not None and r[5] is not None
        ]
    finally:
        cur.close()

    return build_shortage_report(
        scopes=scopes,
        date_from=date_from,
        date_to=date_to,
        branches=branches,
        stock_rows=stock_rows,
        open_line_rows=open_line_rows,
        include_customer=include_customer,
    )


def query_rahkaran_expiry(
    connection,
    *,
    today: date | None = None,
    horizon_days: int = 180,
) -> dict[str, Any]:
    """Read-only Rahkaran query for finished-goods batch balances & expiry dates."""
    ref_today = today or datetime.now(timezone.utc).astimezone(_TEHRAN_TZ).date()
    cur = connection.cursor()
    try:
        cur.execute("SELECT TOP (1) FiscalYearID FROM GNR3.FiscalYear ORDER BY FiscalYearID DESC OPTION(MAXDOP 1)")
        fy_row = cur.fetchone()
        if not fy_row:
            return build_expiry_report(batch_rows=[], today=ref_today, horizon_days=horizon_days)
        cur_fy = int(fy_row[0])

        cur.execute(
            """
            WITH batch_bal AS (
                SELECT tf.StoreRef, tf.PartRef, tf.BatchRef,
                       SUM(CASE WHEN s.Direction = 1 THEN tf.Quantity
                                WHEN s.Direction = 2 THEN -tf.Quantity ELSE 0 END) AS qty
                FROM LGS3.InventoryVoucherItemTrackingFactor tf WITH (NOLOCK)
                JOIN LGS3.InventoryVoucherSpecification s WITH (NOLOCK)
                  ON s.InventoryVoucherSpecificationID = tf.InventoryVoucherSpecificationRef
                WHERE tf.FiscalYearRef = ?
                  AND tf.StoreRef IN (2, 3, 4, 5)
                  AND tf.BatchRef IS NOT NULL
                  AND s.TypeOfEffectOnStock = 1
                GROUP BY tf.StoreRef, tf.PartRef, tf.BatchRef
                HAVING SUM(CASE WHEN s.Direction = 1 THEN tf.Quantity
                                WHEN s.Direction = 2 THEN -tf.Quantity ELSE 0 END) > 0
            )
            SELECT st.Name AS StoreName,
                   bb.PartRef,
                   pt.Code AS PartCode,
                   pt.Name AS PartName,
                   b.Number AS BatchNumber,
                   bb.qty,
                   expc.CharacteristicValue AS ExpiryRaw,
                   prodc.CharacteristicValue AS ProdRaw
            FROM batch_bal bb
            JOIN LGS3.Store st WITH (NOLOCK) ON st.StoreID = bb.StoreRef
            JOIN LGS3.Part pt WITH (NOLOCK) ON pt.PartID = bb.PartRef
            JOIN LGS3.Batch b WITH (NOLOCK) ON b.BatchID = bb.BatchRef
            LEFT JOIN LGS3.BatchCharacteristic expc WITH (NOLOCK)
              ON expc.BatchRef = bb.BatchRef AND expc.CharacteristicRef = 1
            LEFT JOIN LGS3.BatchCharacteristic prodc WITH (NOLOCK)
              ON prodc.BatchRef = bb.BatchRef AND prodc.CharacteristicRef = 2
            OPTION(MAXDOP 1)
            """,
            (cur_fy,),
        )
        batch_rows = [
            {
                "store_name": clean_text(r[0]),
                "part_ref": int(r[1]),
                "part_code": clean_text(r[2]),
                "part_name": clean_text(r[3]),
                "batch_number": clean_text(r[4]),
                "qty": _float_num(r[5]),
                "expiry_raw": r[6],
                "prod_raw": r[7],
            }
            for r in cur.fetchall()
            if r[1] is not None
        ]
    finally:
        cur.close()

    return build_expiry_report(batch_rows=batch_rows, today=ref_today, horizon_days=horizon_days)


def query_stock_watch(
    kconn,
    scopes: list[str],
    date_from: date,
    date_to: date,
    *,
    horizon_days: int = 180,
    include_customer: bool = False,
    rconn=None,
    expiry_status: str = "not_enabled",
) -> dict[str, Any]:
    """Combine Karamad pre-invoice shortage watch and optional Rahkaran factory batch expiry."""
    shortage = query_preinvoice_shortage(
        kconn, scopes, date_from, date_to, include_customer=include_customer
    )
    if rconn is not None:
        expiry = query_rahkaran_expiry(rconn, horizon_days=horizon_days)
    else:
        expiry = {
            "status": expiry_status,
            "horizon_days": horizon_days,
            "summary": None,
            "by_store": [],
            "items": [],
        }

    return {
        "shortage": shortage,
        "expiry": expiry,
        "provenance": {
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "horizon_days": horizon_days,
            "include_customer": include_customer,
            "karamad_expiry_note": (
                "در کارآمد ستون تاریخ انقضای کالاهای شعب فعلاً ثبت نشده (۰ ردیف پر)؛ پایش انقضا از بچ‌های مثبت انبار محصول کارخانه در راهکاران خوانده می‌شود."
            ),
            "shortage_note": (
                "تقاضای تجمیعی درخواست‌های باز (بدون ضایعات/مغایرت) با موجودی قابل‌فروش شعبه مقایسه می‌شود؛ اگر دو درخواست به‌تنهایی زیر موجودی باشند اما جمعشان از موجودی بگذرد، هشدار رقابت ثبت می‌شود."
            ),
        },
    }
