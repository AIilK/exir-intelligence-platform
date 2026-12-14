"""ارسال خودکار واتساپ (گزارش اکسل ویزیتورها و سرپرست‌های هیبرید، بدهی مشتری، چک‌های پیش‌رو).

- evolution_client: کلاینت Evolution API v2 (پیش‌فرض) + فکتوری get_client()
- waha_client: کلاینت جایگزین WAHA + نرمال‌سازی شماره موبایل
- store: SQLite جدا (قواعد ارسال، صف پیام‌ها، شماره‌های جایگزین/لغو اشتراک)
- composer: ساخت پیام‌ها و اتصال به گزارش‌ساز کامل اکسل + بازیابی چندمنبعی شماره
- phone_importer: ایمپورت مستقیم اکسل شماره‌های تکمیل‌شده به جدول recipients
- runner: اجرای زمان‌بندی‌شده قواعد (شنبه و چهارشنبه ۰۸:۰۰) و ارسال صف با فاصله زمانی تصادفی
"""

from app.services.whatsapp.evolution_client import EvolutionClient, GatewayError, get_client

__all__ = ["EvolutionClient", "GatewayError", "get_client"]
