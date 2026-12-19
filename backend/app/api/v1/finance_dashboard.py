from __future__ import annotations

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile, status
from pathlib import Path
from tempfile import NamedTemporaryFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from typing import Literal


router = APIRouter(prefix="/finance", tags=["finance-intelligence"])

class AlertUpdate(BaseModel):
    status: str
    assignee: str | None = None


def _refresh_finance_agents_after_karamad_import(result: dict) -> dict:
    """Refresh agent reports after a successful KarAmand snapshot update.

    Import success is never rolled back if SQL/LLM refresh is temporarily unavailable.
    The response tells the UI whether the new report was generated or still needs a retry.
    """
    try:
        from app.services.page_agent_orchestrator import PageAgentOrchestrator
        refreshed = PageAgentOrchestrator().run_all(trigger="karamad_snapshot_update")
        result["agent_refresh"] = {
            "status": "success",
            "report_id": refreshed.get("report_id"),
            "data_version": refreshed.get("data_version"),
            "generated_at": refreshed.get("generated_at"),
        }
    except Exception as exc:
        result["agent_refresh"] = {
            "status": "pending",
            "message": "فایل ثبت شد، اما گزارش Agentها در این لحظه بازسازی نشد؛ اجرای دستی Agentها دوباره تلاش می‌کند.",
            "error": f"{type(exc).__name__}: {str(exc)[:240]}",
        }
    return result


@router.post("/karamad-payment-transfers/upload", summary="ورود حواله‌های پرداختی کارآمد از Excel")
async def upload_karamad_payment_transfers(file: UploadFile = File(...)):
    from app.services.karamad_payment_transfer_service import KaramadPaymentTransferService

    filename = Path(file.filename or "").name
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=422, detail="فقط فایل Excel با پسوند xlsx مجاز است.")
    temporary: Path | None = None
    try:
        content = await file.read()
        if len(content) > 25 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="حجم فایل نباید بیشتر از ۲۵ مگابایت باشد.")
        with NamedTemporaryFile(delete=False, suffix=".xlsx") as handle:
            handle.write(content)
            temporary = Path(handle.name)
        return KaramadPaymentTransferService().import_workbook(temporary, filename)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"پردازش حواله‌های کارآمد با خطا مواجه شد: {exc}") from exc
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


@router.get("/karamad-payment-transfers", summary="فهرست حواله‌های پرداختی واردشده از کارآمد")
def karamad_payment_transfers(
    month: str | None = Query(default=None, description="ماه شمسی مانند 1405/06"),
    search: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=200, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
):
    from app.services.karamad_payment_transfer_service import KaramadPaymentTransferService

    try:
        return KaramadPaymentTransferService().report(
            month=month, search=search, limit=limit, offset=offset
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/karamad-manual/folder/status", summary="وضعیت پوشه ورود خودکار چهار فایل کارآمد")
def karamad_manual_folder_status():
    from app.services.karamad_manual_import_service import KaramadManualImportService
    return KaramadManualImportService().status()


@router.post("/karamad-manual/folder/scan", summary="بررسی فوری پوشه چهار فایل کارآمد")
def karamad_manual_folder_scan():
    from app.services.karamad_manual_import_service import KaramadManualImportService
    try:
        result = KaramadManualImportService().scan()
        if result.get("imported_count"):
            return _refresh_finance_agents_after_karamad_import(result)
        return result
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"بررسی پوشه کارآمد با خطا مواجه شد: {exc}") from exc


@router.post("/karamad-manual/upload", summary="ورود دستی یکی از چهار خروجی کارآمد")
async def upload_karamad_manual(
    file: UploadFile = File(...),
    source_kind: str | None = Query(default=None, pattern="^(received_cheques|issued_cheques|received_transfers|paid_transfers)$"),
):
    from app.services.karamad_manual_import_service import KaramadManualImportService
    filename = Path(file.filename or "").name
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=422, detail="فقط فایل Excel با پسوند xlsx مجاز است.")
    temporary: Path | None = None
    try:
        content = await file.read()
        if len(content) > 25 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="حجم فایل نباید بیشتر از ۲۵ مگابایت باشد.")
        with NamedTemporaryFile(delete=False, suffix=".xlsx") as handle:
            handle.write(content)
            temporary = Path(handle.name)
        result = KaramadManualImportService().import_workbook(temporary, filename, source_kind)
        return _refresh_finance_agents_after_karamad_import(result)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"پردازش فایل کارآمد با خطا مواجه شد: {exc}") from exc
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


@router.post("/karamad-manual/received-cheques/replace", summary="جایگزینی کامل سبد چک‌های دریافتی کارآمد")
async def replace_karamad_received_cheques(file: UploadFile = File(...)):
    from app.services.karamad_manual_import_service import KaramadManualImportService
    filename = Path(file.filename or "").name
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=422, detail="برای به‌روزرسانی سبد چک دریافتی فقط فایل xlsx مجاز است.")
    temporary: Path | None = None
    try:
        content = await file.read()
        if len(content) > 25 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="حجم فایل نباید بیشتر از ۲۵ مگابایت باشد.")
        with NamedTemporaryFile(delete=False, suffix=".xlsx") as handle:
            handle.write(content)
            temporary = Path(handle.name)
        result = KaramadManualImportService().import_workbook(temporary, filename, "received_cheques")
        if not result.get("import", {}).get("snapshot_replace") and not result.get("duplicate_file"):
            raise HTTPException(status_code=422, detail="این فایل ساختار سبد کامل چک‌های دریافتی کارآمد را ندارد.")
        return _refresh_finance_agents_after_karamad_import(result)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"به‌روزرسانی سبد چک دریافتی کارآمد با خطا مواجه شد: {exc}") from exc
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


@router.post("/karamad-manual/issued-cheques/replace", summary="جایگزینی چک‌های پرداختی ثبت‌شده کارآمد")
async def replace_karamad_issued_cheques(file: UploadFile = File(...)):
    from app.services.karamad_manual_import_service import KaramadManualImportService
    filename = Path(file.filename or "").name
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=422, detail="برای به‌روزرسانی چک‌های پرداختی ثبت‌شده فقط فایل xlsx مجاز است.")
    temporary: Path | None = None
    try:
        content = await file.read()
        if len(content) > 25 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="حجم فایل نباید بیشتر از ۲۵ مگابایت باشد.")
        with NamedTemporaryFile(delete=False, suffix=".xlsx") as handle:
            handle.write(content)
            temporary = Path(handle.name)
        result = KaramadManualImportService().import_workbook(temporary, filename, "issued_cheques")
        imported = result.get("import", {})
        if not result.get("duplicate_file") and (not imported.get("snapshot_replace") or imported.get("snapshot_kind") != "issued_cheques"):
            raise HTTPException(status_code=422, detail="این فایل ساختار چک‌های پرداختی ثبت‌شده کارآمد را ندارد.")
        return _refresh_finance_agents_after_karamad_import(result)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"به‌روزرسانی چک‌های پرداختی کارآمد با خطا مواجه شد: {exc}") from exc
    finally:
        if temporary and temporary.exists():
            temporary.unlink()

@router.get("/karamad-manual/movements", summary="گردش یکتاشده چهار فایل کارآمد")
def karamad_manual_movements(
    month: str | None = Query(default=None, description="ماه شمسی مانند 1405/06"),
    direction: str | None = Query(default=None, pattern="^(inflow|outflow)$"),
    classification: str | None = Query(default=None, pattern="^(operational|company_bank_transfer|petty_cash)$"),
    search: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=500, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    branch: str | None = Query(default=None, max_length=200),
):
    from app.services.karamad_manual_import_service import KaramadManualImportService
    try:
        return KaramadManualImportService().report(month, direction, classification, search, limit, offset, branch)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/karamad-manual/customer-summary", summary="خلاصه رفتار مشتری از داده‌های کارآمد با فیلتر شعبه")
def karamad_customer_summary(branch: str | None = Query(default=None, max_length=200)):
    # V159: live SQL first (transfers + received cheques; issued cheques still
    # merged in from the manual snapshot inside the live service itself),
    # falling back to the fully-manual snapshot only if the live source errors.
    try:
        from app.services.karamad_live_customer_activity_service import KaramadLiveCustomerActivityService
        return KaramadLiveCustomerActivityService().customer_summary(branch=branch)
    except Exception:
        from app.services.karamad_manual_import_service import KaramadManualImportService
        return KaramadManualImportService().customer_summary(branch=branch)


@router.get("/karamad-manual/customer-detail", summary="ریز چک و حواله یک مشتری از کارآمد")
def karamad_customer_detail(
    customer_name: str = Query(..., min_length=1, max_length=300),
    branch: str | None = Query(default=None, max_length=200),
):
    try:
        from app.services.karamad_live_customer_activity_service import KaramadLiveCustomerActivityService
        return KaramadLiveCustomerActivityService().customer_detail(customer_name=customer_name, branch=branch)
    except Exception:
        from app.services.karamad_manual_import_service import KaramadManualImportService
        return KaramadManualImportService().customer_detail(customer_name=customer_name, branch=branch)


@router.post("/customer-automation/run", summary="اجرای فوری اتوماسیون رفتار مشتری")
def run_customer_automation():
    from app.services.customer_automation_service import CustomerAutomationService
    try: return CustomerAutomationService().run(trigger="manual")
    except Exception as exc: raise HTTPException(status_code=500, detail=f"اجرای اتوماسیون با خطا مواجه شد: {exc}") from exc

@router.get("/customer-automation/status", summary="وضعیت زمان‌بندی و آخرین اجراها")
def customer_automation_status():
    from app.automation.daily_finance_job import scheduler_status
    from app.services.customer_automation_service import CustomerAutomationStore
    return {"scheduler":scheduler_status(),"recent_runs":CustomerAutomationStore().recent_runs()}

@router.get("/customer-automation/latest", summary="آخرین خروجی کامل اتوماسیون و Agent")
def customer_automation_latest():
    from app.services.customer_automation_service import CustomerAutomationStore
    payload = CustomerAutomationStore().latest_payload()
    if payload is None:
        return {"status": "empty", "message": "هنوز اجرای موفق ذخیره‌شده‌ای وجود ندارد."}
    return payload


@router.get(
    "/customer-cheque-behavior",
    summary="امتیاز خوش‌قولی و سیاست پذیرش چک تمام مشتریان",
)
def customer_cheque_behavior(
    history_days: int = Query(default=365, ge=30, le=730),
    forecast_days: int = Query(default=30, ge=7, le=180),
    allowed_term_days: int = Query(default=90, ge=1, le=365),
    limit: int | None = Query(default=200, ge=1, le=5000),
):
    from app.services.finance_prediction_service import FinancePredictionService

    try:
        return FinancePredictionService(
            history_days=history_days,
            forecast_days=forecast_days,
            allowed_term_days=allowed_term_days,
        ).customer_predictions(limit=limit)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"تحلیل رفتار چکی مشتریان با خطا مواجه شد: {exc}",
        ) from exc

@router.get("/customer-alerts", summary="هشدارهای قابل پیگیری مشتری")
def customer_alerts(alert_status: str=Query(default="open",alias="status"),limit:int=Query(default=100,ge=1,le=500)):
    from app.services.customer_automation_service import CustomerAutomationStore
    return {"status":"success","alerts":CustomerAutomationStore().list_alerts(alert_status,limit)}

@router.patch("/customer-alerts/{alert_id}", summary="تایید، ارجاع یا حل هشدار")
def update_customer_alert(alert_id:str,body:AlertUpdate):
    if body.status not in {"open","acknowledged","in_progress","resolved"}: raise HTTPException(status_code=422,detail="وضعیت هشدار نامعتبر است.")
    from app.services.customer_automation_service import CustomerAutomationStore
    if not CustomerAutomationStore().update_alert(alert_id,body.status,body.assignee): raise HTTPException(status_code=404,detail="هشدار پیدا نشد.")
    return {"status":"success","alert_id":alert_id,"new_status":body.status}

@router.get("/representative-intelligence", summary="تحلیل رفتار مشتریان به تفکیک نماینده")
def representative_intelligence():
    from app.services.customer_intelligence_service import CustomerIntelligenceService
    from app.services.representative_intelligence_service import RepresentativeIntelligenceService
    try: return RepresentativeIntelligenceService().aggregate(CustomerIntelligenceService().dashboard(limit=1000)["customers"])
    except Exception as exc: raise HTTPException(status_code=500,detail=f"تحلیل نمایندگان با خطا مواجه شد: {exc}") from exc


@router.get("/representative-mapping/template.csv", summary="دانلود قالب ارتباط مشتری و نماینده")
def representative_mapping_template():
    from app.services.customer_intelligence_service import CustomerIntelligenceService
    from app.services.representative_intelligence_service import RepresentativeIntelligenceService
    try:
        customers = CustomerIntelligenceService().dashboard(limit=1000)["customers"]
        content = RepresentativeIntelligenceService.build_template(customers)
        return Response(
            content=content.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="customer_representative_mapping.csv"'},
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت قالب نمایندگان با خطا مواجه شد: {exc}") from exc


@router.post("/representative-mapping/upload", summary="بارگذاری ارتباط مشتری و نماینده")
async def representative_mapping_upload(file: UploadFile = File(...)):
    from app.services.customer_intelligence_service import CustomerIntelligenceService
    from app.services.representative_intelligence_service import RepresentativeIntelligenceService
    if not str(file.filename or "").lower().endswith(".csv"):
        raise HTTPException(status_code=422, detail="فقط فایل CSV مجاز است.")
    try:
        customers = CustomerIntelligenceService().dashboard(limit=1000)["customers"]
        valid_refs = {str(item["counterpart_ref"]) for item in customers}
        result = RepresentativeIntelligenceService().save_mapping(await file.read(), valid_refs)
        result["analysis"] = RepresentativeIntelligenceService().aggregate(customers)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"بارگذاری Mapping نمایندگان با خطا مواجه شد: {exc}") from exc


@router.get("/customer-intelligence", summary="داشبورد هوشمند رفتار مشتری")
def customer_intelligence(
    history_days: int = Query(default=365, ge=30, le=730),
    forecast_days: int = Query(default=30, ge=1, le=180),
    allowed_term_days: int = Query(default=90, ge=1, le=365),
    limit: int = Query(default=200, ge=1, le=1000),
):
    from app.services.customer_intelligence_service import CustomerIntelligenceService
    try:
        return CustomerIntelligenceService(
            history_days=history_days,
            forecast_days=forecast_days,
            allowed_term_days=allowed_term_days,
        ).dashboard(limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"تحلیل رفتار مشتری با خطا مواجه شد: {exc}") from exc


@router.get("/customer-collection-portfolio", summary="پرتفوی جامع مطالبات و پوشش وصول مشتریان")
def customer_collection_portfolio(
    limit: int = Query(default=300, ge=1, le=1000),
    source: str = Query(default="rahkaran", pattern="^(rahkaran|karamad)$"),
    branch: str | None = Query(default=None, max_length=200),
    year: int | None = Query(default=None, ge=1395, le=1500),
    month: int | None = Query(default=None, ge=1, le=12),
):
    if source == "karamad":
        from app.services.karamad_live_customer_activity_service import KaramadLiveCustomerActivityService
        try:
            return KaramadLiveCustomerActivityService().collection_portfolio(branch=branch, limit=limit)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"بارگذاری ماژول جامع مطالبات مشتریان کارآمد با خطا مواجه شد: {exc}") from exc
    from app.services.customer_intelligence_service import CustomerIntelligenceService
    try:
        if year and month:
            # فیلتر ماه: مانده هر مشتری تا پایان همان ماه شمسی (ماه جاری = تا امروز)
            import datetime as _dt
            import jdatetime
            nxt = jdatetime.date(year + (month == 12), month % 12 + 1, 1).togregorian()
            as_of = min(nxt - _dt.timedelta(days=1), _dt.date.today())
            return CustomerIntelligenceService().portfolio_as_of(limit, as_of)
        return CustomerIntelligenceService().collection_portfolio(limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"بارگذاری ماژول جامع مطالبات مشتریان با خطا مواجه شد: {exc}") from exc


@router.get("/customer-file/rahkaran/{counterpart_ref}", summary="پرونده مشتری راهکاران: فاکتورهای خرید و ۵ فاکتور آخر")
def customer_file_rahkaran(counterpart_ref: int):
    from app.services.customer_file_service import CustomerFileService
    try:
        return CustomerFileService().rahkaran(counterpart_ref)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت فاکتورهای مشتری از راهکاران با خطا مواجه شد: {exc}") from exc


@router.get("/customer-file/karamad", summary="پرونده مشتری کارآمد: فاکتورها، ۵ فاکتور آخر و ویزیتور/سرپرست/هیبرید")
def customer_file_karamad(dl_refs: str = Query(..., min_length=1, max_length=2000, pattern=r"^\d+(,\d+)*$")):
    from app.services.customer_file_service import CustomerFileService
    try:
        return CustomerFileService().karamad([int(x) for x in dl_refs.split(",")])
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت فاکتورهای مشتری از کارآمد با خطا مواجه شد: {exc}") from exc


@router.get("/ai-analysis/{kind}/{key}", summary="تحلیل هوشمند پرونده هیبرید یا نماینده راهکاران از روی تاریخچه")
def ai_file_analysis(kind: str, key: str):
    from app.services import ai_file_analysis_service as ai
    if kind not in ai.KINDS:
        raise HTTPException(status_code=404, detail="نوع پرونده نامعتبر است.")
    return ai.latest(kind, key)


@router.post("/ai-analysis/{kind}/{key}/refresh", summary="تحلیل دوباره یک پرونده (در پس‌زمینه، حدود یک دقیقه)")
def ai_file_analysis_refresh(kind: str, key: str):
    from app.services import ai_file_analysis_service as ai
    if kind not in ai.KINDS:
        raise HTTPException(status_code=404, detail="نوع پرونده نامعتبر است.")
    if not ai.enabled():
        raise HTTPException(status_code=503, detail="تحلیل هوشمند غیرفعال است (کلید OpenAI تنظیم نشده).")
    return {"status": "building", "started": ai.refresh_one_in_background(kind, key)}


@router.get("/sales-network/risk", summary="گزارش هفتگی ریسک هیبریدها: امتیاز، سطح، دلیل و تغییر نسبت به هفته و ماه قبل")
def hybrid_risk():
    from app.services import hybrid_risk_service

    return hybrid_risk_service.latest()


@router.post("/sales-network/risk/refresh", summary="ساخت دوباره گزارش ریسک هیبریدها (در پس‌زمینه، چند دقیقه)")
def hybrid_risk_refresh():
    from app.services import hybrid_risk_service

    started = hybrid_risk_service.build_in_background("manual")
    return {"status": "building", "started": started}


@router.get("/sales-network", summary="شبکه فروش کارآمد: هیبرید من‌ها به تفکیک شعبه")
def sales_network_overview():
    from app.services.karamad_sales_network_service import KaramadSalesNetworkService
    try:
        return KaramadSalesNetworkService().overview()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت شبکه فروش کارآمد با خطا مواجه شد: {exc}") from exc


@router.get("/sales-network/branches/{branch_id}", summary="پرونده هیبرید (شعبه): فروش، ویزیتورها، مطالبات و چک‌ها")
def sales_network_branch(branch_id: int):
    from app.services.karamad_sales_network_service import KaramadSalesNetworkService
    try:
        result = KaramadSalesNetworkService().branch_file(branch_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت پرونده شعبه با خطا مواجه شد: {exc}") from exc
    if result.get("status") == "not_found":
        raise HTTPException(status_code=404, detail="شعبه پیدا نشد.")
    return result


@router.get("/sales-network/visitor-finance", summary="مانده بدهی و چک برگشتی همه ویزیتورهای هیبرید (صفحه تحقق و پورسانت)")
def sales_network_visitor_finance():
    from app.services.karamad_sales_network_service import KaramadSalesNetworkService
    try:
        return KaramadSalesNetworkService().visitor_finance()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت بدهی ویزیتورها با خطا مواجه شد: {exc}") from exc


@router.get("/sales-network/visitors/{visitor_id}", summary="پرونده ویزیتور: فروش، مطالبات و چک‌ها")
def sales_network_visitor(visitor_id: int):
    from app.services.karamad_sales_network_service import KaramadSalesNetworkService
    try:
        result = KaramadSalesNetworkService().visitor_file(visitor_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت پرونده ویزیتور با خطا مواجه شد: {exc}") from exc
    if result.get("status") == "not_found":
        raise HTTPException(status_code=404, detail="ویزیتور پیدا نشد.")
    return result


@router.get("/sales-network/{kind}/{scope_id}/debt-detail", summary="جزئیات مانده بدهی مشتریان یک شعبه یا ویزیتور")
def sales_network_debt_detail(kind: str, scope_id: int):
    from app.services.karamad_sales_network_service import KaramadSalesNetworkService
    scope = {"branches": "branch", "visitors": "visitor"}.get(kind)
    if scope is None:
        raise HTTPException(status_code=404, detail="نوع پرونده نامعتبر است.")
    try:
        return KaramadSalesNetworkService().debt_detail(scope, scope_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت جزئیات بدهی با خطا مواجه شد: {exc}") from exc


@router.get("/distribution", summary="توزیع بار کارآمد: فاکتورهای توزیع‌نشده، سرعت خروج و موزعان")
def distribution_overview():
    from app.services.karamad_distribution_service import KaramadDistributionService
    try:
        return KaramadDistributionService().overview()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت اطلاعات توزیع بار با خطا مواجه شد: {exc}") from exc


@router.get("/distribution/lead-time", summary="سرعت خروج بار فاکتورهای یک ماه به تفکیک هیبرید")
def distribution_lead_time(year: int, month: int = Query(ge=1, le=12)):
    from app.services.karamad_distribution_service import KaramadDistributionService
    try:
        return KaramadDistributionService().lead_time(year, month)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت سرعت خروج بار با خطا مواجه شد: {exc}") from exc


# فهرست‌های سنگین گزارش ماه که نمای مدیر لازم ندارد (حدود ۹۰٪ حجم پاسخ)
DISTRIBUTION_DETAIL_KEYS = ("customers", "undistributed", "collection_control")


@router.get("/distribution/monthly", summary="توزیع و وصول فاکتورهای یک ماه هیبریدها (مثل گزارش واحد مالی)")
def distribution_monthly(year: int, month: int, view: str = Query("full", pattern="^(full|summary)$")):
    """view=summary: فقط جمع‌ها، فروش شرکت و ردیف هر هیبرید (برای نمای مدیر)، بدون فهرست مشتریان و فاکتورها."""
    from app.services.karamad_distribution_service import KaramadDistributionService
    if not (1 <= month <= 12):
        raise HTTPException(status_code=400, detail="ماه نامعتبر است.")
    try:
        data = KaramadDistributionService().monthly(year, month)
        if view == "summary":
            return {k: v for k, v in data.items() if k not in DISTRIBUTION_DETAIL_KEYS}
        return data
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت گزارش توزیع و وصول با خطا مواجه شد: {exc}") from exc


@router.get("/distribution/hybrid-exit-vouchers", summary="ردیابی حواله خروج هیبریدها: حواله راهکاران ← فاکتور فروش ← ثبت خرید کارآمد")
def distribution_hybrid_exit_vouchers(
    from_date: str | None = Query(default=None),
    to_date: str | None = Query(default=None),
    region: str | None = Query(default=None),
    refresh: bool = Query(default=False),
):
    from app.services.hybrid_exit_voucher_tracking_service import HybridExitVoucherTrackingService
    try:
        return HybridExitVoucherTrackingService().report(
            from_date=from_date,
            to_date=to_date,
            region=region,
            refresh=refresh,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت گزارش حواله خروج هیبریدها با خطا مواجه شد: {exc}") from exc


@router.get("/distribution/hybrid-exit-vouchers.xlsx", summary="خروجی Excel ردیابی حواله خروج هیبریدها")
def distribution_hybrid_exit_vouchers_excel(
    from_date: str | None = Query(default=None),
    to_date: str | None = Query(default=None),
    region: str | None = Query(default=None),
    refresh: bool = Query(default=False),
):
    from app.services.hybrid_exit_voucher_tracking_service import HybridExitVoucherTrackingService
    try:
        content = HybridExitVoucherTrackingService().build_excel(
            from_date=from_date,
            to_date=to_date,
            region=region,
            refresh=refresh,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت Excel حواله خروج هیبریدها با خطا مواجه شد: {exc}") from exc
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=hybrid-exit-vouchers.xlsx"},
    )


@router.get("/distribution/hybrid-exit-vouchers/{order_id}/skus", summary="ریز کالاها (SKU) یک حواله فروش هیبرید")
def distribution_hybrid_order_skus(order_id: int):
    from app.services.hybrid_exit_voucher_tracking_service import HybridExitVoucherTrackingService
    try:
        return HybridExitVoucherTrackingService().order_skus(order_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت ریز SKU حواله فروش با خطا مواجه شد: {exc}") from exc


@router.get("/payables", summary="پرداخت تجاری: حساب‌های پرداختنی تجاری (511002) و غیرتجاری (512001) به تفکیک طرف حساب")
def payables_overview():
    from app.services.payables_service import PayablesService
    try:
        return PayablesService().overview()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت حساب‌های پرداختنی با خطا مواجه شد: {exc}") from exc


@router.get("/payables/{module}/{dl_code}", summary="ریز گردش یک طرف حساب پرداختنی (مثل گزارش ریز گردش راهکاران)")
def payables_ledger(module: str, dl_code: str):
    from app.services.payables_service import PayablesService
    try:
        return PayablesService().ledger(module, dl_code)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت ریز گردش طرف حساب با خطا مواجه شد: {exc}") from exc


@router.get("/expenses", summary="هزینه‌های راهکاران و کارآمد در دو سطح کل و معین")
def expenses_overview(
    fiscal_year_id: int | None = Query(default=None),
    fiscal_year: str | None = Query(default=None),
    source: str = Query(default="rahkaran"),
    from_date: str | None = Query(default=None),
    to_date: str | None = Query(default=None),
):
    from app.services.expenses_service import ExpensesService
    try:
        return ExpensesService().overview(
            fiscal_year_id=fiscal_year_id,
            fiscal_year=fiscal_year,
            source=source,
            from_date=from_date,
            to_date=to_date,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت گزارش هزینه‌ها با خطا مواجه شد: {exc}") from exc


@router.get("/expenses/sales-analysis", summary="تحلیل نسبت هزینه‌ها به فروش در سال‌های ۱۴۰۵ و ۱۴۰۴")
def expenses_sales_analysis(
    source: str = Query(default="all"),
    years: str = Query(default="1405,1404"),
):
    from app.services.expenses_service import ExpensesService
    try:
        year_tuple = tuple(y.strip() for y in years.split(",") if y.strip()) or ("1405", "1404")
        return ExpensesService().sales_analysis(source=source, years=year_tuple)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت تحلیل فروش و هزینه‌ها با خطا مواجه شد: {exc}") from exc


@router.get("/expenses/sl/{sl_code}", summary="ریز اسناد و تفصیلی یک حساب معین هزینه راهکاران یا کارآمد")
def expenses_sl_detail(
    sl_code: str,
    fiscal_year_id: int | None = Query(default=None),
    fiscal_year: str | None = Query(default=None),
    source: str = Query(default="rahkaran"),
    from_date: str | None = Query(default=None),
    to_date: str | None = Query(default=None),
    dl_code: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
):
    from app.services.expenses_service import ExpensesService
    try:
        return ExpensesService().sl_detail(
            sl_code=sl_code,
            fiscal_year_id=fiscal_year_id,
            fiscal_year=fiscal_year,
            source=source,
            from_date=from_date,
            to_date=to_date,
            dl_code=dl_code,
            search=search,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت ریز حساب معین هزینه با خطا مواجه شد: {exc}") from exc


@router.get("/inventory-pricing", summary="هشدار اسناد انبار قیمت‌گذاری‌نشده راهکاران: خلاصه انبارها و ماه‌ها")
def inventory_pricing_summary():
    from app.services.inventory_pricing_service import InventoryPricingService
    try:
        return InventoryPricingService().summary()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت وضعیت قیمت‌گذاری انبار با خطا مواجه شد: {exc}") from exc


@router.get("/inventory-pricing/documents", summary="ریز اسناد انبار قیمت‌گذاری‌نشده")
def inventory_pricing_documents(
    store_id: int | None = Query(default=None),
    direction: str | None = Query(default=None, pattern="^(receipt|issue)$"),
    factory_only: bool = Query(default=False),
    pricing: str = Query(default="unpriced", pattern="^(unpriced|priced|all)$"),
):
    from app.services.inventory_pricing_service import InventoryPricingService
    try:
        rows = InventoryPricingService().documents(store_id=store_id, direction=direction, factory_only=factory_only, pricing=pricing)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت ریز اسناد قیمت‌گذاری‌نشده با خطا مواجه شد: {exc}") from exc
    return {"status": "success", "count": len(rows), "documents": rows}


@router.get("/inventory-pricing/temporary", summary="اسناد موقت انبار که هنوز به سند دائم تبدیل نشده‌اند")
def inventory_pricing_temporary(
    store_id: int | None = Query(default=None),
    factory_only: bool = Query(default=False),
):
    from app.services.inventory_pricing_service import InventoryPricingService
    try:
        rows = InventoryPricingService().temporary_documents(store_id=store_id, factory_only=factory_only)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت اسناد موقت تبدیل‌نشده با خطا مواجه شد: {exc}") from exc
    return {"status": "success", "count": len(rows), "documents": rows}


@router.get("/inventory-pricing.xlsx", summary="Excel اسناد انبار قیمت‌گذاری‌نشده")
def inventory_pricing_excel():
    from datetime import date
    from urllib.parse import quote
    from app.services.inventory_pricing_service import InventoryPricingService
    from app.utils.jalali import format_jalali_date
    try:
        content = InventoryPricingService().workbook().getvalue()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت Excel قیمت‌گذاری انبار با خطا مواجه شد: {exc}") from exc
    name = f"اسناد-انبار-قیمت-گذاری-نشده-{format_jalali_date(date.today()).replace('/', '-')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=inventory-pricing.xlsx; filename*=UTF-8''{quote(name)}"},
    )


def _purchase_from(from_year: int | None):
    import jdatetime
    return jdatetime.date(from_year, 1, 1).togregorian() if from_year else None


@router.get("/purchase-documents", summary="اسناد خرید انبار ثبت‌حسابداری‌نشده (عملیات گروهی اسناد راهکاران)")
def purchase_documents(
    accounting: str = Query(default="unposted", pattern="^(unposted|all)$"),
    from_year: int | None = Query(default=None, ge=1395, le=1500),
    refresh: bool = Query(default=False),
):
    from app.services.purchase_documents_service import PurchaseDocumentsService
    try:
        return PurchaseDocumentsService().documents(accounting=accounting, from_date=_purchase_from(from_year), refresh=refresh)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت اسناد خرید از راهکاران با خطا مواجه شد: {exc}") from exc


@router.get("/purchase-items", summary="مرور تدارکات: ردیف‌های رسید خرید دائم و موقت")
def purchase_items(from_year: int | None = Query(default=None, ge=1395, le=1500), refresh: bool = Query(default=False)):
    from app.services.purchase_documents_service import PurchaseDocumentsService
    try:
        return PurchaseDocumentsService().items(from_date=_purchase_from(from_year), refresh=refresh)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت مرور تدارکات از راهکاران با خطا مواجه شد: {exc}") from exc


@router.get("/purchase-items/{item_id}/pair", summary="سند یک ردیف مرور تدارکات و سند مرتبط موقت↔دائم")
def purchase_item_pair(item_id: int):
    from app.services.purchase_documents_service import PurchaseDocumentsService
    try:
        return PurchaseDocumentsService().voucher_pair(item_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت سند مرتبط با خطا مواجه شد: {exc}") from exc


@router.get("/purchase-{report}.xlsx", summary="Excel اسناد خرید / مرور تدارکات")
def purchase_excel(
    report: str,
    from_year: int | None = Query(default=None, ge=1395, le=1500),
    year: int | None = Query(default=None, ge=1395, le=1500),
    month: int | None = Query(default=None, ge=1, le=12),
):
    from datetime import date
    from urllib.parse import quote
    from app.services.purchase_documents_service import PurchaseDocumentsService
    from app.utils.jalali import format_jalali_date
    if report not in ("documents", "items"):
        raise HTTPException(status_code=404, detail="گزارش نامعتبر")
    try:
        content = PurchaseDocumentsService().workbook(report, _purchase_from(from_year or year), year=year, month=month).getvalue()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت Excel با خطا مواجه شد: {exc}") from exc
    title = "عملیات-گروهی-اسناد" if report == "documents" else "مرور-تدارکات"
    name = f"{title}-{format_jalali_date(date.today()).replace('/', '-')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=purchase-{report}.xlsx; filename*=UTF-8''{quote(name)}"},
    )


@router.get("/supplier-prepayments/domestic", summary="پیش‌پرداخت تامین‌کنندگان داخلی (معین ۵۱۱۰۰۲)")
def supplier_prepayments_domestic(
    from_year: int | None = Query(default=None, ge=1395, le=1500),
    only_prepaid: bool = Query(default=True),
    refresh: bool = Query(default=False),
):
    from app.services.supplier_prepayments_service import SupplierPrepaymentsService
    try:
        return SupplierPrepaymentsService().domestic(
            from_date=_purchase_from(from_year),
            only_prepaid=only_prepaid,
            refresh=refresh,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت پیش‌پرداخت تامین‌کنندگان داخلی از راهکاران با خطا مواجه شد: {exc}") from exc


@router.get("/supplier-prepayments/domestic/{dl_code}", summary="جزئیات پیش‌پرداخت، پیش‌فاکتور، ورود کالا و چک‌های یک تامین‌کننده داخلی")
def supplier_prepayments_domestic_detail(
    dl_code: str,
    from_year: int | None = Query(default=None, ge=1395, le=1500),
):
    from app.services.supplier_prepayments_service import SupplierPrepaymentsService
    try:
        return SupplierPrepaymentsService().domestic_detail(dl_code=dl_code, from_date=_purchase_from(from_year))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت جزئیات تامین‌کننده از راهکاران با خطا مواجه شد: {exc}") from exc


@router.get("/supplier-prepayments/foreign", summary="پیش‌پرداخت سفارشات خارجی (معین ۱۲۱۰۰۶)")
def supplier_prepayments_foreign(
    from_year: int | None = Query(default=None, ge=1395, le=1500),
    only_open: bool = Query(default=True),
    refresh: bool = Query(default=False),
):
    from app.services.supplier_prepayments_service import SupplierPrepaymentsService
    try:
        return SupplierPrepaymentsService().foreign(
            from_date=_purchase_from(from_year),
            only_open=only_open,
            refresh=refresh,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت پیش‌پرداخت سفارشات خارجی از راهکاران با خطا مواجه شد: {exc}") from exc


@router.get("/supplier-prepayments/foreign/{dl4_code}", summary="ریز اسناد حسابداری و پرداخت‌های یک سفارش خارجی")
def supplier_prepayments_foreign_detail(
    dl4_code: str,
    dl5_code: str | None = Query(default=None),
    from_year: int | None = Query(default=None, ge=1395, le=1500),
):
    from app.services.supplier_prepayments_service import SupplierPrepaymentsService
    try:
        return SupplierPrepaymentsService().foreign_detail(
            dl4_code=dl4_code,
            dl5_code=dl5_code,
            from_date=_purchase_from(from_year),
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت جزئیات سفارش خارجی از راهکاران با خطا مواجه شد: {exc}") from exc


@router.get("/supplier-prepayments/{scope}.xlsx", summary="خروجی اکسل پیش‌پرداخت تامین‌کنندگان")
def supplier_prepayments_excel(
    scope: str,
    from_year: int | None = Query(default=None, ge=1395, le=1500),
):
    from datetime import date
    from urllib.parse import quote
    from app.services.supplier_prepayments_service import SupplierPrepaymentsService
    from app.utils.jalali import format_jalali_date
    if scope not in ("domestic", "foreign", "all"):
        raise HTTPException(status_code=404, detail="دامنه گزارش نامعتبر")
    try:
        content = SupplierPrepaymentsService().workbook(scope=scope, from_date=_purchase_from(from_year)).getvalue()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت Excel با خطا مواجه شد: {exc}") from exc
    titles = {"domestic": "پیش-پرداخت-داخلی", "foreign": "پیش-پرداخت-خارجی", "all": "پیش-پرداخت-تامین-کنندگان"}
    name = f"{titles[scope]}-{format_jalali_date(date.today()).replace('/', '-')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=supplier-prepayments-{scope}.xlsx; filename*=UTF-8''{quote(name)}"},
    )


@router.get("/supplier-prepayments/attachments/{attachment_id}", summary="دانلود یا پیش‌نمایش فایل پیوست راهکاران")
def supplier_prepayments_attachment(attachment_id: int):
    from urllib.parse import quote
    from app.services.supplier_prepayments_service import SupplierPrepaymentsService
    try:
        att = SupplierPrepaymentsService().get_attachment(attachment_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"خواندن فایل پیوست با خطا مواجه شد: {exc}") from exc
    ctype = att["content_type"]
    disp = "inline" if (ctype.startswith("image/") or ctype == "application/pdf") else "attachment"
    return Response(
        content=att["content"],
        media_type=ctype,
        headers={"Content-Disposition": f"{disp}; filename*=UTF-8''{quote(att['file_name'])}"},
    )


@router.get(
    "/supplier-prepayments/document/{doc_type}/{doc_id}",
    summary="جزئیات سند تدارکات (درخواست خرید، استعلام، پیش‌فاکتور، سفارش، رسید، فاکتور)",
)
def supplier_prepayments_document_detail(doc_type: str, doc_id: int):
    from app.services.supplier_prepayments_service import SupplierPrepaymentsService
    try:
        return SupplierPrepaymentsService().procurement_document_detail(doc_type=doc_type, doc_id=doc_id)
    except ValueError as exc:
        msg = str(exc)
        status = 400 if "نامعتبر" in msg else 404
        raise HTTPException(status_code=status, detail=msg) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"خواندن جزئیات سند با خطا مواجه شد: {exc}") from exc


@router.get("/karamad/unposted-payments.xlsx", summary="Excel مشتریان کارآمد با پرداخت سندنخورده")
def karamad_unposted_payments_excel():
    from datetime import date
    from urllib.parse import quote
    from app.services.karamad_unposted_payment_service import KaramadUnpostedPaymentService
    from app.utils.jalali import format_jalali_date
    try:
        content = KaramadUnpostedPaymentService().workbook().getvalue()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت گزارش پرداخت‌های سندنخورده با خطا مواجه شد: {exc}") from exc
    name = f"پرداخت-سندنخورده-کارآمد-{format_jalali_date(date.today()).replace('/', '-')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=karamad-unposted.xlsx; filename*=UTF-8''{quote(name)}"},
    )


@router.get("/hybrid-settlement-reconciliation.xlsx", summary="Excel تطبیق پرداخت هیبریدها در کارآمد با دریافت شرکت در راهکاران")
def hybrid_settlement_reconciliation_excel(days: int = Query(default=180, ge=30, le=400)):
    from datetime import date
    from urllib.parse import quote
    from app.services.hybrid_settlement_reconciliation_service import HybridSettlementReconciliationService
    from app.utils.jalali import format_jalali_date
    try:
        content = HybridSettlementReconciliationService().workbook(days).getvalue()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت گزارش تطبیق تسویه هیبریدها با خطا مواجه شد: {exc}") from exc
    name = f"تطبیق-تسویه-هیبرید-{format_jalali_date(date.today()).replace('/', '-')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=hybrid-settlement.xlsx; filename*=UTF-8''{quote(name)}"},
    )


def _normalize_reconciliation_date(value: str | None, default: str | None = None) -> str | None:
    """پذیرش تاریخ میلادی (YYYY-MM-DD) یا شمسی (YYYY/MM/DD) و تبدیل آن به ISO میلادی."""
    import re
    from datetime import date as _date
    from app.utils.jalali import parse_jalali_date

    raw = (value or "").strip()
    if not raw:
        return default
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        try:
            _date.fromisoformat(raw)
            return raw
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"تاریخ نامعتبر است: {value}") from exc
    parsed = parse_jalali_date(raw)
    if parsed is not None:
        return parsed.isoformat()
    raise HTTPException(status_code=422, detail=f"فرمت تاریخ باید شمسی (YYYY/MM/DD) یا میلادی (YYYY-MM-DD) باشد: {value}")


@router.get("/hybrid-invoice-reconciliation", summary="مغایرت‌گیری فاکتور فروش راهکاران ↔ فاکتور خرید کارآمد (هیبریدها)")
def hybrid_invoice_reconciliation(
    from_date: str = Query(default="2026-03-21"),
    to_date: str | None = Query(default=None),
    refresh: bool = Query(default=False),
    exclude_transfers: bool = Query(default=True),
):
    from app.services.hybrid_invoice_reconciliation_service import HybridInvoiceReconciliationService
    norm_from = _normalize_reconciliation_date(from_date, default="2026-03-21")
    norm_to = _normalize_reconciliation_date(to_date, default=None)
    try:
        return HybridInvoiceReconciliationService().report(
            from_date=norm_from, to_date=norm_to, refresh=refresh, exclude_transfers=exclude_transfers
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"اجرای مغایرت‌گیری فاکتور هیبریدها با خطا مواجه شد: {exc}") from exc


@router.get("/hybrid-invoice-reconciliation/detail", summary="جزئیات فاکتورهای یک قلم کالا در یک شعبه")
def hybrid_invoice_reconciliation_detail(
    region: str = Query(..., min_length=1),
    code: str = Query(..., min_length=1),
    from_date: str = Query(default="2026-03-21"),
    to_date: str | None = Query(default=None),
    exclude_transfers: bool = Query(default=True),
):
    from app.services.hybrid_invoice_reconciliation_service import HybridInvoiceReconciliationService
    norm_from = _normalize_reconciliation_date(from_date, default="2026-03-21")
    norm_to = _normalize_reconciliation_date(to_date, default=None)
    try:
        return HybridInvoiceReconciliationService().sku_detail(
            region=region, code=code, from_date=norm_from, to_date=norm_to, exclude_transfers=exclude_transfers
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت جزئیات فاکتورها با خطا مواجه شد: {exc}") from exc


@router.get("/hybrid-invoice-reconciliation.xlsx", summary="Excel مغایرت‌گیری فاکتور فروش راهکاران ↔ خرید کارآمد")
def hybrid_invoice_reconciliation_excel(
    from_date: str = Query(default="2026-03-21"),
    to_date: str | None = Query(default=None),
    exclude_transfers: bool = Query(default=True),
):
    from datetime import date
    from urllib.parse import quote
    from app.services.hybrid_invoice_reconciliation_service import HybridInvoiceReconciliationService
    from app.utils.jalali import format_jalali_date
    norm_from = _normalize_reconciliation_date(from_date, default="2026-03-21")
    norm_to = _normalize_reconciliation_date(to_date, default=None)
    try:
        content = HybridInvoiceReconciliationService().workbook(
            from_date=norm_from, to_date=norm_to, exclude_transfers=exclude_transfers
        ).getvalue()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت گزارش اکسل مغایرت فاکتور هیبریدها با خطا مواجه شد: {exc}") from exc
    name = f"مغایرت-فاکتور-هیبرید-{format_jalali_date(date.today()).replace('/', '-')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=hybrid-invoice-reconciliation.xlsx; filename*=UTF-8''{quote(name)}"},
    )


@router.post("/hybrid-invoice-reconciliation/mapping", summary="بارگذاری فایل اکسل مپینگ کد کالاهای کارآمد ↔ راهکاران")
async def upload_hybrid_invoice_mapping(file: UploadFile = File(...)):
    from app.services.hybrid_invoice_reconciliation_service import HybridInvoiceReconciliationService
    filename = Path(file.filename or "mapping.xlsx").name
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=422, detail="فقط فایل Excel با پسوند xlsx یا xlsm مجاز است.")
    try:
        content = await file.read()
        if len(content) > 15 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="حجم فایل نباید بیشتر از ۱۵ مگابایت باشد.")
        return HybridInvoiceReconciliationService().save_custom_mapping(content, filename)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"خواندن فایل مپینگ با خطا مواجه شد: {exc}") from exc


@router.delete("/hybrid-invoice-reconciliation/mapping", summary="حذف فایل مپینگ سفارشی کالاها")
def delete_hybrid_invoice_mapping():
    from app.services.hybrid_invoice_reconciliation_service import HybridInvoiceReconciliationService
    try:
        return HybridInvoiceReconciliationService().clear_custom_mapping()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"حذف فایل مپینگ با خطا مواجه شد: {exc}") from exc


@router.get("/karamad/unrecorded-payments.xlsx", summary="Excel پرداخت‌های ثبت‌نشده احتمالی مشتریان کارآمد")
def karamad_unrecorded_payments_excel():
    from datetime import date
    from urllib.parse import quote
    from app.services.karamad_unrecorded_payment_service import KaramadUnrecordedPaymentService
    from app.utils.jalali import format_jalali_date
    try:
        content = KaramadUnrecordedPaymentService().workbook().getvalue()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت گزارش پرداخت‌های ثبت‌نشده با خطا مواجه شد: {exc}") from exc
    name = f"پرداخت-ثبت-نشده-احتمالی-{format_jalali_date(date.today()).replace('/', '-')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=unrecorded-payments.xlsx; filename*=UTF-8''{quote(name)}"},
    )


@router.get("/distribution.xlsx", summary="Excel همه بخش‌های توزیع بار (ماه انتخابی)")
def distribution_excel(year: int, month: int = Query(ge=1, le=12), days: int = Query(default=30, ge=1, le=90)):
    from urllib.parse import quote
    from app.services.karamad_distribution_service import JALALI_MONTHS, distribution_workbook
    try:
        content = distribution_workbook(year, month, days).getvalue()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت Excel توزیع بار با خطا مواجه شد: {exc}") from exc
    name = f"توزیع-بار-{JALALI_MONTHS[month - 1]}-{year}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=distribution.xlsx; filename*=UTF-8''" + quote(name)},
    )


@router.get("/distribution/timeline", summary="زمان‌بندی توزیع هر فاکتور: ثبت فاکتور، ثبت حواله خروج و تاریخ خروج")
def distribution_timeline(days: int = 14, year: int | None = None, month: int | None = Query(default=None, ge=1, le=12)):
    from app.services.karamad_distribution_service import KaramadDistributionService
    try:
        return KaramadDistributionService().timeline(days, year, month)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت زمان‌بندی توزیع فاکتورها با خطا مواجه شد: {exc}") from exc


@router.get("/customer-intelligence/{counterpart_ref}", summary="تحلیل انسانی رفتار یک مشتری")
def customer_intelligence_detail(
    counterpart_ref: int,
    history_days: int = Query(default=365, ge=30, le=730),
    forecast_days: int = Query(default=30, ge=1, le=180),
    allowed_term_days: int = Query(default=90, ge=1, le=365),
):
    from app.services.customer_intelligence_service import CustomerIntelligenceService
    try:
        return CustomerIntelligenceService(
            history_days=history_days,
            forecast_days=forecast_days,
            allowed_term_days=allowed_term_days,
        ).customer(counterpart_ref)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"تحلیل مشتری با خطا مواجه شد: {exc}") from exc


@router.get(
    "/predictions/customers",
    summary="پیش‌بینی وصول، دیرکرد و ریسک برگشت به تفکیک مشتری",
)
def customer_predictions(
    history_days: int = Query(default=365, ge=30, le=730),
    forecast_days: int = Query(default=30, ge=1, le=180),
    allowed_term_days: int = Query(default=90, ge=1, le=365),
    limit: int = Query(default=200, ge=1, le=1000),
):
    from app.services.finance_prediction_service import FinancePredictionService

    try:
        return FinancePredictionService(
            history_days=history_days,
            forecast_days=forecast_days,
            allowed_term_days=allowed_term_days,
        ).customer_predictions(limit=limit)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"پیش‌بینی مشتریان با خطا مواجه شد: {exc}",
        ) from exc


@router.get(
    "/predictions/customers/{counterpart_ref}",
    summary="پیش‌بینی وصول و ریسک یک مشتری",
)
def customer_prediction(
    counterpart_ref: int,
    history_days: int = Query(default=365, ge=30, le=730),
    forecast_days: int = Query(default=30, ge=1, le=180),
    allowed_term_days: int = Query(default=90, ge=1, le=365),
):
    from app.services.finance_prediction_service import FinancePredictionService

    try:
        return FinancePredictionService(
            history_days=history_days,
            forecast_days=forecast_days,
            allowed_term_days=allowed_term_days,
        ).customer_prediction(counterpart_ref)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"پیش‌بینی مشتری با خطا مواجه شد: {exc}",
        ) from exc


@router.get(
    "/predictions/cheque-return",
    summary="برآورد توضیح‌پذیر احتمال برگشت چک‌های دریافتی آینده",
)
def cheque_return_predictions(
    history_days: int = Query(default=365, ge=30, le=730),
    forecast_days: int = Query(default=30, ge=1, le=180),
    allowed_term_days: int = Query(default=90, ge=1, le=365),
    limit: int = Query(default=100, ge=1, le=500),
    process_all_open: bool = Query(
        default=False,
        description="اگر true باشد تمام چک‌های دریافتی باز به‌صورت Batch بررسی می‌شوند.",
    ),
):
    from app.services.finance_prediction_service import FinancePredictionService

    try:
        return FinancePredictionService(
            history_days=history_days,
            forecast_days=forecast_days,
            allowed_term_days=allowed_term_days,
        ).cheque_return_predictions(
            limit=None if process_all_open else limit,
            batch_size=1000,
            include_all_open=process_all_open,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"پیش‌بینی ریسک برگشت چک با خطا مواجه شد: {exc}",
        ) from exc


@router.get(
    "/collection-priorities",
    summary="پیشنهاد اولویت وصول مشتریان",
)
def collection_priorities(
    history_days: int = Query(default=365, ge=30, le=730),
    forecast_days: int = Query(default=30, ge=1, le=180),
    allowed_term_days: int = Query(default=90, ge=1, le=365),
    limit: int = Query(default=25, ge=1, le=200),
):
    from app.services.finance_prediction_service import FinancePredictionService

    try:
        return FinancePredictionService(
            history_days=history_days,
            forecast_days=forecast_days,
            allowed_term_days=allowed_term_days,
        ).collection_priorities(limit=limit)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"محاسبه اولویت وصول با خطا مواجه شد: {exc}",
        ) from exc


# ---------------------------------------------------------------- سود و زیان (P&L): لایو از SQL یا فایل‌های اکسل مالی
@router.get("/pnl", summary="سود و زیان: دوره‌های گزارش لایو و فایل‌های اکسل پوشه مشترک")
def pnl_overview(include_excel: bool = Query(default=True, description="خواندن فهرست فایل‌های اکسل پوشه مشترک")):
    from app.services import pnl_live_service, pnl_service

    out: dict = {}
    if include_excel:
        try:
            out.update(pnl_service.overview())
        except Exception as exc:  # پوشه مشترک در دسترس نیست؛ گزارش لایو همچنان کار می‌کند
            out["sources_error"] = f"پوشه فایل‌های P&L در دسترس نیست: {exc}"
    try:
        out["periods"] = pnl_live_service.periods()
    except Exception as exc:
        out["periods"], out["periods_error"] = [], f"دوره‌های گزارش ساخته نشد: {exc}"
    return out


@router.get("/pnl/stale-cogs", summary="آلارم قیمت‌گذاری مجدد SKU بر اساس قدمت فاکتور خرید بهای تمام شده")
def pnl_stale_cogs(
    period: str | None = Query(default=None, description="مثلاً 1405-Q2 یا 1405"),
    days: int = Query(default=90, ge=1, le=1825, description="حداکثر سن مجاز فاکتور خرید (روز)"),
    refresh: bool = Query(default=False, description="دوباره خواندن از SQL"),
    profile: Literal["cogs", "cogs2"] = Query(default="cogs", description="نسخه تب بهای تمام شده (cogs یا cogs2)"),
):
    from app.services import pnl_stale_cogs_service

    try:
        kwargs: dict[str, Any] = {"period": period, "days": days, "refresh": refresh}
        if profile != "cogs":
            kwargs["profile"] = profile
        return pnl_stale_cogs_service.get_stale_cogs(**kwargs)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"دوره نامعتبر است: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"بررسی قدمت بهای تمام شده با خطا مواجه شد: {exc}") from exc


class CogsOverridePayload(BaseModel):
    scope: Literal["material", "sku", "semi_finished"]
    part_code: str
    part_name: str = ""
    price_rial: float
    system_price: float | None = None
    old_price: float | None = None
    note: str = ""
    source_sku: str | None = None
    profile: Literal["cogs", "cogs2"] = "cogs"


class CogsBatchOverrideItem(BaseModel):
    part_code: str
    part_name: str = ""
    system_price: float | None = None
    old_price: float | None = None


class CogsBatchOverridePayload(BaseModel):
    items: list[CogsBatchOverrideItem]
    price_rial: float
    note: str = ""
    source_sku: str | None = None
    profile: Literal["cogs", "cogs2"] = "cogs"


class CogsRawMaterialImportItem(BaseModel):
    part_code: str
    part_name: str = ""
    unit: str = ""
    usd_per_kg: float
    system_price: float | None = None
    old_price: float | None = None
    note: str = ""


class CogsRawMaterialImportPayload(BaseModel):
    items: list[CogsRawMaterialImportItem]
    usd_rate_rial: float
    note: str = ""
    save_usd_rate: bool = True
    profile: Literal["cogs", "cogs2"] = "cogs2"


class CogsAllocateSemiFinishedPayload(BaseModel):
    sku_code: str
    target_total_rial: float
    period: str | None = None
    note: str = ""
    profile: Literal["cogs", "cogs2"] = "cogs"


class CogsUsdRatePayload(BaseModel):
    usd_rate_rial: float
    apply_to_usd_overrides: bool = False
    note: str = ""
    profile: Literal["cogs", "cogs2"] = "cogs"


class CogsSemiFinishedPricePayload(BaseModel):
    sf_code: str
    part_name: str = ""
    price_per_kg_rial: float | None = None
    usd_price_per_kg: float | None = None
    usd_rate_rial: float | None = None
    system_price_per_kg: float | None = None
    old_price_per_kg: float | None = None
    note: str = ""
    save_usd_rate: bool = True
    profile: Literal["cogs", "cogs2"] = "cogs"


@router.get("/cogs/overrides", summary="فهرست قیمت‌های دستی فعال بهای تمام شده کالا")
def list_cogs_overrides(profile: Literal["cogs", "cogs2"] = Query(default="cogs")):
    from app.services import cogs_override_service

    return cogs_override_service.list_active_overrides(profile=profile)


@router.post("/cogs/overrides", summary="ثبت یا ویرایش دستی قیمت ماده اولیه یا SKU با ذخیره تاریخچه")
def upsert_cogs_override(payload: CogsOverridePayload, request: Request):
    from app.auth.guard import current_user
    from app.services import cogs_override_service, pnl_stale_cogs_service

    user = current_user(request)
    try:
        row = cogs_override_service.set_override(
            scope=payload.scope,
            part_code=payload.part_code,
            price_rial=payload.price_rial,
            part_name=payload.part_name,
            system_price=payload.system_price,
            old_price=payload.old_price,
            note=payload.note,
            user=user,
            source_sku=payload.source_sku,
            profile=payload.profile,
        )
        pnl_stale_cogs_service.invalidate_cache(profile=payload.profile)
        return {"status": "ok", "override": row}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ثبت قیمت دستی ناموفق بود: {exc}") from exc


@router.post("/cogs/overrides/batch", summary="ثبت گروهی قیمت دستی برای چند قلم پکیجینگ/ماده اولیه")
def upsert_cogs_overrides_batch(payload: CogsBatchOverridePayload, request: Request):
    from app.auth.guard import current_user
    from app.services import cogs_override_service, pnl_stale_cogs_service

    user = current_user(request)
    try:
        res = cogs_override_service.set_overrides_batch(
            items=[it.model_dump() for it in payload.items],
            price_rial=payload.price_rial,
            note=payload.note,
            user=user,
            source_sku=payload.source_sku,
            profile=payload.profile,
        )
        pnl_stale_cogs_service.invalidate_cache(profile=payload.profile)
        return {"status": "ok", **res}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ثبت گروهی قیمت دستی ناموفق بود: {exc}") from exc


def _normalize_excel_header(val: object) -> str:
    s = str(val or "").strip().lower()
    s = s.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    for ch in ("(", ")", "[", "]", "-", "_", ":", "/", "\\", "."):
        s = s.replace(ch, " ")
    return " ".join(s.split())


def _parse_excel_number(val: object) -> float | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val) if val == val else None
    s = str(val).strip()
    if not s:
        return None
    fa_map = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    s = s.translate(fa_map)
    for ch in (",", "٬", "$", "USD", "usd", "دلار", " ", "\u200c", "_"):
        s = s.replace(ch, "")
    s = s.replace("٫", ".")
    if not s:
        return None
    try:
        num = float(s)
        return num if num == num else None
    except ValueError:
        return None


def _collect_raw_materials_from_stale(data: dict) -> dict[str, dict]:
    catalog: dict[str, dict] = {}
    for sku in data.get("skus") or []:
        sku_code = str(sku.get("code") or "").strip()
        sku_name = str(sku.get("name") or "").strip()
        for c in sku.get("components") or []:
            if c.get("category") != "semi_finished":
                continue
            code = str(c.get("code") or "").strip()
            if not code:
                continue
            unit = str(c.get("unit") or "").strip()
            entry = catalog.get(code)
            if entry is None:
                ov_meta = c.get("override_meta") or {}
                is_gram = "گرم" in unit and "کیلو" not in unit
                divisor = 1000.0 if is_gram else 1.0
                usd_per_unit = ov_meta.get("usd_price")
                usd_per_kg = round(float(usd_per_unit) * divisor, 4) if usd_per_unit is not None else None
                entry = {
                    "code": code,
                    "name": str(c.get("name") or "").strip(),
                    "unit": unit,
                    "divisor": divisor,
                    "unit_price": float(c.get("unit_price") or 0),
                    "system_unit_price": float(c.get("system_unit_price") or 0),
                    "usd_per_kg": usd_per_kg,
                    "price_source": c.get("price_source") or "missing",
                    "skus": [],
                    "_sku_seen": set(),
                }
                catalog[code] = entry
            elif not entry["name"] and c.get("name"):
                entry["name"] = str(c.get("name") or "").strip()
            if sku_code and sku_code not in entry["_sku_seen"]:
                entry["_sku_seen"].add(sku_code)
                entry["skus"].append({"code": sku_code, "name": sku_name})
    return catalog


@router.get("/cogs/raw-materials/excel-template", summary="دانلود قالب اکسل مواد اولیه (دلاری به ازای کیلوگرم)")
def download_raw_materials_excel_template(
    period: str | None = Query(default=None),
    profile: Literal["cogs", "cogs2"] = Query(default="cogs2"),
):
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from app.services import pnl_stale_cogs_service

    data = pnl_stale_cogs_service.get_stale_cogs(period=period, profile=profile)
    catalog = _collect_raw_materials_from_stale(data)
    items = sorted(catalog.values(), key=lambda x: (-len(x["skus"]), x["code"]))

    wb = Workbook()
    ws = wb.active
    ws.title = "مواد اولیه دلاری"
    ws.views.sheetView[0].rightToLeft = True

    headers = [
        "کد راهکاران",
        "نام ماده اولیه",
        "قیمت هر کیلوگرم (دلار)",
        "توضیح (اختیاری)",
    ]
    ws.append(headers)

    header_fill = PatternFill(start_color="0F3449", end_color="0F3449", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for it in items:
        ws.append([
            it["code"],
            it["name"],
            it["usd_per_kg"] if it["usd_per_kg"] is not None else "",
            "",
        ])

    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["B"].width = 42
    ws.column_dimensions["C"].width = 24
    ws.column_dimensions["D"].width = 30
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="raw-materials-usd-template.xlsx"'},
    )


@router.post("/cogs/raw-materials/excel-preview", summary="پیش‌نمایش و تطبیق اکسل قیمت دلاری مواد اولیه")
async def preview_raw_materials_excel(
    file: UploadFile = File(...),
    period: str | None = Query(default=None),
    profile: Literal["cogs", "cogs2"] = Query(default="cogs2"),
):
    import io
    from openpyxl import load_workbook
    from app.services import pnl_stale_cogs_service

    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=422, detail="فایل اکسل خالی است.")

    try:
        wb = load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"خواندن فایل اکسل ناموفق بود: {exc}") from exc

    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    if not rows:
        raise HTTPException(status_code=422, detail="شیت اکسل بدون داده است.")

    code_aliases = {"کد راهکاران", "کد ماده", "کد ماده اولیه", "کد کالا", "کد", "code", "part code", "partcode"}
    price_aliases = {
        "قیمت هر کیلوگرم دلار",
        "قیمت کیلویی دلار",
        "قیمت دلاری",
        "قیمت دلار",
        "دلار",
        "usd per kg",
        "usd",
        "price usd",
        "price per kg usd",
    }
    name_aliases = {"نام ماده اولیه", "نام ماده", "نام کالا", "نام", "name", "part name"}
    note_aliases = {"توضیح اختیاری", "توضیح", "توضیحات", "منبع", "note", "comment"}

    header_row_idx: int | None = None
    col_code = col_price = col_name = col_note = None
    for idx, r in enumerate(rows[:5]):
        norm_cells = [_normalize_excel_header(c) for c in r]
        c_code = next((i for i, h in enumerate(norm_cells) if h in code_aliases), None)
        c_price = next(
            (i for i, h in enumerate(norm_cells) if h in price_aliases or ("دلار" in h and "کد" not in h) or h == "usd/kg"),
            None,
        )
        if c_code is not None and c_price is not None:
            header_row_idx = idx
            col_code = c_code
            col_price = c_price
            col_name = next((i for i, h in enumerate(norm_cells) if h in name_aliases), None)
            col_note = next((i for i, h in enumerate(norm_cells) if h in note_aliases), None)
            break

    if header_row_idx is None or col_code is None or col_price is None:
        raise HTTPException(
            status_code=422,
            detail="ستون‌های «کد راهکاران» و «قیمت هر کیلوگرم (دلار)» در ۵ ردیف اول فایل پیدا نشدند.",
        )

    data = pnl_stale_cogs_service.get_stale_cogs(period=period, profile=profile)
    catalog = _collect_raw_materials_from_stale(data)

    matched: list[dict] = []
    unmatched: list[dict] = []
    invalid: list[dict] = []
    skipped_empty = 0
    seen_codes: set[str] = set()

    for r_idx, r in enumerate(rows[header_row_idx + 1 :], start=header_row_idx + 2):
        raw_code = r[col_code] if col_code < len(r) else None
        raw_price = r[col_price] if col_price < len(r) else None
        raw_name = r[col_name] if (col_name is not None and col_name < len(r)) else None
        raw_note = r[col_note] if (col_note is not None and col_note < len(r)) else None

        code = str(raw_code).strip() if raw_code is not None else ""
        if code.endswith(".0") and code[:-2].isdigit():
            code = code[:-2]
        fa_map = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
        code = code.translate(fa_map)
        name_in = str(raw_name).strip() if raw_name is not None else ""
        note_in = str(raw_note).strip() if raw_note is not None else ""

        price_str = str(raw_price).strip() if raw_price is not None else ""
        if not code and not price_str:
            continue
        if not price_str:
            skipped_empty += 1
            continue
        if not code:
            invalid.append({"row": r_idx, "code": "", "name": name_in, "raw_price": price_str, "reason": "کد راهکاران خالی است"})
            continue

        usd_val = _parse_excel_number(raw_price)
        if usd_val is None or usd_val <= 0:
            invalid.append({"row": r_idx, "code": code, "name": name_in, "raw_price": price_str, "reason": "قیمت دلاری نامعتبر یا ≤ صفر"})
            continue

        cat = catalog.get(code)
        if cat is None:
            unmatched.append({"row": r_idx, "code": code, "name": name_in, "usd_per_kg": usd_val, "reason": "در مواد اولیه فعال یافت نشد"})
            continue

        if code in seen_codes:
            continue
        seen_codes.add(code)

        matched.append({
            "row": r_idx,
            "part_code": code,
            "part_name": cat["name"] or name_in,
            "unit": cat["unit"],
            "divisor": cat["divisor"],
            "usd_per_kg": round(usd_val, 4),
            "current_price_rial": cat["unit_price"],
            "system_price_rial": cat["system_unit_price"],
            "affected_sku_count": len(cat["skus"]),
            "sample_skus": [s["name"] or s["code"] for s in cat["skus"][:3]],
            "note": note_in,
        })

    return {
        "status": "ok",
        "matched": matched,
        "unmatched": unmatched,
        "invalid": invalid,
        "skipped_empty": skipped_empty,
        "total_rows": len(rows) - (header_row_idx + 1),
    }


@router.post("/cogs/raw-materials/excel-import", summary="ثبت نهایی قیمت دلاری مواد اولیه از اکسل با تبدیل واحد به گرم/کیلوگرم")
def import_raw_materials_excel(payload: CogsRawMaterialImportPayload, request: Request):
    from app.auth.guard import current_user
    from app.services import cogs_override_service, pnl_stale_cogs_service

    user = current_user(request)
    try:
        res = cogs_override_service.import_raw_materials_usd_kg(
            items=[it.model_dump() for it in payload.items],
            usd_rate_rial=payload.usd_rate_rial,
            note=payload.note,
            save_usd_rate=payload.save_usd_rate,
            user=user,
            profile=payload.profile,
        )
        pnl_stale_cogs_service.invalidate_cache(profile=payload.profile)
        return {"status": "ok", **res}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ثبت گروهی اکسل مواد اولیه ناموفق بود: {exc}") from exc


@router.delete("/cogs/overrides/{scope}/{part_code}", summary="حذف قیمت دستی و بازگشت به قیمت راهکاران")
def delete_cogs_override(
    scope: Literal["material", "sku", "semi_finished"],
    part_code: str,
    request: Request,
    system_price: float | None = Query(default=None),
    note: str = Query(default=""),
    profile: Literal["cogs", "cogs2"] = Query(default="cogs"),
):
    from app.auth.guard import current_user
    from app.services import cogs_override_service, pnl_stale_cogs_service

    user = current_user(request)
    try:
        res = cogs_override_service.reset_override(
            scope=scope,
            part_code=part_code,
            system_price=system_price,
            note=note,
            user=user,
            profile=profile,
        )
        pnl_stale_cogs_service.invalidate_cache(profile=profile)
        return {"status": "ok", **res}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"بازگردانی قیمت ناموفق بود: {exc}") from exc


@router.post(
    "/cogs/overrides/allocate-semi-finished",
    summary="تسهیم متناسب جمع کل قیمت مواد نیمه‌ساخته روی اجزای نیمه‌ساخته یک SKU",
)
def allocate_semi_finished_cogs(payload: CogsAllocateSemiFinishedPayload, request: Request):
    from app.auth.guard import current_user
    from app.services import cogs_override_service, pnl_stale_cogs_service

    user = current_user(request)
    try:
        comp_kwargs: dict[str, Any] = {"sku_code": payload.sku_code, "period": payload.period}
        if payload.profile != "cogs":
            comp_kwargs["profile"] = payload.profile
        components = pnl_stale_cogs_service.get_sku_components_for_allocation(**comp_kwargs)
        res = cogs_override_service.allocate_semi_finished_total(
            sku_code=payload.sku_code,
            target_total_rial=payload.target_total_rial,
            components=components,
            note=payload.note,
            user=user,
            profile=payload.profile,
        )
        pnl_stale_cogs_service.invalidate_cache(profile=payload.profile)
        return {"status": "ok", **res}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"تسهیم قیمت نیمه‌ساخته ناموفق بود: {exc}") from exc


@router.get("/cogs/price-history", summary="تاریخچه کامل تغییرات دستی و تسهیم قیمت بهای تمام شده")
def list_cogs_price_history(
    part_code: str | None = Query(default=None),
    scope: str | None = Query(default=None),
    source_sku: str | None = Query(default=None),
    action: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    profile: Literal["cogs", "cogs2"] = Query(default="cogs"),
):
    from app.services import cogs_override_service

    items = cogs_override_service.list_price_history(
        part_code=part_code,
        scope=scope,
        source_sku=source_sku,
        action=action,
        limit=limit,
        profile=profile,
    )
    return {"items": items}


@router.get("/cogs/usd-rate", summary="دریافت نرخ دلار مرجع و نرخ لحظه‌ای روزانه برای قیمت‌گذاری نیمه‌ساخته")
def get_cogs_usd_rate(
    refresh: bool = Query(default=False, description="دریافت تازه نرخ لحظه‌ای دلار از TGJU"),
    profile: Literal["cogs", "cogs2"] = Query(default="cogs"),
):
    from app.services import cogs_override_service

    return cogs_override_service.get_usd_rate(include_live=True, force_live=refresh, profile=profile)


@router.post("/cogs/usd-rate", summary="ثبت نرخ دلار مرجع و بازمحاسبه اختیاری کدهای نیمه‌ساخته دلاری")
def set_cogs_usd_rate(payload: CogsUsdRatePayload, request: Request):
    from app.auth.guard import current_user
    from app.services import cogs_override_service, pnl_stale_cogs_service

    user = current_user(request)
    try:
        res = cogs_override_service.set_usd_rate(
            usd_rate_rial=payload.usd_rate_rial,
            apply_to_usd_overrides=payload.apply_to_usd_overrides,
            note=payload.note,
            user=user,
            profile=payload.profile,
        )
        pnl_stale_cogs_service.invalidate_cache(profile=payload.profile)
        return {"status": "ok", **res}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ثبت نرخ دلار ناموفق بود: {exc}") from exc


@router.post("/cogs/semi-finished/price", summary="ثبت قیمت کیلویی کد نیمه‌ساخته (دلاری یا ریالی) و تخصیص به SKUهای مشمول")
def set_cogs_semi_finished_price(payload: CogsSemiFinishedPricePayload, request: Request):
    from app.auth.guard import current_user
    from app.services import cogs_override_service, pnl_stale_cogs_service

    user = current_user(request)
    try:
        row = cogs_override_service.set_semi_finished_override(
            sf_code=payload.sf_code,
            price_per_kg_rial=payload.price_per_kg_rial,
            usd_price_per_kg=payload.usd_price_per_kg,
            usd_rate_rial=payload.usd_rate_rial,
            part_name=payload.part_name,
            system_price_per_kg=payload.system_price_per_kg,
            old_price_per_kg=payload.old_price_per_kg,
            note=payload.note,
            save_usd_rate=payload.save_usd_rate,
            user=user,
            profile=payload.profile,
        )
        pnl_stale_cogs_service.invalidate_cache(profile=payload.profile)
        return {"status": "ok", "override": row}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ثبت قیمت نیمه‌ساخته ناموفق بود: {exc}") from exc


@router.get("/pnl/{key}/drilldown", summary="ریز کالاها و مشتریان سود و زیان برای پنجره جزئیات")
def pnl_channel_drilldown(key: str, period: str | None = Query(default=None, description="مثلاً 1405-Q2 یا 1405")):
    from app.services import pnl_live_service

    try:
        return pnl_live_service.load_drilldown(key, period)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"کانال یا دوره نامعتبر است: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"دریافت جزئیات سود و زیان با خطا مواجه شد: {exc}") from exc


@router.get("/pnl/{key}", summary="سود و زیان کل سازمان یا یک کانال (all / hybrid / b2b / export)؛ source=live از SQL یا excel از فایل")
def pnl_channel(key: str, source: str = Query(default="live", pattern="^(live|excel)$"),
                period: str | None = Query(default=None, description="مثلاً 1405-Q2 یا 1405"),
                rebuild: bool = Query(default=False, description="دوباره خواندن از منبع"),
                lite: bool = Query(default=False, description="پاسخ سبک بدون ریز کالا و مشتری")):
    from app.services import pnl_live_service, pnl_service

    try:
        if source == "live":
            return pnl_live_service.load(key, period, refresh=rebuild, lite=lite)
        return pnl_service.load(key, rebuild=rebuild)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"کانال یا دوره نامعتبر است: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت گزارش سود و زیان با خطا مواجه شد: {exc}") from exc


@router.get("/process-health", summary="فرصت‌های بهبود روندها برای نمای مدیر (فقط ۹۰ روز اخیر و فقط موارد قطعی از SQL)")
def process_health(refresh: bool = Query(default=False, description="دوباره ساختن گزارش")):
    from app.services import process_health_service

    try:
        return process_health_service.load(refresh=refresh)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"بررسی روندها با خطا مواجه شد: {exc}") from exc


@router.get("/process-health/detail/{key}", summary="ردیف‌های پشت یک کارت فرصت بهبود روندها")
def process_health_detail(key: str):
    from app.services import process_health_service

    try:
        return process_health_service.detail(key)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"کارت نامعتبر است یا در گزارش فعلی نیست: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ریز کارت با خطا مواجه شد: {exc}") from exc


@router.get("/manager-combined", summary="سهم راهکاران در شاخص‌های نمای مدیر (فروش ماه و مطالبات) برای جمع با کارآمد")
def manager_combined(request: Request, year: int, month: int = Query(ge=1, le=12)):
    from app.auth.guard import INTERNAL_HEADER
    from app.services import manager_combined_service, manager_view_warmer

    # فقط نمای مدیر این آدرس را می‌خواند: یعنی کسی صفحه را باز کرده و داده‌اش باید گرم بماند
    if not request.headers.get(INTERNAL_HEADER):
        manager_view_warmer.touch()

    return manager_combined_service.overview(year, month)


@router.get("/management-sales", summary="مقایسه ماهانه فروش هیبرید، B2B و صادرات")
def management_sales(
    year: int | None = None,
    month: int | None = Query(default=None, ge=1, le=12),
    date_from: str | None = None,
    date_to: str | None = None,
):
    from app.services.manager_combined_service import _sales_api

    if date_from or date_to:
        if not (date_from and date_to):
            raise HTTPException(422, "هر دو تاریخ شروع و پایان الزامی است.")
        params: dict[str, Any] = {"date_from": date_from, "date_to": date_to}
    elif year is not None and month is not None:
        params = {"year": year, "month": month}
    else:
        raise HTTPException(422, "سال و ماه یا بازه تاریخ الزامی است.")

    report = _sales_api("/api/management-sales", params)
    if report is None:
        raise HTTPException(503, "داده‌های داشبورد فروش در دسترس نیست.")
    return report


@router.get("/receivables-summary", summary="مطالبات باز (همان عدد نمای مدیر) برای خلاصه مدیریتی مالی: راهکاران (پرونده مشتری) + مانده دفتر کل شعب کارآمد")
def receivables_summary(request: Request, include_karamad_return_report: bool = False,
                        system: Literal["all", "rahkaran", "karamad"] = "all"):
    if include_karamad_return_report:
        from app.auth.guard import current_user
        from app.auth.modules import user_modules

        if "management" not in user_modules(current_user(request)):
            raise HTTPException(403, detail="دسترسی به خلاصه مدیریتی مالی لازم است.")
    from app.services import manager_combined_service
    from app.services.karamad_sales_network_service import KaramadSalesNetworkService

    out: dict = {"errors": []}
    if system != "karamad":
        try:
            out["rahkaran"] = manager_combined_service.receivables_report(include_details=True)
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"مطالبات راهکاران (پرونده مشتری): {exc}")
    if system != "rahkaran":
        try:
            net = KaramadSalesNetworkService().overview()
            s = net.get("summary") or {}
            branches = []
            for b in net.get("branches") or []:
                debt = b["debt"]
                gross_total = debt["open_account_receivable_rial"]
                credit = float(debt.get("customer_credit_rial") or 0)
                total = round(gross_total - credit, 2)
                returned = b["returned_debt_rial"]
                branches.append({
                    "branch_id": b["branch_id"],
                    "branch_name": b["branch_name"],
                    "debt_rial": total,
                    "gross_debt_rial": gross_total,
                    "credit_rial": credit,
                    "balance_rial": round(total - returned, 2),
                    "returned_rial": returned,
                    "debtor_count": debt["debtor_customer_count"],
                    "open_cheque_rial": b["open_cheque_amount_rial"],
                })
            out["karamad"] = {
                "open_account_receivable_rial": round(sum(b["debt_rial"] for b in branches), 2),
                "gross_open_account_receivable_rial": float(s.get("open_account_receivable_rial") or 0),
                "customer_credit_rial": round(sum(b["credit_rial"] for b in branches), 2),
                "balance_rial": round(sum(b["balance_rial"] for b in branches), 2),
                "returned_rial": round(sum(b["returned_rial"] for b in branches), 2),
                "active_customer_count": s.get("active_customer_count"),
                "branches": branches,
            }
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"مطالبات شعب کارآمد: {exc}")
    if not include_karamad_return_report or system == "rahkaran" or not out.get("karamad"):
        return out
    try:
        from app.services.karamad_sales_network_service import ledger_positions

        report = _karamad_return_balance()
        out["karamad_return_report"] = _attach_return_report_ledger_split(report, ledger_positions())
    except Exception:
        out["karamad_return_report"] = None
    return out


def _attach_return_report_ledger_split(report: dict, positions: dict[int, dict]) -> dict:
    """Split each customer's open returned cheques into the portion actually inside their
    positive ledger balance (``in_ledger_rial``) and the excess outside ledger
    (``outside_ledger_rial``, e.g. cheques settled in ledger but still open in tblChequeD).
    Keeps ``balance + returned_in_ledger == total_ledger_receivable`` both before and after
    treasury posts/closes return vouchers."""
    total_in = 0.0
    total_out = 0.0
    for row in report.get("rows") or []:
        dl = row.get("dl_ref")
        ret = float(row.get("remaining_rial") or 0)
        bal = float((positions.get(int(dl)) or {}).get("balance_rial") or 0) if dl is not None else 0.0
        in_ledger = round(min(max(bal, 0.0), max(ret, 0.0)), 2)
        outside = round(max(ret - in_ledger, 0.0), 2)
        row["ledger_balance_rial"] = round(bal, 2)
        row["in_ledger_rial"] = in_ledger
        row["outside_ledger_rial"] = outside
        total_in += in_ledger
        total_out += outside
    report["in_ledger_rial"] = round(total_in, 2)
    report["outside_ledger_rial"] = round(total_out, 2)
    return report


@router.get("/receivables-summary/monthly", summary="توزیع مانده فعلی حساب مشتریان به تفکیک ماه")
def receivables_monthly(system: Literal["rahkaran", "karamad"]):
    from app.services.karamad_sales_network_service import KaramadSalesNetworkService
    from app.services.receivables_months import rahkaran_monthly_account_balances

    try:
        rows = (rahkaran_monthly_account_balances() if system == "rahkaran"
                else KaramadSalesNetworkService().monthly_account_balances())
        return {"rows": rows}
    except Exception as exc:
        raise HTTPException(503, detail="تفکیک ماهانه مانده حساب در دسترس نیست.") from exc


@router.get("/receivables-summary/monthly.xlsx", summary="خروجی اکسل کل به جز مطالبات و مانده ماهانه (FIFO)")
def receivables_monthly_excel(
    channel: Literal["all", "karamad", "chain", "karamadOnline", "rahkaran", "rahkaranOnline"] = "all",
):
    from datetime import date
    from urllib.parse import quote
    from app.services.receivables_monthly_excel import CHANNEL_LABELS, build_receivables_monthly_workbook
    from app.utils.jalali import format_jalali_date

    try:
        content = build_receivables_monthly_workbook(channel=channel).getvalue()
    except Exception as exc:
        raise HTTPException(503, detail="ساخت خروجی اکسل مطالبات در دسترس نیست.") from exc

    today_str = (format_jalali_date(date.today()) or "").replace("/", "-")
    prefix = "کل-به-جز" if channel == "all" else CHANNEL_LABELS[channel].replace(" ", "-")
    name = f"مطالبات-ماهانه-{prefix}-{today_str}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=receivables-monthly-{channel}.xlsx; filename*=UTF-8''{quote(name)}"},
    )


@router.get("/karamad-return-balance", summary="مانده چک‌های برگشتی کارآمد به تفکیک شعبه و مشتری")
def karamad_return_balance():
    try:
        return _karamad_return_balance()
    except Exception as exc:
        raise HTTPException(503, detail="گزارش مانده چک برگشتی کارآمد در دسترس نیست.") from exc


def _karamad_return_balance():
    from datetime import datetime, timezone
    from decimal import Decimal
    from sqlalchemy import bindparam, text
    from app.database.karamad_sqlserver import get_karamad_sqlserver_engine
    from app.services.karamad_sales_network_service import (
        RETURN_BALANCE_FISCAL_YEAR,
        return_balance_window,
    )
    from app.utils.jalali import format_jalali_date

    # Finance-approved carryovers from the Karamad export. Read their live unpaid
    # balance and status, so later settlements still reduce the report normally.
    start, end, carryover_ids = return_balance_window()
    query = text("""
        SELECT d.BranchRef AS branch_id, b.Name AS branch_name,
               d.DLRef AS dl_ref, dl.Code AS customer_code, dl.Name AS customer_name,
               d.inx AS cheque_id, d.Code AS cheque_number, d.DueDate AS due_date,
               d.Price AS original_rial, r.UnPaid AS remaining_rial
        FROM dbo.tblChequeD d
        JOIN dbo.vwReturnChequeRemain r ON r.inx = d.inx
        LEFT JOIN dbo.tblBranch b ON b.ID = d.BranchRef
        LEFT JOIN dbo.tblDL dl ON dl.ID = d.DLRef
        WHERE d.StatusRef = 7
          AND ((d.DueDate >= :start AND d.DueDate < :end) OR d.inx IN :carryover_ids)
        ORDER BY d.DueDate, d.inx
    """).bindparams(bindparam("carryover_ids", expanding=True))
    with get_karamad_sqlserver_engine().connect() as connection:
        cheques = [dict(row) for row in connection.execute(query, {"start": start, "end": end, "carryover_ids": list(carryover_ids)}).mappings().all()]
    grouped = {}
    for cheque in cheques:
        cheque["due_date_jalali"] = format_jalali_date(cheque["due_date"])
        key = (cheque["branch_id"], cheque["dl_ref"])
        row = grouped.setdefault(key, {
            **{k: cheque[k] for k in ("branch_id", "branch_name", "dl_ref", "customer_code", "customer_name")},
            "remaining_rial": Decimal(0), "cheques": [],
        })
        row["remaining_rial"] += cheque["remaining_rial"] or Decimal(0)
        row["cheques"].append(cheque)
    rows = [row for row in grouped.values() if row["remaining_rial"] != 0]
    return {
        "remaining_rial": sum((row["remaining_rial"] for row in rows), Decimal(0)),
        "rows": rows,
        "cheque_count": sum(1 for cheque in cheques if cheque["remaining_rial"]),
        "fiscal_year": RETURN_BALANCE_FISCAL_YEAR,
        "carryover_cheque_ids": list(carryover_ids),
        "due_from_jalali": f"{RETURN_BALANCE_FISCAL_YEAR}/01/01",
        "due_before_jalali": f"{RETURN_BALANCE_FISCAL_YEAR + 1}/01/01",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }



@router.get("/manager-combined/detail/{card}", summary="ردیف‌های پشت عدد یک کارت نمای مدیر (سهم راهکاران): raw، coll یا open")
def manager_combined_detail(card: Literal["raw", "coll", "open"], year: int, month: int = Query(ge=1, le=12)):
    from app.services import manager_combined_service

    try:
        return manager_combined_service.card_detail(card, year, month)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ریز کارت دریافت نشد: {exc}") from exc


# ---------------------------------------------------------------- گزارش‌ساز اکسل (ویزیتور / سرپرست / هیبرید)
@router.get("/excel-reports/options", summary="گزارش‌ساز اکسل: نام‌ها، شهرها و شعبه‌ها برای فیلتر")
def excel_report_options(date_from: str | None = None, date_to: str | None = None):
    from app.services import excel_reports_service

    return excel_reports_service.options(date_from, date_to)


@router.get("/excel-reports/{kind}.xlsx", summary="گزارش‌ساز اکسل: کارپوشه چندبرگه ویزیتورها، سرپرست‌ها یا هیبریدها")
def excel_report(kind: str, date_from: str | None = None, date_to: str | None = None,
                 city: str | None = None, supervisor: str | None = None, visitor: str | None = None, branch: str | None = None,
                 group: str | None = None):
    from urllib.parse import quote
    from app.services import excel_reports_service

    try:
        content, fname = excel_reports_service.build(kind, date_from, date_to, city or None, supervisor or None,
                                                     visitor or None, branch or None, group or None)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="نوع گزارش نامعتبر است.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ساخت اکسل با خطا مواجه شد: {exc}") from exc
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=report-{kind}.xlsx; filename*=UTF-8''" + quote(fname)})
