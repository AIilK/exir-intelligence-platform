"""ردیابی حواله‌های فروش هیبریدها:
حواله فروش راهکاران (SLS3.[Order]) ← فاکتور فروش راهکاران ← ثبت خرید در کارآمد.

منابع فقط‌خواندنی:
- راهکاران: SLS3.[Order]، SLS3.OrderItemProductDetail، LGS3.Part،
  LGS3.IssuePermit + IssuePermitItem، LGS3.InventoryVoucherItem،
  SLS3.PartInvoicePermit، SLS3.ProductInvoicePermit، SLS3.Invoice + InvoiceItem.
- کارآمد: dbo.vwFactorKLinesFull (فاکتور خرید شعب هیبرید).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from io import BytesIO
import re
import threading
import time
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import text

from app.services.hybrid_invoice_reconciliation_service import (
    DEFAULT_FROM_DATE,
    _as_date,
    _clean_code,
    _clean_text,
    _is_excluded_karamad_invoice,
    normalize_region,
)
from app.utils.jalali import format_jalali_date

CACHE_SECONDS = 300

_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

ORDER_STATE_LABELS: dict[int, str] = {
    1: "ثبت‌شده",
    2: "تأییدشده",
    3: "در حال استفاده",
    4: "بسته",
    5: "معلق",
}

MATCH_LABELS: dict[str, str] = {
    "order_or_voucher_no": "شماره حواله",
    "invoice_no": "شماره فاکتور فروش",
    "amount_region": "مبلغ و منطقه",
    "qty_region": "تعداد و منطقه",
}

STATUS_LABELS: dict[str, str] = {
    "complete": "تکمیل‌شده",
    "no_karamad": "ثبت‌نشده در کارآمد",
    "no_invoice": "بدون فاکتور فروش",
    "pending_both": "بدون فاکتور و کارآمد",
}

_cache: dict[tuple[Any, ...], tuple[float, Any]] = {}
_lock = threading.Lock()


def _extract_nums(value: Any) -> list[str]:
    """استخراج اعداد ۴ تا ۷ رقمی (حواله/فاکتور) با یکسان‌سازی ارقام فارسی و عربی."""
    s = str(value or "").translate(_PERSIAN_DIGITS)
    return [x.lstrip("0") or "0" for x in re.findall(r"\d{4,7}", s)]


def _norm_doc_no(value: Any) -> str:
    s = str(value or "").translate(_PERSIAN_DIGITS).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    if s.isdigit():
        return s.lstrip("0") or "0"
    return s.upper()


def _parse_iso_date(value: str | None, fallback: str) -> date:
    raw = (value or fallback).strip()
    return date.fromisoformat(raw[:10])


class HybridExitVoucherTrackingService:
    """سرویس ردیابی چرخه حواله فروش هیبریدها بین راهکاران و کارآمد + ریز SKU هر حواله."""

    def __init__(self, rahkaran_engine=None, karamad_engine=None):
        self._rahkaran = rahkaran_engine
        self._karamad = karamad_engine

    @property
    def rahkaran(self):
        if self._rahkaran is None:
            from app.database.sqlserver import get_sqlserver_engine
            self._rahkaran = get_sqlserver_engine()
        return self._rahkaran

    @property
    def karamad(self):
        if self._karamad is None:
            from app.database.karamad_sqlserver import get_karamad_sqlserver_engine
            self._karamad = get_karamad_sqlserver_engine()
        return self._karamad

    @staticmethod
    def _clear_cache() -> None:
        with _lock:
            _cache.clear()

    def _fetch_data(self, from_date: str, to_date: str | None) -> dict[str, Any]:
        from_d = _parse_iso_date(from_date, DEFAULT_FROM_DATE)
        lookback_date = (from_d - timedelta(days=7)).isoformat()

        o_date_filter = "o.Date >= :from_date" + (" AND o.Date <= :to_date" if to_date else "")
        params_o: dict[str, Any] = {"from_date": from_date}
        if to_date:
            params_o["to_date"] = to_date

        with self.rahkaran.connect() as c:
            orders = c.execute(
                text(f"""
                    SELECT o.OrderID,
                           o.Number AS OrderNo,
                           CAST(o.Date AS date) AS OrderDate,
                           o.State AS OrderState,
                           o.Description AS OrderDesc,
                           p.FullName AS CustName,
                           st.Name AS StoreName,
                           ISNULL((
                               SELECT COUNT(*)
                               FROM SLS3.OrderItemProductDetail d
                               WHERE d.OrderRef = o.OrderID
                           ), 0) AS SkuCount,
                           ISNULL((
                               SELECT SUM(d.MajorUnitQuantity)
                               FROM SLS3.OrderItemProductDetail d
                               WHERE d.OrderRef = o.OrderID
                           ), 0) AS OrderedQty
                    FROM SLS3.[Order] o
                    JOIN SLS3.Customer cu ON cu.CustomerID = o.CustomerRef
                    JOIN GNR3.Party p ON p.PartyID = cu.PartyRef
                    LEFT JOIN LGS3.Store st ON st.StoreID = o.InventoryRef
                    WHERE {o_date_filter}
                      AND o.State <> 6
                      AND p.FullName LIKE N'%هیبرید%'
                """),
                params_o,
            ).mappings().all()

            link_rows = c.execute(
                text(f"""
                    SELECT DISTINCT ip.ReferenceRef AS OrderID,
                           v.InventoryVoucherID AS VoucherID,
                           v.Number AS VoucherNo,
                           CAST(v.Date AS date) AS VoucherDate,
                           pip.PartInvoicePermitID
                    FROM SLS3.[Order] o
                    JOIN SLS3.Customer cu ON cu.CustomerID = o.CustomerRef
                    JOIN GNR3.Party p ON p.PartyID = cu.PartyRef
                    JOIN LGS3.IssuePermit ip ON ip.ReferenceRef = o.OrderID AND ip.ReferenceType = 8
                    JOIN LGS3.IssuePermitItem ipi ON ipi.IssuePermitRef = ip.IssuePermitID
                    JOIN LGS3.InventoryVoucherItem vi ON vi.ReferenceRef = ipi.IssuePermitItemID AND vi.ReferenceType = 4
                    JOIN LGS3.vwInventoryVoucherWithAllStates v ON v.InventoryVoucherID = vi.InventoryVoucherRef
                    LEFT JOIN SLS3.PartInvoicePermit pip ON pip.ReferenceRef = vi.InventoryVoucherItemID AND pip.ReferenceType = 1
                    WHERE {o_date_filter}
                      AND o.State <> 6
                      AND p.FullName LIKE N'%هیبرید%'
                """),
                params_o,
            ).mappings().all()

            inv_rows = c.execute(
                text("""
                    SELECT i.InvoiceID,
                           i.Number AS InvNo,
                           CAST(i.Date AS date) AS InvDate,
                           i.NetPrice,
                           CAST(prod.RreferenceRefs AS nvarchar(max)) AS RefsXml
                    FROM SLS3.Invoice i
                    JOIN SLS3.InvoiceItem ii ON ii.InvoiceRef = i.InvoiceID AND ii.ReferenceType = 1
                    JOIN SLS3.ProductInvoicePermit prod ON prod.ProductInvoicePermitID = ii.ReferenceRef
                    JOIN SLS3.Customer cu ON cu.CustomerID = i.CustomerRef
                    JOIN GNR3.Party p ON p.PartyID = cu.PartyRef
                    WHERE i.Date >= :inv_from_date
                      AND i.Status IN (2, 11)
                      AND p.FullName LIKE N'%هیبرید%'
                """),
                {"inv_from_date": lookback_date},
            ).mappings().all()

        with self.karamad.connect() as c:
            kd_rows = c.execute(
                text("""
                    SELECT ID,
                           Code AS FactorCode,
                           DateE,
                           BranchCode,
                           BranchName,
                           MAX(SupplierName) AS SupplierName,
                           MAX(SupplierFactorNo) AS SupplierFactorNo,
                           MAX(Description) AS Description,
                           SUM(TotalT) AS TotalQty,
                           SUM(ISNULL(PriceP, 0)) AS NetPrice
                    FROM dbo.vwFactorKLinesFull
                    WHERE DateE >= :kd_from_date
                      AND (BranchName LIKE N'%هیبرید%' OR BranchCode = 20)
                    GROUP BY ID, Code, DateE, BranchCode, BranchName
                """),
                {"kd_from_date": lookback_date},
            ).mappings().all()

        return {
            "orders": [dict(r) for r in orders],
            "link_rows": [dict(r) for r in link_rows],
            "inv_rows": [dict(r) for r in inv_rows],
            "kd_rows": [dict(r) for r in kd_rows],
        }

    @staticmethod
    def _match_orders(data: dict[str, Any]) -> list[dict[str, Any]]:
        """تطبیق ۴مرحله‌ای یک‌به‌یک حواله‌های فروش راهکاران با فاکتور فروش و خرید کارآمد."""
        order_vouchers: dict[int, dict[str, date | None]] = defaultdict(dict)
        pip_to_order: dict[int, int] = {}
        for r in data["link_rows"]:
            oid = r.get("OrderID")
            if oid is None:
                continue
            oid_int = int(oid)
            vno = _clean_text(r.get("VoucherNo"))
            if vno:
                order_vouchers[oid_int][vno] = _as_date(r.get("VoucherDate"))
            pid = r.get("PartInvoicePermitID")
            if pid is not None:
                pip_to_order[int(pid)] = oid_int

        order_to_invs: dict[int, dict[int, tuple[str, date | None, float]]] = defaultdict(dict)
        for r in data["inv_rows"]:
            inv_id = int(r["InvoiceID"])
            inv_no = _clean_text(r["InvNo"])
            inv_date = _as_date(r["InvDate"])
            inv_net = float(r["NetPrice"] or 0)
            for pid_str in re.findall(r"<Ref>(\d+)</Ref>", str(r.get("RefsXml") or "")):
                oid = pip_to_order.get(int(pid_str))
                if oid is not None:
                    order_to_invs[oid][inv_id] = (inv_no, inv_date, inv_net)

        kd_valid: list[dict[str, Any]] = []
        kd_by_num: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in data["kd_rows"]:
            if _is_excluded_karamad_invoice(r):
                continue
            kd_date = _as_date(r["DateE"])
            if kd_date is None:
                continue
            reg = normalize_region(r["BranchName"], karamad=True, branch_code=int(r["BranchCode"]))
            item = {
                "ID": int(r["ID"]),
                "FactorCode": int(r["FactorCode"]),
                "DateE": kd_date,
                "BranchCode": int(r["BranchCode"]),
                "BranchName": _clean_text(r["BranchName"]),
                "SupplierFactorNo": _clean_text(r["SupplierFactorNo"]),
                "Description": _clean_text(r["Description"]),
                "TotalQty": float(r["TotalQty"] or 0),
                "NetPrice": float(r["NetPrice"] or 0),
                "region": reg,
            }
            kd_valid.append(item)
            nums = set(_extract_nums(item["SupplierFactorNo"]) + _extract_nums(item["Description"]))
            for n in nums:
                kd_by_num[n].append(item)

        used_kd: set[int] = set()
        results_by_oid: dict[int, dict[str, Any]] = {}
        pending_tier3: list[tuple[dict[str, Any], str, date | None, list[tuple[str, date | None, float]]]] = []

        def _pick_closest(cands: list[dict[str, Any]], ref_date: date | None) -> dict[str, Any]:
            if ref_date is None:
                return cands[0]
            return min(cands, key=lambda k: abs((k["DateE"] - ref_date).days))

        # Tier 1 & Tier 2: شماره حواله فروش/خروج و شماره فاکتور فروش
        for o in data["orders"]:
            oid = int(o["OrderID"])
            odate = _as_date(o["OrderDate"])
            reg = normalize_region(o["CustName"], karamad=False)
            invs = list(order_to_invs.get(oid, {}).values())
            invs.sort(key=lambda x: (x[1] or date.min, x[0]))

            doc_nums = [_norm_doc_no(o["OrderNo"])] + [_norm_doc_no(vno) for vno in order_vouchers.get(oid, {})]
            doc_nums = [n for n in dict.fromkeys(doc_nums) if n]

            # Tier 1: OrderNo or linked VoucherNo
            cands: list[dict[str, Any]] = []
            for dn in doc_nums:
                cands.extend([k for k in kd_by_num.get(dn, []) if k["ID"] not in used_kd and k["region"] == reg])
            if not cands:
                for dn in doc_nums:
                    cands.extend([k for k in kd_by_num.get(dn, []) if k["ID"] not in used_kd])
            if cands:
                pick = _pick_closest(cands, odate)
                used_kd.add(pick["ID"])
                results_by_oid[oid] = {"kd": pick, "method": "order_or_voucher_no", "invs": invs}
                continue

            # Tier 2: InvNo
            cands = []
            for ino, _, _ in invs:
                ino_norm = _norm_doc_no(ino)
                cands.extend([k for k in kd_by_num.get(ino_norm, []) if k["ID"] not in used_kd and k["region"] == reg])
            if not cands:
                for ino, _, _ in invs:
                    ino_norm = _norm_doc_no(ino)
                    cands.extend([k for k in kd_by_num.get(ino_norm, []) if k["ID"] not in used_kd])
            if cands:
                pick = _pick_closest(cands, odate)
                used_kd.add(pick["ID"])
                results_by_oid[oid] = {"kd": pick, "method": "invoice_no", "invs": invs}
                continue

            pending_tier3.append((o, reg, odate, invs))

        # Tier 3: مبلغ خالص و منطقه
        pending_tier4: list[tuple[dict[str, Any], str, date | None, list[tuple[str, date | None, float]]]] = []
        for o, reg, odate, invs in pending_tier3:
            oid = int(o["OrderID"])
            rk_net = sum(x[2] for x in invs)
            if rk_net > 1000 and odate is not None:
                cands = [
                    k for k in kd_valid
                    if k["ID"] not in used_kd
                    and k["region"] == reg
                    and abs(k["NetPrice"] - rk_net) <= 1000
                    and -5 <= (k["DateE"] - odate).days <= 60
                ]
                if cands:
                    pick = _pick_closest(cands, odate)
                    used_kd.add(pick["ID"])
                    results_by_oid[oid] = {"kd": pick, "method": "amount_region", "invs": invs}
                    continue
            pending_tier4.append((o, reg, odate, invs))

        # Tier 4: تعداد کل و منطقه
        for o, reg, odate, invs in pending_tier4:
            oid = int(o["OrderID"])
            rk_qty = float(o.get("OrderedQty") or 0)
            if rk_qty > 0 and odate is not None:
                cands = [
                    k for k in kd_valid
                    if k["ID"] not in used_kd
                    and k["region"] == reg
                    and abs(k["TotalQty"] - rk_qty) < 0.01
                    and -2 <= (k["DateE"] - odate).days <= 45
                ]
                if cands:
                    pick = _pick_closest(cands, odate)
                    used_kd.add(pick["ID"])
                    results_by_oid[oid] = {"kd": pick, "method": "qty_region", "invs": invs}
                    continue
            results_by_oid[oid] = {"kd": None, "method": "", "invs": invs}

        rows: list[dict[str, Any]] = []
        for o in data["orders"]:
            oid = int(o["OrderID"])
            odate = _as_date(o["OrderDate"])
            ostate = int(o.get("OrderState") or 0)
            reg = normalize_region(o["CustName"], karamad=False)
            res = results_by_oid[oid]
            invs = res["invs"]
            kd = res["kd"]
            method = res["method"]

            inv_nos = [x[0] for x in invs if x[0]]
            inv_dates = [x[1] for x in invs if x[1] is not None]
            inv_date = min(inv_dates) if inv_dates else None
            inv_net = sum(x[2] for x in invs)

            kd_date = kd["DateE"] if kd else None

            d_o_to_inv = (inv_date - odate).days if (odate and inv_date) else None
            d_o_to_kd = (kd_date - odate).days if (odate and kd_date) else None
            d_inv_to_kd = (kd_date - inv_date).days if (inv_date and kd_date) else None

            v_map = order_vouchers.get(oid, {})
            voucher_nos = sorted(v_map.keys())

            if inv_date is not None and kd_date is not None:
                status = "complete"
            elif inv_date is not None and kd_date is None:
                status = "no_karamad"
            elif inv_date is None and kd_date is not None:
                status = "no_invoice"
            else:
                status = "pending_both"

            rows.append({
                "order_id": oid,
                "order_no": _clean_text(o["OrderNo"]),
                "order_date_iso": odate.isoformat() if odate else "",
                "order_date_jalali": format_jalali_date(odate) or "",
                "order_state": ostate,
                "order_state_label": ORDER_STATE_LABELS.get(ostate, str(ostate)),
                "order_desc": _clean_text(o.get("OrderDesc")),
                "region": reg,
                "customer_name": _clean_text(o["CustName"]),
                "store_name": _clean_text(o.get("StoreName")),
                "sku_count": int(o.get("SkuCount") or 0),
                "ordered_qty": round(float(o.get("OrderedQty") or 0), 2),
                "voucher_nos": voucher_nos,
                "voucher_no_display": "، ".join(voucher_nos) if voucher_nos else "",
                "has_invoice": inv_date is not None,
                "invoice_nos": inv_nos,
                "invoice_no_display": "، ".join(inv_nos) if inv_nos else "",
                "invoice_date_iso": inv_date.isoformat() if inv_date else "",
                "invoice_date_jalali": format_jalali_date(inv_date) or "",
                "invoice_net_rial": round(inv_net),
                "has_karamad": kd is not None,
                "karamad_id": kd["ID"] if kd else None,
                "karamad_code": kd["FactorCode"] if kd else None,
                "karamad_branch": kd["BranchName"] if kd else "",
                "karamad_date_iso": kd_date.isoformat() if kd_date else "",
                "karamad_date_jalali": format_jalali_date(kd_date) or "",
                "karamad_net_rial": round(kd["NetPrice"]) if kd else 0,
                "days_order_to_invoice": d_o_to_inv,
                "days_order_to_karamad": d_o_to_kd,
                "days_invoice_to_karamad": d_inv_to_kd,
                "match_method": method,
                "match_label": MATCH_LABELS.get(method, "—"),
                "status": status,
                "status_label": STATUS_LABELS[status],
            })

        rows.sort(key=lambda r: (r["order_date_iso"], r["order_id"]), reverse=True)
        return rows

    def report(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        region: str | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        eff_from = (from_date or DEFAULT_FROM_DATE).strip()
        eff_to = to_date.strip() if to_date else None
        cache_key = (eff_from, eff_to or "")

        all_rows: list[dict[str, Any]] | None = None
        if not refresh:
            with _lock:
                cached = _cache.get(cache_key)
                if cached and (time.time() - cached[0]) < CACHE_SECONDS:
                    all_rows = cached[1]

        if all_rows is None:
            data = self._fetch_data(eff_from, eff_to)
            all_rows = self._match_orders(data)
            with _lock:
                _cache[cache_key] = (time.time(), all_rows)

        regions = sorted({r["region"] for r in all_rows if r["region"]})
        stores = sorted({r["store_name"] for r in all_rows if r["store_name"]})
        rows = [r for r in all_rows if not region or r["region"] == region]

        by_region_map: dict[str, dict[str, Any]] = {}
        for r in rows:
            reg = r["region"]
            entry = by_region_map.setdefault(
                reg,
                {
                    "region": reg,
                    "order_count": 0,
                    "with_invoice_count": 0,
                    "without_invoice_count": 0,
                    "with_karamad_count": 0,
                    "without_karamad_count": 0,
                    "_o_inv_days": [],
                    "_o_kd_days": [],
                },
            )
            entry["order_count"] += 1
            if r["has_invoice"]:
                entry["with_invoice_count"] += 1
            else:
                entry["without_invoice_count"] += 1
            if r["has_karamad"]:
                entry["with_karamad_count"] += 1
            else:
                entry["without_karamad_count"] += 1
            if r["days_order_to_invoice"] is not None:
                entry["_o_inv_days"].append(r["days_order_to_invoice"])
            if r["days_order_to_karamad"] is not None:
                entry["_o_kd_days"].append(r["days_order_to_karamad"])

        by_region: list[dict[str, Any]] = []
        for entry in by_region_map.values():
            oi = entry.pop("_o_inv_days")
            ok = entry.pop("_o_kd_days")
            oc = entry["order_count"]
            entry["avg_days_order_to_invoice"] = round(sum(oi) / len(oi), 1) if oi else None
            entry["avg_days_order_to_karamad"] = round(sum(ok) / len(ok), 1) if ok else None
            entry["karamad_percent"] = round((entry["with_karamad_count"] * 100.0) / oc, 1) if oc else 0.0
            by_region.append(entry)
        by_region.sort(key=lambda x: (-x["without_karamad_count"], -x["order_count"], x["region"]))

        all_oi = [r["days_order_to_invoice"] for r in rows if r["days_order_to_invoice"] is not None]
        all_ok = [r["days_order_to_karamad"] for r in rows if r["days_order_to_karamad"] is not None]
        total = len(rows)
        with_inv = sum(1 for r in rows if r["has_invoice"])
        with_kd = sum(1 for r in rows if r["has_karamad"])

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

        return {
            "from_date": eff_from,
            "from_date_jalali": format_jalali_date(date.fromisoformat(eff_from)) or eff_from,
            "to_date": eff_to or "",
            "generated_at_jalali": format_jalali_date(date.today()) or "",
            "summary": summary,
            "regions": regions,
            "stores": stores,
            "order_states": [{"value": k, "label": v} for k, v in ORDER_STATE_LABELS.items()],
            "by_region": by_region,
            "rows": rows,
        }

    def order_skus(self, order_id: int) -> dict[str, Any]:
        """استخراج ریز کالاها (SKU) یک حواله فروش راهکاران به همراه مقدار خارج‌شده."""
        with self.rahkaran.connect() as c:
            header = c.execute(
                text("""
                    SELECT o.OrderID,
                           o.Number AS OrderNo,
                           CAST(o.Date AS date) AS OrderDate,
                           o.State AS OrderState,
                           o.Description AS OrderDesc,
                           p.FullName AS CustName,
                           st.Name AS StoreName
                    FROM SLS3.[Order] o
                    JOIN SLS3.Customer cu ON cu.CustomerID = o.CustomerRef
                    JOIN GNR3.Party p ON p.PartyID = cu.PartyRef
                    LEFT JOIN LGS3.Store st ON st.StoreID = o.InventoryRef
                    WHERE o.OrderID = :oid
                """),
                {"oid": int(order_id)},
            ).mappings().first()
            if not header:
                raise KeyError(f"حواله فروش {order_id} یافت نشد.")

            sku_rows = c.execute(
                text("""
                    SELECT d.OrderItemProductDetailID,
                           pt.Code AS PartCode,
                           pt.Name AS PartName,
                           d.MajorUnitQuantity AS OrderedQty,
                           ISNULL(x.IssuedQty, 0) AS IssuedQty
                    FROM SLS3.OrderItemProductDetail d
                    JOIN LGS3.Part pt ON pt.PartID = d.PartRef
                    OUTER APPLY (
                        SELECT SUM(vi.MajorUnitQuantity) AS IssuedQty
                        FROM LGS3.IssuePermitItem ipi
                        JOIN LGS3.InventoryVoucherItem vi
                          ON vi.ReferenceRef = ipi.IssuePermitItemID
                         AND vi.ReferenceType = 4
                         AND vi.PartRef = ipi.PartRef
                        WHERE ipi.ReferenceRef = d.OrderItemProductDetailID
                    ) x
                    WHERE d.OrderRef = :oid
                    ORDER BY d.OrderItemProductDetailID
                """),
                {"oid": int(order_id)},
            ).mappings().all()

        skus = []
        total_ordered = 0.0
        total_issued = 0.0
        for idx, r in enumerate(sku_rows, start=1):
            oq = float(r["OrderedQty"] or 0)
            iq = float(r["IssuedQty"] or 0)
            rem = max(0.0, oq - iq)
            total_ordered += oq
            total_issued += iq
            skus.append({
                "row_no": idx,
                "detail_id": int(r["OrderItemProductDetailID"]),
                "part_code": _clean_code(r["PartCode"]),
                "part_name": _clean_text(r["PartName"]),
                "ordered_qty": round(oq, 2),
                "issued_qty": round(iq, 2),
                "remaining_qty": round(rem, 2),
            })

        odate = _as_date(header["OrderDate"])
        ostate = int(header["OrderState"] or 0)
        return {
            "order_id": int(header["OrderID"]),
            "order_no": _clean_text(header["OrderNo"]),
            "order_date_iso": odate.isoformat() if odate else "",
            "order_date_jalali": format_jalali_date(odate) or "",
            "order_state_label": ORDER_STATE_LABELS.get(ostate, str(ostate)),
            "customer_name": _clean_text(header["CustName"]),
            "region": normalize_region(header["CustName"], karamad=False),
            "store_name": _clean_text(header["StoreName"]),
            "order_desc": _clean_text(header["OrderDesc"]),
            "sku_count": len(skus),
            "total_ordered_qty": round(total_ordered, 2),
            "total_issued_qty": round(total_issued, 2),
            "total_remaining_qty": round(max(0.0, total_ordered - total_issued), 2),
            "skus": skus,
        }

    def build_excel(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
        region: str | None = None,
        refresh: bool = False,
    ) -> bytes:
        data = self.report(from_date=from_date, to_date=to_date, region=region, refresh=refresh)
        wb = Workbook()

        header_fill = PatternFill("solid", fgColor="1E3A5F")
        header_font = Font(name="Tahoma", size=10, bold=True, color="FFFFFF")
        body_font = Font(name="Tahoma", size=10)
        bold_font = Font(name="Tahoma", size=10, bold=True)
        warn_fill = PatternFill("solid", fgColor="FDECEC")
        ok_fill = PatternFill("solid", fgColor="EBF7EE")
        thin = Side(style="thin", color="D1D5DB")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        center = Alignment(horizontal="center", vertical="center")
        right = Alignment(horizontal="right", vertical="center")

        def _style_sheet(ws, headers: list[str], widths: list[int]) -> None:
            ws.views.sheetView[0].rightToLeft = True
            ws.append(headers)
            for idx, w in enumerate(widths, start=1):
                cell = ws.cell(row=1, column=idx)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = center
                cell.border = border
                ws.column_dimensions[get_column_letter(idx)].width = w
            ws.freeze_panes = "A2"

        ws1 = wb.active
        ws1.title = "خلاصه هیبریدها"
        _style_sheet(
            ws1,
            [
                "منطقه / هیبرید",
                "کل حواله فروش",
                "دارای فاکتور فروش",
                "بدون فاکتور فروش",
                "ثبت‌شده در کارآمد",
                "ثبت‌نشده در کارآمد",
                "درصد ثبت کارآمد",
                "میانگین روز (حواله←فاکتور)",
                "میانگین روز (حواله←کارآمد)",
            ],
            [24, 14, 16, 16, 16, 16, 16, 22, 22],
        )
        for item in data["by_region"]:
            ws1.append([
                item["region"],
                item["order_count"],
                item["with_invoice_count"],
                item["without_invoice_count"],
                item["with_karamad_count"],
                item["without_karamad_count"],
                f"{item['karamad_percent']}٪",
                item["avg_days_order_to_invoice"] if item["avg_days_order_to_invoice"] is not None else "—",
                item["avg_days_order_to_karamad"] if item["avg_days_order_to_karamad"] is not None else "—",
            ])
            r_idx = ws1.max_row
            for c_idx in range(1, 10):
                cell = ws1.cell(row=r_idx, column=c_idx)
                cell.font = bold_font if c_idx == 1 else body_font
                cell.alignment = right if c_idx == 1 else center
                cell.border = border
                if item["without_karamad_count"] > 0 and c_idx == 6:
                    cell.fill = warn_fill

        ws2 = wb.create_sheet("ریز حواله‌های فروش")
        _style_sheet(
            ws2,
            [
                "شماره حواله فروش",
                "تاریخ حواله فروش",
                "وضعیت حواله",
                "منطقه / هیبرید",
                "نام مشتری (راهکاران)",
                "انبار",
                "تعداد SKU",
                "مقدار کل",
                "شماره فاکتور فروش",
                "تاریخ فاکتور فروش",
                "فاصله حواله←فاکتور (روز)",
                "کد سند کارآمد",
                "تاریخ ثبت خرید کارآمد",
                "فاصله حواله←کارآمد (روز)",
                "فاصله فاکتور←کارآمد (روز)",
                "روش تطبیق",
                "وضعیت ردیابی",
            ],
            [16, 15, 14, 20, 28, 16, 11, 12, 18, 15, 18, 14, 16, 18, 18, 20, 20],
        )
        for row in data["rows"]:
            ws2.append([
                row["order_no"],
                row["order_date_jalali"],
                row["order_state_label"],
                row["region"],
                row["customer_name"],
                row["store_name"],
                row["sku_count"],
                row["ordered_qty"],
                row["invoice_no_display"] or "—",
                row["invoice_date_jalali"] or "—",
                row["days_order_to_invoice"] if row["days_order_to_invoice"] is not None else "—",
                row["karamad_code"] if row["karamad_code"] is not None else "—",
                row["karamad_date_jalali"] or "—",
                row["days_order_to_karamad"] if row["days_order_to_karamad"] is not None else "—",
                row["days_invoice_to_karamad"] if row["days_invoice_to_karamad"] is not None else "—",
                row["match_label"],
                row["status_label"],
            ])
            r_idx = ws2.max_row
            for c_idx in range(1, 18):
                cell = ws2.cell(row=r_idx, column=c_idx)
                cell.font = body_font
                cell.alignment = right if c_idx in (4, 5, 6) else center
                cell.border = border
                if c_idx == 17:
                    cell.fill = ok_fill if row["status"] == "complete" else warn_fill

        buf = BytesIO()
        wb.save(buf)
        return buf.getvalue()
