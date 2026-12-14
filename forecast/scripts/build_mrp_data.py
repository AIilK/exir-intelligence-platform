"""Extract active Major BOMs, separated main/weighing inventory, open purchase requests, and dated/station ledgers from Rahkaran (read-only)."""
import json
import re
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

import jdatetime
import numpy as np
import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SCRIPT_DIR.parents[1]
PLAN_PATH = ROOT_DIR / "backend" / "data" / "production_forecast" / "plan.json"
OUT_PATH = ROOT_DIR / "backend" / "data" / "production_forecast" / "mrp_data.json"

sys.path.insert(0, str(SCRIPT_DIR))
import pull_data as PD  # noqa: E402
from production_dashboard_data import TEHRAN, write_json  # noqa: E402

# Main healthy raw/packaging stores ONLY (weighing stores 31/32/33 and dormant stores are kept separate!)
MAIN_RAW_STORES = {"5", "6", "7"}
NON_BOM_DEFAULT_STORES = {"4", "5", "6", "7"}
WEIGHING_STORES = {"31", "32", "33"}
PURCHASE_CODES = {"02", "03", "55"}
USAGE_CODES = {"51", "57", "105", "05"}
NON_BOM_OUTFLOW_POS = {"69", "45", "30", "51", "57", "105"}
NON_BOM_OUTFLOW_NEG = {"18", "05"}
PR_STATE_LABELS = {
    1: "ثبت‌شده",
    2: "تأییدشده",
    3: "در حال اقدام",
    4: "نیمه‌تحویل",
}

BOM_SQL = """
SELECT CAST(pp.Code AS nvarchar(50)) AS parent_code,
       LTRIM(RTRIM(ISNULL(pp.Name, N''))) AS parent_name,
       CAST(b.Title AS nvarchar(200)) AS bom_title,
       CAST(b.DecompositionQuantity AS float) AS decomp_qty,
       CAST(cp.Code AS nvarchar(50)) AS child_code,
       LTRIM(RTRIM(ISNULL(cp.Name, N''))) AS child_name,
       LTRIM(RTRIM(ISNULL(cu.Name, N''))) AS child_unit,
       LTRIM(RTRIM(ISNULL(cc.Name, N''))) AS child_cat,
       CAST(ISNULL(n.StandardConsumption, 0) + ISNULL(n.WastageConsumption, 0) AS float) AS req_qty
FROM CAC3.BillOfMaterial b
JOIN LGS3.Part pp ON pp.PartID = b.PartRef
JOIN CAC3.BillOfMaterialNode n ON n.BillOfMaterialRef = b.BillOfMaterialID
JOIN LGS3.Part cp ON cp.PartID = n.PartRef
LEFT JOIN GNR3.Unit cu ON cu.UnitID = cp.MajorUnitRef
LEFT JOIN LGS3.Category cc ON cc.CategoryID = cp.CategoryRef
WHERE b.IsMajor = 1
  AND b.Status = 1
  AND n.ParentNodeRef IS NOT NULL
  AND ISNULL(n.IsIneffective, 0) = 0
  AND b.DecompositionQuantity > 0
"""

STOCK_SQL = """
SELECT CAST(pt.Code AS nvarchar(50)) AS code,
       LTRIM(RTRIM(ISNULL(pt.Name, N''))) AS name,
       LTRIM(RTRIM(ISNULL(u.Name, N''))) AS unit,
       LTRIM(RTRIM(ISNULL(c.Name, N''))) AS part_cat,
       CAST(st.Code AS nvarchar(20)) AS store,
       LTRIM(RTRIM(ISNULL(st.Name, N''))) AS store_name,
       CAST(SUM(CASE sp.Direction WHEN 1 THEN 1 ELSE -1 END * vi.MajorUnitQuantity) AS float) AS qty
FROM LGS3.InventoryVoucherItem vi
JOIN LGS3.InventoryVoucher iv ON iv.InventoryVoucherID = vi.InventoryVoucherRef
JOIN LGS3.InventoryVoucherSpecification sp ON sp.InventoryVoucherSpecificationID = iv.InventoryVoucherSpecificationRef
JOIN LGS3.Part pt ON pt.PartID = vi.PartRef
JOIN LGS3.Store st ON st.StoreID = iv.StoreRef
LEFT JOIN GNR3.Unit u ON u.UnitID = pt.MajorUnitRef
LEFT JOIN LGS3.Category c ON c.CategoryID = pt.CategoryRef
WHERE sp.TypeOfEffectOnStock = 1
  AND iv.State = 2
  AND iv.FiscalYearRef = (SELECT MAX(FiscalYearRef) FROM LGS3.InventoryVoucher)
GROUP BY pt.Code, pt.Name, u.Name, c.Name, st.Code, st.Name
HAVING SUM(CASE sp.Direction WHEN 1 THEN 1 ELSE -1 END * vi.MajorUnitQuantity) <> 0
"""

TEMP_STOCK_SQL = """
SELECT CAST(pt.Code AS nvarchar(50)) AS code,
       CAST(st.Code AS nvarchar(20)) AS store,
       CAST(SUM(CASE sp.Direction WHEN 1 THEN 1 ELSE -1 END * vi.MajorUnitQuantity) AS float) AS qty
FROM LGS3.InventoryVoucherItem vi
JOIN LGS3.InventoryVoucher iv ON iv.InventoryVoucherID = vi.InventoryVoucherRef
JOIN LGS3.InventoryVoucherSpecification sp ON sp.InventoryVoucherSpecificationID = iv.InventoryVoucherSpecificationRef
JOIN LGS3.Part pt ON pt.PartID = vi.PartRef
JOIN LGS3.Store st ON st.StoreID = iv.StoreRef
WHERE sp.TypeOfEffectOnStock = 1
  AND iv.State = 1
  AND iv.FiscalYearRef = (SELECT MAX(FiscalYearRef) FROM LGS3.InventoryVoucher)
GROUP BY pt.Code, st.Code
HAVING SUM(CASE sp.Direction WHEN 1 THEN 1 ELSE -1 END * vi.MajorUnitQuantity) <> 0
"""

NON_BOM_CANDIDATE_SQL = """
SELECT DISTINCT CAST(pt.Code AS nvarchar(50)) AS code,
       LTRIM(RTRIM(ISNULL(pt.Name, N''))) AS name,
       LTRIM(RTRIM(ISNULL(u.Name, N''))) AS unit,
       LTRIM(RTRIM(ISNULL(c.Name, N''))) AS part_cat
FROM LGS3.Part pt
LEFT JOIN GNR3.Unit u ON u.UnitID = pt.MajorUnitRef
LEFT JOIN LGS3.Category c ON c.CategoryID = pt.CategoryRef
WHERE pt.State = 1
  AND pt.Code NOT LIKE '8%'
  AND (
      pt.Code LIKE '1__99%'
      OR pt.Name LIKE N'%کاسه رنگ%'
      OR pt.Name LIKE N'%کاتالوگ%'
      OR EXISTS (
          SELECT 1
          FROM LGS3.InventoryVoucherItem vi
          JOIN LGS3.InventoryVoucher iv ON iv.InventoryVoucherID = vi.InventoryVoucherRef
          JOIN LGS3.InventoryVoucherSpecification sp ON sp.InventoryVoucherSpecificationID = iv.InventoryVoucherSpecificationRef
          JOIN LGS3.Store st ON st.StoreID = iv.StoreRef
          WHERE vi.PartRef = pt.PartID
            AND sp.TypeOfEffectOnStock = 1
            AND iv.State = 2
            AND st.Code IN ('5', '6', '7')
            AND iv.Date >= DATEADD(month, -24, CAST(GETDATE() AS date))
            AND pt.Code NOT LIKE '1%'
      )
      OR EXISTS (
          SELECT 1
          FROM PRC3.PurchaseRequest pr
          JOIN PRC3.PurchaseRequestItem pri ON pri.PurchaseRequestRef = pr.PurchaseRequestID
          JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = pri.PurchaseItemRef
          WHERE pi.PartRef = pt.PartID
            AND pr.State IN (1, 2, 3, 4)
            AND pri.State IN (1, 2, 3, 4)
            AND pr.RequestDate >= DATEADD(month, -18, CAST(GETDATE() AS date))
            AND pt.Code NOT LIKE '1%'
      )
  )
"""

OPEN_PR_SQL = """
SELECT CAST(pt.Code AS nvarchar(50)) AS code,
       CAST(pr.Number AS nvarchar(50)) AS pr_number,
       CONVERT(char(10), pr.RequestDate, 23) AS req_d,
       CONVERT(char(10), pri.DemandDate, 23) AS demand_d,
       pr.State AS pr_state,
       pri.State AS pri_state,
       LTRIM(RTRIM(ISNULL(pri.Description, N''))) AS pri_desc,
       LTRIM(RTRIM(ISNULL(pr.Description, N''))) AS pr_desc,
       CAST(pri.MajorUnitQuantity AS float) AS req_qty,
       CAST(
           ISNULL((SELECT SUM(di.MajorUnitQuantity)
                   FROM PRC3.DeliveryItem di
                   WHERE di.PurchaseRequestItemRef = pri.PurchaseRequestItemID AND ISNULL(di.State, 1) NOT IN (5, 6)), 0)
         + ISNULL((SELECT SUM(ddi.MajorUnitQuantity)
                   FROM PRC3.DirectDeliveryReceiptItem ddi
                   WHERE ddi.PurchaseRequestItemRef = pri.PurchaseRequestItemID AND ISNULL(ddi.State, 1) NOT IN (5, 6)), 0)
       AS float) AS delivered_qty
FROM PRC3.PurchaseRequest pr
JOIN PRC3.PurchaseRequestItem pri ON pri.PurchaseRequestRef = pr.PurchaseRequestID
JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = pri.PurchaseItemRef
JOIN LGS3.Part pt ON pt.PartID = pi.PartRef
WHERE pr.State IN (1, 2, 3, 4)
  AND pri.State IN (1, 2, 3, 4)
  AND pr.RequestDate >= DATEADD(month, -18, CAST(GETDATE() AS date))
"""

LEDGER_SQL = """
SELECT CAST(pt.Code AS nvarchar(50)) AS code,
       CONVERT(char(10), iv.Date, 23) AS d,
       CAST(sp.Code AS nvarchar(20)) AS spec_code,
       LTRIM(RTRIM(ISNULL(sp.Name, N''))) AS spec_name,
       CAST(st.Code AS nvarchar(20)) AS store,
       LTRIM(RTRIM(ISNULL(st.Name, N''))) AS store_name,
       LTRIM(RTRIM(ISNULL(dl.Title, ISNULL(NULLIF(vi.CounterpartEntityText, N''), ISNULL(iv.CounterpartEntityText, N'سایر'))))) AS station,
       CAST(SUM(vi.MajorUnitQuantity) AS float) AS qty
FROM LGS3.InventoryVoucherItem vi
JOIN LGS3.InventoryVoucher iv ON iv.InventoryVoucherID = vi.InventoryVoucherRef
JOIN LGS3.InventoryVoucherSpecification sp ON sp.InventoryVoucherSpecificationID = iv.InventoryVoucherSpecificationRef
JOIN LGS3.Part pt ON pt.PartID = vi.PartRef
JOIN LGS3.Store st ON st.StoreID = iv.StoreRef
LEFT JOIN FIN3.DL dl ON dl.Code = vi.Level5DLCode
WHERE sp.TypeOfEffectOnStock = 1
  AND iv.State = 2
  AND sp.Code IN ('02', '03', '55', '51', '57', '105', '05', '69', '45', '30', '18')
  AND iv.Date >= '2023-03-21'
  AND iv.Date <= CAST(GETDATE() AS date)
GROUP BY pt.Code, CONVERT(char(10), iv.Date, 23), sp.Code, sp.Name, st.Code, st.Name,
         LTRIM(RTRIM(ISNULL(dl.Title, ISNULL(NULLIF(vi.CounterpartEntityText, N''), ISNULL(iv.CounterpartEntityText, N'سایر')))))
"""

INVOICE_SQL = """
SELECT CAST(pt.Code AS nvarchar(50)) AS code,
       CAST(inv.Number AS nvarchar(50)) AS inv_no,
       CONVERT(char(10), inv.InvoiceDate, 23) AS inv_d,
       LTRIM(RTRIM(COALESCE(NULLIF(p.CompanyName, N''), NULLIF(p.FullName, N''), N'نامشخص'))) AS supplier,
       LTRIM(RTRIM(ISNULL(cur.Title, N'ریال'))) AS currency,
       CAST(SUM(ii.MajorUnitQuantity) AS float) AS qty,
       CAST(SUM(ii.Price) AS float) AS price,
       CAST(SUM(ii.NetPrice) AS float) AS net_price
FROM PRC3.Invoice inv
JOIN PRC3.InvoiceItem ii ON ii.InvoiceRef = inv.InvoiceID
JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = ii.PurchaseItemRef
JOIN LGS3.Part pt ON pt.PartID = pi.PartRef
LEFT JOIN PRC3.Supplier s ON s.SupplierID = COALESCE(ii.SupplierRef, inv.SupplierRef)
LEFT JOIN GNR3.Party p ON p.PartyID = s.PartyRef
LEFT JOIN GNR3.Currency cur ON cur.CurrencyID = COALESCE(ii.CurrencyRef, inv.CurrencyRef)
WHERE inv.State = 3
  AND ISNULL(ii.State, 3) <> 4
  AND ii.MajorUnitQuantity > 0
  AND inv.InvoiceDate <= CAST(GETDATE() AS date)
GROUP BY pt.Code, inv.Number, CONVERT(char(10), inv.InvoiceDate, 23),
         LTRIM(RTRIM(COALESCE(NULLIF(p.CompanyName, N''), NULLIF(p.FullName, N''), N'نامشخص'))),
         LTRIM(RTRIM(ISNULL(cur.Title, N'ریال')))
"""


def _norm_unit(u: str) -> str:
    s = str(u or "").strip().rstrip(".")
    return s or "عدد"


def _kind_of(code: str) -> str:
    c = str(code or "").strip()
    if c.startswith("2"):
        return "raw"
    if c.startswith("3"):
        return "packaging"
    return "other"


PREFIX_3_GROUP = {
    "201": "اسانس",
    "202": "مواد اولیه مایع / حلال",
    "203": "روغن و ویتامین",
    "204": "رنگدانه و پیگمنت",
    "205": "مواد اولیه پودری / شیمیایی",
    "311": "تیوب",
    "312": "شیشه",
    "315": "درب",
    "316": "جعبه",
    "317": "کارتن",
    "318": "لیبل",
    "319": "والو / پمپ / افشانه",
    "320": "دگمه اسپری",
    "321": "نایلون / کیسه",
    "322": "فرچه",
    "323": "واشر / استاپر",
    "324": "قالب آرایشی",
    "327": "مقسم کارتن",
    "328": "بروشور / پوستر",
    "330": "فویل",
    "399": "لوازم جانبی بسته‌بندی",
    "416": "نایلون شیرینگ",
    "125": "اقلام تبلیغاتی",
}

PKG_LINE_2 = {
    "01": "رنگ مو",
    "02": "اکسیدان",
    "03": "اسپری",
    "04": "پودر دکلره",
    "05": "واکس مو",
    "06": "سرم مو",
    "07": "نرم‌کننده مو",
    "08": "ژل مو",
    "09": "ماسک مو",
    "10": "شامپو",
    "11": "دئودورانت",
    "12": "موبر / وکس",
    "13": "کرم دست و صورت",
    "14": "دوفازی",
    "15": "کرم موبر",
    "18": "رنگ ابرو",
    "50": "لاک ناخن",
    "51": "کرم پودر",
    "52": "پنکک",
    "53": "رژگونه",
    "54": "رژلب",
    "56": "آرایش‌پاک‌کن / کانسیلر",
    "57": "موس صورت",
    "59": "ریمل",
    "61": "خط چشم / بالم لب",
    "62": "خط چشم",
    "68": "سایه چشم",
    "70": "افترشیو",
    "71": "کف ریش",
}


def _classify_code(code: str, name: str) -> tuple[str, str]:
    """Decode Rahkaran 3-digit prefix + middle line digits into (item_group, code_line)."""
    c = str(code or "").strip()
    n = str(name or "")
    p3 = c[:3]
    mid2 = c[3:5] if len(c) >= 5 else ""
    line = PKG_LINE_2.get(mid2, "") if c.startswith("3") else ""

    if p3 == "310":
        if mid2 in ("03", "71") or "آلومینیوم" in n or "فلزی" in n or ("اسپری" in n and "گره" not in n):
            grp = "قوطی فلزی / اسپری"
        elif mid2 == "12":
            grp = "ظرف آلومینیومی"
        elif mid2 in ("54", "56", "57", "59", "61", "62") or "پوکه" in n:
            grp = "پوکه / ظرف آرایشی"
        else:
            grp = "قوطی پلاستیکی / پت"
        return grp, line
    if c.startswith("8"):
        return "نیمه‌ساخته", ""
    if re.match(r"^1\d\d99", c) or "کاسه رنگ" in n or "کاتالوگ" in n:
        return "اقلام تبلیغاتی / خارج از BOM", ""
    if p3 in PREFIX_3_GROUP:
        return PREFIX_3_GROUP[p3], line
    if c.startswith("2"):
        return "مواد اولیه سایر", ""
    if c.startswith("3"):
        return "بسته‌بندی سایر", line
    return "سایر اقلام", ""


def _explode_boms(bom_df: pd.DataFrame):
    """Recursively explode all active Major BOMs to leaf ingredients."""
    bom_map = {}
    meta_map = {}
    for parent_code, grp in bom_df.groupby("parent_code"):
        p_code = str(parent_code)
        first = grp.iloc[0]
        decomp = float(first["decomp_qty"])
        title = str(first["bom_title"] or "").strip()
        children = []
        for row in grp.itertuples(index=False):
            c_code = str(row.child_code)
            per_unit = float(row.req_qty) / decomp
            if per_unit <= 0:
                continue
            children.append((c_code, per_unit))
            meta_map.setdefault(
                c_code,
                {
                    "name": str(row.child_name or "").strip(),
                    "unit": _norm_unit(row.child_unit),
                    "part_cat": str(getattr(row, "child_cat", "") or "").strip(),
                },
            )
        if children:
            bom_map[p_code] = (title, children)

    memo = {}

    def expand(code: str, stack: frozenset[str], depth: int = 0) -> dict[str, float]:
        if code not in bom_map or depth >= 8 or code in stack:
            return {code: 1.0}
        if code in memo and not (stack & {code}):
            return memo[code]
        acc: dict[str, float] = {}
        next_stack = stack | {code}
        _, children = bom_map[code]
        for child_code, factor in children:
            if child_code in bom_map and child_code not in next_stack and depth + 1 < 8:
                sub = expand(child_code, next_stack, depth + 1)
                for leaf_code, leaf_factor in sub.items():
                    acc[leaf_code] = acc.get(leaf_code, 0.0) + factor * leaf_factor
            else:
                acc[child_code] = acc.get(child_code, 0.0) + factor
        if not stack:
            memo[code] = acc
        return acc

    sku_bom = {}
    leaf_codes = set()
    for code, (title, _) in bom_map.items():
        leaves = expand(code, frozenset())
        items = [[lc, round(float(qty), 8)] for lc, qty in sorted(leaves.items()) if lc != code and qty > 0]
        if items:
            sku_bom[code] = {"bom_title": title, "items": items}
            if not code.startswith("8"):
                leaf_codes.update(lc for lc, _ in items)
    if not leaf_codes:
        for entry in sku_bom.values():
            leaf_codes.update(lc for lc, _ in entry["items"])
    return sku_bom, meta_map, leaf_codes


def _compute_non_bom_forecast(
    usg: pd.DataFrame | None,
    closed_month: str,
    season_12: list[float],
) -> dict:
    """Compute deseasonalized monthly baseline & ABC-like variability for a non-BOM item."""
    if usg is None or usg.empty:
        return {"monthly_base": 0.0, "monthly_sd": 0.0, "active_months_12m": 0, "total_12m": 0.0, "abc_class": "-"}
    # Build last 12 closed Jalali months ending at closed_month
    try:
        cy, cm = map(int, closed_month.split("/"))
    except Exception:
        today_j = jdatetime.date.fromgregorian(date=datetime.now(TEHRAN).date())
        cy, cm = today_j.year, today_j.month
        cm -= 1
        if cm <= 0:
            cm += 12
            cy -= 1
    idx = cy * 12 + (cm - 1)
    months_12 = []
    for k in range(11, -1, -1):
        yy, mm = divmod(idx - k, 12)
        months_12.append(f"{yy:04d}/{mm + 1:02d}")
    m_series = usg.groupby("pm")["signed_qty"].sum()
    vals = [max(0.0, float(m_series.get(m, 0.0))) for m in months_12]
    total_12m = sum(vals)
    active_months = sum(1 for v in vals if v > 0)
    if total_12m <= 0:
        return {"monthly_base": 0.0, "monthly_sd": 0.0, "active_months_12m": 0, "total_12m": 0.0, "abc_class": "-"}
    # Use recent 6 closed months if item was active in last 6m, else 12m
    recent_6 = vals[-6:]
    use_vals = recent_6 if sum(recent_6) > 0 else vals
    use_months = months_12[-6:] if sum(recent_6) > 0 else months_12
    deseason = []
    for m, v in zip(use_months, use_vals):
        mi = int(m.split("/")[1]) - 1
        sf = float(season_12[mi]) if 0 <= mi < len(season_12) and season_12[mi] > 0 else 1.0
        deseason.append(v / sf)
    arr = np.array(deseason, dtype=float)
    base = float(arr.mean()) if len(arr) else 0.0
    sd = float(arr.std()) if len(arr) else 0.0
    abc = "A" if active_months >= 8 else ("B" if active_months >= 4 else "C")
    return {
        "monthly_base": round(base, 3),
        "monthly_sd": round(sd, 3),
        "active_months_12m": int(active_months),
        "total_12m": round(total_12m, 2),
        "abc_class": abc,
    }


def main():
    with closing(PD.rahkaran()) as cn:
        bom_df = PD.df(cn, BOM_SQL)
        stock_df = PD.df(cn, STOCK_SQL)
        temp_stock_df = PD.df(cn, TEMP_STOCK_SQL)
        non_bom_df = PD.df(cn, NON_BOM_CANDIDATE_SQL)
        open_pr_df = PD.df(cn, OPEN_PR_SQL)
        ledger_df = PD.df(cn, LEDGER_SQL)
        invoice_df = PD.df(cn, INVOICE_SQL)

    sku_bom, part_meta, leaf_codes = _explode_boms(bom_df)
    print(f"Exploded Major BOMs: {len(sku_bom):,} parts -> {len(leaf_codes):,} unique leaf ingredients", flush=True)

    # Identify active non-BOM items (promotional 1xx99/کاسه رنگ/کاتالوگ + non-BOM items in stores 5/6/7)
    active_stock_codes = set(stock_df["code"].astype(str))
    active_pr_codes = set(open_pr_df["code"].astype(str))
    active_ledger_codes = set(ledger_df["code"].astype(str))
    non_bom_codes = set()
    for row in non_bom_df.itertuples(index=False):
        c = str(row.code)
        if c in leaf_codes:
            continue
        is_promo = bool(re.match(r"^1\d\d99", c) or "کاسه رنگ" in str(row.name or "") or "کاتالوگ" in str(row.name or ""))
        if not is_promo and c not in active_stock_codes and c not in active_pr_codes and c not in active_ledger_codes:
            continue
        if is_promo and c not in active_stock_codes and c not in active_pr_codes and c not in active_ledger_codes:
            continue
        non_bom_codes.add(c)
        part_meta.setdefault(
            c,
            {
                "name": str(row.name or "").strip(),
                "unit": _norm_unit(row.unit),
                "part_cat": str(row.part_cat or "").strip(),
            },
        )
    all_codes = leaf_codes | non_bom_codes
    print(f"Non-BOM active items added: {len(non_bom_codes):,} -> total MRP items: {len(all_codes):,}", flush=True)

    plan_coverage = {"forecast_skus": 0, "forecast_with_bom": 0, "need_skus": 0, "need_with_bom": 0}
    closed_month = ""
    season_12 = [1.0] * 12
    if PLAN_PATH.is_file():
        plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
        ov = plan.get("overview", {})
        closed_month = str(ov.get("closed_month") or "")
        seas = ov.get("seasonality") or {}
        hyb_s = seas.get("hybrid") or [1.0] * 12
        b2b_s = seas.get("b2b") or [1.0] * 12
        season_12 = [(float(h) + float(b)) / 2.0 for h, b in zip(hyb_s, b2b_s)]
        for r in plan.get("products", []):
            code = str(r["code"])
            has_bom = code in sku_bom
            if r.get("has_forecast"):
                plan_coverage["forecast_skus"] += 1
                plan_coverage["forecast_with_bom"] += int(has_bom)
            if (r.get("production_need") or 0) > 0:
                plan_coverage["need_skus"] += 1
                plan_coverage["need_with_bom"] += int(has_bom)

    stock_sub = stock_df.loc[stock_df["code"].isin(all_codes)].copy()
    temp_sub = temp_stock_df.loc[temp_stock_df["code"].isin(all_codes)].copy()
    ledger_sub = ledger_df.loc[ledger_df["code"].isin(all_codes)].copy()
    pr_sub = open_pr_df.loc[open_pr_df["code"].isin(all_codes)].copy()
    inv_sub = invoice_df.loc[invoice_df["code"].isin(all_codes)].copy()

    # Jalali dates map across ledger, open PRs, and procurement invoices
    today_dt = datetime.now(TEHRAN).date()
    cutoff_12m = (pd.Timestamp(today_dt) - pd.Timedelta(days=365)).date().isoformat()
    uniq_dates = sorted(
        set(ledger_sub["d"].dropna().astype(str))
        | set(pr_sub["req_d"].dropna().astype(str))
        | set(pr_sub["demand_d"].dropna().astype(str))
        | set(inv_sub["inv_d"].dropna().astype(str))
    )
    j_map, pm_map, py_map = {}, {}, {}
    for ds in uniq_dates:
        if not ds or ds == "None":
            continue
        jd = jdatetime.date.fromgregorian(date=pd.Timestamp(ds).date())
        j_map[ds] = f"{jd.year:04d}/{jd.month:02d}/{jd.day:02d}"
        pm_map[ds] = f"{jd.year:04d}/{jd.month:02d}"
        py_map[ds] = f"{jd.year:04d}"

    # Procurement invoices (فاکتور مرور تدارکات) grouped by ingredient
    invoices_by_code: dict[str, list[dict]] = {}
    if not inv_sub.empty:
        inv_sub["pd"] = inv_sub["inv_d"].map(j_map)
        inv_sub["py"] = inv_sub["inv_d"].map(py_map)
        for code, grp in inv_sub.groupby("code"):
            c = str(code)
            grp_s = grp.sort_values(["inv_d", "inv_no"], ascending=[False, False])
            rows_out = []
            for r in grp_s.itertuples(index=False):
                qty = float(r.qty or 0.0)
                if qty <= 0:
                    continue
                price = float(r.price or 0.0)
                net_price = float(r.net_price or 0.0)
                unit_price = price / qty
                net_unit_price = net_price / qty
                rows_out.append({
                    "y": str(r.py),
                    "pd": str(r.pd),
                    "d": str(r.inv_d),
                    "inv_no": str(r.inv_no),
                    "supplier": str(r.supplier or "نامشخص").strip(),
                    "qty": round(qty, 2),
                    "unit_price": round(unit_price, 2),
                    "net_unit_price": round(net_unit_price, 2),
                    "net_price": round(net_price, 0),
                    "currency": str(r.currency or "ریال").strip(),
                })
            if rows_out:
                invoices_by_code[c] = rows_out

    ledger_sub["pd"] = ledger_sub["d"].map(j_map)
    ledger_sub["pm"] = ledger_sub["d"].map(pm_map)
    ledger_sub["py"] = ledger_sub["d"].map(py_map)
    is_non_bom_row = ledger_sub["code"].astype(str).isin(non_bom_codes)
    ledger_sub["signed_qty"] = ledger_sub.apply(
        lambda r: (-float(r["qty"]) if r["spec_code"] in ("55", "05", "18") else float(r["qty"])),
        axis=1,
    )
    ledger_sub["is_purchase"] = ledger_sub["spec_code"].isin(PURCHASE_CODES)
    ledger_sub["is_usage"] = (
        ledger_sub["spec_code"].isin(USAGE_CODES) & (~is_non_bom_row)
    ) | (
        ledger_sub["spec_code"].isin(NON_BOM_OUTFLOW_POS | NON_BOM_OUTFLOW_NEG) & is_non_bom_row
    )

    # Open purchase requests per ingredient (all open PRs, not capped at 20)
    open_pr_by_code = {}
    if not pr_sub.empty:
        pr_sub["open_qty"] = (pr_sub["req_qty"].astype(float) - pr_sub["delivered_qty"].astype(float)).clip(lower=0.0)
        pr_sub = pr_sub.loc[pr_sub["open_qty"] > 0.001].copy()
        pr_sub["pd"] = pr_sub["req_d"].map(j_map)
        pr_sub["demand_pd"] = pr_sub["demand_d"].map(lambda x: j_map.get(str(x), "") if pd.notna(x) else "")
        for code, grp in pr_sub.groupby("code"):
            c = str(code)
            grp_s = grp.sort_values("req_d", ascending=False)
            prs_out = []
            for r in grp_s.itertuples(index=False):
                st_code = int(getattr(r, "pri_state", None) or getattr(r, "pr_state", 0) or 0)
                desc = str(getattr(r, "pri_desc", "") or "").strip() or str(getattr(r, "pr_desc", "") or "").strip()
                prs_out.append({
                    "number": str(r.pr_number),
                    "d": str(r.req_d),
                    "pd": str(r.pd or ""),
                    "demand_d": str(getattr(r, "demand_d", "") or ""),
                    "demand_pd": str(getattr(r, "demand_pd", "") or ""),
                    "req_qty": round(float(r.req_qty), 2),
                    "delivered_qty": round(float(r.delivered_qty), 2),
                    "open_qty": round(float(r.open_qty), 2),
                    "state_label": PR_STATE_LABELS.get(st_code, f"وضعیت {st_code}"),
                    "description": desc,
                })
            open_pr_by_code[c] = {
                "open_pr_qty": round(float(grp_s["open_qty"].sum()), 2),
                "open_prs": prs_out,
            }

    # Informational temporary stock (iv.State = 1) keyed by (code, store)
    temp_by_code_store = {}
    if not temp_sub.empty:
        for r in temp_sub.itertuples(index=False):
            temp_by_code_store[(str(r.code), str(r.store))] = float(r.qty or 0.0)

    # Stock grouped by ingredient (main 5/6/7 vs weighing 31/32/33 vs dormant)
    stock_by_code = {}
    for code, grp in stock_sub.groupby("code"):
        c = str(code)
        is_nb = c in non_bom_codes
        first = grp.iloc[0]
        part_meta.setdefault(
            c,
            {
                "name": str(first["name"] or "").strip(),
                "unit": _norm_unit(first["unit"]),
                "part_cat": str(first.get("part_cat") or "").strip(),
            },
        )
        if not part_meta[c].get("part_cat"):
            part_meta[c]["part_cat"] = str(first.get("part_cat") or "").strip()
        stores = []
        main_tot = 0.0
        weighing_tot = 0.0
        dormant_tot = 0.0
        temp_tot = 0.0
        default_store_set = NON_BOM_DEFAULT_STORES if is_nb else MAIN_RAW_STORES
        for row in grp.sort_values("qty", ascending=False).itertuples(index=False):
            q = float(row.qty)
            st_code = str(row.store)
            is_main = st_code in default_store_set
            is_weigh = st_code in WEIGHING_STORES
            t_qty = temp_by_code_store.get((c, st_code), 0.0)
            if is_main:
                main_tot += q
                temp_tot += t_qty
            elif is_weigh:
                weighing_tot += q
            else:
                dormant_tot += q
            st_entry = {
                "store": st_code,
                "store_name": str(row.store_name or "").strip(),
                "qty": round(q, 2),
                "active": is_main,
                "store_group": "main" if is_main else ("weighing" if is_weigh else "dormant"),
            }
            if abs(t_qty) > 1e-6:
                st_entry["temp_qty"] = round(t_qty, 2)
            stores.append(st_entry)
        stock_by_code[c] = {
            "current_stock": round(max(0.0, main_tot), 2),
            "weighing_stock": round(max(0.0, weighing_tot), 2),
            "dormant_stock": round(dormant_tot, 2),
            "temp_stock": round(temp_tot, 2),
            "stores": stores,
        }

    ledger_by_code = {str(c): g for c, g in ledger_sub.groupby("code")}

    ingredients = {}
    for code in sorted(all_codes):
        is_nb = code in non_bom_codes
        meta = part_meta.get(code, {"name": "", "unit": "عدد"})
        st = stock_by_code.get(
            code,
            {
                "current_stock": 0.0,
                "weighing_stock": 0.0,
                "dormant_stock": 0.0,
                "temp_stock": sum(
                    v for (cc, sc), v in temp_by_code_store.items()
                    if cc == code and sc in (NON_BOM_DEFAULT_STORES if is_nb else MAIN_RAW_STORES)
                ),
                "stores": [],
            },
        )
        pr_info = open_pr_by_code.get(code, {"open_pr_qty": 0.0, "open_prs": []})
        lg = ledger_by_code.get(code)

        bought_12m = used_12m = bought_24m = used_24m = 0.0
        bought_1402 = used_1402 = bought_1403 = used_1403 = 0.0
        bought_1404 = used_1404 = bought_1405 = used_1405 = 0.0
        source_type = ""
        last_p_date = last_p_pd = last_u_date = last_u_pd = None
        last_p_qty = last_u_qty = 0.0
        monthly_history = []
        purchases = []
        usages = []
        stations_by_year = {"1404": [], "1405": []}

        if lg is not None and not lg.empty:
            pur = lg.loc[lg["is_purchase"]].copy()
            usg = lg.loc[lg["is_usage"]].copy()

            cutoff_24m = (pd.Timestamp(today_dt) - pd.Timedelta(days=730)).date().isoformat()
            bought_24m = float(pur.loc[pur["d"] >= cutoff_24m, "signed_qty"].sum()) if not pur.empty else 0.0
            used_24m = float(usg.loc[usg["d"] >= cutoff_24m, "signed_qty"].sum()) if not usg.empty else 0.0
            bought_12m = float(pur.loc[pur["d"] >= cutoff_12m, "signed_qty"].sum()) if not pur.empty else 0.0
            used_12m = float(usg.loc[usg["d"] >= cutoff_12m, "signed_qty"].sum()) if not usg.empty else 0.0

            if not pur.empty:
                bought_1402 = float(pur.loc[pur["py"] == "1402", "signed_qty"].sum())
                bought_1403 = float(pur.loc[pur["py"] == "1403", "signed_qty"].sum())
                bought_1404 = float(pur.loc[pur["py"] == "1404", "signed_qty"].sum())
                bought_1405 = float(pur.loc[pur["py"] == "1405", "signed_qty"].sum())
                has_foreign = (pur["spec_code"] == "03").any()
                has_domestic = (pur["spec_code"] == "02").any()
                source_type = "خارجی / داخلی" if (has_foreign and has_domestic) else ("خارجی" if has_foreign else ("داخلی" if has_domestic else ""))
                pur_sorted = pur.sort_values(["d", "qty"], ascending=[False, False])
                pur_pos = pur_sorted.loc[pur_sorted["signed_qty"] > 0]
                if not pur_pos.empty:
                    top_p = pur_pos.iloc[0]
                    last_p_date = str(top_p["d"])
                    last_p_pd = str(top_p["pd"])
                    last_p_qty = round(float(pur_pos.loc[pur_pos["d"] == last_p_date, "signed_qty"].sum()), 2)
                for row in pur_sorted.head(25).itertuples(index=False):
                    purchases.append({
                        "d": str(row.d),
                        "pd": str(row.pd),
                        "qty": round(float(row.signed_qty), 2),
                        "spec": str(row.spec_name),
                        "store": str(row.store_name),
                    })

            if not usg.empty:
                used_1402 = float(usg.loc[usg["py"] == "1402", "signed_qty"].sum())
                used_1403 = float(usg.loc[usg["py"] == "1403", "signed_qty"].sum())
                used_1404 = float(usg.loc[usg["py"] == "1404", "signed_qty"].sum())
                used_1405 = float(usg.loc[usg["py"] == "1405", "signed_qty"].sum())
                for yr in ("1404", "1405"):
                    sub_y = usg.loc[usg["py"] == yr]
                    if not sub_y.empty:
                        by_st = sub_y.groupby("station")["signed_qty"].sum()
                        by_st = by_st[by_st > 0].sort_values(ascending=False)
                        tot_y = float(by_st.sum()) or 1.0
                        stations_by_year[yr] = [
                            {"station": str(sname), "qty": round(float(q), 2), "pct": round(100.0 * float(q) / tot_y, 1)}
                            for sname, q in by_st.items()
                        ]
                usg_sorted = usg.sort_values(["d", "qty"], ascending=[False, False])
                usg_pos = usg_sorted.loc[usg_sorted["signed_qty"] > 0]
                if not usg_pos.empty:
                    top_u = usg_pos.iloc[0]
                    last_u_date = str(top_u["d"])
                    last_u_pd = str(top_u["pd"])
                    last_u_qty = round(float(usg_pos.loc[usg_pos["d"] == last_u_date, "signed_qty"].sum()), 2)
                for row in usg_sorted.head(25).itertuples(index=False):
                    usages.append({
                        "d": str(row.d),
                        "pd": str(row.pd),
                        "qty": round(float(row.signed_qty), 2),
                        "spec": str(row.spec_name),
                        "store": str(row.store_name),
                        "station": str(row.station),
                    })

            m_pur = pur.groupby("pm")["signed_qty"].sum() if not pur.empty else pd.Series(dtype=float)
            m_usg = usg.groupby("pm")["signed_qty"].sum() if not usg.empty else pd.Series(dtype=float)
            all_pms = sorted(set(m_pur.index) | set(m_usg.index))[-15:]
            for pm in all_pms:
                monthly_history.append({
                    "pm": str(pm),
                    "bought": round(float(m_pur.get(pm, 0.0)), 2),
                    "used": round(float(m_usg.get(pm, 0.0)), 2),
                })

        item_group, code_line = _classify_code(code, meta["name"])
        invs = invoices_by_code.get(code, [])
        seen_sup = []
        for inv_row in invs:
            sn = str(inv_row.get("supplier") or "").strip()
            if sn and sn != "نامشخص" and sn not in seen_sup:
                seen_sup.append(sn)
        last_inv = invs[0] if invs else None
        recent_qtys = sorted(float(x["qty"]) for x in invs[:5] if float(x.get("qty") or 0) > 0)
        typical_order_qty = recent_qtys[len(recent_qtys) // 2] if recent_qtys else 0.0

        nb_forecast = _compute_non_bom_forecast(usg if lg is not None and not lg.empty else None, closed_month, season_12) if is_nb else None

        ingredients[code] = {
            "code": code,
            "name": meta["name"],
            "unit": meta["unit"],
            "kind": _kind_of(code),
            "is_non_bom": is_nb,
            "non_bom_forecast": nb_forecast,
            "con": code[:3],
            "item_group": item_group,
            "code_line": code_line,
            "part_category": meta.get("part_cat") or "",
            "source_type": source_type,
            "suppliers": seen_sup,
            "last_supplier": (last_inv["supplier"] if last_inv else ""),
            "last_invoice_pd": (last_inv["pd"] if last_inv else ""),
            "last_unit_price": (float(last_inv["unit_price"]) if last_inv else 0.0),
            "last_net_unit_price": (float(last_inv["net_unit_price"]) if last_inv else 0.0),
            "typical_order_qty": round(float(typical_order_qty), 2),
            "current_stock": st["current_stock"],
            "weighing_stock": st["weighing_stock"],
            "dormant_stock": st["dormant_stock"],
            "temp_stock": round(float(st.get("temp_stock") or 0.0), 2),
            "stores": st["stores"],
            "open_pr_qty": pr_info["open_pr_qty"],
            "open_prs": pr_info["open_prs"],
            "bought_1402": round(max(0.0, bought_1402), 2),
            "used_1402": round(max(0.0, used_1402), 2),
            "bought_1403": round(max(0.0, bought_1403), 2),
            "used_1403": round(max(0.0, used_1403), 2),
            "bought_1404": round(max(0.0, bought_1404), 2),
            "used_1404": round(max(0.0, used_1404), 2),
            "bought_1405": round(max(0.0, bought_1405), 2),
            "used_1405": round(max(0.0, used_1405), 2),
            "stations_by_year": stations_by_year,
            "bought_12m": round(max(0.0, bought_12m), 2),
            "used_12m": round(max(0.0, used_12m), 2),
            "bought_24m": round(max(0.0, bought_24m), 2),
            "used_24m": round(max(0.0, used_24m), 2),
            "last_purchase_date": last_p_date,
            "last_purchase_pd": last_p_pd,
            "last_purchase_qty": last_p_qty,
            "last_usage_date": last_u_date,
            "last_usage_pd": last_u_pd,
            "last_usage_qty": last_u_qty,
            "monthly_history": monthly_history,
            "purchases": purchases,
            "usages": usages,
            "procurement_invoices": invs,
        }

    fin_bom = {c: v for c, v in sku_bom.items() if not str(c).startswith("8")}
    payload = {
        "generated_at": datetime.now(TEHRAN).isoformat(timespec="seconds"),
        "formula_rule": "IsMajor=1 AND Status=1 (فرمول اصلی فعال)",
        "voucher_rule": "iv.State = 2 (فقط اسناد دائم)",
        "active_stores": sorted(MAIN_RAW_STORES),
        "non_bom_default_stores": sorted(NON_BOM_DEFAULT_STORES),
        "weighing_stores": sorted(WEIGHING_STORES),
        "plan_coverage": plan_coverage,
        "ingredient_count": len(ingredients),
        "non_bom_count": len(non_bom_codes),
        "bom_count": len(fin_bom),
        "open_pr_ingredients": len(open_pr_by_code),
        "invoice_ingredients": len(invoices_by_code),
        "sku_bom": fin_bom,
        "ingredients": ingredients,
    }
    write_json(OUT_PATH, payload)
    size_mb = OUT_PATH.stat().st_size / (1024 * 1024)
    print(f"Wrote {OUT_PATH} ({size_mb:.2f} MB) | BOMs={len(fin_bom):,} | Ingredients={len(ingredients):,} | OpenPR={len(open_pr_by_code):,} | InvoiceParts={len(invoices_by_code):,}", flush=True)


if __name__ == "__main__":
    main()
