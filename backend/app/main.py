import logging
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from app.api.treasury import router as treasury_router
from app.api.v1.finance_dashboard import router as finance_dashboard_router
from app.api.v1.finance_operations import router as finance_operations_router
from app.api.v1.liquidity import router as liquidity_router
from app.api.v1.whatsapp import router as whatsapp_router
from app.api.v1.staff_contracts import router as staff_contracts_router
from app.api.v1.global_search import router as global_search_router
from app.api.v1.production_forecast import router as production_forecast_router
from app.api.v1.p02 import router as p02_router
from app.api.v1.channel_prices import router as channel_prices_router
from app.api.v1.product_profit import router as product_profit_router
from app.chatbot.router import router as chatbot_router
from app.auth.router import router as auth_router
from app.auth.alarms import router as alarms_router
from app.auth.reminders import router as reminders_router
from app.auth.guard import auth_middleware


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.environ.get("EXIR_STAGE20C_OFFLINE") == "1":
        from app.p02_evaluation import isolated_auth_path, lifespan as evaluation_lifespan
        if os.environ.get("P02_UI_ENABLED") == "0":
            isolated_auth_path()
            yield
            return
        async with evaluation_lifespan(app):
            yield
        return
    if os.environ.get("EXIR_P02_CONTROLLED_RUNTIME") == "1":
        from app.automation.p02_job import start_operational_scheduler
        scheduler = start_operational_scheduler()
        try:
            yield
        finally:
            if scheduler is not None:
                scheduler.shutdown(wait=True)
        return
    from app.auth.store import init_tables
    from app.services.cogs_override_service import init_tables as init_cogs_tables
    from app.services.product_profit_service import init_tables as init_product_profit_tables
    init_tables()
    init_cogs_tables()
    init_product_profit_tables()
    from app.automation.daily_finance_job import start_customer_scheduler, stop_customer_scheduler
    from app.services.whatsapp import runner as whatsapp_runner
    whatsapp_runner.startup()  # پیام‌هایی که وسط ارسال مانده بودند دوباره در صف
    start_customer_scheduler()
    p02_scheduler = None
    try:
        from app.services.p02.access import load_full_dashboard_env
        if load_full_dashboard_env() or os.environ.get("P02_MODE") == "pilot":
            from app.automation.p02_job import start_operational_scheduler
            p02_scheduler = start_operational_scheduler()
    except Exception as exc:
        logger.warning("P02 full-dashboard startup skipped: %s", exc)
    from app.services.karamad_sales_network_service import warm_up
    warm_up()
    from app.services.channel_prices_service import warm_up as channel_prices_warm_up
    channel_prices_warm_up()
    import threading
    from app.services.cheque_registration import index as cheque_registration_index
    threading.Thread(target=cheque_registration_index, daemon=True).start()
    from app.chatbot.search import warm_up as chatbot_warm_up
    chatbot_warm_up()  # نمایه جستجوی چت‌بات و پرتفوی مشتریان از همان اول آماده باشد
    from app.services import manager_view_warmer
    manager_view_warmer.start()  # همه داده نمای مدیر از همان اول ساخته و تا وقتی کسی صفحه را می‌بیند گرم نگه داشته شود
    from app.services.staff_contracts import refresh_alarms_async
    refresh_alarms_async()  # الارم «یک هفته مانده به پایان قرارداد» بعد از هر راه‌اندازی تازه شود
    from app.core.config import settings
    if settings.hybrid_risk_weekly_enabled:
        def _hybrid_risk_catch_up():
            import time
            from app.services import hybrid_risk_service
            time.sleep(180)  # بعد از آماده‌سازی نمای مدیر، تا هم‌زمان روی دیتابیس فشار نیاورند
            hybrid_risk_service.ensure_recent()
            from app.services import ai_file_analysis_service
            time.sleep(300)  # تحلیل هوشمند از امتیاز ریسک تازه هم استفاده می‌کند
            ai_file_analysis_service.ensure_recent()
        threading.Thread(target=_hybrid_risk_catch_up, name="hybrid-risk-catch-up", daemon=True).start()
    yield
    if p02_scheduler is not None:
        p02_scheduler.shutdown(wait=False)
    stop_customer_scheduler()

logger = logging.getLogger(__name__)


class ChequeAwareJSONResponse(JSONResponse):
    """هر ردیف چک در پاسخ‌های JSON را با «ثبت در سیستم» (registered_at / registered_by) کامل می‌کند.

    قبلاً این کار در یک میدلور انجام می‌شد که بدنهٔ هر پاسخ را کامل در حافظه جمع، دوباره parse و دوباره
    سریالایز می‌کرد. حالا روی خروجی jsonable_encoder (که کپی تازه است، نه دادهٔ کش سرویس‌ها) و درست قبل از
    یک‌بار سریالایز شدن انجام می‌شود. اگر نمایهٔ ثبت چک هنوز ساخته نشده، پاسخ منتظر نمی‌ماند."""

    def render(self, content: Any) -> bytes:
        if os.environ.get("EXIR_STAGE20C_OFFLINE") != "1" and isinstance(content, (dict, list)):
            try:
                from app.services.cheque_registration import annotate
                annotate(content, wait=False)
            except Exception:
                logger.exception("cheque registration annotate failed")
        return super().render(content)


app = FastAPI(
    title="Exir AI Platform",
    version="0.8.0",
    lifespan=lifespan,
    default_response_class=ChequeAwareJSONResponse,
)

# پاسخ‌های بزرگ (فهرست چک‌ها، گردش‌ها) فشرده روی شبکه می‌روند؛ حجم JSON را معمولاً ۵ تا ۲۰ برابر کم می‌کند.
app.add_middleware(GZipMiddleware, minimum_size=1024)

# ورود و سطح دسترسی ماژول‌ها (app/auth/guard.py)؛ قبل از CORS ثبت می‌شود تا CORS بیرونی‌تر باشد و پاسخ ۴۰۱/۴۰۳ هم هدر CORS بگیرد.
app.middleware("http")(auth_middleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5500",
        "http://localhost:5500",
        "http://127.0.0.1:3000",
        "http://localhost:3000",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ],
    allow_origin_regex=(
        r"^http://(?:localhost|127\.0\.0\.1|10(?:\.\d{1,3}){3}|"
        r"192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])"
        r"(?:\.\d{1,3}){2}):(?:3000|5173)$"
    ),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(finance_dashboard_router, prefix="/api/v1")
app.include_router(finance_operations_router, prefix="/api/v1")
app.include_router(treasury_router, prefix="/api/v1")
app.include_router(liquidity_router, prefix="/api/v1")
app.include_router(chatbot_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(alarms_router, prefix="/api/v1")
app.include_router(reminders_router, prefix="/api/v1")
app.include_router(whatsapp_router, prefix="/api/v1")
app.include_router(staff_contracts_router, prefix="/api/v1")
app.include_router(global_search_router, prefix="/api/v1")
app.include_router(production_forecast_router, prefix="/api/v1")
app.include_router(p02_router, prefix="/api/v1")
app.include_router(channel_prices_router, prefix="/api/v1")
app.include_router(product_profit_router, prefix="/api/v1")

@app.get("/")
def root():
    return {
        "status": "running",
        "message": "Exir AI Platform is running",
    }
