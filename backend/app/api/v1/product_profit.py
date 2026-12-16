from __future__ import annotations

from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.services import product_profit_service

router = APIRouter(prefix="/finance/product-profit", tags=["finance-product-profit"])


class ProductProfitSettingsPayload(BaseModel):
    opex_pct: dict[str, float] = Field(default_factory=dict)
    channel_margin_pct: dict[str, float] = Field(default_factory=dict)
    channel_discounts: dict[str, float | None] = Field(default_factory=dict)
    sku_discounts: dict[str, float | None] = Field(default_factory=dict)


class ProductProfitExportPayload(BaseModel):
    cogs_profile: Literal["cogs", "cogs2"] = "cogs"
    opex_pct: dict[str, float] | None = None
    channel_margin_pct: dict[str, float] | None = None
    channel_discounts: dict[str, float | None] | None = None
    sku_discounts: dict[str, float | None] | None = None
    brand: str | None = None
    category: str | None = None
    search: str | None = None
    visible_channels: list[str] | None = None


def _updated_by_from_request(request: Request) -> str | None:
    user = getattr(request.state, "user", None)
    if not isinstance(user, dict):
        return None
    full_name = str(user.get("full_name") or "").strip()
    username = str(user.get("username") or "").strip()
    return full_name or username or None


@router.get("/overview", summary="محاسبه سود کالا به ریز SKU و گروه کالا")
def overview(
    cogs_profile: Literal["cogs", "cogs2"] = Query(default="cogs", description="نسخه بهای تمام شده (cogs یا cogs2)"),
    refresh: bool = Query(default=False),
):
    try:
        return product_profit_service.get_overview(cogs_profile=cogs_profile, refresh=refresh)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"دریافت گزارش سود کالا ناموفق بود: {exc}") from exc


@router.get("/settings", summary="دریافت تنظیمات ذخیره‌شده Opex و تخفیف‌های سود کالا")
def get_settings():
    try:
        return {"status": "success", "settings": product_profit_service.get_settings()}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"دریافت تنظیمات سود کالا ناموفق بود: {exc}") from exc


@router.post("/settings", summary="ذخیره تنظیمات درصد Opex و تخفیف‌های دستی مدیریت")
def save_settings(payload: ProductProfitSettingsPayload, request: Request):
    try:
        saved = product_profit_service.save_settings(
            opex_pct=payload.opex_pct,
            channel_margin_pct=payload.channel_margin_pct,
            channel_discounts=payload.channel_discounts,
            sku_discounts=payload.sku_discounts,
            updated_by=_updated_by_from_request(request),
        )
        return {"status": "success", "settings": saved}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"ذخیره تنظیمات سود کالا ناموفق بود: {exc}") from exc


@router.post("/export.xlsx", summary="خروجی اکسل سود کالا به ریز SKU و گروه کالا")
def export_excel(payload: ProductProfitExportPayload):
    try:
        content, fname = product_profit_service.export_excel(
            cogs_profile=payload.cogs_profile,
            opex_pct=payload.opex_pct,
            channel_margin_pct=payload.channel_margin_pct,
            channel_discounts=payload.channel_discounts,
            sku_discounts=payload.sku_discounts,
            brand=payload.brand,
            category=payload.category,
            search=payload.search,
            visible_channels=payload.visible_channels,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"ساخت اکسل سود کالا ناموفق بود: {exc}") from exc
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=product-profit.xlsx; filename*=UTF-8''" + quote(fname)},
    )
