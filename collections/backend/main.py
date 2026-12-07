"""FastAPI entrypoint for the standalone Receivables Collections backend (port 8020)."""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import config
from db import init_db
from finance_client import FinanceApiError, FinanceClient
from service import CollectionsService, ConflictError, NotFoundError

finance_client = FinanceClient()
service = CollectionsService(config.COLLECTIONS_DB_PATH)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db(config.COLLECTIONS_DB_PATH)
    yield


app = FastAPI(
    title="سامانه مستقل وصول مطالبات",
    version="1.0.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------- auth helpers
def _extract_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return request.cookies.get(config.COOKIE_NAME)


def require_auth(request: Request) -> tuple[dict[str, Any], str]:
    token = _extract_token(request)
    try:
        profile = finance_client.me(token)
        user = profile.get("user") or {}
        return {"profile": profile, "user": user, "token": token}, token or ""
    except FinanceApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


def require_user(request: Request) -> dict[str, Any]:
    ctx, _ = require_auth(request)
    return ctx


# ---------------------------------------------------------------- schemas
class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=128)


class CaseOpenBody(BaseModel):
    source_system: str
    external_ref: str
    customer_code: str | None = None
    customer_name: str
    branch_id: int | None = None
    branch_name: str | None = None
    visitor_name: str | None = None
    debt_rial: float | None = None
    returned_rial: float | None = None
    debt_at: str | None = None


class CaseUpdateBody(BaseModel):
    version: int | None = None
    workflow_status: str | None = None
    priority: str | None = None
    assignee_username: str | None = None
    assignee_name: str | None = None
    next_action_at: str | None = None
    next_action_note: str | None = None
    reason: str | None = None


class ActionOutcomeItem(BaseModel):
    outcome_code: str
    custom_title: str | None = None
    custom_description: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class PromiseInput(BaseModel):
    promise_type: str = "cash_transfer"
    amount_rial: float = Field(ge=0)
    due_date: str
    note: str | None = None


class TaskInput(BaseModel):
    title: str
    due_date: str
    assignee_username: str | None = None
    assignee_name: str | None = None


class FollowupCreateBody(BaseModel):
    idempotency_key: str | None = None
    channel: str = "call"
    occurred_at: str | None = None
    note: str | None = None
    workflow_status_after: str | None = None
    observed_debt_rial: float | None = None
    observed_returned_rial: float | None = None
    observed_data_at: str | None = None
    outcomes: list[ActionOutcomeItem]
    promise: PromiseInput | None = None
    next_task: TaskInput | None = None


class PromiseUpdateBody(BaseModel):
    status: str | None = None
    fulfilled_amount_rial: float | None = Field(default=None, ge=0)
    note: str | None = None


class TaskUpdateBody(BaseModel):
    status: str


class OutcomeFieldSchema(BaseModel):
    key: str
    label: str
    type: str = "text"
    required: bool = False
    options: list[str] | None = None


class OutcomeCreateBody(BaseModel):
    code: str | None = None
    label: str
    category: str = "custom"
    default_workflow_status: str = "in_progress"
    fields: list[OutcomeFieldSchema] = Field(default_factory=list)


class OutcomeUpdateBody(BaseModel):
    label: str | None = None
    category: str | None = None
    default_workflow_status: str | None = None
    fields: list[OutcomeFieldSchema] | None = None
    is_active: bool | None = None


# ---------------------------------------------------------------- health & auth
@app.get("/api/collections/health")
def health():
    return {
        "status": "ok",
        "service": "collections",
        "finance_api_url": config.FINANCE_API_URL,
        "db_path": str(config.COLLECTIONS_DB_PATH),
    }


@app.post("/api/collections/auth/login")
def auth_login(body: LoginBody, response: Response):
    try:
        profile, token = finance_client.login(body.username, body.password)
    except FinanceApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    if token:
        response.set_cookie(
            config.COOKIE_NAME,
            token,
            max_age=7 * 86400,
            httponly=True,
            samesite="lax",
            path="/",
        )
    return profile


@app.post("/api/collections/auth/logout")
def auth_logout(request: Request, response: Response):
    finance_client.logout(_extract_token(request))
    response.delete_cookie(config.COOKIE_NAME, path="/")
    return {"status": "success"}


@app.get("/api/collections/auth/me")
def auth_me(ctx: dict[str, Any] = Depends(require_user)):
    return ctx["profile"]


# ---------------------------------------------------------------- receivables (read-only from Finance API)
@app.get("/api/collections/receivables/summary")
def receivables_summary(ctx: dict[str, Any] = Depends(require_user)):
    try:
        snap = finance_client.fetch_receivables_summary(ctx["token"])
    except FinanceApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    reports = service.get_reports()
    return {
        "sync": {
            "fetched_at": snap["fetched_at"],
            "is_stale": snap["is_stale"],
            "source": snap["source"],
            "error": snap["error"],
        },
        "finance": snap["data"],
        "collections_summary": reports["summary"],
    }


@app.get("/api/collections/receivables/karamad/{branch_id}")
def receivables_karamad_branch(
    branch_id: int,
    search: str | None = None,
    visitor: str | None = None,
    workflow_status: str | None = None,
    outcome_code: str | None = None,
    assignee: str | None = None,
    min_debt_rial: float | None = None,
    has_returned_cheque: bool = False,
    sort: str = "debt_desc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    ctx: dict[str, Any] = Depends(require_user),
):
    try:
        snap = finance_client.fetch_branch_debt_detail(ctx["token"], branch_id)
    except FinanceApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    raw = snap["data"] or {}
    customers_in = []
    for c in raw.get("customers") or []:
        visitors = c.get("visitors") or []
        primary_visitor = visitors[0]["visitor_name"] if visitors else ""
        customers_in.append(
            {
                "source_system": "karamad",
                "external_ref": str(c.get("dl_ref")),
                "customer_code": str(c.get("customer_code") or ""),
                "customer_name": c.get("customer_name") or "—",
                "branch_id": branch_id,
                "debt_rial": float(c.get("debt_rial") or 0),
                "returned_cheque_rial": float(c.get("returned_cheque_rial") or 0),
                "returned_cheque_nominal_rial": float(c.get("returned_cheque_nominal_rial") or 0),
                "oldest_unpaid_invoice_date_jalali": c.get("oldest_unpaid_invoice_date_jalali") or "",
                "last_invoice_date_jalali": c.get("last_invoice_date_jalali") or "",
                "last_payment_date_jalali": c.get("last_payment_date_jalali") or "",
                "visitor_name": primary_visitor,
                "visitors": visitors,
            }
        )

    paged = service.merge_and_filter_customers(
        source_system="karamad",
        raw_customers=customers_in,
        search=search,
        visitor=visitor,
        workflow_status=workflow_status,
        outcome_code=outcome_code,
        assignee=assignee,
        min_debt_rial=min_debt_rial,
        has_returned_cheque=has_returned_cheque,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return {
        "sync": {
            "fetched_at": snap["fetched_at"],
            "is_stale": snap["is_stale"],
            "source": snap["source"],
            "error": snap["error"],
        },
        "branch_meta": {
            "branch_id": branch_id,
            "total_debt_rial": float(raw.get("total_debt_rial") or 0),
            "debtor_customer_count": int(raw.get("debtor_customer_count") or 0),
            "returned_cheque_nominal_rial": float(raw.get("returned_cheque_nominal_rial") or 0),
            "visitors": raw.get("visitors") or [],
            "aging": raw.get("aging") or [],
            "origin": raw.get("origin") or {},
        },
        **paged,
    }


@app.get("/api/collections/receivables/rahkaran")
def receivables_rahkaran(
    search: str | None = None,
    workflow_status: str | None = None,
    outcome_code: str | None = None,
    assignee: str | None = None,
    min_debt_rial: float | None = None,
    has_returned_cheque: bool = False,
    sort: str = "debt_desc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    ctx: dict[str, Any] = Depends(require_user),
):
    try:
        snap = finance_client.fetch_receivables_summary(ctx["token"])
    except FinanceApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    rahkaran = ((snap["data"] or {}).get("rahkaran")) or {}
    customers_in = []
    for c in rahkaran.get("customers") or []:
        code = str(c.get("code") or "")
        bal = float(c.get("balance_rial") or 0)
        ret = float(c.get("returned_rial") or 0)
        customers_in.append(
            {
                "source_system": "rahkaran",
                "external_ref": code or str(c.get("name") or ""),
                "customer_code": code,
                "customer_name": c.get("name") or "—",
                "branch_id": None,
                "branch_name": "راهکاران",
                "balance_rial": bal,
                "debt_rial": round(bal + ret, 2),
                "returned_cheque_rial": ret,
                "open_cheques_rial": float(c.get("open_cheques_rial") or 0),
                "overdue_rial": float(c.get("overdue_rial") or 0),
                "last_invoice_date_jalali": c.get("last_invoice") or "",
                "visitor_name": "",
                "visitors": [],
            }
        )

    paged = service.merge_and_filter_customers(
        source_system="rahkaran",
        raw_customers=customers_in,
        search=search,
        workflow_status=workflow_status,
        outcome_code=outcome_code,
        assignee=assignee,
        min_debt_rial=min_debt_rial,
        has_returned_cheque=has_returned_cheque,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return {
        "sync": {
            "fetched_at": snap["fetched_at"],
            "is_stale": snap["is_stale"],
            "source": snap["source"],
            "error": snap["error"],
        },
        "rahkaran_meta": {
            "balance_rial": float(rahkaran.get("balance_rial") or 0),
            "returned_rial": float(rahkaran.get("returned_rial") or 0),
            "debtor_count": int(rahkaran.get("debtor_count") or 0),
        },
        **paged,
    }


# ---------------------------------------------------------------- cases & follow-ups
@app.get("/api/collections/cases")
def list_cases(
    search: str | None = None,
    workflow_status: str | None = None,
    outcome_code: str | None = None,
    assignee: str | None = None,
    source_system: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    ctx: dict[str, Any] = Depends(require_user),
):
    del ctx
    return service.list_cases(
        search=search,
        workflow_status=workflow_status,
        outcome_code=outcome_code,
        assignee=assignee,
        source_system=source_system,
        page=page,
        page_size=page_size,
    )


@app.post("/api/collections/cases/open")
def open_case(body: CaseOpenBody, ctx: dict[str, Any] = Depends(require_user)):
    try:
        return service.get_or_create_case(body.model_dump(), ctx["user"])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/collections/cases/{case_id}")
def get_case(case_id: int, ctx: dict[str, Any] = Depends(require_user)):
    del ctx
    try:
        return service.get_case_detail(case_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.patch("/api/collections/cases/{case_id}")
def patch_case(case_id: int, body: CaseUpdateBody, ctx: dict[str, Any] = Depends(require_user)):
    try:
        return service.update_case(case_id, body.model_dump(exclude_unset=True), ctx["user"])
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/collections/cases/{case_id}/actions")
def create_action(case_id: int, body: FollowupCreateBody, ctx: dict[str, Any] = Depends(require_user)):
    try:
        return service.create_followup_action(case_id, body.model_dump(), ctx["user"])
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.patch("/api/collections/promises/{promise_id}")
def patch_promise(promise_id: int, body: PromiseUpdateBody, ctx: dict[str, Any] = Depends(require_user)):
    try:
        return service.update_promise(promise_id, body.model_dump(exclude_unset=True), ctx["user"])
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.patch("/api/collections/tasks/{task_id}")
def patch_task(task_id: int, body: TaskUpdateBody, ctx: dict[str, Any] = Depends(require_user)):
    try:
        return service.update_task(task_id, body.model_dump(), ctx["user"])
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# ---------------------------------------------------------------- worklist, outcomes & reports
@app.get("/api/collections/worklist")
def worklist(
    tab: str = "overdue",
    only_mine: bool = False,
    ctx: dict[str, Any] = Depends(require_user),
):
    assignee = ctx["user"].get("username") if only_mine else None
    return service.get_worklist(tab=tab, assignee_username=assignee)


@app.get("/api/collections/outcomes")
def list_outcomes(include_inactive: bool = False, ctx: dict[str, Any] = Depends(require_user)):
    del ctx
    return {"items": service.list_outcomes(include_inactive=include_inactive)}


@app.post("/api/collections/outcomes")
def create_outcome(body: OutcomeCreateBody, ctx: dict[str, Any] = Depends(require_user)):
    try:
        return service.create_custom_outcome(body.model_dump(), ctx["user"])
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.patch("/api/collections/outcomes/{code}")
def update_outcome(code: str, body: OutcomeUpdateBody, ctx: dict[str, Any] = Depends(require_user)):
    try:
        return service.update_custom_outcome(code, body.model_dump(exclude_unset=True), ctx["user"])
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/collections/reports")
def reports(ctx: dict[str, Any] = Depends(require_user)):
    del ctx
    return service.get_reports()
