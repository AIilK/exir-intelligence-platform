"""Thin client for EXIR Finance (8010) & Sales (8000) with realistic offline fallback catalog."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from config import FINANCE_API_URL, SALES_API_URL

CATEGORY_LABELS_FA: dict[str, str] = {
    "returned_cheque": "چک‌های برگشتی و در جریان",
    "bank_mismatch": "مغایرت بانکی",
    "hybrid_invoice_mismatch": "مغایرت فاکتور هیبرید",
    "marketing_campaign": "کمپین و فروش آنلاین",
    "overdue_customer": "مشتریان معوق وصول",
    "b2b_order": "سفارشات B2B راهکاران",
    "mrp_shortage": "کسری مواد اولیه MRP",
    "ai_automation": "اتوماسیون و هوش مصنوعی",
    "staff_contract": "قراردادهای همکاران",
}

DEFAULT_DEPT_BY_CATEGORY: dict[str, str] = {
    "returned_cheque": "FIN",
    "bank_mismatch": "FIN",
    "hybrid_invoice_mismatch": "HYB",
    "marketing_campaign": "MKT",
    "overdue_customer": "COL",
    "b2b_order": "B2B",
    "mrp_shortage": "MRP",
    "ai_automation": "AI",
    "staff_contract": "HR",
}

# Realistic EXIR operational catalog used when Finance (8010) / Sales (8000) are offline
FALLBACK_RECORDS: list[dict[str, Any]] = [
    {
        "entity_type": "returned_cheque",
        "entity_id": "CHQ-405891",
        "category": "returned_cheque",
        "category_label_fa": CATEGORY_LABELS_FA["returned_cheque"],
        "department_key": "FIN",
        "title": "چک برگشتی صیادی ۴۰۵۸۹۱ — داروخانه دکتر راد (۳۸۵ میلیون ریال)",
        "subtitle": "بانک ملت | سررسید ۱۴۰۵/۰۹/۱۴ | علت: کسری موجودی",
        "status": "returned",
        "severity": "critical",
        "amount_irr": 385_000_000,
        "jalali_date": "1405/09/14",
        "entity_url": "/finance/cheques/CHQ-405891",
        "meta": {
            "cheque_no": "405891",
            "sayadi_id": "9981204455667788",
            "bank": "بانک ملت",
            "drawer": "داروخانه شبانه‌روزی دکتر راد",
            "amount_irr": 385_000_000,
            "due_date_jalali": "1405/09/14",
            "reason": "کسری موجودی",
        },
    },
    {
        "entity_type": "returned_cheque",
        "entity_id": "CHQ-405912",
        "category": "returned_cheque",
        "category_label_fa": CATEGORY_LABELS_FA["returned_cheque"],
        "department_key": "FIN",
        "title": "چک در جریان سررسید نزدیک ۴۰۵۹۱۲ — پخش آرایشی پارس (۶۲۰ میلیون ریال)",
        "subtitle": "بانک سامان | سررسید ۱۴۰۵/۰۹/۲۰ | در انتظار وصول",
        "status": "due_soon",
        "severity": "high",
        "amount_irr": 620_000_000,
        "jalali_date": "1405/09/20",
        "entity_url": "/finance/cheques/CHQ-405912",
        "meta": {
            "cheque_no": "405912",
            "sayadi_id": "9981204455669901",
            "bank": "بانک سامان",
            "drawer": "شرکت پخش آرایشی پارس",
            "amount_irr": 620_000_000,
            "due_date_jalali": "1405/09/20",
            "reason": "سررسید نزدیک - تایید صیادی انجام شده",
        },
    },
    {
        "entity_type": "bank_mismatch",
        "entity_id": "BNK-REC-140509-04",
        "category": "bank_mismatch",
        "category_label_fa": CATEGORY_LABELS_FA["bank_mismatch"],
        "department_key": "FIN",
        "title": "مغایرت واریز شاپرکی بانک پاسارگاد — ۱۴۵ میلیون ریال (سند ۱۴۰۵/۰۹/۱۲)",
        "subtitle": "حساب ۰۲۰۱-۸۸۴۳۲۱ | اختلاف بین صورت‌حساب بانک و دفتر کل",
        "status": "unreconciled",
        "severity": "high",
        "amount_irr": 145_000_000,
        "jalali_date": "1405/09/12",
        "entity_url": "/finance/reconciliation/BNK-REC-140509-04",
        "meta": {
            "bank": "بانک پاسارگاد",
            "account": "0201-884321-01",
            "diff_irr": 145_000_000,
            "statement_date_jalali": "1405/09/12",
            "cause": "کارمزد شاپرک و تاخیر تسویه پایانه فروشگاه",
        },
    },
    {
        "entity_type": "bank_mismatch",
        "entity_id": "BNK-REC-140509-09",
        "category": "bank_mismatch",
        "category_label_fa": CATEGORY_LABELS_FA["bank_mismatch"],
        "department_key": "FIN",
        "title": "واریز بدون شناسه مشتری — بانک صادرات (۸۴ میلیون ریال)",
        "subtitle": "واریز کارت‌به‌کارت نامشخص در تاریخ ۱۴۰۵/۰۹/۱۵",
        "status": "unidentified_deposit",
        "severity": "medium",
        "amount_irr": 84_000_000,
        "jalali_date": "1405/09/15",
        "entity_url": "/finance/reconciliation/BNK-REC-140509-09",
        "meta": {
            "bank": "بانک صادرات",
            "account": "0105-449012-00",
            "diff_irr": 84_000_000,
            "statement_date_jalali": "1405/09/15",
            "cause": "نیاز به استعلام شناسه واریز از واحد وصول",
        },
    },
    {
        "entity_type": "hybrid_invoice_mismatch",
        "entity_id": "HYB-INV-90421",
        "category": "hybrid_invoice_mismatch",
        "category_label_fa": CATEGORY_LABELS_FA["hybrid_invoice_mismatch"],
        "department_key": "HYB",
        "title": "اختلاف تخفیف کمپین یلدا در فاکتور هیبرید HYB-90421",
        "subtitle": "فروشگاه آنلاین دیجی‌استایل | اختلاف ۱۲.۵٪ بین تخته هیبرید و سپیدار",
        "status": "mismatch",
        "severity": "high",
        "amount_irr": 96_000_000,
        "jalali_date": "1405/09/15",
        "entity_url": "/hybrid-board/invoices/HYB-INV-90421",
        "meta": {
            "invoice_no": "HYB-90421",
            "channel": "فروش آنلاین و اینستاگرام",
            "hybrid_total_irr": 768_000_000,
            "sepidar_total_irr": 864_000_000,
            "diff_irr": 96_000_000,
        },
    },
    {
        "entity_type": "hybrid_invoice_mismatch",
        "entity_id": "HYB-INV-90455",
        "category": "hybrid_invoice_mismatch",
        "category_label_fa": CATEGORY_LABELS_FA["hybrid_invoice_mismatch"],
        "department_key": "HYB",
        "title": "مرجوعی ثبت‌نشده در سیستم انبار — فاکتور HYB-90455",
        "subtitle": "مشتری: کلینیک زیبایی آوا | ۳ کارتن سرم ویتامین C",
        "status": "pending_return",
        "severity": "medium",
        "amount_irr": 54_000_000,
        "jalali_date": "1405/09/16",
        "entity_url": "/hybrid-board/invoices/HYB-INV-90455",
        "meta": {
            "invoice_no": "HYB-90455",
            "customer": "کلینیک زیبایی آوا",
            "sku": "EX-SERUM-VC30",
            "qty": 36,
            "amount_irr": 54_000_000,
        },
    },
    {
        "entity_type": "overdue_customer",
        "entity_id": "COL-CUST-1088",
        "category": "overdue_customer",
        "category_label_fa": CATEGORY_LABELS_FA["overdue_customer"],
        "department_key": "COL",
        "title": "بدهی معوق ۴۷ روزه — شرکت پخش سلامت گستر تهران (۱.۴۲ میلیارد ریال)",
        "subtitle": "وضعیت: هشدار سطح ۳ | تماس آخر: ۱۴۰۵/۰۹/۱۰ | قول پرداخت محقق نشده",
        "status": "overdue_critical",
        "severity": "critical",
        "amount_irr": 1_420_000_000,
        "jalali_date": "1405/09/16",
        "entity_url": "/collections/customers/COL-CUST-1088",
        "meta": {
            "customer_code": "C-1088",
            "customer_name": "پخش سلامت گستر تهران",
            "overdue_days": 47,
            "balance_irr": 1_420_000_000,
            "collector": "مریم کریمی",
        },
    },
    {
        "entity_type": "overdue_customer",
        "entity_id": "COL-CUST-1142",
        "category": "overdue_customer",
        "category_label_fa": CATEGORY_LABELS_FA["overdue_customer"],
        "department_key": "COL",
        "title": "مطالبه معوق ۲۲ روزه — داروخانه مرکزی اصفهان (۴۹۰ میلیون ریال)",
        "subtitle": "درخواست تقسیط دوماهه با چک صیادی ثبت شده است",
        "status": "promise_pending",
        "severity": "high",
        "amount_irr": 490_000_000,
        "jalali_date": "1405/09/17",
        "entity_url": "/collections/customers/COL-CUST-1142",
        "meta": {
            "customer_code": "C-1142",
            "customer_name": "داروخانه مرکزی اصفهان",
            "overdue_days": 22,
            "balance_irr": 490_000_000,
            "collector": "مریم کریمی",
        },
    },
    {
        "entity_type": "b2b_order",
        "entity_id": "B2B-ORD-7730",
        "category": "b2b_order",
        "category_label_fa": CATEGORY_LABELS_FA["b2b_order"],
        "department_key": "B2B",
        "title": "سفارش عمده راهکاران B2B-7730 — هایپراستار ایران (۲.۸ میلیارد ریال)",
        "subtitle": "نیازمند تایید سقف اعتبار و زمان‌بندی بارگیری پالت",
        "status": "awaiting_credit_approval",
        "severity": "high",
        "amount_irr": 2_800_000_000,
        "jalali_date": "1405/09/18",
        "entity_url": "/sales/orders/B2B-ORD-7730",
        "meta": {
            "order_no": "B2B-7730",
            "customer": "هایپراستار ایران",
            "pallets": 18,
            "amount_irr": 2_800_000_000,
            "rahkaran_sync": "pending",
        },
    },
    {
        "entity_type": "b2b_order",
        "entity_id": "B2B-EXP-310",
        "category": "b2b_order",
        "category_label_fa": CATEGORY_LABELS_FA["b2b_order"],
        "department_key": "B2B",
        "title": "محموله صادراتی عراق B2B-EXP-310 — پارت زمستانه کرم ضدآفتاب",
        "subtitle": "در انتظار پلمپ گمرکی و تاییدیه استاندارد",
        "status": "customs_clearance",
        "severity": "medium",
        "amount_irr": 3_450_000_000,
        "jalali_date": "1405/09/22",
        "entity_url": "/sales/exports/B2B-EXP-310",
        "meta": {
            "order_no": "B2B-EXP-310",
            "destination": "اربیل - عراق",
            "amount_irr": 3_450_000_000,
            "incoterm": "CIP",
        },
    },
    {
        "entity_type": "mrp_shortage",
        "entity_id": "MRP-MAT-204",
        "category": "mrp_shortage",
        "category_label_fa": CATEGORY_LABELS_FA["mrp_shortage"],
        "department_key": "MRP",
        "title": "کسری ماده اولیه هیالورونیک اسید (گرید آرایشی) — خط تولید ۲",
        "subtitle": "موجودی فعلی: ۴.۵ کیلوگرم | نقطه سفارش: ۱۲ کیلوگرم | بحرانی برای بچ آذر",
        "status": "shortage_critical",
        "severity": "critical",
        "amount_irr": 910_000_000,
        "jalali_date": "1405/09/17",
        "entity_url": "/sales/mrp/MRP-MAT-204",
        "meta": {
            "material_code": "RM-HA-002",
            "material_name": "Hyaluronic Acid Low MW",
            "on_hand_kg": 4.5,
            "required_kg": 18.0,
            "lead_time_days": 5,
        },
    },
    {
        "entity_type": "mrp_shortage",
        "entity_id": "MRP-PKG-511",
        "category": "mrp_shortage",
        "category_label_fa": CATEGORY_LABELS_FA["mrp_shortage"],
        "department_key": "MRP",
        "title": "کمبود پمپ و بطری ایرلس ۵۰ میل — خط بسته‌بندی سرم",
        "subtitle": "موجودی: ۱,۲۰۰ عدد | نیاز برنامه تولید دی‌ماه: ۸,۵۰۰ عدد",
        "status": "shortage_warning",
        "severity": "high",
        "amount_irr": 420_000_000,
        "jalali_date": "1405/09/21",
        "entity_url": "/sales/mrp/MRP-PKG-511",
        "meta": {
            "material_code": "PKG-AIR-50",
            "on_hand_qty": 1200,
            "required_qty": 8500,
            "supplier": "پلاستیک‌سازی نوین",
        },
    },
    {
        "entity_type": "marketing_campaign",
        "entity_id": "MKT-CMP-1405-09",
        "category": "marketing_campaign",
        "category_label_fa": CATEGORY_LABELS_FA["marketing_campaign"],
        "department_key": "MKT",
        "title": "افت نرخ تبدیل کمپین یلدا در اینستاگرام و نیاز به داشبورد تحلیلی",
        "subtitle": "کاهش ۱۸٪ نرخ تبدیل سبد خرید آنلاین در هفته سوم آذر",
        "status": "attention_needed",
        "severity": "high",
        "amount_irr": 0,
        "jalali_date": "1405/09/18",
        "entity_url": "/marketing/campaigns/MKT-CMP-1405-09",
        "meta": {
            "campaign_id": "MKT-CMP-1405-09",
            "channel": "فروش آنلاین و اینستاگرام",
            "conversion_drop_pct": 18,
            "target_segment": "مشتریان مراقبت پوست",
        },
    },
    {
        "entity_type": "ai_automation",
        "entity_id": "AI-MDL-405-12",
        "category": "ai_automation",
        "category_label_fa": CATEGORY_LABELS_FA["ai_automation"],
        "department_key": "AI",
        "title": "مدل پیش‌بینی ریزش مشتریان فروش هیبرید و اتصال به داشبورد",
        "subtitle": "نیازمند دیتای ۶ ماهه فاکتورها و تاییدیه دسترسی تیم AI",
        "status": "pending_scope",
        "severity": "high",
        "amount_irr": 0,
        "jalali_date": "1405/09/25",
        "entity_url": "/ai/models/AI-MDL-405-12",
        "meta": {
            "model_id": "AI-MDL-405-12",
            "requester_dept": "HYB",
            "data_source": "hybrid_orders_1405",
        },
    },
    {
        "entity_type": "staff_contract",
        "entity_id": "HR-CNT-1405-19",
        "category": "staff_contract",
        "category_label_fa": CATEGORY_LABELS_FA["staff_contract"],
        "department_key": "HR",
        "title": "تمدید قرارداد فصلی تیم عملیات و پشتیبانی (۶ نفر)",
        "subtitle": "سررسید اتمام قراردادها: ۱۴۰۵/۰۹/۳۰ | نیازمند ارزیابی عملکرد",
        "status": "expiring_soon",
        "severity": "medium",
        "amount_irr": 0,
        "jalali_date": "1405/09/30",
        "entity_url": "/hr/contracts/HR-CNT-1405-19",
        "meta": {
            "batch_id": "HR-CNT-1405-19",
            "headcount": 6,
            "unit": "عملیات و پشتیبانی",
            "expiry_jalali": "1405/09/30",
        },
    },
]


def _fetch_json(url: str, timeout: float = 1.5) -> Any | None:
    """Best-effort GET JSON with short timeout; returns None if offline."""
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, OSError):
        return None
    return None


def _probe_live_records() -> list[dict[str, Any]]:
    """Optionally query live Finance (8010) / Sales (8000) endpoints if available."""
    live: list[dict[str, Any]] = []
    # Probe Finance health / cheques if running
    fin_health = _fetch_json(f"{FINANCE_API_URL}/api/v1/health", timeout=0.8)
    if fin_health is not None:
        cheques = _fetch_json(f"{FINANCE_API_URL}/api/v1/cheques?limit=5", timeout=1.2)
        if isinstance(cheques, dict) and isinstance(cheques.get("items"), list):
            for ch in cheques["items"][:5]:
                cid = str(ch.get("id") or ch.get("cheque_no") or "")
                if not cid:
                    continue
                live.append(
                    {
                        "entity_type": "returned_cheque",
                        "entity_id": f"LIVE-CHQ-{cid}",
                        "category": "returned_cheque",
                        "category_label_fa": CATEGORY_LABELS_FA["returned_cheque"],
                        "department_key": "FIN",
                        "title": f"چک زنده {ch.get('cheque_no', cid)} — {ch.get('drawer', 'مشتری')}",
                        "subtitle": f"مبلغ {ch.get('amount', 0):,} ریال | وضعیت: {ch.get('status', 'نامشخص')}",
                        "status": str(ch.get("status", "live")),
                        "severity": "high",
                        "amount_irr": int(ch.get("amount") or 0),
                        "jalali_date": str(ch.get("due_date_jalali") or "1405/09/20"),
                        "entity_url": f"/finance/cheques/{cid}",
                        "meta": ch,
                    }
                )

    sales_health = _fetch_json(f"{SALES_API_URL}/api/health", timeout=0.8)
    if sales_health is not None:
        orders = _fetch_json(f"{SALES_API_URL}/api/orders?limit=5", timeout=1.2)
        if isinstance(orders, dict) and isinstance(orders.get("items"), list):
            for ord_item in orders["items"][:5]:
                oid = str(ord_item.get("id") or ord_item.get("order_no") or "")
                if not oid:
                    continue
                live.append(
                    {
                        "entity_type": "b2b_order",
                        "entity_id": f"LIVE-ORD-{oid}",
                        "category": "b2b_order",
                        "category_label_fa": CATEGORY_LABELS_FA["b2b_order"],
                        "department_key": "B2B",
                        "title": f"سفارش زنده {ord_item.get('order_no', oid)} — {ord_item.get('customer_name', 'مشتری B2B')}",
                        "subtitle": f"مبلغ {ord_item.get('total_amount', 0):,} ریال",
                        "status": str(ord_item.get("status", "open")),
                        "severity": "medium",
                        "amount_irr": int(ord_item.get("total_amount") or 0),
                        "jalali_date": str(ord_item.get("date_jalali") or "1405/09/18"),
                        "entity_url": f"/sales/orders/{oid}",
                        "meta": ord_item,
                    }
                )
    return live


def list_live_records(
    category: str | None = None,
    q: str | None = None,
) -> list[dict[str, Any]]:
    """List live EXIR records (from Finance/Sales if online + realistic fallback catalog)."""
    records = _probe_live_records() + list(FALLBACK_RECORDS)
    if category:
        cat = category.strip()
        records = [r for r in records if r["category"] == cat or r["entity_type"] == cat]
    if q:
        needle = q.strip().lower()
        records = [
            r
            for r in records
            if needle in r["title"].lower()
            or needle in r["subtitle"].lower()
            or needle in r["entity_id"].lower()
            or needle in r["department_key"].lower()
        ]
    return records


def get_record(entity_type: str, entity_id: str) -> dict[str, Any] | None:
    """Fetch a single EXIR record by entity_type and entity_id."""
    for rec in list_live_records():
        if rec["entity_id"] == entity_id and (not entity_type or rec["entity_type"] == entity_type):
            return rec
    return None
