"""ماژول‌های اپ و اینکه هر ماژول به چه صفحه، هشدار (Alarm)، API و ابزار چت‌باتی دسترسی می‌دهد.

هر کاربر فهرستی از کلید ماژول‌ها دارد؛ مدیر سیستم (is_admin) همه را می‌بیند.
کلید صفحه‌ها همان View فرانت (dashboard-client.tsx) است.
ماژول‌های sales* صفحه‌های فروش داشبورد یکپارچه‌اند (view مالی ندارند)؛ نگاشت مسیرهایشان در unified/src/Shell.jsx (canOpen)
و نگاشت APIهای فروش در sales/backend/exir_auth.py است. ماژول chatbot اجازه استفاده از دستیار هوشمند است.
group: دسته‌بندی در فرم «مدیریت کاربران».
"""

from __future__ import annotations

from typing import Any

MODULES: dict[str, dict[str, Any]] = {
    "hybridOperations": {
        "title": "کنترل عملیات هیبرید",
        "group": "sales",
        "description": "کارتابل تأیید درخواست‌ها، چرخه سفارش، کسری و انقضا، ویزیت میدانی و پیگیری‌های هیبرید",
        "views": [], "alarm_agents": [],
        "chat_tools": [
            "hybrid_morning_brief",
            "hybrid_approval_bottlenecks",
            "hybrid_order_shortages",
            "hybrid_field_and_tasks",
        ],
    },
    "productionForecast": {
        "title": "Forecast تولید",
        "group": "forecast",
        "description": "صفحه‌های Forecast تولید و برنامه‌ریزی مواد اولیه (MRP)",
        "views": [], "alarm_agents": [], "chat_tools": [],
    },
    "discounts": {
        "title": "تخفیف‌ها",
        "description": "صفحه تخفیف‌ها",
        "views": ["discounts"],
        "alarm_agents": [],
        "chat_tools": [],
    },
    "management": {
        "title": "خلاصه مدیریتی مالی",
        "description": "صفحه‌های نمای مدیر، خلاصه مدیریتی مالی و تاریخچه و مقایسه + الارم‌های مالی",
        "views": ["overview", "management", "history"],
        # خلاصه مالی همه بلوک‌هایش را نشان می‌دهد؛ پس الارم همان بخش‌ها را هم می‌گیرد.
        "alarm_agents": ["management", "received_cheques", "issued_cheques", "payables", "liquidity", "distribution"],
        "chat_tools": ["cheques_overview", "cheque_status_list", "liquidity_forecast", "payables_overview", "distribution_month"],
    },
    "sales": {
        "title": "خلاصه مدیریتی فروش",
        "group": "sales",
        "description": "صفحه‌های نمای مدیر، خلاصه مدیریتی فروش و نمودار پیشرفت فروش + الارم‌های فروش",
        "views": ["overview", "sales", "salesComparison"],
        "alarm_agents": ["sales_manager", "sales_pace", "sales_requests", "sales_finance_bridge", "distribution"],
        "chat_tools": ["distribution_month", "sales_hybrids", "sales_team", "sales_b2b"],
    },
    "salesOverview": {
        "title": "نمای کلی فروش",
        "group": "sales",
        "description": "صفحه نمای کلی فروش (کارآمد)",
        "views": [], "alarm_agents": [],
        "chat_tools": ["sales_hybrids"],
    },
    "salesHybrid": {
        "title": "عملکرد هیبرید و پرونده هیبریدها",
        "group": "sales",
        "description": "صفحه عملکرد هیبرید، پرونده هیبریدها و ویزیتورها + الارم هیبرید",
        "views": [], "alarm_agents": ["sales_pace", "sales_requests"],
        "chat_tools": ["sales_hybrids"],
    },
    "salesHybridTargets": {
        "title": "تارگت شعب هیبرید",
        "group": "sales",
        "description": "صفحه تارگت شعب هیبرید (تخصیص تارگت ماهانه شعب و ریز تارگت افراد)",
        "views": [], "alarm_agents": [], "chat_tools": [],
    },
    "salesTeam": {
        "title": "تیم فروش (ویزیتورها)",
        "group": "sales",
        "description": "صفحه تیم فروش (ویزیتورها) و پرونده ویزیتورها",
        "views": [], "alarm_agents": [],
        "chat_tools": ["sales_team"],
    },
    "salesProducts": {
        "title": "محصولات و گروه‌ها",
        "group": "sales",
        "description": "صفحه محصولات و گروه‌ها (کارآمد)",
        "views": [], "alarm_agents": [], "chat_tools": [],
    },
    "salesCustomers": {
        "title": "مشتریان فروش",
        "group": "sales",
        "description": "صفحه مشتریان (فروش کارآمد) + الارم پل فروش و مالی",
        "views": [], "alarm_agents": ["sales_finance_bridge"], "chat_tools": [],
    },
    "salesAnalysis": {
        "title": "تحلیل فروش",
        "group": "sales",
        "description": "صفحه تحلیل فروش (کارآمد)",
        "views": [], "alarm_agents": [], "chat_tools": ["sales_hybrids"],
    },
    "salesInventory": {
        "title": "موجودی و سفارش",
        "group": "sales",
        "description": "صفحه موجودی و سفارش (کارآمد)",
        "views": [], "alarm_agents": [], "chat_tools": [],
    },
    "salesB2B": {
        "title": "فروش راهکاران (B2B)",
        "group": "sales",
        "description": "تمام صفحه‌های فروش راهکاران (B2B): نمای کلی، نمایندگان، محصولات، کیفیت، مقایسه، سفارش‌ها و پرونده نمایندگان",
        "views": [], "alarm_agents": [], "chat_tools": ["sales_b2b"],
    },
    "salesExport": {
        "title": "فروش صادراتی",
        "group": "sales",
        "description": "صفحه فروش صادراتی (راهکاران)",
        "views": [], "alarm_agents": [], "chat_tools": [],
    },
    "salesCommission": {
        "title": "تحقق و پورسانت",
        "group": "sales",
        "description": "صفحه‌های تحقق و پورسانت (کارآمد) و پورسانت نمایندگان و صادرات",
        "views": [], "alarm_agents": [], "chat_tools": [],
    },
    "customers": {
        "title": "پرونده مشتری",
        "description": "صفحه پرونده مشتری + الارم رفتار مشتری",
        "views": ["customers"],
        "alarm_agents": ["customer_behavior"],
        "chat_tools": ["find_customer", "find_cheque"],
    },
    "cheques": {
        "title": "چک و سررسید",
        "description": "صفحه‌های چک و سررسید، چک‌های دریافتی و چک‌های پرداختی + الارم چک‌ها",
        "views": ["cheques", "receivedCheques", "issuedCheques"],
        "alarm_agents": ["received_cheques", "issued_cheques"],
        "chat_tools": ["cheques_overview", "cheque_status_list", "find_cheque", "find_customer"],
    },
    "cashBank": {
        "title": "نقد و حواله",
        "description": "صفحه نقد و حواله (گردش نقد و بانک) + الارم نقد و حواله",
        "views": ["cashBank"],
        "alarm_agents": ["cash_bank_movement"],
        "chat_tools": [],
    },
    "companyPayments": {
        "title": "حواله‌های پرداختی شرکت",
        "description": "صفحه حواله‌های پرداختی شرکت + الارم حواله‌ها",
        "views": ["companyPayments"],
        "alarm_agents": ["company_payments"],
        "chat_tools": [],
    },
    "payables": {
        "title": "پرداخت تجاری",
        "description": "صفحه پرداخت تجاری (حساب‌های ۵۱۱۰۰۲ و ۵۱۲۰۰۱) + الارم پرداختنی‌ها",
        "views": ["payables"],
        "alarm_agents": ["payables"],
        "chat_tools": ["payables_overview", "find_supplier"],
    },
    "expenses": {
        "title": "هزینه‌ها",
        "group": "finance",
        "description": "صفحه هزینه‌ها (مرور کل، معین و تفصیلی هزینه‌ها)",
        "views": ["expenses"],
        "alarm_agents": [],
        "chat_tools": [],
    },
    "liquidity": {
        "title": "نقدینگی",
        "description": "صفحه نقدینگی و پیش‌بینی جریان نقد + الارم نقدینگی",
        "views": ["liquidity"],
        "alarm_agents": ["liquidity"],
        "chat_tools": ["liquidity_forecast"],
    },
    "pnl": {
        "title": "سود و زیان (P&L)",
        "description": "صفحه سود و زیان (P&L) سه کانال + دسترسی به داده‌های بهای تمام شده",
        "views": ["pnl"],
        "alarm_agents": [],
        "chat_tools": [],
    },
    "cogs": {
        "title": "بهای تمام شده کالا",
        "group": "finance",
        "description": "تب اصلی بهای تمام شده کالا (نسخه ۱ — مسیر /finance/cogs)",
        "views": ["cogs"],
        "alarm_agents": [],
        "chat_tools": [],
    },
    "cogs2": {
        "title": "بهای تمام شده کالا (نسخه ۲)",
        "group": "finance",
        "description": "تب دوم بهای تمام شده کالا (نسخه ۲ — مسیر /finance/cogs2، قابل تنظیم مستقل)",
        "views": ["cogs2"],
        "alarm_agents": [],
        "chat_tools": [],
    },
    "excelReports": {
        "title": "گزارش‌ساز اکسل",
        "group": "forecast",
        "description": "صفحه گزارش‌ساز اکسل",
        "views": [],
        "alarm_agents": [],
        "chat_tools": [],
    },
    "inventoryPricing": {
        "title": "قیمت‌گذاری انبار",
        "description": "صفحه قیمت‌گذاری انبار (اسناد انبار قیمت‌گذاری‌نشده)",
        "views": ["inventoryPricing"],
        "alarm_agents": [],
        "chat_tools": ["inventory_pricing"],
    },
    "channelPrices": {
        "title": "قیمت کانال‌ها و لیست قیمت‌ها",
        "group": "finance",
        "description": "صفحه لیست قیمت کالاها و قیمت کانال‌ها",
        "views": ["channelPrices"],
        "alarm_agents": [],
        "chat_tools": [],
    },
    "productProfit": {
        "title": "سود کالا",
        "group": "finance",
        "description": "صفحه محاسبه سود کالا به ریز SKU و گروه کالا با کسر بهای تمام شده، Opex و تخفیف مدیریت",
        "views": ["productProfit"],
        "alarm_agents": [],
        "chat_tools": [],
    },
    "purchaseDocs": {
        "title": "اسناد خرید",
        "description": "صفحه اسناد خرید (اسناد ثبت‌حسابداری‌نشده و تطبیق رسیدها)",
        "views": ["purchaseDocs"],
        "alarm_agents": [],
        "chat_tools": ["purchase_documents", "find_product", "find_supplier"],
    },
    "supplierPrepayments": {
        "title": "پیش‌پرداخت تامین‌کنندگان",
        "group": "finance",
        "views": ["supplierPrepayments"],
        "alarm_agents": [],
        "chat_tools": ["find_supplier", "find_product"],
    },
    "hybridInvoiceReconciliation": {
        "title": "مغایرت فاکتور هیبریدها",
        "group": "finance",
        "description": "صفحه مغایرت فاکتور هیبریدها",
        "views": ["hybridInvoiceReconciliation"],
        "alarm_agents": [],
        "chat_tools": [],
    },
    "collections": {
        "title": "مرکز عملیات وصول",
        "description": "صفحه‌های مرکز عملیات وصول و تحلیل نماینده (مالی) + الارم وصول",
        "views": ["collections", "representatives"],
        "alarm_agents": ["collection", "representative"],
        "chat_tools": ["cheque_status_list", "find_customer", "find_cheque"],
    },
    "distribution": {
        "title": "توزیع بار",
        "description": "صفحه‌های توزیع بار و حواله فروش هیبریدها + الارم توزیع",
        "views": ["distribution", "hybridExitVouchers"],
        "alarm_agents": ["distribution"],
        "chat_tools": ["distribution_month"],
    },
    "performance": {
        "title": "دقت پیش‌بینی",
        "group": "system",
        "description": "صفحه دقت پیش‌بینی",
        "views": ["performance"],
        "alarm_agents": [],
        "chat_tools": [],
    },
    "settings": {
        "title": "قوانین و اتوماسیون",
        "group": "system",
        "description": "صفحه قوانین و اتوماسیون",
        "views": ["settings"],
        "alarm_agents": [],
        "chat_tools": [],
    },
    "reconciliation": {
        "title": "مغایرت‌گیری بانک",
        "group": "finance",
        "description": "صفحه مغایرت‌گیری بانک + الارم مغایرت بانکی",
        "views": [],
        "alarm_agents": ["reconciliation"],
        "chat_tools": [],
    },
    "contracts": {
        # تاریخ پایان قرارداد همکاران و الارم یک هفته مانده (app/services/staff_contracts.py)
        "title": "قراردادهای همکاران",
        "group": "system",
        "description": "صفحه قراردادهای همکاران + الارم پایان قرارداد",
        "views": [], "alarm_agents": ["contracts"], "chat_tools": [],
    },
    "whatsapp": {
        # ارسال خودکار بدهی، چک‌های پیش‌رو و اکسل ویزیتورها با واتساپ (app/services/whatsapp)
        "title": "ارسال واتساپ",
        "group": "system",
        "description": "صفحه ارسال واتساپ (ارسال خودکار بدهی و چک‌ها)",
        "views": ["whatsapp"], "alarm_agents": [], "chat_tools": [],
    },
    "chatbot": {
        # اجازه استفاده از دستیار هوشمند؛ داده‌ای که جواب می‌دهد همچنان به ماژول‌های دیگر همین کاربر محدود است.
        "title": "دستیار هوشمند (چت‌بات)",
        "group": "system",
        "description": "اجازه استفاده از دستیار هوشمند (پاسخ‌ها محدود به ماژول‌های مجاز همین کاربر)",
        "views": [], "alarm_agents": [], "chat_tools": [],
    },
}
GROUP_TITLES = {
    "finance": "مالی و خزانه",
    "sales": "فروش",
    "forecast": "Forecast و گزارش‌ها",
    "system": "سیستم",
}

# صفحه‌هایی که همه کاربران واردشده می‌بینند (مرکز هشدارهای ماژول‌های خودشان).
COMMON_VIEWS = ["alerts"]

# API هایی که فقط برای بعضی ماژول‌ها باز است (پیشوند مسیر ← ماژول‌های مجاز). بقیه APIها فقط ورود می‌خواهند.
# «admin» یعنی فقط مدیر سیستم (اجرای دستی همه Agentها).
API_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("/api/v1/p02", ("hybridOperations",)),
    ("/api/v1/forecast/refresh", ("admin",)),
    ("/api/v1/forecast/distributors/overrides", ("admin",)),
    ("/api/v1/forecast", ("productionForecast",)),
    ("/api/v1/chatbot", ("chatbot",)),
    ("/api/v1/whatsapp", ("whatsapp",)),
    ("/api/v1/finance/contracts", ("contracts",)),
    ("/api/v1/finance/agents/run-all", ("admin",)),
    ("/api/v1/finance/payables", ("payables", "management")),
    ("/api/v1/finance/expenses", ("expenses", "management")),
    ("/api/v1/finance/pnl/stale-cogs", ("cogs", "cogs2", "pnl")),
    ("/api/v1/finance/cogs", ("cogs", "cogs2", "pnl")),
    ("/api/v1/finance/pnl", ("pnl",)),
    ("/api/v1/finance/excel-reports", ("excelReports",)),
    ("/api/v1/finance/process-health", ("management",)),
    ("/api/v1/finance/manager-combined", ("management", "sales")),
    ("/api/v1/finance/management-sales", ("sales",)),
    ("/api/v1/finance/receivables-summary", ("management", "customers", "sales")),
    ("/api/v1/finance/karamad-return-balance", ("management", "cheques")),
    ("/api/v1/finance/purchase-", ("purchaseDocs",)),
    ("/api/v1/finance/supplier-prepayments", ("supplierPrepayments",)),
    ("/api/v1/finance/hybrid-invoice-reconciliation", ("hybridInvoiceReconciliation", "purchaseDocs", "management")),
    ("/api/v1/finance/inventory-pricing", ("inventoryPricing",)),
    ("/api/v1/finance/channel-prices", ("channelPrices", "management", "inventoryPricing")),
    ("/api/v1/finance/product-profit", ("productProfit", "channelPrices", "cogs", "cogs2", "pnl", "management")),
    ("/api/v1/finance/distribution", ("distribution", "management", "sales")),
    # فقط ستون‌های مانده بدهی و چک برگشتی صفحه «تحقق و پورسانت» (اولین تطابق اعمال می‌شود)
    ("/api/v1/finance/ai-analysis/hybrid", ("customers", "sales")),
    ("/api/v1/finance/ai-analysis/rep", ("salesB2B", "customers")),
    ("/api/v1/finance/sales-network/visitor-finance", ("salesCommission", "customers", "sales")),
    ("/api/v1/finance/sales-network", ("customers", "sales", "salesHybridTargets")),
    ("/api/v1/finance/collection-cases", ("collections",)),
    ("/api/v1/finance/representative-", ("collections",)),
    ("/api/v1/finance/karamad-payment-transfers", ("cashBank", "companyPayments")),
    ("/api/v1/treasury/cash-bank", ("cashBank", "management")),
    ("/api/v1/treasury/payment-orders", ("companyPayments",)),
    ("/api/v1/liquidity/summary", ("liquidity", "management")),
    ("/api/v1/liquidity/financing", ("liquidity", "management")),
    ("/api/v1/liquidity/payroll", ("liquidity", "management")),
    ("/api/v1/liquidity/bank-balances", ("liquidity", "management")),
]


# ماژول‌های خلاصه (چند بخش را با هم نشان می‌دهند): الارم هر Agent ترجیحاً به ماژول اصلی خودش نسبت داده می‌شود.
SUMMARY_MODULES = ("management", "sales")


def alarm_module(user: dict[str, Any], agent_key: str) -> str | None:
    """ماژولی از ماژول‌های کاربر که این الارم زیر آن نشان داده می‌شود (اول ماژول اصلی، بعد خلاصه‌ها)."""
    mine = user_modules(user)
    ordered = [k for k in mine if k not in SUMMARY_MODULES] + [k for k in mine if k in SUMMARY_MODULES]
    return next((k for k in ordered if agent_key in MODULES[k]["alarm_agents"]), None)


def all_module_keys() -> list[str]:
    return list(MODULES)


def clean_modules(keys: list[str] | None) -> list[str]:
    return [k for k in dict.fromkeys(keys or []) if k in MODULES]


def user_modules(user: dict[str, Any]) -> list[str]:
    return all_module_keys() if user.get("is_admin") else clean_modules(user.get("modules"))


def allowed_views(user: dict[str, Any]) -> list[str]:
    views = [v for key in user_modules(user) for v in MODULES[key]["views"]]
    return list(dict.fromkeys(views + COMMON_VIEWS + (["users"] if user.get("is_admin") else [])))


def alarm_agents(user: dict[str, Any]) -> set[str]:
    return {a for key in user_modules(user) for a in MODULES[key]["alarm_agents"]}


def chat_tools(user: dict[str, Any]) -> set[str] | None:
    """None یعنی همه ابزارها (مدیر سیستم)."""
    if user.get("is_admin"):
        return None
    return {t for key in user_modules(user) for t in MODULES[key]["chat_tools"]}


def api_allowed(user: dict[str, Any], path: str) -> bool:
    for prefix, modules in API_RULES:
        if path.startswith(prefix):
            if user.get("is_admin"):
                return True
            return bool(set(modules) & set(user_modules(user)))
    return True


def catalog() -> list[dict[str, Any]]:
    return [
        {
            "key": k,
            "title": m["title"],
            "description": m.get("description", ""),
            "views": m["views"],
            "has_alarms": bool(m["alarm_agents"]),
            "has_chat": bool(m["chat_tools"]),
            "group": m.get("group", "finance"),
            "group_title": GROUP_TITLES[m.get("group", "finance")],
        }
        for k, m in MODULES.items()
    ]


def module_titles(user: dict[str, Any]) -> list[str]:
    return [MODULES[k]["title"] for k in user_modules(user)]
