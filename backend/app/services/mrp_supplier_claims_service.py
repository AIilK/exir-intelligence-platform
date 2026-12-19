"""Read-only Rahkaran service for MRP supplier claims (open proformas/orders & prepayments)."""

from __future__ import annotations

import threading
import time
from datetime import date, datetime
from typing import Any

from sqlalchemy import text

from app.services.supplier_prepayments_service import (
    SupplierPrepaymentsService,
    _as_date,
    _t,
)
from app.utils.jalali import format_jalali_date

CACHE_SECONDS = 300
JALALI_1405_START = date(2026, 3, 21)
_DIGIT_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك\u200c", "01234567890123456789یک ")

_cache: dict[Any, tuple[float, Any]] = {}
_lock = threading.Lock()


def _norm_sup(name: Any) -> str:
    """Normalize supplier names across Rahkaran tables and mrp_data.json."""
    s = str(name or "").translate(_DIGIT_TRANS).lower()
    return " ".join(s.split()).strip()


def _norm_doc_no(num: Any) -> str:
    return _t(num).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))


def _safe_float(val: Any) -> float:
    try:
        return float(val or 0.0)
    except (TypeError, ValueError):
        return 0.0


class MrpSupplierClaimsService:
    """Aggregates open proformas/orders (PRC3) and supplier prepayments (511002) for MRP."""

    def __init__(self, engine=None):
        self._engine = engine

    @property
    def engine(self):
        if self._engine is None:
            from app.database.sqlserver import get_sqlserver_engine
            self._engine = get_sqlserver_engine()
        return self._engine

    def _cached(self, key: Any, build, refresh: bool = False):
        if self._engine is None:
            with _lock:
                hit = _cache.get(key)
                if hit and not refresh and time.time() - hit[0] < CACHE_SECONDS:
                    return hit[1]
        value = build()
        if self._engine is None:
            with _lock:
                _cache[key] = (time.time(), value)
        return value

    def _fetch_pending_procurement(self) -> list[dict[str, Any]]:
        """Query undelivered PRC3.Quotation & PRC3.[Order] items from Jalali year 1405 onwards (1405/01/01+) and deduplicate."""
        with self.engine.connect() as c:
            q_rows = c.execute(text("""
                SELECT q.QuotationID,
                       q.Number AS QuotationNumber,
                       q.QuotationDate,
                       q.State AS QState,
                       q.SupplierRef AS SupplierID,
                       LTRIM(RTRIM(COALESCE(NULLIF(p.CompanyName, N''), NULLIF(p.FullName, N''), N'نامشخص'))) AS SupplierName,
                       dl.Code AS DLCode,
                       pt.Code AS PartCode,
                       LTRIM(RTRIM(ISNULL(pt.Name, N''))) AS PartName,
                       LTRIM(RTRIM(ISNULL(un.Name, N'عدد'))) AS UnitName,
                       qi.PurchaseRequestItemRef AS PRItemID,
                       CAST(qi.MajorUnitQuantity AS float) AS Qty,
                       CAST(ISNULL(qi.Fee, 0) AS float) AS Fee,
                       CAST(ISNULL(qi.NetPrice, 0) AS float) AS NetPrice,
                       ISNULL(d1.DelivQty, 0) + ISNULL(d2.DelivQty, 0) AS DeliveredQty,
                       ord.OrderID,
                       ord.OrderNumber,
                       ord.OrderDate
                FROM PRC3.Quotation q
                JOIN PRC3.QuotationItem qi ON qi.QuotationRef = q.QuotationID
                JOIN PRC3.Supplier s ON s.SupplierID = q.SupplierRef
                JOIN GNR3.Party p ON p.PartyID = s.PartyRef
                LEFT JOIN FIN3.DL dl ON dl.ReferenceID = p.PartyID
                LEFT JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = qi.PurchaseItemRef
                LEFT JOIN LGS3.Part pt ON pt.PartID = pi.PartRef
                LEFT JOIN GNR3.Unit un ON un.UnitID = COALESCE(qi.UnitRef, pt.MajorUnitRef)
                OUTER APPLY (
                    SELECT CAST(ISNULL(SUM(di.MajorUnitQuantity), 0) AS float) AS DelivQty
                    FROM PRC3.DeliveryItem di
                    WHERE qi.PurchaseRequestItemRef IS NOT NULL
                      AND di.PurchaseRequestItemRef = qi.PurchaseRequestItemRef
                      AND ISNULL(di.State, 1) NOT IN (5, 6)
                ) d1
                OUTER APPLY (
                    SELECT CAST(ISNULL(SUM(ddi.MajorUnitQuantity), 0) AS float) AS DelivQty
                    FROM PRC3.DirectDeliveryReceiptItem ddi
                    WHERE qi.PurchaseRequestItemRef IS NOT NULL
                      AND ddi.PurchaseRequestItemRef = qi.PurchaseRequestItemRef
                      AND ISNULL(ddi.State, 1) NOT IN (5, 6)
                ) d2
                OUTER APPLY (
                    SELECT TOP 1 o.OrderID, o.Number AS OrderNumber, o.OrderDate
                    FROM PRC3.OrderItem oi
                    JOIN PRC3.[Order] o ON o.OrderID = oi.OrderRef
                    WHERE qi.PurchaseRequestItemRef IS NOT NULL
                      AND oi.PurchaseRequestItemRef = qi.PurchaseRequestItemRef
                      AND COALESCE(oi.SupplierRef, o.SupplierRef) = q.SupplierRef
                    ORDER BY o.OrderDate DESC, o.OrderID DESC
                ) ord
                WHERE q.QuotationDate >= :start_date
                  AND q.State IN (3, 8)
                  AND qi.MajorUnitQuantity > ISNULL(d1.DelivQty, 0) + ISNULL(d2.DelivQty, 0) + 0.0001
                ORDER BY q.QuotationDate DESC, q.QuotationID DESC
            """), {"start_date": JALALI_1405_START}).mappings().all()

            o_rows = c.execute(text("""
                SELECT o.OrderID,
                       o.Number AS OrderNumber,
                       o.OrderDate,
                       o.State AS OState,
                       oi.State AS OIState,
                       COALESCE(oi.SupplierRef, o.SupplierRef) AS SupplierID,
                       LTRIM(RTRIM(COALESCE(NULLIF(p.CompanyName, N''), NULLIF(p.FullName, N''), N'نامشخص'))) AS SupplierName,
                       dl.Code AS DLCode,
                       pt.Code AS PartCode,
                       LTRIM(RTRIM(ISNULL(pt.Name, N''))) AS PartName,
                       LTRIM(RTRIM(ISNULL(un.Name, N'عدد'))) AS UnitName,
                       oi.PurchaseRequestItemRef AS PRItemID,
                       CAST(oi.MajorUnitQuantity AS float) AS Qty,
                       CAST(ISNULL(oi.Fee, 0) AS float) AS Fee,
                       CAST(ISNULL(oi.NetPrice, 0) AS float) AS NetPrice,
                       ISNULL(d.DelivQty, 0) AS DeliveredQty
                FROM PRC3.[Order] o
                JOIN PRC3.OrderItem oi ON oi.OrderRef = o.OrderID
                JOIN PRC3.Supplier s ON s.SupplierID = COALESCE(oi.SupplierRef, o.SupplierRef)
                JOIN GNR3.Party p ON p.PartyID = s.PartyRef
                LEFT JOIN FIN3.DL dl ON dl.ReferenceID = p.PartyID
                LEFT JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = oi.PurchaseItemRef
                LEFT JOIN LGS3.Part pt ON pt.PartID = pi.PartRef
                LEFT JOIN GNR3.Unit un ON un.UnitID = COALESCE(oi.UnitRef, pt.MajorUnitRef)
                OUTER APPLY (
                    SELECT CAST(ISNULL(SUM(di.MajorUnitQuantity), 0) AS float) AS DelivQty
                    FROM PRC3.DeliveryItem di
                    WHERE di.ReferenceType = 1
                      AND di.ReferenceRef = oi.OrderItemID
                      AND ISNULL(di.State, 1) NOT IN (5, 6)
                ) d
                WHERE o.OrderDate >= :start_date
                  AND o.State IN (3, 4)
                  AND oi.MajorUnitQuantity > ISNULL(d.DelivQty, 0) + 0.0001
                ORDER BY o.OrderDate DESC, o.OrderID DESC
            """), {"start_date": JALALI_1405_START}).mappings().all()

        merged: dict[tuple[Any, ...], dict[str, Any]] = {}

        for r in q_rows:
            sup_id = int(r["SupplierID"])
            part_code = _t(r["PartCode"])
            pr_item_id = int(r["PRItemID"]) if r["PRItemID"] is not None else None
            qty = _safe_float(r["Qty"])
            deliv = _safe_float(r["DeliveredQty"])
            rem = max(0.0, qty - deliv)
            if rem <= 0.0001:
                continue
            fee = _safe_float(r["Fee"])
            net_price = _safe_float(r["NetPrice"])
            has_real_price = fee > 10.0 and net_price > 0
            q_date = _as_date(r["QuotationDate"])
            if q_date is not None and q_date < JALALI_1405_START:
                continue
            o_date = _as_date(r["OrderDate"])

            key = (
                ("pr", sup_id, pr_item_id, part_code)
                if pr_item_id is not None
                else ("q", sup_id, int(r["QuotationID"]), part_code)
            )
            status_label = "تحویل ناقص" if deliv > 0 else ("سفارش‌شده · منتظر تحویل" if r["OrderNumber"] else "پیش‌فاکتور ثبت‌شده")
            existing = merged.get(key)
            if existing is None:
                merged[key] = {
                    "source_type": "quotation_and_order" if r["OrderNumber"] else "quotation",
                    "supplier_id": sup_id,
                    "supplier_name": _t(r["SupplierName"]),
                    "dl_code": _t(r["DLCode"]),
                    "part_code": part_code,
                    "part_name": _t(r["PartName"]),
                    "unit": _t(r["UnitName"]) or "عدد",
                    "quotation_no": _t(r["QuotationNumber"]),
                    "quotation_date": q_date.isoformat() if q_date else "",
                    "quotation_date_jalali": format_jalali_date(q_date) or "",
                    "order_no": _t(r["OrderNumber"]),
                    "order_date": o_date.isoformat() if o_date else "",
                    "order_date_jalali": format_jalali_date(o_date) or "",
                    "ordered_qty": round(qty, 2),
                    "delivered_qty": round(deliv, 2),
                    "remaining_qty": round(rem, 2),
                    "fee_rial": round(fee, 2) if has_real_price else 0.0,
                    "net_price_rial": round(net_price, 0) if has_real_price else 0.0,
                    "net_price_toman": round(net_price / 10.0, 0) if has_real_price else 0.0,
                    "has_real_price": has_real_price,
                    "status_label": status_label,
                    "prepaid_matched": False,
                    "_sort_date": (q_date or o_date or date.min).isoformat(),
                }
            else:
                if qty > existing["ordered_qty"]:
                    existing["ordered_qty"] = round(qty, 2)
                    existing["remaining_qty"] = round(max(0.0, qty - existing["delivered_qty"]), 2)
                if not existing["quotation_no"] and r["QuotationNumber"]:
                    existing["quotation_no"] = _t(r["QuotationNumber"])
                    existing["quotation_date_jalali"] = format_jalali_date(q_date) or ""
                if has_real_price and not existing["has_real_price"]:
                    existing["fee_rial"] = round(fee, 2)
                    existing["net_price_rial"] = round(net_price, 0)
                    existing["net_price_toman"] = round(net_price / 10.0, 0)
                    existing["has_real_price"] = True

        for r in o_rows:
            sup_id = int(r["SupplierID"])
            part_code = _t(r["PartCode"])
            pr_item_id = int(r["PRItemID"]) if r["PRItemID"] is not None else None
            qty = _safe_float(r["Qty"])
            deliv = _safe_float(r["DeliveredQty"])
            rem = max(0.0, qty - deliv)
            if rem <= 0.0001:
                continue
            fee = _safe_float(r["Fee"])
            net_price = _safe_float(r["NetPrice"])
            has_real_price = fee > 10.0 and net_price > 0
            o_date = _as_date(r["OrderDate"])
            if o_date is not None and o_date < JALALI_1405_START:
                continue

            key = (
                ("pr", sup_id, pr_item_id, part_code)
                if pr_item_id is not None
                else ("o", sup_id, int(r["OrderID"]), part_code)
            )
            existing = merged.get(key)
            if existing is None:
                merged[key] = {
                    "source_type": "order",
                    "supplier_id": sup_id,
                    "supplier_name": _t(r["SupplierName"]),
                    "dl_code": _t(r["DLCode"]),
                    "part_code": part_code,
                    "part_name": _t(r["PartName"]),
                    "unit": _t(r["UnitName"]) or "عدد",
                    "quotation_no": "",
                    "quotation_date": "",
                    "quotation_date_jalali": "",
                    "order_no": _t(r["OrderNumber"]),
                    "order_date": o_date.isoformat() if o_date else "",
                    "order_date_jalali": format_jalali_date(o_date) or "",
                    "ordered_qty": round(qty, 2),
                    "delivered_qty": round(deliv, 2),
                    "remaining_qty": round(rem, 2),
                    "fee_rial": round(fee, 2) if has_real_price else 0.0,
                    "net_price_rial": round(net_price, 0) if has_real_price else 0.0,
                    "net_price_toman": round(net_price / 10.0, 0) if has_real_price else 0.0,
                    "has_real_price": has_real_price,
                    "status_label": "تحویل ناقص" if deliv > 0 else "سفارش باز",
                    "prepaid_matched": False,
                    "_sort_date": (o_date or date.min).isoformat(),
                }
            else:
                existing["source_type"] = "quotation_and_order"
                existing["order_no"] = _t(r["OrderNumber"])
                existing["order_date"] = o_date.isoformat() if o_date else ""
                existing["order_date_jalali"] = format_jalali_date(o_date) or ""
                # Use higher ordered qty (e.g. newer quotation vs older partial order) and actual order delivery
                best_qty = max(existing["ordered_qty"], qty)
                best_deliv = max(existing["delivered_qty"], deliv) if deliv > 0 else existing["delivered_qty"]
                existing["ordered_qty"] = round(best_qty, 2)
                existing["delivered_qty"] = round(best_deliv, 2)
                existing["remaining_qty"] = round(max(0.0, best_qty - best_deliv), 2)
                existing["status_label"] = "تحویل ناقص" if best_deliv > 0 else "سفارش‌شده · منتظر تحویل"
                if has_real_price and not existing["has_real_price"]:
                    existing["fee_rial"] = round(fee, 2)
                    existing["net_price_rial"] = round(net_price, 0)
                    existing["net_price_toman"] = round(net_price / 10.0, 0)
                    existing["has_real_price"] = True

        items = [v for v in merged.values() if v["remaining_qty"] > 0.0001]
        items.sort(key=lambda x: (x["_sort_date"], x["remaining_qty"]), reverse=True)
        return items

    def _get_pending_dataset(self, refresh: bool = False) -> list[dict[str, Any]]:
        return self._cached("pending_procurement_1405", self._fetch_pending_procurement, refresh=refresh)

    def get_all_supplier_claims_summary(self, refresh: bool = False) -> dict[str, dict[str, Any]]:
        """Summary keyed by normalized supplier name: open proforma/order counts + 511002 prepayments."""
        def _build():
            pending_items = self._get_pending_dataset(refresh=refresh)
            prep_svc = SupplierPrepaymentsService(engine=self._engine)
            dom = prep_svc.domestic(only_prepaid=True, refresh=refresh)

            summary: dict[str, dict[str, Any]] = {}
            by_sup_id: dict[int, str] = {}

            for it in pending_items:
                norm_name = _norm_sup(it["supplier_name"])
                if not norm_name:
                    continue
                entry = summary.setdefault(norm_name, {
                    "supplier_name": it["supplier_name"],
                    "supplier_id": it["supplier_id"],
                    "dl_code": it["dl_code"],
                    "open_proforma_items_count": 0,
                    "open_proforma_qty_total": 0.0,
                    "prepayment_balance_rial": 0.0,
                    "prepayment_balance_toman": 0.0,
                    "paid_proforma_count": 0,
                    "open_cheque_count": 0,
                    "open_cheque_rial": 0.0,
                    "prepayment_status_label": "",
                })
                entry["open_proforma_items_count"] += 1
                entry["open_proforma_qty_total"] = round(entry["open_proforma_qty_total"] + float(it["remaining_qty"]), 2)
                if it.get("supplier_id") is not None:
                    by_sup_id[int(it["supplier_id"])] = norm_name

            for sup in dom.get("suppliers", []):
                sname = _t(sup.get("supplier_name"))
                norm_name = _norm_sup(sname)
                sid = sup.get("supplier_id")
                target_key = by_sup_id.get(int(sid)) if (sid is not None and int(sid) in by_sup_id) else norm_name
                if not target_key:
                    continue
                entry = summary.setdefault(target_key, {
                    "supplier_name": sname,
                    "supplier_id": sid,
                    "dl_code": _t(sup.get("dl_code")),
                    "open_proforma_items_count": 0,
                    "open_proforma_qty_total": 0.0,
                    "prepayment_balance_rial": 0.0,
                    "prepayment_balance_toman": 0.0,
                    "paid_proforma_count": 0,
                    "open_cheque_count": 0,
                    "open_cheque_rial": 0.0,
                    "prepayment_status_label": "",
                })
                bal_rial = max(0.0, float(sup.get("balance_rial") or 0.0))
                entry["dl_code"] = entry["dl_code"] or _t(sup.get("dl_code"))
                entry["prepayment_balance_rial"] = bal_rial
                entry["prepayment_balance_toman"] = round(bal_rial / 10.0, 0)
                entry["paid_proforma_count"] = len(sup.get("proforma_refs") or [])
                entry["open_cheque_count"] = int(sup.get("open_cheque_count") or 0)
                entry["open_cheque_rial"] = float(sup.get("open_cheque_rial") or 0.0)
                entry["prepayment_status_label"] = _t(sup.get("status_label"))

            return summary

        return self._cached("all_supplier_claims_summary", _build, refresh=refresh)

    def _resolve_dl_code(self, supplier_name: str, summary_entry: dict[str, Any] | None) -> str:
        if summary_entry and summary_entry.get("dl_code"):
            return str(summary_entry["dl_code"])
        needle = _norm_sup(supplier_name)
        if not needle:
            return ""
        with self.engine.connect() as c:
            rows = c.execute(text("""
                SELECT dl.Code AS DLCode,
                       LTRIM(RTRIM(COALESCE(NULLIF(p.CompanyName, N''), NULLIF(p.FullName, N''), dl.Title, N''))) AS Name
                FROM FIN3.DL dl
                LEFT JOIN GNR3.Party p ON p.PartyID = dl.ReferenceID
                WHERE dl.Code IS NOT NULL
                  AND (dl.Title LIKE :like_q OR p.CompanyName LIKE :like_q OR p.FullName LIKE :like_q)
            """), {"like_q": f"%{_t(supplier_name)[:20]}%"}).mappings().all()
        for r in rows:
            if _norm_sup(r["Name"]) == needle:
                return _t(r["DLCode"])
        return _t(rows[0]["DLCode"]) if rows else ""

    def get_supplier_claims_detail(self, supplier_name: str, refresh: bool = False) -> dict[str, Any]:
        """Full supplier claims: undelivered proformas/orders + paid proformas & prepayments."""
        needle = _norm_sup(supplier_name)
        if not needle:
            return {
                "available": False,
                "supplier_name": supplier_name,
                "dl_code": "",
                "financial": None,
                "pending_items": [],
                "pending_items_count": 0,
                "paid_proformas": [],
                "paid_proformas_count": 0,
                "recent_payments": [],
                "open_cheques": [],
            }

        summary_map = self.get_all_supplier_claims_summary(refresh=refresh)
        summary_entry = summary_map.get(needle)
        if summary_entry is None:
            summary_entry = next(
                (v for k, v in summary_map.items() if needle in k or k in needle),
                None,
            )

        all_pending = self._get_pending_dataset(refresh=refresh)
        pending_items = [
            {k: v for k, v in it.items() if not k.startswith("_")}
            for it in all_pending
            if _norm_sup(it["supplier_name"]) == needle
            or (summary_entry and summary_entry.get("supplier_id") and it.get("supplier_id") == summary_entry.get("supplier_id"))
        ]

        dl_code = self._resolve_dl_code(supplier_name, summary_entry)
        financial = None
        paid_proformas: list[dict[str, Any]] = []
        recent_payments: list[dict[str, Any]] = []
        open_cheques: list[dict[str, Any]] = []

        if dl_code:
            prep_svc = SupplierPrepaymentsService(engine=self._engine)
            detail = self._cached(
                ("domestic_detail", dl_code),
                lambda: prep_svc.domestic_detail(dl_code),
                refresh=refresh,
            )
            sup_fin = detail.get("supplier") or {}
            payments = detail.get("payments") or []
            cheques = detail.get("cheques") or []
            bal_rial = float(sup_fin.get("balance_rial") or 0.0)
            open_chqs = [ch for ch in cheques if ch.get("is_open")]
            open_chq_rial = sum(float(ch.get("amount_rial") or 0.0) for ch in open_chqs)

            financial = {
                "dl_code": dl_code,
                "supplier_id": sup_fin.get("supplier_id"),
                "debit_rial": float(sup_fin.get("debit_rial") or 0.0),
                "credit_rial": float(sup_fin.get("credit_rial") or 0.0),
                "balance_rial": bal_rial,
                "balance_toman": round(max(0.0, bal_rial) / 10.0, 0),
                "open_cheque_count": len(open_chqs),
                "open_cheque_rial": open_chq_rial,
                "open_cheque_toman": round(open_chq_rial / 10.0, 0),
                "status_label": (summary_entry or {}).get("prepayment_status_label") or ("مانده پیش‌پرداخت باز" if bal_rial > 0 else "تسویه / بدون مانده"),
            }

            # Map proforma_no -> latest payment/cheque jalali date
            pf_last_date: dict[str, str] = {}
            for p in payments:
                dt = str(p.get("date_jalali") or "")
                for ref in (p.get("proforma_refs") or ["بدون شماره پیش‌فاکتور"]):
                    if dt > pf_last_date.get(ref, ""):
                        pf_last_date[ref] = dt
            for ch in cheques:
                dt = str(ch.get("agreement_date_jalali") or ch.get("due_date_jalali") or "")
                for ref in (ch.get("proforma_refs") or ["بدون شماره پیش‌فاکتور"]):
                    if dt > pf_last_date.get(ref, ""):
                        pf_last_date[ref] = dt

            paid_pf_set: set[str] = set()
            for pf in detail.get("proformas") or []:
                pno = str(pf.get("proforma_no") or "")
                if pno and pno != "بدون شماره پیش‌فاکتور":
                    paid_pf_set.add(_norm_doc_no(pno))
                p_rial = float(pf.get("payment_rial") or 0.0)
                c_rial = float(pf.get("cheque_rial") or 0.0)
                tot_rial = p_rial + c_rial
                paid_proformas.append({
                    "proforma_no": pno,
                    "last_date_jalali": pf_last_date.get(pno, ""),
                    "payment_count": int(pf.get("payment_count") or 0),
                    "payment_rial": p_rial,
                    "payment_toman": round(p_rial / 10.0, 0),
                    "cheque_count": int(pf.get("cheque_count") or 0),
                    "open_cheque_count": int(pf.get("open_cheque_count") or 0),
                    "cheque_rial": c_rial,
                    "cheque_toman": round(c_rial / 10.0, 0),
                    "total_paid_rial": tot_rial,
                    "total_paid_toman": round(tot_rial / 10.0, 0),
                    "matched_quotation": pf.get("matched_quotation"),
                    "matched_order": pf.get("matched_order"),
                    "matched_invoice": pf.get("matched_invoice"),
                    "sample_descriptions": pf.get("sample_descriptions") or [],
                })

            for it in pending_items:
                qno = _norm_doc_no(it.get("quotation_no"))
                ono = _norm_doc_no(it.get("order_no"))
                if (qno and qno in paid_pf_set) or (ono and ono in paid_pf_set):
                    it["prepaid_matched"] = True

            recent_payments = [
                {
                    "number": p.get("number") or "",
                    "date_jalali": p.get("date_jalali") or "",
                    "amount_rial": float(p.get("amount_rial") or 0.0),
                    "amount_toman": round(float(p.get("amount_rial") or 0.0) / 10.0, 0),
                    "proforma_refs": p.get("proforma_refs") or [],
                    "description": p.get("description") or "",
                }
                for p in payments[:15]
            ]
            open_cheques = [
                {
                    "serial_number": ch.get("serial_number") or "",
                    "due_date_jalali": ch.get("due_date_jalali") or "",
                    "bank_name": ch.get("bank_name") or "",
                    "amount_rial": float(ch.get("amount_rial") or 0.0),
                    "amount_toman": round(float(ch.get("amount_rial") or 0.0) / 10.0, 0),
                    "proforma_refs": ch.get("proforma_refs") or [],
                    "description": ch.get("description") or "",
                }
                for ch in open_chqs[:15]
            ]

        return {
            "available": True,
            "supplier_name": (summary_entry or {}).get("supplier_name") or supplier_name,
            "dl_code": dl_code,
            "financial": financial,
            "pending_items": pending_items,
            "pending_items_count": len(pending_items),
            "paid_proformas": paid_proformas,
            "paid_proformas_count": len(paid_proformas),
            "recent_payments": recent_payments,
            "open_cheques": open_cheques,
        }


_default_service = MrpSupplierClaimsService()


def get_all_supplier_claims_summary(refresh: bool = False) -> dict[str, dict[str, Any]]:
    try:
        return _default_service.get_all_supplier_claims_summary(refresh=refresh)
    except Exception:
        return {}


def get_supplier_claims_detail(supplier_name: str, refresh: bool = False) -> dict[str, Any]:
    try:
        return _default_service.get_supplier_claims_detail(supplier_name, refresh=refresh)
    except Exception as exc:
        return {
            "available": False,
            "error": str(exc),
            "supplier_name": supplier_name,
            "dl_code": "",
            "financial": None,
            "pending_items": [],
            "pending_items_count": 0,
            "paid_proformas": [],
            "paid_proformas_count": 0,
            "recent_payments": [],
            "open_cheques": [],
        }
