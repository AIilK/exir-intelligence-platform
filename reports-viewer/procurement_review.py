"""گزارش تجمیعی مرور تدارکات به ازای هر قلم درخواست خرید در تمام سال‌های مالی."""
from collections import defaultdict
from contextlib import closing
from decimal import Decimal

from jalali import jalali_date

TITLE = "مرور تدارکات"

PRC_STATES = {
    1: "ثبت شده",
    3: "تایید شده",
    4: "در جریان",
    6: "متوقف شده",
    7: "بسته شده",
    8: "دستور شده",
}

PART_REQ_STATES = {
    1: "ثبت شده",
    2: "تایید شده",
    4: "در جریان",
    5: "پاس شده",
    6: "متوقف شده",
    7: "بسته شده",
}

COLUMNS = [
    "سال مالی",
    "کد قلم",
    "عنوان قلم",
    "واحد سنجش",
    "مرحله فعلی",
    "کارشناس خرید",
    "تامین‌کننده",
    "مرکز درخواست‌کننده",
    "دپارتمان خرید",
    "شماره درخواست کالا از انبار",
    "تاریخ درخواست کالا از انبار",
    "مقدار درخواست کالا از انبار",
    "شماره درخواست خرید",
    "تاریخ درخواست خرید",
    "تاریخ نیاز",
    "وضعیت درخواست خرید",
    "مقدار درخواست خرید",
    "شماره استعلام",
    "تاریخ استعلام",
    "مهلت استعلام",
    "وضعیت استعلام",
    "مقدار استعلام",
    "شماره پیش فاکتور",
    "تاریخ پیش فاکتور",
    "وضعیت پیش فاکتور",
    "تعداد پیش فاکتور",
    "مقدار پیش فاکتور",
    "فی پیش فاکتور",
    "مبلغ خالص پیش فاکتور",
    "ارز پیش فاکتور",
    "شماره دستور خرید",
    "تاریخ دستور خرید",
    "وضعیت دستور خرید",
    "مقدار دستور خرید",
    "مبلغ خالص دستور خرید",
    "شماره سفارش",
    "تاریخ سفارش",
    "وضعیت سفارش",
    "مقدار سفارش",
    "مبلغ خالص سفارش",
    "شماره تحویل",
    "تاریخ تحویل",
    "وضعیت تحویل",
    "مقدار تحویل شده",
    "شماره رسید موقت",
    "تاریخ رسید موقت",
    "مقدار رسید موقت",
    "شماره رسید دائم",
    "تاریخ رسید دائم",
    "مقدار رسید دائم",
    "شماره فاکتور",
    "تاریخ فاکتور",
    "وضعیت فاکتور",
    "مقدار فاکتور",
    "مبلغ خالص فاکتور",
    "شماره فاکتور برگشتی",
    "تاریخ فاکتور برگشتی",
    "مقدار برگشتی",
    "مبلغ برگشتی",
    "مانده نسبت به تحویل",
    "مانده نسبت به رسید دائم",
    "توضیحات",
]

_BASE_SQL = """
SELECT i.PurchaseRequestItemID,
       ISNULL(fy.Title, '') AS FiscalYear,
       pi.Code,
       COALESCE(p.Name, sv.Name, '') AS ItemTitle,
       ISNULL(u.Name, '') AS UnitTitle,
       ISNULL(ap.FullName, '') AS AgentName,
       ISNULL(sp.FullName, '') AS SupplierName,
       ISNULL(pl.Name, '') AS RequestingCenter,
       ISNULL(pd.Title, '') AS PurchasingDepartment,
       ISNULL(lpr.Number, '') AS PartReqNumber,
       lpr.[Date] AS PartReqDate,
       lpri.MajorUnitQuantity AS PartReqQty,
       pr.Number AS PRNumber,
       pr.RequestDate AS PRDate,
       i.DemandDate,
       i.State AS PRState,
       i.MajorUnitQuantity AS PRQty,
       ISNULL(i.Description, '') AS Description
FROM PRC3.PurchaseRequestItem i
JOIN PRC3.PurchaseRequest pr ON pr.PurchaseRequestID = i.PurchaseRequestRef
LEFT JOIN GNR3.FiscalYear fy ON fy.FiscalYearID = pr.FiscalYearRef
JOIN PRC3.PurchaseItem pi ON pi.PurchaseItemID = i.PurchaseItemRef
LEFT JOIN LGS3.Part p ON p.PartID = pi.PartRef
LEFT JOIN LGS3.Service sv ON sv.ServiceID = pi.ServiceRef
LEFT JOIN GNR3.Unit u ON u.UnitID = i.UnitRef
LEFT JOIN LGS3.Plant pl ON pl.PlantID = pr.RequestingCenterRef
LEFT JOIN PRC3.PurchasingDepartment pd ON pd.PurchasingDepartmentID = pr.PurchasingDepartmentRef
LEFT JOIN PRC3.PurchasingAgent ag ON ag.PurchasingAgentID = i.PurchasingAgentRef
LEFT JOIN GNR3.Party ap ON ap.PartyID = ag.PartyRef
LEFT JOIN PRC3.Supplier sup ON sup.SupplierID = i.SupplierRef
LEFT JOIN GNR3.Party sp ON sp.PartyID = sup.PartyRef
LEFT JOIN LGS3.PartRequestItem lpri ON i.ReferenceType = 2 AND lpri.PartRequestItemID = i.ReferenceRef
LEFT JOIN LGS3.PartRequest lpr ON lpr.PartRequestID = lpri.PartRequestRef
ORDER BY pr.RequestDate DESC, pr.Number DESC, i.RowNumber ASC
"""

_INQUIRY_SQL = """
SELECT ii.ReferenceRef AS PurchaseRequestItemID,
       i.Number,
       i.InquiryDate,
       i.InquiryDeadLineDate,
       ii.State,
       ii.MajorUnitQuantity,
       ISNULL(ap.FullName, '') AS AgentName
FROM PRC3.InquiryItem ii
JOIN PRC3.Inquiry i ON i.InquiryID = ii.InquiryRef
LEFT JOIN PRC3.PurchasingAgent ag ON ag.PurchasingAgentID = ii.PurchasingAgentRef
LEFT JOIN GNR3.Party ap ON ap.PartyID = ag.PartyRef
WHERE ii.ReferenceType = 1 AND ii.ReferenceRef IS NOT NULL
ORDER BY i.InquiryDate ASC, i.InquiryID ASC, ii.InquiryItemID ASC
"""

_QUOTATION_SQL = """
SELECT qi.PurchaseRequestItemRef AS PurchaseRequestItemID,
       q.Number,
       q.QuotationDate,
       qi.State,
       qi.MajorUnitQuantity,
       qi.Fee,
       qi.NetPrice,
       ISNULL(c.Title, '') AS CurrencyTitle,
       ISNULL(sp.FullName, '') AS SupplierName,
       ISNULL(ap.FullName, '') AS AgentName
FROM PRC3.QuotationItem qi
JOIN PRC3.Quotation q ON q.QuotationID = qi.QuotationRef
LEFT JOIN PRC3.Supplier sup ON sup.SupplierID = COALESCE(qi.SupplierRef, q.SupplierRef)
LEFT JOIN GNR3.Party sp ON sp.PartyID = sup.PartyRef
LEFT JOIN GNR3.Currency c ON c.CurrencyID = COALESCE(qi.CurrencyRef, q.CurrencyRef)
LEFT JOIN PRC3.PurchasingAgent ag ON ag.PurchasingAgentID = qi.PurchasingAgentRef
LEFT JOIN GNR3.Party ap ON ap.PartyID = ag.PartyRef
WHERE qi.PurchaseRequestItemRef IS NOT NULL
ORDER BY q.QuotationDate ASC, q.QuotationID ASC, qi.QuotationItemID ASC
"""

_PO_SQL = """
SELECT poi.PurchaseRequestItemRef AS PurchaseRequestItemID,
       po.Number,
       po.PurchaseOrderDate,
       poi.State,
       poi.MajorUnitQuantity,
       poi.NetPrice,
       ISNULL(sp.FullName, '') AS SupplierName,
       ISNULL(ap.FullName, '') AS AgentName
FROM PRC3.PurchaseOrderItem poi
JOIN PRC3.PurchaseOrder po ON po.PurchaseOrderID = poi.PurchaseOrderRef
LEFT JOIN PRC3.Supplier sup ON sup.SupplierID = poi.SupplierRef
LEFT JOIN GNR3.Party sp ON sp.PartyID = sup.PartyRef
LEFT JOIN PRC3.PurchasingAgent ag ON ag.PurchasingAgentID = poi.PurchasingAgentRef
LEFT JOIN GNR3.Party ap ON ap.PartyID = ag.PartyRef
WHERE poi.PurchaseRequestItemRef IS NOT NULL
ORDER BY po.PurchaseOrderDate ASC, po.PurchaseOrderID ASC, poi.PurchaseOrderItemID ASC
"""

_ORDER_SQL = """
SELECT oi.PurchaseRequestItemRef AS PurchaseRequestItemID,
       o.Number,
       o.OrderDate,
       oi.State,
       oi.MajorUnitQuantity,
       oi.NetPrice,
       ISNULL(sp.FullName, '') AS SupplierName,
       ISNULL(ap.FullName, '') AS AgentName
FROM PRC3.OrderItem oi
JOIN PRC3.[Order] o ON o.OrderID = oi.OrderRef
LEFT JOIN PRC3.Supplier sup ON sup.SupplierID = COALESCE(oi.SupplierRef, o.SupplierRef)
LEFT JOIN GNR3.Party sp ON sp.PartyID = sup.PartyRef
LEFT JOIN PRC3.PurchasingAgent ag ON ag.PurchasingAgentID = oi.PurchasingAgentRef
LEFT JOIN GNR3.Party ap ON ap.PartyID = ag.PartyRef
WHERE oi.PurchaseRequestItemRef IS NOT NULL
ORDER BY o.OrderDate ASC, o.OrderID ASC, oi.OrderItemID ASC
"""

_DELIVERY_SQL = """
SELECT di.PurchaseRequestItemRef AS PurchaseRequestItemID,
       d.Number,
       d.DeliveryDate,
       di.State,
       di.MajorUnitQuantity
FROM PRC3.DeliveryItem di
JOIN PRC3.Delivery d ON d.DeliveryID = di.DeliveryRef
WHERE di.PurchaseRequestItemRef IS NOT NULL
ORDER BY d.DeliveryDate ASC, d.DeliveryID ASC, di.DeliveryItemID ASC
"""

_RECEIPTS_SQL = """
WITH di AS (
  SELECT di.DeliveryItemID, di.PurchaseRequestItemRef
  FROM PRC3.DeliveryItem di
  WHERE di.PurchaseRequestItemRef IS NOT NULL
),
pm AS (
  SELECT p.ReceiptPermitItemID, di.PurchaseRequestItemRef
  FROM LGS3.ReceiptPermitItem p
  JOIN di ON p.ReferenceType = 4 AND p.ReferenceRef = di.DeliveryItemID
),
iv AS (
  SELECT i.InventoryVoucherItemID, i.ReferenceType, i.ReferenceRef,
         sp.TypeOfEffectOnStock AS eff,
         v.Number, v.[Date],
         i.MajorUnitQuantity * CASE sp.Direction WHEN 1 THEN 1 ELSE -1 END AS q
  FROM LGS3.InventoryVoucherItem i
  JOIN LGS3.InventoryVoucher v ON v.InventoryVoucherID = i.InventoryVoucherRef AND v.State <> 3
  JOIN LGS3.InventoryVoucherSpecification sp ON sp.InventoryVoucherSpecificationID = i.InventoryVoucherSpecificationRef
  WHERE i.ReferenceType IN (1, 2)
),
tmp AS (
  SELECT iv.*, pm.PurchaseRequestItemRef
  FROM iv
  JOIN pm ON iv.ReferenceType = 2 AND iv.ReferenceRef = pm.ReceiptPermitItemID
)
SELECT 0 AS Kind, PurchaseRequestItemRef, Number, [Date], q
FROM tmp
WHERE eff = 2
UNION ALL
SELECT 1 AS Kind, PurchaseRequestItemRef, Number, [Date], q
FROM tmp
WHERE eff = 1
UNION ALL
SELECT 1 AS Kind, t.PurchaseRequestItemRef, iv.Number, iv.[Date], iv.q
FROM iv
JOIN tmp t ON iv.ReferenceType = 1 AND iv.ReferenceRef = t.InventoryVoucherItemID
WHERE iv.eff = 1
ORDER BY [Date] ASC, Number ASC
"""

_INVOICE_SQL = """
SELECT ii.PurchaseRequestItemRef AS PurchaseRequestItemID,
       inv.Number,
       inv.InvoiceDate,
       ii.State,
       ii.MajorUnitQuantity,
       ii.NetPrice,
       ISNULL(sp.FullName, '') AS SupplierName
FROM PRC3.InvoiceItem ii
JOIN PRC3.Invoice inv ON inv.InvoiceID = ii.InvoiceRef
LEFT JOIN PRC3.Supplier sup ON sup.SupplierID = COALESCE(ii.SupplierRef, inv.SupplierRef)
LEFT JOIN GNR3.Party sp ON sp.PartyID = sup.PartyRef
WHERE ii.PurchaseRequestItemRef IS NOT NULL
ORDER BY inv.InvoiceDate ASC, inv.InvoiceID ASC, ii.InvoiceItemID ASC
"""

_REFUND_SQL = """
SELECT ii.PurchaseRequestItemRef AS PurchaseRequestItemID,
       r.Number,
       r.RefundDate,
       ri.MajorUnitQuantity,
       ri.NetPrice
FROM PRC3.RefundItem ri
JOIN PRC3.Refund r ON r.RefundID = ri.RefundRef
JOIN PRC3.InvoiceItem ii ON ri.ReferenceType = 2 AND ii.InvoiceItemID = ri.ReferenceRef
WHERE ii.PurchaseRequestItemRef IS NOT NULL
ORDER BY r.RefundDate ASC, r.RefundID ASC, ri.RefundItemID ASC
"""


def _dedup(items):
    seen = set()
    out = []
    for item in items:
        s = str(item).strip() if item is not None else ""
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _join_text(items):
    return "، ".join(_dedup(items))


def _fmt_dates(dates):
    valid = sorted(d for d in dates if d is not None)
    if not valid:
        return ""
    unique = _dedup(jalali_date(d) for d in valid)
    if len(unique) > 3:
        return f"{unique[0]} تا {unique[-1]}"
    return "، ".join(unique)


def _fmt_states(states):
    return _join_text(PRC_STATES.get(s, str(s)) for s in states if s is not None)


def _sum_opt(values):
    nums = [v for v in values if v is not None]
    if not nums:
        return None
    return sum(nums, Decimal(0))


def _weighted_fee(rows):
    """محاسبه فی پیش‌فاکتور: اگر یکسان باشد همان فی، وگرنه میانگین وزنی بر اساس مقدار."""
    fees = [r[5] for r in rows if r[5] is not None]
    if not fees:
        return None
    if len(set(fees)) == 1:
        return fees[0]
    total_qty = sum((r[4] or Decimal(0)) for r in rows if r[5] is not None)
    if total_qty > 0:
        weighted = sum((r[5] * (r[4] or Decimal(0))) for r in rows if r[5] is not None) / total_qty
        return round(float(weighted), 2)
    return fees[-1]


def _group_by_pri(cur, sql):
    cur.execute(sql)
    grouped = defaultdict(list)
    for row in cur.fetchall():
        grouped[row[0]].append(row)
    return grouped


def _current_stage(pr_state, has_inq, has_quo, has_po, has_ord, has_del, tmp_qty, perm_qty, has_inv, has_ref):
    if pr_state == 6:
        return "متوقف شده"
    if has_ref:
        return "فاکتور برگشتی"
    if has_inv:
        return "فاکتور شده"
    if perm_qty is not None and perm_qty > 0:
        return "رسید دائم انبار"
    if tmp_qty is not None and tmp_qty > 0:
        return "رسید موقت انبار"
    if has_del:
        return "تحویل شده"
    if has_ord:
        return "سفارش خرید"
    if has_po:
        return "دستور خرید"
    if has_quo:
        return "پیش فاکتور"
    if has_inq:
        return "استعلام"
    return "درخواست خرید"


def fetch(connect, current_fy_sql=None):
    """داده‌های تجمیعی مرور تدارکات را از دیتابیس راهکاران می‌خواند."""
    with closing(connect()) as conn:
        cur = conn.cursor()
        cur.execute(_BASE_SQL)
        base_rows = cur.fetchall()
        inquiries = _group_by_pri(cur, _INQUIRY_SQL)
        quotations = _group_by_pri(cur, _QUOTATION_SQL)
        purchase_orders = _group_by_pri(cur, _PO_SQL)
        orders = _group_by_pri(cur, _ORDER_SQL)
        deliveries = _group_by_pri(cur, _DELIVERY_SQL)
        invoices = _group_by_pri(cur, _INVOICE_SQL)
        refunds = _group_by_pri(cur, _REFUND_SQL)

        cur.execute(_RECEIPTS_SQL)
        temp_receipts = defaultdict(list)
        perm_receipts = defaultdict(list)
        for kind, pri_id, num, dt_val, qty in cur.fetchall():
            target = temp_receipts if kind == 0 else perm_receipts
            target[pri_id].append((num, dt_val, qty))

    out = []
    for base in base_rows:
        (
            pri_id, fiscal_year, code, title, unit, pr_agent, pr_supplier,
            req_center, pr_dept, part_req_num, part_req_date, part_req_qty,
            pr_num, pr_date, demand_date, pr_state, pr_qty, desc,
        ) = base

        inq_rows = inquiries.get(pri_id, ())
        quo_rows = quotations.get(pri_id, ())
        po_rows = purchase_orders.get(pri_id, ())
        ord_rows = orders.get(pri_id, ())
        del_rows = deliveries.get(pri_id, ())
        tmp_rows = temp_receipts.get(pri_id, ())
        prm_rows = perm_receipts.get(pri_id, ())
        inv_rows = invoices.get(pri_id, ())
        ref_rows = refunds.get(pri_id, ())

        agents = [pr_agent]
        if not (pr_agent or "").strip():
            agents = (
                [r[6] for r in inq_rows]
                + [r[9] for r in quo_rows]
                + [r[7] for r in po_rows]
                + [r[7] for r in ord_rows]
            )
            agents = _dedup(agents)[:1]

        suppliers = _join_text(
            [r[6] for r in inv_rows]
            + [r[6] for r in ord_rows]
            + [r[6] for r in po_rows]
            + [r[8] for r in quo_rows]
            + [pr_supplier]
        )

        del_qty = _sum_opt(r[4] for r in del_rows)
        tmp_qty = _sum_opt(r[2] for r in tmp_rows)
        prm_qty = _sum_opt(r[2] for r in prm_rows)

        stage = _current_stage(
            pr_state,
            bool(inq_rows), bool(quo_rows), bool(po_rows),
            bool(ord_rows), bool(del_rows), tmp_qty, prm_qty,
            bool(inv_rows), bool(ref_rows),
        )

        base_qty = pr_qty if pr_qty is not None else Decimal(0)
        rem_del = Decimal(0) if pr_state == 6 else base_qty - (del_qty or Decimal(0))
        rem_prm = Decimal(0) if pr_state == 6 else base_qty - (prm_qty or Decimal(0))

        out.append([
            fiscal_year,
            code,
            title,
            unit,
            stage,
            _join_text(agents),
            suppliers,
            req_center,
            pr_dept,
            part_req_num,
            jalali_date(part_req_date) if part_req_date is not None else "",
            part_req_qty,
            pr_num,
            jalali_date(pr_date) if pr_date is not None else "",
            jalali_date(demand_date) if demand_date is not None else "",
            PRC_STATES.get(pr_state, str(pr_state)) if pr_state is not None else "",
            pr_qty,
            _join_text(r[1] for r in inq_rows),
            _fmt_dates(r[2] for r in inq_rows),
            _fmt_dates(r[3] for r in inq_rows),
            _fmt_states(r[4] for r in inq_rows),
            _sum_opt(r[5] for r in inq_rows),
            _join_text(r[1] for r in quo_rows),
            _fmt_dates(r[2] for r in quo_rows),
            _fmt_states(r[3] for r in quo_rows),
            len(quo_rows) if quo_rows else None,
            _sum_opt(r[4] for r in quo_rows),
            _weighted_fee(quo_rows),
            _sum_opt(r[6] for r in quo_rows),
            _join_text(r[7] for r in quo_rows),
            _join_text(r[1] for r in po_rows),
            _fmt_dates(r[2] for r in po_rows),
            _fmt_states(r[3] for r in po_rows),
            _sum_opt(r[4] for r in po_rows),
            _sum_opt(r[5] for r in po_rows),
            _join_text(r[1] for r in ord_rows),
            _fmt_dates(r[2] for r in ord_rows),
            _fmt_states(r[3] for r in ord_rows),
            _sum_opt(r[4] for r in ord_rows),
            _sum_opt(r[5] for r in ord_rows),
            _join_text(r[1] for r in del_rows),
            _fmt_dates(r[2] for r in del_rows),
            _fmt_states(r[3] for r in del_rows),
            del_qty,
            _join_text(r[0] for r in tmp_rows),
            _fmt_dates(r[1] for r in tmp_rows),
            tmp_qty,
            _join_text(r[0] for r in prm_rows),
            _fmt_dates(r[1] for r in prm_rows),
            prm_qty,
            _join_text(r[1] for r in inv_rows),
            _fmt_dates(r[2] for r in inv_rows),
            _fmt_states(r[3] for r in inv_rows),
            _sum_opt(r[4] for r in inv_rows),
            _sum_opt(r[5] for r in inv_rows),
            _join_text(r[1] for r in ref_rows),
            _fmt_dates(r[2] for r in ref_rows),
            _sum_opt(r[3] for r in ref_rows),
            _sum_opt(r[4] for r in ref_rows),
            rem_del,
            rem_prm,
            desc,
        ])

    return COLUMNS, out
