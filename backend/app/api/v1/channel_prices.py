from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Response

from app.services import channel_prices_service

router = APIRouter(prefix="/finance/channel-prices", tags=["finance-channel-prices"])


@router.get("/overview", summary="نمای کلی قیمت کانال‌ها و لیست قیمت‌های راهکاران و کارآمد")
def overview(
    refresh: bool = Query(default=False),
    include_expired: bool = Query(default=False),
):
    try:
        return channel_prices_service.overview(refresh=refresh, include_expired=include_expired)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"دریافت لیست قیمت کانال‌ها ناموفق بود: {exc}") from exc


@router.get("/section", summary="جزئیات کالاهای یک لیست قیمت راهکاران یا یک بخش قیمت کارآمد")
def section_items(
    source: str = Query(..., description="rahkaran | karamad"),
    section_id: int = Query(...),
    branch_id: int | None = Query(default=None),
):
    try:
        return channel_prices_service.section_items(source=source, section_id=section_id, branch_id=branch_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"دریافت اقلام بخش قیمت ناموفق بود: {exc}") from exc


@router.get("/product/{code}", summary="همه قیمت‌های ثبت‌شده برای یک کالا در کل کانال‌ها")
def product_detail(code: str):
    try:
        return channel_prices_service.product_detail(code)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"دریافت جزئیات قیمت کالا ناموفق بود: {exc}") from exc


@router.get("/compare", summary="مقایسه ستونی ۲ تا ۶ بخش قیمت")
def compare_sections(sections: str = Query(..., description="فهرست با کاما، مثلاً rahkaran:812,karamad:41")):
    try:
        tokens = [s.strip() for s in sections.split(",") if s.strip()]
        return channel_prices_service.compare_sections(tokens)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"مقایسه بخش‌های قیمت ناموفق بود: {exc}") from exc


@router.get("/export.xlsx", summary="خروجی اکسل قیمت کانال‌ها و لیست قیمت‌ها")
def export_excel(
    channel: str | None = Query(default=None),
    brand: str | None = Query(default=None),
    search: str | None = Query(default=None),
    dedupe: bool = Query(default=True),
):
    try:
        content, fname = channel_prices_service.export_excel(
            channel=channel,
            brand=brand,
            search=search,
            dedupe=dedupe,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"ساخت اکسل قیمت کانال‌ها ناموفق بود: {exc}") from exc
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=channel-prices.xlsx; filename*=UTF-8''" + quote(fname)},
    )
