"""Persian correspondence templates with strict grant-aware evidence projection."""

from decimal import Decimal

try:
    import jdatetime
except ImportError:
    jdatetime = None

TEMPLATE_TITLES = (
    ("auto", "انتخاب خودکار (بر اساس وضعیت پرونده)"),
    ("excess_approval", "درخواست تأیید مازاد / بررسی مالی مشتری"),
    ("shortage_supply", "پیگیری کسری کالا / مجوز کارخانه"),
    ("cross_month_promotion", "درخواست تمدید طرح فروش / پروموشن ماه بعد"),
    ("standard", "قالب عمومی هماهنگی"),
)


def template_catalog():
    return [{"key": k, "label": title} for k, title in TEMPLATE_TITLES]


def _jalali_date(value):
    if value is None:
        return "نامشخص"
    if jdatetime is not None:
        jd = jdatetime.date.fromgregorian(date=value)
        return f"{jd.year:04d}/{jd.month:02d}/{jd.day:02d}"
    return value.isoformat()


def _num(value):
    if value is None or value == "":
        return "نامشخص"
    dec = Decimal(str(value))
    if not dec.is_finite():
        return "نامشخص"
    if dec == dec.to_integral_value():
        return f"{int(dec):,}"
    return f"{dec.normalize():f}"


def _toman(rial_value):
    if rial_value is None or rial_value == "":
        return "نامشخص"
    dec = Decimal(str(rial_value))
    if not dec.is_finite():
        return "نامشخص"
    toman_val = round(dec / Decimal("10"))
    return f"{int(toman_val):,} تومان"


def _resolve_template_kind(case, purpose, template_kind, order_status):
    if template_kind and template_kind != "auto":
        return template_kind
    if purpose == "promotion" or (order_status and order_status.get("is_cross_month")):
        return "cross_month_promotion"
    if purpose == "approval":
        return "excess_approval"
    if purpose == "supply" or (
        purpose == "invoice"
        and order_status
        and order_status.get("lifecycle") in {"partial", "awaiting_invoice", "uninvoiced"}
    ):
        return "shortage_supply"
    return "standard"


def _branch_label(case):
    if case.approval_snapshot and case.approval_snapshot.branch_name:
        return case.approval_snapshot.branch_name
    if case.order_snapshot and case.order_snapshot.branch_name:
        return case.order_snapshot.branch_name
    if case.supply_snapshot and case.supply_snapshot.customer_name:
        return case.supply_snapshot.customer_name
    return case.scope


def template(
    case,
    purpose,
    *,
    template_kind="auto",
    order_comparison=None,
    order_status=None,
    supply_comparison=None,
    notes=None,
    include_customer=False,
    include_quantities=False,
):
    resolved = _resolve_template_kind(case, purpose, template_kind, order_status)
    branch = _branch_label(case)
    jdate = _jalali_date(case.business_date)

    subjects = {
        "excess_approval": f"درخواست بررسی و تأیید مالی درخواست شماره {case.number} ({branch})",
        "shortage_supply": f"پیگیری کسری کالا و صدور فاکتور/حواله مرجع {case.number} ({branch})",
        "cross_month_promotion": f"درخواست بررسی و تمدید پروموشن/طرح فروش درخواست {case.number} ({branch})",
        "standard": f"هماهنگی و پیگیری مرجع {case.number} ({branch})",
    }
    subject = subjects.get(resolved, subjects["standard"])

    facts = [
        f"- شعبه / دامنه: {branch}",
        f"- شماره مرجع: {case.number} (تاریخ ثبت: {jdate})",
    ]
    if include_customer and case.customer is not None:
        facts.append(f"- مشتری: {case.customer.name} (کد: {case.customer.code})")

    if case.approval_snapshot is not None:
        snap = case.approval_snapshot
        facts.append(f"- مبلغ کل درخواست: {_toman(snap.total)}")
        if snap.payment_type:
            facts.append(f"- نحوه پرداخت: {snap.payment_type}")
        if snap.routing_candidate:
            facts.append(f"- مرحله منتظر تأیید: {snap.routing_candidate.name}")
        if include_customer and case.customer_finance is not None:
            cf = case.customer_finance
            if cf.ledger_balance_rial is not None:
                facts.append(f"- مانده کل دفتر کل مشتری: {_toman(cf.ledger_balance_rial)}")
            ret = cf.total_returned_count if cf.total_returned_count is not None else cf.branch_returned_count
            if ret is not None:
                ret_amt = cf.total_returned_amount if cf.total_returned_amount is not None else cf.branch_returned_amount
                facts.append(
                    f"- وضعیت چک برگشتی باز: {ret} فقره"
                    + (f" ({_toman(ret_amt)})" if ret and ret_amt is not None else "")
                )

    if case.order_snapshot is not None:
        osnap = case.order_snapshot
        if osnap.request_total is not None:
            facts.append(f"- مبلغ کل درخواست: {_toman(osnap.request_total)}")
        if osnap.invoiced_total is not None:
            facts.append(f"- جمع فاکتورشده: {_toman(osnap.invoiced_total)}")
        if osnap.remaining_amount is not None:
            facts.append(f"- مبلغ باقیمانده: {_toman(osnap.remaining_amount)}")

    invoices = [ev for ev in case.evidence if ev.kind == "invoice"]
    if invoices:
        inv_text = "، ".join(
            f"{ev.number or ev.ref} (تاریخ {_jalali_date(ev.date)}"
            + (f"، {_toman(ev.total)}" if ev.total is not None else "")
            + ")"
            for ev in invoices[:10]
        )
        facts.append(f"- فاکتورهای مرتبط: {inv_text}")

    permits = [ev for ev in case.evidence if ev.kind == "permit"]
    vouchers = [ev for ev in case.evidence if ev.kind == "outbound_voucher"]
    if permits or vouchers:
        parts = []
        if permits:
            parts.append("مجوزها: " + "، ".join(f"{ev.number or ev.ref} ({_jalali_date(ev.date)})" for ev in permits[:8]))
        if vouchers:
            parts.append("حواله‌ها: " + "، ".join(f"{ev.number or ev.ref} ({_jalali_date(ev.date)})" for ev in vouchers[:8]))
        facts.append("- اسناد انبار راهکاران: " + " | ".join(parts))

    detail_lines = []
    if include_quantities and order_comparison:
        shortages = [row for row in order_comparison if row.get("status") in {"shortage", "unbilled"}]
        if shortages:
            detail_lines.append("اقلام دارای کسری یا فاکتورنشده:")
            for row in shortages[:15]:
                title = row.get("product_name") or f"کالا {row.get('product')}"
                code = f" ({row['product_code']})" if row.get("product_code") else ""
                stock = row.get("branch_stock")
                stock_part = f" | موجودی فعلی شعبه: {_num(stock)}" if stock is not None else ""
                detail_lines.append(
                    f"  • {title}{code}: درخواستی {_num(row.get('requested_qty'))} | "
                    f"فاکتورشده {_num(row.get('invoiced_qty'))} | کسری {_num(row.get('remaining_qty'))}{stock_part}"
                )
    elif include_quantities and supply_comparison:
        unissued = [row for row in supply_comparison if Decimal(str(row.get("remaining_qty") or "0")) > 0]
        if unissued:
            detail_lines.append("اقلام منتظر مجوز یا خروج از کارخانه:")
            for row in unissued[:15]:
                title = row.get("product_name") or f"کالا {row.get('product')}"
                code = f" ({row['product_code']})" if row.get("product_code") else ""
                detail_lines.append(
                    f"  • {title}{code}: سفارش {_num(row.get('ordered_qty'))} | "
                    f"مجوز {_num(row.get('permitted_qty'))} | حواله {_num(row.get('issued_qty'))} | "
                    f"باقیمانده {_num(row.get('remaining_qty'))}"
                )

    note_texts = [
        str(n.get("body") or "").strip()
        for n in (notes or ())
        if str(n.get("body") or "").strip()
    ]
    if note_texts:
        detail_lines.append("یادداشت کارشناس فروش: " + note_texts[0])

    closings = {
        "excess_approval": (
            f"خواهشمند است با توجه به اطلاعات مالی فوق، درخواست شماره {case.number} را از نظر سقف اعتبار/تأیید مازاد بررسی و نتیجه را جهت ثبت در کارآمد اعلام فرمایید."
        ),
        "shortage_supply": (
            f"با توجه به کسری یا تکمیل‌نشدن اقلام فوق برای مرجع {case.number}، خواهشمند است وضعیت تأمین کارخانه / صدور مجوز و فاکتور باقیمانده را بررسی و نتیجه را اعلام فرمایید."
        ),
        "cross_month_promotion": (
            f"با توجه به اینکه درخواست شماره {case.number} به دلیل تأمین/تکمیل به ماه جاری منتقل شده است، خواهشمند است جهت حفظ شرایط پروموشن و تخفیفات مشتری در زمان صدور فاکتور مساعدت و نتیجه را اعلام فرمایید."
        ),
        "standard": (
            f"لطفاً وضعیت مرجع «{case.number}» را بررسی و نتیجه و اقدام بعدی را اعلام فرمایید."
        ),
    }

    sections = [
        f"موضوع: {subject}",
        "",
        "با سلام و احترام،",
        *facts,
    ]
    if detail_lines:
        sections.extend(["", *detail_lines])
    sections.extend(["", closings.get(resolved, closings["standard"]), "با تشکر و احترام"])
    return "\n".join(sections)
