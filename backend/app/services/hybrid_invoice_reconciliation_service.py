"""تطبیق فاکتورهای فروش راهکاران به هیبریدها ↔ فاکتورهای خرید شعب هیبرید در کارآمد.

منابع فقط‌خواندنی:
- راهکاران: SLS3.Invoice + SLS3.InvoiceItem (Status IN (2, 11)، مشتریان شامل «هیبرید»)،
  SLS3.ReturnInvoice + SLS3.ReturnInvoiceItem و تعریف کالا SLS3.Product.
- کارآمد: dbo.vwFactorKLinesFull (فاکتور خرید)، dbo.vwFactorOLinesFull (برگشت از خرید)
  و dbo.tblGoods (ضریب کارتن Unity و کد مرجع SupplierSystemCode).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from io import BytesIO
import json
from pathlib import Path
import re
import threading
import time
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import text

from app.core.config import BACKEND_DIR
from app.services.hybrid_settlement_reconciliation_service import region_of
from app.utils.jalali import format_jalali_date

DEFAULT_FROM_DATE = "2026-03-21"
CACHE_SECONDS = 300
CUSTOM_MAPPING_PATH = BACKEND_DIR / "data" / "hybrid_invoice_mapping.json"

CARTON_BARCODE_MAPPINGS: dict[str, str] = {
    "1601104341": "1601104041",
    "1601104202": "1601104002",
    "1601104203": "1601104003",
    "1601104204": "1601104004",
    "1601104205": "1601104005",
    "1601104207": "1601104007",
    "1601104208": "1601104008",
    "1601104209": "1601104009",
    "1601104210": "1601104010",
    "1601104211": "1601104011",
    "1601104212": "1601104012",
    "1601104215": "1601104015",
    "1601104216": "1601104016",
    "1601104217": "1601104017",
    "1601104218": "1601104018",
    "1601104219": "1601104019",
    "1601104220": "1601104020",
    "1601104221": "1601104021",
    "1601104234": "1601104034",
    "1607101101": "1607101001",
    "1607101102": "1607101002",
    "1601101103": "1601101003",
    "1601101114": "1601101014",
    "1100501103": "1100501003",
    "1500403201": "1500403001",
    "1155003150": "1155001050",
    "1155003168": "1155001068",
}

DIFFERENT_CODE_MAPPINGS: dict[str, str] = {
    "1803001002": "1803001001",
    "1300": "1300201001",
    "1209601001": "3999601001",
    "1151203003": "1151203001",
    "1359908007": "1255404111",
    "1209911003": "1205004081",
    "1208001002": "1208001001",
    "1750203004": "1750203006",
}

REGION_DISPLAY_MAP: dict[frozenset[str], str] = {
    frozenset({"غرب", "تهران"}): "تهران غرب",
    frozenset({"شرق", "تهران"}): "تهران شرق",
    frozenset({"جنوبی", "خراسان"}): "خراسان جنوبی",
    frozenset({"شرقی", "آذربایجان"}): "آذربایجان شرقی",
    frozenset({"غربی", "آذربایجان"}): "آذربایجان غربی",
}

_cache: dict[tuple[Any, ...], tuple[float, Any]] = {}
_lock = threading.Lock()


def _clean_text(value: Any) -> str:
    text_val = str(value or "").replace("ي", "ی").replace("ك", "ک").replace("\xa0", " ").replace("‌", " ")
    return re.sub(r"\s+", " ", text_val).strip()


_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _clean_code(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    s = str(value).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def _clean_inv_no(value: Any) -> str:
    """پاک‌سازی شماره فاکتور (تبدیل ارقام فارسی/عربی به انگلیسی و حذف .0)."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    s = str(value).translate(_PERSIAN_DIGITS).translate(_ARABIC_DIGITS).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def _inv_match_key(value: Any) -> str:
    """کلید یکتای تطبیق شماره فاکتور برای Join بین راهکاران و کارآمد."""
    s = _clean_inv_no(value)
    if not s:
        return ""
    if s.isdigit():
        return s.lstrip("0") or "0"
    return s.upper()


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


TRANSFER_KEYWORDS = ("انتقال از انبار", "اتقال از انبار", "سی و سه پل", "سو و سه پل", "انتقال و اصلاح")


def _is_excluded_karamad_invoice(row: Any) -> str | None:
    """تشخیص فاکتورهای انتقال بین انبارها یا باطل‌شده/اشتباه در کارآمد."""
    desc = _clean_text(row["Description"])
    if any(k in desc for k in TRANSFER_KEYWORDS) or (int(row["ID"]) == 14788 and int(row["BranchCode"]) == 8):
        return "انتقال انبار"
    if "باطل شده" in desc or desc == "اشتباه":
        return "باطل شده / اشتباه"
    return None


def normalize_region(name: Any, *, karamad: bool = False, branch_code: int | None = None) -> str:
    """تبدیل نام مشتری راهکاران یا شعبه کارآمد به نام یکتای منطقه."""
    if karamad and branch_code == 20:
        return "تهران شرق"
    tokens = region_of(name, karamad=karamad)
    if tokens in REGION_DISPLAY_MAP:
        return REGION_DISPLAY_MAP[tokens]
    return " ".join(sorted(tokens)) or _clean_text(name)


def parse_mapping_workbook(excel_bytes: bytes) -> dict[str, str]:
    """استخراج جدول مپینگ کد کارآمد -> کد راهکاران از فایل اکسل."""
    wb = load_workbook(BytesIO(excel_bytes), data_only=True, read_only=True)
    try:
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()
    if not rows:
        return {}

    headers = [_clean_text(h) for h in rows[0]]
    kd_idx = None
    rk_idx = None
    for idx, h in enumerate(headers):
        hl = h.lower()
        if kd_idx is None and ("کارا" in h or "karamad" in hl or "goods" in hl):
            kd_idx = idx
        elif rk_idx is None and ("راهکاران" in h or "همکاران" in h or "rahkaran" in hl or "product" in hl):
            rk_idx = idx
    if kd_idx is None or rk_idx is None:
        kd_idx, rk_idx = 0, 1

    mapping: dict[str, str] = {}
    for row in rows[1:]:
        if len(row) <= max(kd_idx, rk_idx):
            continue
        kc = _clean_code(row[kd_idx])
        rc = _clean_code(row[rk_idx])
        if kc and rc and kc != rc:
            mapping[kc] = rc
    return mapping


class HybridInvoiceReconciliationService:
    """سرویس تطبیق فاکتورهای فروش راهکاران با خرید شعب هیبرید در کارآمد."""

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

    @staticmethod
    def custom_mapping_info() -> dict[str, Any]:
        if not CUSTOM_MAPPING_PATH.exists():
            return {"active": False, "filename": "", "count": 0, "uploaded_at": ""}
        try:
            payload = json.loads(CUSTOM_MAPPING_PATH.read_text(encoding="utf-8"))
            mapping = payload.get("mapping") or {}
            return {
                "active": bool(mapping),
                "filename": str(payload.get("filename") or ""),
                "count": len(mapping),
                "uploaded_at": str(payload.get("uploaded_at") or ""),
            }
        except Exception:
            return {"active": False, "filename": "", "count": 0, "uploaded_at": ""}

    @staticmethod
    def _load_saved_custom_mapping() -> dict[str, str]:
        if not CUSTOM_MAPPING_PATH.exists():
            return {}
        try:
            payload = json.loads(CUSTOM_MAPPING_PATH.read_text(encoding="utf-8"))
            raw = payload.get("mapping") or {}
            return {_clean_code(k): _clean_code(v) for k, v in raw.items() if _clean_code(k) and _clean_code(v)}
        except Exception:
            return {}

    def save_custom_mapping(self, excel_bytes: bytes, filename: str) -> dict[str, Any]:
        mapping = parse_mapping_workbook(excel_bytes)
        if not mapping:
            raise ValueError("هیچ جفت کد معتبری (کد کارآمد ← کد راهکاران) در فایل اکسل پیدا نشد.")
        CUSTOM_MAPPING_PATH.parent.mkdir(parents=True, exist_ok=True)
        uploaded_at = format_jalali_date(date.today()) or date.today().isoformat()
        payload = {
            "filename": Path(filename or "mapping.xlsx").name,
            "uploaded_at": uploaded_at,
            "count": len(mapping),
            "mapping": mapping,
        }
        CUSTOM_MAPPING_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self._clear_cache()
        return {"status": "success", **self.custom_mapping_info()}

    def clear_custom_mapping(self) -> dict[str, Any]:
        if CUSTOM_MAPPING_PATH.exists():
            CUSTOM_MAPPING_PATH.unlink()
        self._clear_cache()
        return {"status": "success", **self.custom_mapping_info()}

    # ------------------------------------------------------------------ data
    def _fetch_data(self, from_date: str, to_date: str | None) -> dict[str, Any]:
        rk_date_filter = "i.Date >= :from_date" + (" AND i.Date <= :to_date" if to_date else "")
        rk_ret_date_filter = "r.Date >= :from_date" + (" AND r.Date <= :to_date" if to_date else "")
        kd_date_filter = "DateE >= :from_date" + (" AND DateE <= :to_date" if to_date else "")
        params: dict[str, Any] = {"from_date": from_date}
        if to_date:
            params["to_date"] = to_date

        with self.rahkaran.connect() as c:
            rk_prods = {
                _clean_code(r["ProductCode"]): _clean_text(r["ProductName"])
                for r in c.execute(
                    text("SELECT LTRIM(RTRIM(Number)) AS ProductCode, Name AS ProductName FROM SLS3.Product WHERE Number IS NOT NULL")
                ).mappings().all()
                if _clean_code(r["ProductCode"])
            }
            rk_sales = c.execute(
                text(f"""
                    SELECT i.InvoiceID, i.Number AS InvNo, i.Date,
                           c.Number AS CustCode, p.FullName AS CustName,
                           LTRIM(RTRIM(pr.Number)) AS ProductCode, pr.Name AS ProductName,
                           ii.MajorUnitQuantity AS Qty, ii.Price AS Gross,
                           ISNULL(ii.ReductionAmount, 0) AS Discount,
                           ISNULL(ii.AdditionAmount, 0) AS Vat,
                           ii.NetPrice AS Net
                    FROM SLS3.Invoice i
                    JOIN SLS3.InvoiceItem ii ON ii.InvoiceRef = i.InvoiceID
                    JOIN SLS3.Customer c ON c.CustomerID = i.CustomerRef
                    JOIN GNR3.Party p ON p.PartyID = c.PartyRef
                    JOIN SLS3.Product pr ON pr.ProductID = ii.ProductRef
                    WHERE {rk_date_filter} AND i.Status IN (2, 11) AND p.FullName LIKE N'%هیبرید%'
                """),
                params,
            ).mappings().all()
            rk_returns = c.execute(
                text(f"""
                    SELECT p.FullName AS CustName,
                           COUNT(DISTINCT r.ReturnInvoiceID) AS RetInvCnt,
                           SUM(ri.MajorUnitQuantity) AS RetQty,
                           SUM(ri.NetPrice) AS RetNet
                    FROM SLS3.ReturnInvoice r
                    JOIN SLS3.ReturnInvoiceItem ri ON ri.ReturnInvoiceRef = r.ReturnInvoiceID
                    JOIN SLS3.Customer c ON c.CustomerID = r.CustomerRef
                    JOIN GNR3.Party p ON p.PartyID = c.PartyRef
                    WHERE {rk_ret_date_filter} AND r.Status IN (2, 11) AND p.FullName LIKE N'%هیبرید%'
                    GROUP BY p.FullName
                """),
                params,
            ).mappings().all()

        with self.karamad.connect() as c:
            kd_goods = {
                _clean_code(r["GoodsCode"]): {
                    "name": _clean_text(r["GoodsName"]),
                    "unity": float(r["Unity"] or 0),
                    "supplier_code": _clean_code(r["SupplierSystemCode"]),
                }
                for r in c.execute(
                    text(
                        "SELECT CAST(Code AS nvarchar(50)) AS GoodsCode, Name AS GoodsName, "
                        "Unity, LTRIM(RTRIM(ISNULL(SupplierSystemCode, N''))) AS SupplierSystemCode "
                        "FROM dbo.tblGoods"
                    )
                ).mappings().all()
                if _clean_code(r["GoodsCode"])
            }
            kd_purchases = c.execute(
                text(f"""
                    SELECT ID, Code AS FactorCode, DateE, BranchCode, BranchName,
                           SupplierName, BrandName, Description, SupplierFactorNo,
                           CAST(GoodsCode AS nvarchar(50)) AS GoodsCode, GoodsName, Unity,
                           MasterT, SlaveT, TotalT AS Qty, ISNULL(Price, 0) AS UnitPrice,
                           ISNULL(SumPrice, 0) AS Gross, ISNULL(Discount, 0) AS Discount,
                           ISNULL(Vat, 0) AS Vat, ISNULL(PriceP, 0) AS Net
                    FROM dbo.vwFactorKLinesFull
                    WHERE {kd_date_filter} AND (BranchName LIKE N'%هیبرید%' OR BranchCode = 20)
                """),
                params,
            ).mappings().all()
            kd_returns = c.execute(
                text(f"""
                    SELECT BranchCode, BranchName,
                           COUNT(DISTINCT ID) AS RetInvCnt,
                           SUM(TotalT) AS RetQty,
                           SUM(PriceP) AS RetNet
                    FROM dbo.vwFactorOLinesFull
                    WHERE {kd_date_filter} AND (BranchName LIKE N'%هیبرید%' OR BranchCode = 20)
                    GROUP BY BranchCode, BranchName
                """),
                params,
            ).mappings().all()

        return {
            "rk_prods": rk_prods,
            "rk_sales": rk_sales,
            "rk_returns": rk_returns,
            "kd_goods": kd_goods,
            "kd_purchases": kd_purchases,
            "kd_returns": kd_returns,
        }

    @staticmethod
    def _build_product_mapping(
        rk_prods: dict[str, str],
        kd_goods: dict[str, dict[str, Any]],
        kd_purchases: list[Any],
        external_map: dict[str, str],
    ) -> tuple[dict[str, tuple[str, str]], dict[str, float]]:
        qty_by_kd_code: dict[str, float] = defaultdict(float)
        for row in kd_purchases:
            qty_by_kd_code[_clean_code(row["GoodsCode"])] += float(row["Qty"] or 0)

        resolved: dict[str, tuple[str, str]] = {}

        def _register(kc: str, rc: str, label: str) -> None:
            if kc and rc and kc not in resolved:
                resolved[kc] = (rc, label)

        for kc, rc in external_map.items():
            _register(kc, rc, "اکسل مپینگ سفارشی")

        for kc, info in kd_goods.items():
            sc = info["supplier_code"]
            if sc and sc != kc and kc not in rk_prods and sc in rk_prods:
                _register(kc, sc, "فیلد SupplierSystemCode کارآمد")

        for kc, rc in CARTON_BARCODE_MAPPINGS.items():
            if kc not in rk_prods and rc in rk_prods:
                _register(kc, rc, "تغییر کارتن / بارکد جدید (استنتاج‌شده)")
        for kc, rc in DIFFERENT_CODE_MAPPINGS.items():
            if kc not in rk_prods and rc in rk_prods:
                _register(kc, rc, "کد جایگزین با نام و تعداد مطابق (استنتاج‌شده)")

        for kc in qty_by_kd_code:
            if kc in resolved or kc in rk_prods:
                continue
            if len(kc) == 10 and kc.isdigit():
                cand = kc[:7] + "0" + kc[8:]
                if cand in rk_prods:
                    _register(kc, cand, "الگوی خودکار کارتن")

        return resolved, qty_by_kd_code

    @staticmethod
    def _reconcile(
        data: dict[str, Any],
        mapping: dict[str, tuple[str, str]],
        exclude_transfers: bool = True,
    ) -> dict[str, Any]:
        rk_prods = data["rk_prods"]
        kd_goods = data["kd_goods"]

        rk_customers: dict[str, dict[str, Any]] = {}
        rk_branch_invs: dict[str, set[int]] = defaultdict(set)
        rk_branch_totals: dict[str, dict[str, float]] = defaultdict(
            lambda: {"qty": 0.0, "gross": 0.0, "discount": 0.0, "vat": 0.0, "net": 0.0}
        )
        rk_sku: dict[tuple[str, str], dict[str, Any]] = defaultdict(
            lambda: {
                "qty": 0.0,
                "gross": 0.0,
                "discount": 0.0,
                "vat": 0.0,
                "net": 0.0,
                "invs": set(),
                "inv_nos": set(),
                "name": "",
            }
        )
        rk_region_inv_map: dict[tuple[str, str], str] = {}
        rk_inv_agg: dict[tuple[str, str], dict[str, Any]] = {}

        for r in data["rk_sales"]:
            cust_code = _clean_code(r["CustCode"])
            cust_name = _clean_text(r["CustName"])
            reg = normalize_region(cust_name, karamad=False)
            prod_code = _clean_code(r["ProductCode"])
            prod_name = _clean_text(r["ProductName"])
            qty = float(r["Qty"] or 0)
            gross = float(r["Gross"] or 0)
            discount = float(r["Discount"] or 0)
            vat = float(r["Vat"] or 0)
            net = float(r["Net"] or 0)
            inv_id = int(r["InvoiceID"])
            inv_no = _clean_inv_no(r["InvNo"])
            inv_key = _inv_match_key(inv_no) or f"__rk_{inv_id}"
            d_obj = _as_date(r["Date"])

            rk_branch_invs[reg].add(inv_id)
            bt = rk_branch_totals[reg]
            bt["qty"] += qty
            bt["gross"] += gross
            bt["discount"] += discount
            bt["vat"] += vat
            bt["net"] += net

            sku = rk_sku[(reg, prod_code)]
            sku["qty"] += qty
            sku["gross"] += gross
            sku["discount"] += discount
            sku["vat"] += vat
            sku["net"] += net
            sku["invs"].add(inv_id)
            if inv_no:
                sku["inv_nos"].add(inv_no)
                rk_region_inv_map.setdefault((reg, inv_key), inv_no)
            if prod_name:
                sku["name"] = prod_name

            inv_entry = rk_inv_agg.get((reg, inv_key))
            if inv_entry is None:
                inv_entry = {
                    "inv_no": inv_no,
                    "date_iso": d_obj.isoformat() if d_obj else "",
                    "date_jalali": format_jalali_date(d_obj) or "",
                    "cust_codes": set(),
                    "cust_names": set(),
                    "qty": 0.0,
                    "net": 0.0,
                    "lines": 0,
                }
                rk_inv_agg[(reg, inv_key)] = inv_entry
            if cust_code:
                inv_entry["cust_codes"].add(cust_code)
            if cust_name:
                inv_entry["cust_names"].add(cust_name)
            inv_entry["qty"] += qty
            inv_entry["net"] += net
            inv_entry["lines"] += 1

            cust = rk_customers.setdefault(
                cust_code,
                {"cust_code": cust_code, "cust_name": cust_name, "region": reg, "invs": set(), "qty": 0.0, "net": 0.0},
            )
            cust["invs"].add(inv_id)
            cust["qty"] += qty
            cust["net"] += net

        rk_ret_by_reg: dict[str, dict[str, float]] = defaultdict(lambda: {"invs": 0, "qty": 0.0, "net": 0.0})
        for r in data["rk_returns"]:
            reg = normalize_region(r["CustName"], karamad=False)
            rk_ret_by_reg[reg]["invs"] += int(r["RetInvCnt"] or 0)
            rk_ret_by_reg[reg]["qty"] += float(r["RetQty"] or 0)
            rk_ret_by_reg[reg]["net"] += float(r["RetNet"] or 0)

        kd_branches: dict[int, dict[str, Any]] = {}
        kd_branch_invs: dict[str, set[int]] = defaultdict(set)
        kd_branch_totals: dict[str, dict[str, float]] = defaultdict(
            lambda: {"qty": 0.0, "gross": 0.0, "discount": 0.0, "vat": 0.0, "net": 0.0, "zero_lines": 0, "zero_qty": 0.0}
        )
        kd_sku_raw: dict[tuple[str, str], float] = defaultdict(float)
        kd_sku_mapped: dict[tuple[str, str], dict[str, Any]] = defaultdict(
            lambda: {
                "qty": 0.0,
                "gross": 0.0,
                "discount": 0.0,
                "vat": 0.0,
                "net": 0.0,
                "invs": set(),
                "factor_codes": set(),
                "supplier_inv_nos": set(),
                "zero_lines": 0,
                "zero_qty": 0.0,
                "kd_codes": set(),
                "kd_names": set(),
                "unmapped": False,
            }
        )
        kd_inv_agg: dict[tuple[str, str], dict[str, Any]] = {}
        zero_price_rows: list[dict[str, Any]] = []
        excluded_map: dict[int, dict[str, Any]] = {}

        for r in data["kd_purchases"]:
            branch_code = int(r["BranchCode"])
            branch_name = _clean_text(r["BranchName"])
            reg = normalize_region(branch_name, karamad=True, branch_code=branch_code)
            qty = float(r["Qty"] or 0)
            net = float(r["Net"] or 0)
            inv_id = int(r["ID"])
            factor_code = int(r["FactorCode"] or 0)
            sfn = _clean_inv_no(r["SupplierFactorNo"])
            sfn_key = _inv_match_key(sfn)
            d_obj = _as_date(r["DateE"])
            d_jalali = format_jalali_date(d_obj) or ""

            excl_reason = _is_excluded_karamad_invoice(r) if exclude_transfers else None
            if excl_reason:
                ex = excluded_map.get(inv_id)
                if ex is None:
                    ex = {
                        "id": inv_id,
                        "factor_code": factor_code,
                        "supplier_factor_no": sfn,
                        "date_jalali": d_jalali,
                        "branch_name": branch_name,
                        "region": reg,
                        "supplier": _clean_text(r["SupplierName"]),
                        "description": _clean_text(r["Description"]),
                        "reason": excl_reason,
                        "lines": 0,
                        "qty": 0.0,
                        "net": 0.0,
                    }
                    excluded_map[inv_id] = ex
                ex["lines"] += 1
                ex["qty"] += qty
                ex["net"] += net
                continue

            kc = _clean_code(r["GoodsCode"])
            kname = _clean_text(r["GoodsName"]) or kd_goods.get(kc, {}).get("name", "")
            unit_price = float(r["UnitPrice"] or 0)
            gross = float(r["Gross"] or 0)
            discount = float(r["Discount"] or 0)
            vat = float(r["Vat"] or 0)

            kd_sku_raw[(reg, kc)] += qty

            if kc in mapping:
                canon_code, _ = mapping[kc]
                is_unmapped = False
            elif kc in rk_prods:
                canon_code = kc
                is_unmapped = False
            else:
                canon_code = kc
                is_unmapped = True

            kd_branch_invs[reg].add(inv_id)
            bt = kd_branch_totals[reg]
            bt["qty"] += qty
            bt["gross"] += gross
            bt["discount"] += discount
            bt["vat"] += vat
            bt["net"] += net

            sku = kd_sku_mapped[(reg, canon_code)]
            sku["qty"] += qty
            sku["gross"] += gross
            sku["discount"] += discount
            sku["vat"] += vat
            sku["net"] += net
            sku["invs"].add(inv_id)
            if factor_code:
                sku["factor_codes"].add(str(factor_code))
            if sfn:
                sku["supplier_inv_nos"].add(sfn)
            sku["kd_codes"].add(kc)
            if kname:
                sku["kd_names"].add(kname)
            if is_unmapped:
                sku["unmapped"] = True

            kd_inv_key = (reg, sfn_key if sfn_key else f"__empty__{inv_id}")
            kd_entry = kd_inv_agg.get(kd_inv_key)
            if kd_entry is None:
                kd_entry = {
                    "factor_codes": set(),
                    "supplier_factor_no": sfn,
                    "date_iso": d_obj.isoformat() if d_obj else "",
                    "date_jalali": d_jalali,
                    "suppliers": set(),
                    "descriptions": set(),
                    "qty": 0.0,
                    "net": 0.0,
                    "lines": 0,
                }
                kd_inv_agg[kd_inv_key] = kd_entry
            if factor_code:
                kd_entry["factor_codes"].add(str(factor_code))
            supplier_txt = _clean_text(r["SupplierName"])
            desc_txt = _clean_text(r["Description"])
            if supplier_txt:
                kd_entry["suppliers"].add(supplier_txt)
            if desc_txt:
                kd_entry["descriptions"].add(desc_txt)
            kd_entry["qty"] += qty
            kd_entry["net"] += net
            kd_entry["lines"] += 1

            if abs(unit_price) < 1e-6:
                bt["zero_lines"] += 1
                bt["zero_qty"] += qty
                sku["zero_lines"] += 1
                sku["zero_qty"] += qty
                zero_price_rows.append(
                    {
                        "date_jalali": d_jalali,
                        "region": reg,
                        "branch_name": branch_name,
                        "factor_code": factor_code,
                        "supplier_factor_no": sfn,
                        "rk_matched_inv_no": rk_region_inv_map.get((reg, sfn_key), "") if sfn_key else "",
                        "supplier": supplier_txt,
                        "description": desc_txt,
                        "goods_code": kc,
                        "canon_code": canon_code,
                        "goods_name": kname,
                        "master_t": round(float(r["MasterT"] or 0), 2),
                        "slave_t": round(float(r["SlaveT"] or 0), 2),
                        "total_t": round(qty, 2),
                    }
                )

            br = kd_branches.setdefault(
                branch_code,
                {"branch_code": branch_code, "branch_name": branch_name, "region": reg, "invs": set(), "qty": 0.0, "net": 0.0},
            )
            br["invs"].add(inv_id)
            br["qty"] += qty
            br["net"] += net

        kd_ret_by_reg: dict[str, dict[str, float]] = defaultdict(lambda: {"invs": 0, "qty": 0.0, "net": 0.0})
        for r in data["kd_returns"]:
            reg = normalize_region(r["BranchName"], karamad=True, branch_code=int(r["BranchCode"]))
            kd_ret_by_reg[reg]["invs"] += int(r["RetInvCnt"] or 0)
            kd_ret_by_reg[reg]["qty"] += float(r["RetQty"] or 0)
            kd_ret_by_reg[reg]["net"] += float(r["RetNet"] or 0)

        raw_all_keys = set(rk_sku.keys()) | set(kd_sku_raw.keys())
        raw_exact_matches = sum(
            1 for k in raw_all_keys if abs((rk_sku[k]["qty"] if k in rk_sku else 0.0) - kd_sku_raw.get(k, 0.0)) < 0.001
        )

        all_sku_keys = sorted(set(rk_sku.keys()) | set(kd_sku_mapped.keys()))
        sku_rows: list[dict[str, Any]] = []
        branch_sku_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "exact": 0})

        for reg, code in all_sku_keys:
            r_info = rk_sku.get((reg, code))
            k_info = kd_sku_mapped.get((reg, code))
            r_qty = r_info["qty"] if r_info else 0.0
            k_qty = k_info["qty"] if k_info else 0.0
            qty_diff = k_qty - r_qty
            r_net = r_info["net"] if r_info else 0.0
            k_net = k_info["net"] if k_info else 0.0
            net_diff = k_net - r_net
            r_vat = r_info["vat"] if r_info else 0.0
            k_vat = k_info["vat"] if k_info else 0.0
            zero_lines = k_info["zero_lines"] if k_info else 0
            unmapped = bool(k_info and k_info["unmapped"])

            if unmapped:
                status = "کد بدون معادل"
            elif qty_diff < -0.001:
                status = "کمبود در کارآمد"
            elif qty_diff > 0.001:
                status = "اضافه در کارآمد"
            elif zero_lines > 0 or abs(net_diff) >= 10_000:
                status = "مغایرت ریالی / فی صفر"
            else:
                status = "مطابق"

            branch_sku_counts[reg]["total"] += 1
            if abs(qty_diff) < 0.001 and not unmapped:
                branch_sku_counts[reg]["exact"] += 1

            prod_name = (
                (r_info["name"] if r_info and r_info["name"] else "")
                or rk_prods.get(code, "")
                or (" / ".join(sorted(k_info["kd_names"])) if k_info else "")
            )
            kd_codes_str = "، ".join(sorted(k_info["kd_codes"])) if k_info else ""
            rk_inv_nos_list = sorted(r_info["inv_nos"]) if r_info else []
            kd_sfn_list = sorted(k_info["supplier_inv_nos"]) if k_info else []
            rk_keys = {_inv_match_key(x) for x in rk_inv_nos_list}
            matched_inv_nos = sorted({x for x in kd_sfn_list if _inv_match_key(x) in rk_keys})
            sku_rows.append(
                {
                    "region": reg,
                    "canon_code": code,
                    "prod_name": prod_name,
                    "kd_codes": kd_codes_str,
                    "rk_inv_nos": "، ".join(rk_inv_nos_list),
                    "kd_supplier_inv_nos": "، ".join(kd_sfn_list),
                    "matched_inv_nos": "، ".join(matched_inv_nos),
                    "rk_qty": round(r_qty, 2),
                    "kd_qty": round(k_qty, 2),
                    "qty_diff": round(qty_diff, 2),
                    "rk_net": round(r_net),
                    "kd_net": round(k_net),
                    "net_diff": round(net_diff),
                    "rk_vat": round(r_vat),
                    "kd_vat": round(k_vat),
                    "zero_lines": zero_lines,
                    "status": status,
                    "is_qty_mismatch": abs(qty_diff) >= 0.001 or unmapped,
                }
            )

        all_regions = sorted(
            set(rk_branch_totals.keys()) | set(kd_branch_totals.keys()),
            key=lambda x: -abs(kd_branch_totals[x]["qty"] - rk_branch_totals[x]["qty"]),
        )
        branch_rows: list[dict[str, Any]] = []
        for reg in all_regions:
            rt = rk_branch_totals[reg]
            kt = kd_branch_totals[reg]
            r_ret = rk_ret_by_reg[reg]
            k_ret = kd_ret_by_reg[reg]
            sc = branch_sku_counts[reg]
            rate = round(100.0 * sc["exact"] / sc["total"], 1) if sc["total"] else 0.0
            qty_diff = kt["qty"] - rt["qty"]
            net_diff = kt["net"] - rt["net"]
            if abs(qty_diff) < 0.001 and kt["zero_lines"] == 0 and abs(net_diff) < 10_000:
                b_status = "مطابق"
            elif abs(qty_diff) < 0.001:
                b_status = "تعداد مطابق / اختلاف ریالی یا فی صفر"
            elif qty_diff < 0:
                b_status = "کمبود تعداد در کارآمد"
            else:
                b_status = "اضافه تعداد در کارآمد"

            branch_rows.append(
                {
                    "region": reg,
                    "rk_inv": len(rk_branch_invs[reg]),
                    "kd_inv": len(kd_branch_invs[reg]),
                    "rk_qty": round(rt["qty"]),
                    "kd_qty": round(kt["qty"]),
                    "qty_diff": round(qty_diff),
                    "rk_gross": round(rt["gross"]),
                    "kd_gross": round(kt["gross"]),
                    "rk_vat": round(rt["vat"]),
                    "kd_vat": round(kt["vat"]),
                    "rk_net": round(rt["net"]),
                    "kd_net": round(kt["net"]),
                    "net_diff": round(net_diff),
                    "zero_lines": kt["zero_lines"],
                    "rk_ret_inv": r_ret["invs"],
                    "rk_ret_qty": round(r_ret["qty"]),
                    "kd_ret_inv": k_ret["invs"],
                    "kd_ret_qty": round(k_ret["qty"]),
                    "sku_total": sc["total"],
                    "sku_exact": sc["exact"],
                    "sku_match_pct": rate,
                    "status": b_status,
                }
            )

        zero_price_rows.sort(key=lambda x: (x["region"], x["date_jalali"], str(x["factor_code"])))
        excluded_invoices = sorted(
            [
                {**v, "qty": round(v["qty"]), "net": round(v["net"])}
                for v in excluded_map.values()
            ],
            key=lambda x: (-x["qty"], x["region"], x["factor_code"]),
        )

        invoice_matches: list[dict[str, Any]] = []
        for reg, inv_key in set(rk_inv_agg.keys()) | set(kd_inv_agg.keys()):
            r_inv = rk_inv_agg.get((reg, inv_key))
            k_inv = kd_inv_agg.get((reg, inv_key))
            r_qty = float(r_inv["qty"]) if r_inv else 0.0
            k_qty = float(k_inv["qty"]) if k_inv else 0.0
            qty_diff = k_qty - r_qty
            r_net = float(r_inv["net"]) if r_inv else 0.0
            k_net = float(k_inv["net"]) if k_inv else 0.0
            net_diff = k_net - r_net
            rk_inv_no = r_inv["inv_no"] if r_inv else ""
            kd_sfn = k_inv["supplier_factor_no"] if k_inv else ""
            join_inv_no = rk_inv_no or kd_sfn

            if r_inv and k_inv:
                join_status = "تطبیق کامل" if abs(qty_diff) < 0.001 else "متصل با اختلاف تعداد"
            elif r_inv:
                join_status = "فقط در راهکاران"
            elif kd_sfn:
                join_status = "فقط در کارآمد (بدون تطبیق)"
            else:
                join_status = "بدون شماره مرجع در کارآمد"

            invoice_matches.append(
                {
                    "region": reg,
                    "join_inv_no": join_inv_no,
                    "rk_inv_no": rk_inv_no,
                    "rk_date_jalali": r_inv["date_jalali"] if r_inv else "",
                    "rk_cust_name": " / ".join(sorted(r_inv["cust_names"])) if r_inv else "",
                    "kd_factor_codes": "، ".join(sorted(k_inv["factor_codes"])) if k_inv else "",
                    "kd_supplier_factor_no": kd_sfn,
                    "kd_date_jalali": k_inv["date_jalali"] if k_inv else "",
                    "kd_supplier": " / ".join(sorted(k_inv["suppliers"])) if k_inv else "",
                    "rk_qty": round(r_qty, 2),
                    "kd_qty": round(k_qty, 2),
                    "qty_diff": round(qty_diff, 2),
                    "rk_net": round(r_net),
                    "kd_net": round(k_net),
                    "net_diff": round(net_diff),
                    "join_status": join_status,
                }
            )
        invoice_matches.sort(key=lambda x: (x["region"], -abs(x["qty_diff"]), x["join_inv_no"]))

        return {
            "branch_rows": branch_rows,
            "sku_rows": sku_rows,
            "invoice_matches": invoice_matches,
            "zero_price_rows": zero_price_rows,
            "excluded_invoices": excluded_invoices,
            "rk_customers": sorted(
                [
                    {
                        "cust_code": c["cust_code"],
                        "cust_name": c["cust_name"],
                        "region": c["region"],
                        "inv_count": len(c["invs"]),
                        "qty": round(c["qty"]),
                    }
                    for c in rk_customers.values()
                ],
                key=lambda x: (x["region"], -x["qty"]),
            ),
            "kd_branches": {
                br["region"]: {"branch_code": br["branch_code"], "branch_name": br["branch_name"]}
                for br in kd_branches.values()
            },
            "raw_sku_total": len(raw_all_keys),
            "raw_sku_exact": raw_exact_matches,
            "mapped_sku_total": len(sku_rows),
            "mapped_sku_exact": sum(1 for r in sku_rows if not r["is_qty_mismatch"]),
        }

    def _compute(
        self,
        from_date: str,
        to_date: str | None,
        external_mapping_path: Path | None = None,
        exclude_transfers: bool = True,
    ) -> dict[str, Any]:
        if external_mapping_path is not None:
            external_map = parse_mapping_workbook(external_mapping_path.read_bytes())
        else:
            external_map = self._load_saved_custom_mapping()

        data = self._fetch_data(from_date, to_date)
        mapping, qty_by_kd_code = self._build_product_mapping(
            data["rk_prods"], data["kd_goods"], data["kd_purchases"], external_map
        )
        res = self._reconcile(data, mapping, exclude_transfers=exclude_transfers)
        return {"data": data, "mapping": mapping, "qty_by_kd_code": qty_by_kd_code, "res": res}

    def _cached_compute(
        self,
        from_date: str,
        to_date: str | None,
        refresh: bool = False,
        exclude_transfers: bool = True,
    ) -> dict[str, Any]:
        key = (from_date, to_date or "", bool(exclude_transfers))
        if not refresh:
            with _lock:
                hit = _cache.get(key)
                if hit and time.time() - hit[0] < CACHE_SECONDS:
                    return hit[1]
        value = self._compute(from_date, to_date, exclude_transfers=exclude_transfers)
        with _lock:
            _cache[key] = (time.time(), value)
        return value

    # ------------------------------------------------------------------ outputs
    def report(
        self,
        from_date: str = DEFAULT_FROM_DATE,
        to_date: str | None = None,
        refresh: bool = False,
        exclude_transfers: bool = True,
    ) -> dict[str, Any]:
        bundle = self._cached_compute(from_date, to_date, refresh=refresh, exclude_transfers=exclude_transfers)
        data = bundle["data"]
        mapping = bundle["mapping"]
        qty_by_kd_code = bundle["qty_by_kd_code"]
        res = bundle["res"]

        branch_rows = res["branch_rows"]
        rk_qty = sum(r["rk_qty"] for r in branch_rows)
        kd_qty = sum(r["kd_qty"] for r in branch_rows)
        rk_net = sum(r["rk_net"] for r in branch_rows)
        kd_net = sum(r["kd_net"] for r in branch_rows)
        rk_inv = sum(r["rk_inv"] for r in branch_rows)
        kd_inv = sum(r["kd_inv"] for r in branch_rows)

        raw_total = res["raw_sku_total"]
        raw_exact = res["raw_sku_exact"]
        mapped_total = res["mapped_sku_total"]
        mapped_exact = res["mapped_sku_exact"]

        from_d = date.fromisoformat(from_date)
        to_d = date.fromisoformat(to_date) if to_date else None

        discrepancies = sorted(
            [x for x in res["sku_rows"] if x["is_qty_mismatch"]],
            key=lambda x: (-abs(x["qty_diff"]), x["region"], x["canon_code"]),
        )
        product_mappings = [
            {
                "kd_code": kc,
                "kd_name": data["kd_goods"].get(kc, {}).get("name", ""),
                "unity": data["kd_goods"].get(kc, {}).get("unity", 0),
                "rk_code": rc,
                "rk_name": data["rk_prods"].get(rc, ""),
                "source": source,
                "qty_1405": round(qty_by_kd_code.get(kc, 0.0)),
            }
            for kc, (rc, source) in sorted(
                mapping.items(), key=lambda kv: (-qty_by_kd_code.get(kv[0], 0.0), kv[0])
            )
        ]

        branch_mappings: list[dict[str, Any]] = []
        seen_kd_regions: set[str] = set()
        for cust in res["rk_customers"]:
            reg = cust["region"]
            kd_br = res["kd_branches"].get(reg)
            if kd_br:
                seen_kd_regions.add(reg)
            branch_mappings.append(
                {
                    "cust_code": cust["cust_code"],
                    "cust_name": cust["cust_name"],
                    "inv_count": cust["inv_count"],
                    "qty": cust["qty"],
                    "region": reg,
                    "kd_branch_code": kd_br["branch_code"] if kd_br else None,
                    "kd_branch_name": kd_br["branch_name"] if kd_br else "—",
                }
            )
        for reg, kd_br in res["kd_branches"].items():
            if reg not in seen_kd_regions:
                branch_mappings.append(
                    {
                        "cust_code": "",
                        "cust_name": "—",
                        "inv_count": 0,
                        "qty": 0,
                        "region": reg,
                        "kd_branch_code": kd_br["branch_code"],
                        "kd_branch_name": kd_br["branch_name"],
                    }
                )

        return {
            "status": "success",
            "summary": {
                "from_date": from_date,
                "to_date": to_date,
                "from_date_jalali": format_jalali_date(from_d) or from_date,
                "to_date_jalali": format_jalali_date(to_d) if to_d else "تا امروز",
                "generated_at_jalali": format_jalali_date(date.today()) or "",
                "branch_count": len(branch_rows),
                "mapping_count": len(mapping),
                "custom_mapping": self.custom_mapping_info(),
                "raw_sku_total": raw_total,
                "raw_sku_exact": raw_exact,
                "raw_sku_match_pct": round(100.0 * raw_exact / raw_total, 1) if raw_total else 0.0,
                "mapped_sku_total": mapped_total,
                "mapped_sku_exact": mapped_exact,
                "mapped_sku_match_pct": round(100.0 * mapped_exact / mapped_total, 1) if mapped_total else 0.0,
                "rk_inv": rk_inv,
                "kd_inv": kd_inv,
                "rk_qty": rk_qty,
                "kd_qty": kd_qty,
                "qty_diff": kd_qty - rk_qty,
                "rk_net": rk_net,
                "kd_net": kd_net,
                "net_diff": kd_net - rk_net,
                "zero_price_count": len(res["zero_price_rows"]),
                "discrepancy_count": len(discrepancies),
                "invoice_total_count": len(res["invoice_matches"]),
                "invoice_matched_count": sum(
                    1
                    for x in res["invoice_matches"]
                    if x["join_status"] in ("تطبیق کامل", "متصل با اختلاف تعداد")
                ),
                "exclude_transfers": bool(exclude_transfers),
                "excluded_invoice_count": len(res["excluded_invoices"]),
                "excluded_qty": sum(x["qty"] for x in res["excluded_invoices"]),
            },
            "branches": branch_rows,
            "discrepancies": discrepancies,
            "invoice_matches": res["invoice_matches"],
            "zero_price_rows": res["zero_price_rows"],
            "excluded_invoices": res["excluded_invoices"],
            "product_mappings": product_mappings,
            "branch_mappings": branch_mappings,
        }

    def sku_detail(
        self,
        region: str,
        code: str,
        from_date: str = DEFAULT_FROM_DATE,
        to_date: str | None = None,
        exclude_transfers: bool = True,
    ) -> dict[str, Any]:
        """جزئیات فاکتورهای فروش راهکاران و خرید کارآمد برای یک شعبه و کد کالای مشخص."""
        bundle = self._cached_compute(from_date, to_date, refresh=False, exclude_transfers=exclude_transfers)
        data = bundle["data"]
        mapping = bundle["mapping"]
        target_region = _clean_text(region)
        target_code = _clean_code(code)

        rk_invoices: list[dict[str, Any]] = []
        prod_name = data["rk_prods"].get(target_code, "")
        for r in data["rk_sales"]:
            if _clean_code(r["ProductCode"]) != target_code:
                continue
            if normalize_region(r["CustName"], karamad=False) != target_region:
                continue
            d = _as_date(r["Date"])
            if not prod_name:
                prod_name = _clean_text(r["ProductName"])
            rk_invoices.append(
                {
                    "date_iso": d.isoformat() if d else "",
                    "date_jalali": format_jalali_date(d) or "",
                    "inv_no": _clean_inv_no(r["InvNo"]),
                    "cust_code": _clean_code(r["CustCode"]),
                    "cust_name": _clean_text(r["CustName"]),
                    "qty": round(float(r["Qty"] or 0), 2),
                    "gross": round(float(r["Gross"] or 0)),
                    "discount": round(float(r["Discount"] or 0)),
                    "vat": round(float(r["Vat"] or 0)),
                    "net": round(float(r["Net"] or 0)),
                }
            )
        rk_invoices.sort(key=lambda x: (x["date_iso"], x["inv_no"]), reverse=True)

        kd_invoices: list[dict[str, Any]] = []
        for r in data["kd_purchases"]:
            if exclude_transfers and _is_excluded_karamad_invoice(r):
                continue
            kc = _clean_code(r["GoodsCode"])
            canon = mapping[kc][0] if kc in mapping else kc
            if canon != target_code:
                continue
            if normalize_region(r["BranchName"], karamad=True, branch_code=int(r["BranchCode"])) != target_region:
                continue
            d = _as_date(r["DateE"])
            gname = _clean_text(r["GoodsName"]) or data["kd_goods"].get(kc, {}).get("name", "")
            if not prod_name:
                prod_name = gname
            unit_price = float(r["UnitPrice"] or 0)
            kd_invoices.append(
                {
                    "date_iso": d.isoformat() if d else "",
                    "date_jalali": format_jalali_date(d) or "",
                    "factor_code": int(r["FactorCode"] or 0),
                    "supplier_factor_no": _clean_inv_no(r["SupplierFactorNo"]),
                    "supplier": _clean_text(r["SupplierName"]),
                    "description": _clean_text(r["Description"]),
                    "goods_code": kc,
                    "goods_name": gname,
                    "unity": float(r["Unity"] or 0),
                    "master_t": round(float(r["MasterT"] or 0), 2),
                    "slave_t": round(float(r["SlaveT"] or 0), 2),
                    "qty": round(float(r["Qty"] or 0), 2),
                    "unit_price": round(unit_price),
                    "vat": round(float(r["Vat"] or 0)),
                    "net": round(float(r["Net"] or 0)),
                    "is_zero_price": abs(unit_price) < 1e-6,
                }
            )
        kd_invoices.sort(key=lambda x: (x["date_iso"], x["factor_code"]), reverse=True)

        rk_by_key: dict[str, str] = {}
        for x in rk_invoices:
            k = _inv_match_key(x["inv_no"])
            if k and k not in rk_by_key:
                rk_by_key[k] = x["inv_no"]

        kd_factors_by_key: dict[str, list[int]] = defaultdict(list)
        for x in kd_invoices:
            k = _inv_match_key(x["supplier_factor_no"])
            if k and x["factor_code"] not in kd_factors_by_key[k]:
                kd_factors_by_key[k].append(x["factor_code"])

        for x in rk_invoices:
            k = _inv_match_key(x["inv_no"])
            matched_kd = kd_factors_by_key.get(k, []) if k else []
            x["matched_kd_factors"] = matched_kd
            x["join_matched"] = bool(matched_kd)

        for x in kd_invoices:
            k = _inv_match_key(x["supplier_factor_no"])
            matched_rk = rk_by_key.get(k, "") if k else ""
            x["matched_rk_inv_no"] = matched_rk
            x["join_matched"] = bool(matched_rk)

        rk_qty = round(sum(x["qty"] for x in rk_invoices), 2)
        kd_qty = round(sum(x["qty"] for x in kd_invoices), 2)
        rk_net = round(sum(x["net"] for x in rk_invoices))
        kd_net = round(sum(x["net"] for x in kd_invoices))
        zero_lines = sum(1 for x in kd_invoices if x["is_zero_price"])

        return {
            "status": "success",
            "region": target_region,
            "canon_code": target_code,
            "prod_name": prod_name,
            "summary": {
                "rk_count": len(rk_invoices),
                "kd_count": len(kd_invoices),
                "rk_qty": rk_qty,
                "kd_qty": kd_qty,
                "qty_diff": round(kd_qty - rk_qty, 2),
                "rk_net": rk_net,
                "kd_net": kd_net,
                "net_diff": kd_net - rk_net,
                "zero_price_lines": zero_lines,
            },
            "rahkaran_invoices": rk_invoices,
            "karamad_invoices": kd_invoices,
        }

    def workbook(
        self,
        from_date: str = DEFAULT_FROM_DATE,
        to_date: str | None = None,
        external_mapping_path: Path | None = None,
        exclude_transfers: bool = True,
    ) -> BytesIO:
        if external_mapping_path is not None:
            bundle = self._compute(
                from_date, to_date, external_mapping_path=external_mapping_path, exclude_transfers=exclude_transfers
            )
        else:
            bundle = self._cached_compute(from_date, to_date, refresh=False, exclude_transfers=exclude_transfers)

        data = bundle["data"]
        mapping = bundle["mapping"]
        qty_by_kd_code = bundle["qty_by_kd_code"]
        res = bundle["res"]

        wb = Workbook()
        wb.remove(wb.active)

        head_fill = PatternFill("solid", fgColor="1B365D")
        head_font = Font(name="Tahoma", size=10, color="FFFFFF", bold=True)
        body_font = Font(name="Tahoma", size=9)
        bold_font = Font(name="Tahoma", size=9, bold=True)
        total_fill = PatternFill("solid", fgColor="E2E8F0")
        green_fill = PatternFill("solid", fgColor="DCFCE7")
        red_fill = PatternFill("solid", fgColor="FEE2E2")
        amber_fill = PatternFill("solid", fgColor="FEF3C7")
        thin = Side(style="thin", color="CBD5E1")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)

        def add_sheet(
            title: str,
            headers: list[str],
            rows: list[list[Any]],
            *,
            num_cols: set[int] | None = None,
            pct_cols: set[int] | None = None,
            status_col: int | None = None,
            has_total_row: bool = False,
        ) -> None:
            ws = wb.create_sheet(title)
            ws.views.sheetView[0].rightToLeft = True
            ws.append(headers)
            for cell in ws[1]:
                cell.fill = head_fill
                cell.font = head_font
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                cell.border = border
            ws.row_dimensions[1].height = 28

            num_cols = num_cols or set()
            pct_cols = pct_cols or set()
            for r_idx, row in enumerate(rows, start=2):
                ws.append(row)
                is_total = has_total_row and r_idx == len(rows) + 1
                for c_idx in range(1, len(headers) + 1):
                    cell = ws.cell(row=r_idx, column=c_idx)
                    cell.font = bold_font if is_total else body_font
                    cell.border = border
                    cell.alignment = Alignment(
                        horizontal="right" if isinstance(cell.value, str) else "center",
                        vertical="center",
                        wrap_text=True,
                    )
                    if is_total:
                        cell.fill = total_fill
                    if c_idx in num_cols:
                        cell.number_format = "#,##0"
                    elif c_idx in pct_cols:
                        cell.number_format = "0.0"

                if status_col and not is_total:
                    scell = ws.cell(row=r_idx, column=status_col)
                    sval = str(scell.value or "")
                    if sval in ("مطابق", "تطبیق کامل"):
                        scell.fill = green_fill
                    elif "کمبود" in sval or "اضافه" in sval or "بدون تطبیق" in sval or "فقط در" in sval:
                        scell.fill = red_fill
                    elif sval:
                        scell.fill = amber_fill

            ws.freeze_panes = "A2"
            if rows:
                last_row = len(rows) + (0 if has_total_row else 1)
                if last_row >= 2:
                    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{last_row}"

            for c_idx in range(1, len(headers) + 1):
                col_letter = get_column_letter(c_idx)
                max_len = max(
                    [len(str(headers[c_idx - 1]))]
                    + [len(str(ws.cell(row=r, column=c_idx).value or "")) for r in range(2, min(len(rows) + 2, 250))]
                )
                ws.column_dimensions[col_letter].width = max(11, min(max_len + 5, 42))

        b_headers = [
            "شعبه / منطقه",
            "تعداد فاکتور راهکاران",
            "تعداد فاکتور کارآمد",
            "تعداد کالا راهکاران",
            "تعداد کالا کارآمد",
            "اختلاف تعداد",
            "ناخالص راهکاران (ریال)",
            "ناخالص کارآمد (ریال)",
            "مالیات راهکاران (ریال)",
            "مالیات کارآمد (ریال)",
            "خالص راهکاران (ریال)",
            "قابل پرداخت کارآمد (ریال)",
            "اختلاف ریالی",
            "ردیف فی صفر کارآمد",
            "تعداد برگشتی راهکاران",
            "مقدار برگشتی راهکاران",
            "تعداد برگشتی کارآمد",
            "مقدار برگشتی کارآمد",
            "تعداد SKU",
            "SKU مطابق",
            "درصد تطبیق SKU",
            "وضعیت",
        ]
        b_rows = [
            [
                r["region"],
                r["rk_inv"],
                r["kd_inv"],
                r["rk_qty"],
                r["kd_qty"],
                r["qty_diff"],
                r["rk_gross"],
                r["kd_gross"],
                r["rk_vat"],
                r["kd_vat"],
                r["rk_net"],
                r["kd_net"],
                r["net_diff"],
                r["zero_lines"],
                r["rk_ret_inv"],
                r["rk_ret_qty"],
                r["kd_ret_inv"],
                r["kd_ret_qty"],
                r["sku_total"],
                r["sku_exact"],
                r["sku_match_pct"],
                r["status"],
            ]
            for r in res["branch_rows"]
        ]
        tot_sku = sum(r["sku_total"] for r in res["branch_rows"])
        tot_exact = sum(r["sku_exact"] for r in res["branch_rows"])
        b_rows.append(
            [
                "جمع کل",
                sum(r["rk_inv"] for r in res["branch_rows"]),
                sum(r["kd_inv"] for r in res["branch_rows"]),
                sum(r["rk_qty"] for r in res["branch_rows"]),
                sum(r["kd_qty"] for r in res["branch_rows"]),
                sum(r["qty_diff"] for r in res["branch_rows"]),
                sum(r["rk_gross"] for r in res["branch_rows"]),
                sum(r["kd_gross"] for r in res["branch_rows"]),
                sum(r["rk_vat"] for r in res["branch_rows"]),
                sum(r["kd_vat"] for r in res["branch_rows"]),
                sum(r["rk_net"] for r in res["branch_rows"]),
                sum(r["kd_net"] for r in res["branch_rows"]),
                sum(r["net_diff"] for r in res["branch_rows"]),
                sum(r["zero_lines"] for r in res["branch_rows"]),
                sum(r["rk_ret_inv"] for r in res["branch_rows"]),
                sum(r["rk_ret_qty"] for r in res["branch_rows"]),
                sum(r["kd_ret_inv"] for r in res["branch_rows"]),
                sum(r["kd_ret_qty"] for r in res["branch_rows"]),
                tot_sku,
                tot_exact,
                round(100.0 * tot_exact / tot_sku, 1) if tot_sku else 0.0,
                "",
            ]
        )
        add_sheet(
            "خلاصه شعب",
            b_headers,
            b_rows,
            num_cols=set(range(2, 21)),
            pct_cols={21},
            status_col=22,
            has_total_row=True,
        )

        sku_headers = [
            "شعبه / منطقه",
            "کد معیار (راهکاران)",
            "نام کالا",
            "کد(های) کارآمد مپ‌شده",
            "شماره فاکتور مرجع (Join)",
            "تعداد راهکاران",
            "تعداد کارآمد",
            "اختلاف تعداد",
            "خالص راهکاران (ریال)",
            "قابل پرداخت کارآمد (ریال)",
            "اختلاف ریالی",
            "مالیات راهکاران (ریال)",
            "مالیات کارآمد (ریال)",
            "تعداد ردیف فی صفر",
            "وضعیت",
        ]
        mismatch_rows = [
            [
                r["region"],
                r["canon_code"],
                r["prod_name"],
                r["kd_codes"],
                r["matched_inv_nos"] or r["kd_supplier_inv_nos"] or r["rk_inv_nos"],
                r["rk_qty"],
                r["kd_qty"],
                r["qty_diff"],
                r["rk_net"],
                r["kd_net"],
                r["net_diff"],
                r["rk_vat"],
                r["kd_vat"],
                r["zero_lines"],
                r["status"],
            ]
            for r in sorted(
                [x for x in res["sku_rows"] if x["is_qty_mismatch"]],
                key=lambda x: (-abs(x["qty_diff"]), x["region"], x["canon_code"]),
            )
        ]
        add_sheet("مغایرت کالایی", sku_headers, mismatch_rows, num_cols={6, 7, 8, 9, 10, 11, 12, 13, 14}, status_col=15)

        all_sku_rows = [
            [
                r["region"],
                r["canon_code"],
                r["prod_name"],
                r["kd_codes"],
                r["matched_inv_nos"] or r["kd_supplier_inv_nos"] or r["rk_inv_nos"],
                r["rk_qty"],
                r["kd_qty"],
                r["qty_diff"],
                r["rk_net"],
                r["kd_net"],
                r["net_diff"],
                r["rk_vat"],
                r["kd_vat"],
                r["zero_lines"],
                r["status"],
            ]
            for r in sorted(res["sku_rows"], key=lambda x: (x["region"], -abs(x["qty_diff"]), x["canon_code"]))
        ]
        add_sheet("تطبیق کامل کالاها", sku_headers, all_sku_rows, num_cols={6, 7, 8, 9, 10, 11, 12, 13, 14}, status_col=15)

        inv_headers = [
            "شعبه / منطقه",
            "شماره فاکتور مبنای Join",
            "شماره فاکتور فروش راهکاران",
            "تاریخ راهکاران",
            "مشتری راهکاران",
            "شماره فاکتور خرید کارآمد",
            "شماره فاکتور فروش در کارآمد",
            "تاریخ کارآمد",
            "تأمین‌کننده کارآمد",
            "تعداد راهکاران",
            "تعداد کارآمد",
            "اختلاف تعداد",
            "خالص راهکاران (ریال)",
            "قابل پرداخت کارآمد (ریال)",
            "اختلاف ریالی",
            "وضعیت Join",
        ]
        inv_rows = [
            [
                r["region"],
                r["join_inv_no"],
                r["rk_inv_no"],
                r["rk_date_jalali"],
                r["rk_cust_name"],
                r["kd_factor_codes"],
                r["kd_supplier_factor_no"],
                r["kd_date_jalali"],
                r["kd_supplier"],
                r["rk_qty"],
                r["kd_qty"],
                r["qty_diff"],
                r["rk_net"],
                r["kd_net"],
                r["net_diff"],
                r["join_status"],
            ]
            for r in res["invoice_matches"]
        ]
        add_sheet("تطبیق فاکتورها (Join)", inv_headers, inv_rows, num_cols={10, 11, 12, 13, 14, 15}, status_col=16)

        zp_headers = [
            "تاریخ شمسی",
            "شعبه / منطقه",
            "نام شعبه در کارآمد",
            "شماره فاکتور کارآمد",
            "شماره فاکتور فروش (مرجع)",
            "تأمین‌کننده",
            "شرح فاکتور",
            "کد کالا کارآمد",
            "کد معادل راهکاران",
            "نام کالا",
            "کارتن (MasterT)",
            "جزء (SlaveT)",
            "جمع تعدادی (TotalT)",
        ]
        zp_rows = [
            [
                r["date_jalali"],
                r["region"],
                r["branch_name"],
                r["factor_code"],
                r["supplier_factor_no"],
                r["supplier"],
                r["description"],
                r["goods_code"],
                r["canon_code"],
                r["goods_name"],
                r["master_t"],
                r["slave_t"],
                r["total_t"],
            ]
            for r in res["zero_price_rows"]
        ]
        add_sheet("ردیف‌های فی صفر کارآمد", zp_headers, zp_rows, num_cols={11, 12, 13})

        map_headers = [
            "کد کالا در کارآمد",
            "نام کالا در کارآمد",
            "ضریب کارتن (Unity)",
            "کد معادل در راهکاران",
            "نام کالا در راهکاران",
            "منبع / روش مپینگ",
            "جمع تعداد خرید ۱۴۰۵ در کارآمد",
        ]
        map_rows = [
            [
                kc,
                data["kd_goods"].get(kc, {}).get("name", ""),
                data["kd_goods"].get(kc, {}).get("unity", 0),
                rc,
                data["rk_prods"].get(rc, ""),
                source,
                round(qty_by_kd_code.get(kc, 0.0)),
            ]
            for kc, (rc, source) in sorted(
                mapping.items(), key=lambda kv: (-qty_by_kd_code.get(kv[0], 0.0), kv[0])
            )
        ]
        add_sheet("جدول مپینگ کالاها", map_headers, map_rows, num_cols={3, 7})

        br_map_headers = [
            "کد مشتری راهکاران",
            "نام مشتری راهکاران",
            "تعداد فاکتور ۱۴۰۵",
            "جمع تعداد ۱۴۰۵",
            "منطقه معیار",
            "کد شعبه کارآمد",
            "نام شعبه کارآمد",
        ]
        br_map_rows = []
        seen_kd_regions: set[str] = set()
        for cust in res["rk_customers"]:
            reg = cust["region"]
            kd_br = res["kd_branches"].get(reg)
            if kd_br:
                seen_kd_regions.add(reg)
            br_map_rows.append(
                [
                    cust["cust_code"],
                    cust["cust_name"],
                    cust["inv_count"],
                    cust["qty"],
                    reg,
                    kd_br["branch_code"] if kd_br else "",
                    kd_br["branch_name"] if kd_br else "—",
                ]
            )
        for reg, kd_br in res["kd_branches"].items():
            if reg not in seen_kd_regions:
                br_map_rows.append(["", "—", 0, 0, reg, kd_br["branch_code"], kd_br["branch_name"]])
        add_sheet("جدول مپینگ شعب", br_map_headers, br_map_rows, num_cols={3, 4})

        if res["excluded_invoices"]:
            ex_headers = [
                "شناسه فاکتور",
                "شماره فاکتور کارآمد",
                "تاریخ شمسی",
                "شعبه / منطقه",
                "نام شعبه در کارآمد",
                "تأمین‌کننده",
                "شرح فاکتور",
                "علت حذف",
                "تعداد ردیف",
                "جمع تعداد",
                "مبلغ کل (ریال)",
            ]
            ex_rows = [
                [
                    x["id"],
                    x["factor_code"],
                    x["date_jalali"],
                    x["region"],
                    x["branch_name"],
                    x["supplier"],
                    x["description"],
                    x["reason"],
                    x["lines"],
                    x["qty"],
                    x["net"],
                ]
                for x in res["excluded_invoices"]
            ]
            add_sheet("فاکتورهای مستثنا شده", ex_headers, ex_rows, num_cols={1, 2, 9, 10, 11})

        out = BytesIO()
        wb.save(out)
        out.seek(0)
        return out
