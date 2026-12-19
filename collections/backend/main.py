"""FastAPI entrypoint for the standalone Receivables Collections backend (port 8020)."""

from __future__ import annotations

import re
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import config
import phone_lookup
from auth_store import AuthStore
from db import init_db
from excel_export import build_monthly_breakdown_excel, build_receivables_excel, build_report_excel
from finance_client import FinanceApiError, FinanceClient
from service import (
    CollectionsService,
    ConflictError,
    NotFoundError,
    compute_auto_priority,
    group_debt_by_month,
)

finance_client = FinanceClient()
service = CollectionsService(config.COLLECTIONS_DB_PATH)
auth_store = AuthStore(config.COLLECTIONS_DB_PATH)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db(config.COLLECTIONS_DB_PATH)
    yield


app = FastAPI(
    title="سامانه مستقل وصول مطالبات",
    version="1.1.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------- auth helpers
def _extract_collections_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return request.cookies.get(config.COLLECTIONS_SESSION_COOKIE)


def _extract_exir_token(request: Request) -> str | None:
    return request.cookies.get(config.COOKIE_NAME)


def require_user(request: Request) -> dict[str, Any]:
    col_token = _extract_collections_token(request)
    if col_token:
        sess = auth_store.get_session_user(col_token)
        if sess:
            fin_token = sess.get("exir_token") or auth_store.get_finance_bridge_token()
            return {
                "user": sess["user"],
                "profile": {"user": sess["user"]},
                "token": fin_token,
                "exir_token": sess.get("exir_token"),
                "collections_token": col_token,
            }

    raise HTTPException(status_code=401, detail="برای استفاده از سامانه وارد شوید.")


def require_admin(ctx: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    if ctx["user"].get("role") != "admin":
        raise HTTPException(status_code=403, detail="فقط مدیر سیستم به این بخش دسترسی دارد.")
    return ctx


def require_manager_or_admin(ctx: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    if ctx["user"].get("role") not in {"admin", "finance_manager"}:
        raise HTTPException(status_code=403, detail="فقط مدیر مالی یا مدیر سیستم به این بخش دسترسی دارد.")
    return ctx


def require_officer_or_admin(ctx: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    if ctx["user"].get("role") not in {"admin", "officer"}:
        raise HTTPException(status_code=403, detail="فقط کارشناس وصول یا مدیر سیستم امکان ویرایش و حذف دارد.")
    return ctx


# ---------------------------------------------------------------- channel exclusion helpers
def _norm_fa(text: str | None) -> str:
    s = str(text or "").replace("ي", "ی")
    return re.sub(r"[\s\u200c]+", " ", s).strip()


def is_excluded_karamad_branch(branch_name: str | None) -> bool:
    return _norm_fa(branch_name) in {"زنجیره ای", "اینترنتی"}


def is_excluded_rahkaran_customer(customer_name: str | None) -> bool:
    norm = _norm_fa(customer_name)
    return "اینترنت" in norm or "زنجیره" in norm


# ---------------------------------------------------------------- schemas
class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=128)


class UserCreateBody(BaseModel):
    username: str = Field(min_length=3, max_length=60)
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=6, max_length=128)
    role: str = "officer"


class UserUpdateBody(BaseModel):
    full_name: str | None = None
    role: str | None = None
    password: str | None = None
    is_active: bool | None = None


class ExirUserImportBody(BaseModel):
    username: str = Field(min_length=1, max_length=60)
    full_name: str = Field(min_length=1, max_length=120)
    role: str = "officer"


class FinanceReviewBody(BaseModel):
    decision: str
    note: str | None = None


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


class ActionEditBody(BaseModel):
    channel: str | None = None
    note: str | None = None
    workflow_status_after: str | None = None
    outcomes: list[ActionOutcomeItem]
    reason: str | None = None


class DeleteReasonBody(BaseModel):
    reason: str | None = None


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
    local_user = auth_store.authenticate_local(body.username, body.password)
    if local_user:
        col_token = auth_store.create_session(local_user["id"], exir_token=None)
        response.set_cookie(
            config.COLLECTIONS_SESSION_COOKIE,
            col_token,
            max_age=7 * 86400,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return {"user": local_user}

    try:
        profile, exir_token = finance_client.login(body.username, body.password)
    except FinanceApiError as exc:
        if exc.status_code in (401, 503):
            raise HTTPException(status_code=401, detail="نام کاربری یا رمز عبور اشتباه است.") from exc
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    exir_user = profile.get("user") or {}
    try:
        synced_user = auth_store.sync_exir_user(
            exir_user,
            exir_token=exir_token,
            modules=profile.get("modules") or [],
        )
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    if not synced_user["is_active"]:
        raise HTTPException(status_code=403, detail="حساب کاربری شما در سامانه وصول غیرفعال است.")

    col_token = auth_store.create_session(synced_user["id"], exir_token=exir_token)
    response.set_cookie(
        config.COLLECTIONS_SESSION_COOKIE,
        col_token,
        max_age=7 * 86400,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return {"user": synced_user}


@app.post("/api/collections/auth/logout")
def auth_logout(request: Request, response: Response):
    auth_store.delete_session(_extract_collections_token(request))
    response.delete_cookie(config.COLLECTIONS_SESSION_COOKIE, path="/")
    return {"status": "success"}


@app.get("/api/collections/auth/me")
def auth_me(ctx: dict[str, Any] = Depends(require_user)):
    return ctx["profile"]


# ---------------------------------------------------------------- user management
@app.get("/api/collections/users/assignees")
def list_assignees(ctx: dict[str, Any] = Depends(require_user)):
    del ctx
    return {"items": auth_store.list_active_assignees()}


@app.get("/api/collections/users")
def list_users(ctx: dict[str, Any] = Depends(require_admin)):
    del ctx
    return {"items": auth_store.list_users()}


@app.get("/api/collections/users/exir")
def list_exir_users(ctx: dict[str, Any] = Depends(require_admin)):
    local_by_username = {u["username"].lower(): u for u in auth_store.list_users()}
    try:
        exir_users = finance_client.fetch_exir_users(ctx["token"])
    except FinanceApiError as exc:
        return {"items": [], "error": exc.message}

    items = []
    for eu in exir_users:
        uname = str(eu.get("username") or "").strip().lower()
        local = local_by_username.get(uname)
        items.append(
            {
                "exir_id": eu.get("id"),
                "username": uname,
                "full_name": eu.get("full_name") or uname,
                "exir_is_admin": bool(eu.get("is_admin")),
                "exir_is_active": bool(eu.get("is_active", True)),
                "in_collections": local is not None,
                "collections_user_id": local["id"] if local else None,
                "collections_role": local["role"] if local else None,
                "collections_role_label": local["role_label"] if local else None,
            }
        )
    return {"items": items, "error": None}


@app.post("/api/collections/users/import-exir")
def import_exir_user(body: ExirUserImportBody, ctx: dict[str, Any] = Depends(require_admin)):
    try:
        user = auth_store.upsert_exir_member(
            username=body.username,
            full_name=body.full_name,
            role=body.role,
            actor_username=ctx["user"]["username"],
        )
        return {"user": user}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/collections/users")
def create_user(body: UserCreateBody, ctx: dict[str, Any] = Depends(require_admin)):
    try:
        user = auth_store.create_local_user(
            username=body.username,
            full_name=body.full_name,
            password=body.password,
            role=body.role,
            actor_username=ctx["user"]["username"],
        )
        return {"user": user}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.patch("/api/collections/users/{user_id}")
def update_user(user_id: int, body: UserUpdateBody, ctx: dict[str, Any] = Depends(require_admin)):
    del ctx
    try:
        user = auth_store.update_user(
            user_id,
            full_name=body.full_name,
            role=body.role,
            password=body.password,
            is_active=body.is_active,
        )
        return {"user": user}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def reconcile_finance_summary(
    data: dict[str, Any] | None,
    *,
    branch_debits: dict[int, float] | None = None,
) -> dict[str, Any] | None:
    """Apply gross debtor Karamad receivables (no credit deduction) and return-report ledger split consistently."""
    if not data or not isinstance(data, dict):
        return data

    out = dict(data)
    raw_karamad = data.get("karamad")
    raw_rahkaran = data.get("rahkaran") or {}

    if isinstance(raw_karamad, dict):
        karamad = dict(raw_karamad)
        report = data.get("karamad_return_report")
        branches_list: list[dict[str, Any]] = []
        for raw_b in raw_karamad.get("branches") or []:
            b = dict(raw_b)
            gross_branch = round(
                float(b.get("gross_debt_rial") if b.get("gross_debt_rial") is not None else (b.get("debt_rial") or 0)),
                2,
            )
            b["debt_rial"] = gross_branch
            b["gross_debt_rial"] = gross_branch
            b["balance_rial"] = round(gross_branch - float(b.get("returned_rial") or 0), 2)
            branches_list.append(b)

        if isinstance(report, dict) and isinstance(report.get("rows"), list):
            branches_map: dict[int, dict[str, Any]] = {}
            for b in branches_list:
                bid = int(b["branch_id"])
                gross_branch = float(b["debt_rial"])
                branches_map[bid] = {
                    **b,
                    "balance_rial": gross_branch,
                    "returned_rial": 0.0,
                }
            excluded_in_ledger = 0.0
            for row in report.get("rows") or []:
                bid = int(row.get("branch_id") if row.get("branch_id") is not None else -1)
                in_ledger = float(
                    row.get("in_ledger_rial")
                    if row.get("in_ledger_rial") is not None
                    else (row.get("remaining_rial") or 0)
                )
                if in_ledger <= 0:
                    continue
                branch = branches_map.get(bid)
                bname = (branch or {}).get("branch_name") or row.get("branch_name") or ""
                if is_excluded_karamad_branch(bname):
                    excluded_in_ledger += in_ledger
                    continue
                if branch is None:
                    branch = {
                        "branch_id": bid,
                        "branch_name": row.get("branch_name") or "شعبه نامشخص",
                        "debt_rial": 0.0,
                        "gross_debt_rial": 0.0,
                        "credit_rial": 0.0,
                        "debtor_count": 0,
                        "balance_rial": 0.0,
                        "returned_rial": 0.0,
                    }
                    branches_map[bid] = branch
                branch["returned_rial"] = round(float(branch["returned_rial"]) + in_ledger, 2)
                branch["balance_rial"] = round(float(branch["balance_rial"]) - in_ledger, 2)

            branches_list = list(branches_map.values())
            karamad["returned_outside_ledger_rial"] = round(float(report.get("outside_ledger_rial") or 0), 2)
            karamad["returned_report_remaining_rial"] = round(float(report.get("remaining_rial") or 0), 2)
            karamad["reconciled_with_return_report"] = True

        kept_branches = [b for b in branches_list if not is_excluded_karamad_branch(b.get("branch_name"))]
        for b in kept_branches:
            bid = int(b["branch_id"])
            if branch_debits:
                b["total_debit_rial"] = round(float(branch_debits.get(bid, 0.0)), 2)
            else:
                b["total_debit_rial"] = float(b.get("debt_rial") or 0)
        if branch_debits:
            kept_branches.sort(key=lambda b: float(b.get("total_debit_rial") or 0), reverse=True)
        else:
            kept_branches.sort(key=lambda b: float(b.get("debt_rial") or 0), reverse=True)
        karamad["branches"] = kept_branches
        karamad["open_account_receivable_rial"] = round(sum(float(b.get("debt_rial") or 0) for b in kept_branches), 2)
        karamad["gross_open_account_receivable_rial"] = karamad["open_account_receivable_rial"]
        karamad["total_debit_rial"] = round(sum(float(b.get("total_debit_rial") or 0) for b in kept_branches), 2)
        karamad["customer_credit_rial"] = round(sum(float(b.get("credit_rial") or 0) for b in kept_branches), 2)
        karamad["returned_rial"] = round(sum(float(b.get("returned_rial") or 0) for b in kept_branches), 2)
        karamad["balance_rial"] = round(karamad["open_account_receivable_rial"] - karamad["returned_rial"], 2)
        out["karamad"] = karamad
    else:
        karamad = {}

    if isinstance(raw_rahkaran, dict) and raw_rahkaran:
        rahkaran = dict(raw_rahkaran)
        all_custs = raw_rahkaran.get("customers") or []
        excluded_custs = [c for c in all_custs if is_excluded_rahkaran_customer(c.get("name"))]
        kept_custs = [c for c in all_custs if not is_excluded_rahkaran_customer(c.get("name"))]
        excl_bal = sum(float(c.get("balance_rial") or 0) for c in excluded_custs)
        excl_ret = sum(float(c.get("returned_rial") or 0) for c in excluded_custs)
        rahkaran["customers"] = kept_custs
        if isinstance(raw_rahkaran.get("top"), list):
            rahkaran["top"] = [c for c in raw_rahkaran["top"] if not is_excluded_rahkaran_customer(c.get("name"))]
        rahkaran["balance_rial"] = round(float(raw_rahkaran.get("balance_rial") or 0) - excl_bal, 2)
        rahkaran["returned_rial"] = round(float(raw_rahkaran.get("returned_rial") or 0) - excl_ret, 2)
        if all_custs:
            rahkaran["debtor_count"] = len(kept_custs)
        out["rahkaran"] = rahkaran
    else:
        rahkaran = {}

    karamad_gross_rial = float(
        karamad.get("open_account_receivable_rial")
        or karamad.get("gross_open_account_receivable_rial")
        or 0
    )
    karamad_net_rial = karamad_gross_rial
    karamad_credit_rial = float(karamad.get("customer_credit_rial") or 0)
    karamad_balance_rial = float(karamad.get("balance_rial") or 0)
    karamad_returned_rial = float(karamad.get("returned_rial") or 0)
    karamad_returned_outside_ledger_rial = float(karamad.get("returned_outside_ledger_rial") or 0)

    rahkaran_balance_rial = float(rahkaran.get("balance_rial") or 0)
    rahkaran_returned_rial = float(rahkaran.get("returned_rial") or 0)
    rahkaran_total_rial = round(rahkaran_balance_rial + rahkaran_returned_rial, 2)

    karamad_total_debit_rial = float(karamad.get("total_debit_rial") or karamad_gross_rial)
    out["totals"] = {
        "karamad_net_rial": round(karamad_net_rial, 2),
        "karamad_gross_rial": round(karamad_gross_rial, 2),
        "karamad_total_debit_rial": round(karamad_total_debit_rial, 2),
        "karamad_credit_rial": round(karamad_credit_rial, 2),
        "karamad_balance_rial": round(karamad_balance_rial, 2),
        "karamad_returned_rial": round(karamad_returned_rial, 2),
        "karamad_returned_outside_ledger_rial": round(karamad_returned_outside_ledger_rial, 2),
        "rahkaran_total_rial": rahkaran_total_rial,
        "rahkaran_balance_rial": round(rahkaran_balance_rial, 2),
        "rahkaran_returned_rial": round(rahkaran_returned_rial, 2),
        "grand_total_rial": round(karamad_gross_rial + rahkaran_total_rial, 2),
        "grand_total_with_karamad_debit_rial": round(karamad_total_debit_rial + rahkaran_total_rial, 2),
        "grand_returned_in_ledger_rial": round(karamad_returned_rial + rahkaran_returned_rial, 2),
    }
    return out


# ---------------------------------------------------------------- receivables (read-only from Finance API)
def _karamad_customer_row(
    c: dict[str, Any],
    branch_id: int,
    branch_name: str,
    phones: dict[str, dict[str, str]],
) -> dict[str, Any]:
    ref = str(c.get("dl_ref"))
    visitors = c.get("visitors") or []
    primary_visitor = visitors[0]["visitor_name"] if visitors else ""
    ph = phones.get(ref) or {}
    return {
        "source_system": "karamad",
        "external_ref": ref,
        "customer_code": str(c.get("customer_code") or ""),
        "customer_name": c.get("customer_name") or "—",
        "branch_id": branch_id,
        "branch_name": branch_name,
        "mobile": ph.get("mobile") or "",
        "tel": ph.get("tel") or "",
        "debt_rial": float(c.get("debt_rial") or 0),
        "returned_cheque_rial": float(c.get("returned_cheque_rial") or 0),
        "returned_cheque_nominal_rial": float(c.get("returned_cheque_nominal_rial") or 0),
        "oldest_unpaid_invoice_date_jalali": c.get("oldest_unpaid_invoice_date_jalali") or "",
        "last_invoice_date_jalali": c.get("last_invoice_date_jalali") or "",
        "last_payment_date_jalali": c.get("last_payment_date_jalali") or "",
        "debt_by_date": c.get("debt_by_date") or [],
        "ledger_months": c.get("months") or {},
        "visitor_name": primary_visitor,
        "visitors": visitors,
    }


@app.get("/api/collections/receivables/summary")
def receivables_summary(refresh: bool = False, ctx: dict[str, Any] = Depends(require_user)):
    try:
        snap = finance_client.fetch_receivables_summary(ctx["token"], force_refresh=refresh)
    except FinanceApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    reports = service.get_reports()
    branch_debits = phone_lookup.get_karamad_branch_debits(force_refresh=refresh)
    return {
        "sync": {
            "fetched_at": snap["fetched_at"],
            "is_stale": snap["is_stale"],
            "source": snap["source"],
            "error": snap["error"],
            "systems": snap.get("systems") or {},
        },
        "finance": reconcile_finance_summary(snap["data"], branch_debits=branch_debits),
        "collections_summary": reports["summary"],
    }


def _load_karamad_all_rows(
    token: str | None, *, refresh: bool = False
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    sum_snap = finance_client.fetch_receivables_summary(token, force_refresh=refresh)
    systems = sum_snap.get("systems") or {}
    karamad_sys = systems.get("karamad") or {}
    karamad_down = not refresh and karamad_sys.get("source") == "cache"

    reconciled = reconcile_finance_summary(sum_snap["data"]) or {}
    branches = (reconciled.get("karamad") or {}).get("branches") or []
    phones = phone_lookup.get_karamad_phones(force_refresh=refresh)

    def _fetch_one(b: dict[str, Any]):
        bid = int(b["branch_id"])
        snap = finance_client.fetch_branch_debt_detail(
            token, bid, force_refresh=refresh, cache_only=karamad_down
        )
        return b, snap

    results: list[tuple[dict[str, Any], dict[str, Any]]] = []
    if branches:
        with ThreadPoolExecutor(max_workers=min(6, len(branches))) as pool:
            results = list(pool.map(_fetch_one, branches))

    by_ref: dict[str, dict[str, Any]] = {}
    visitor_totals: dict[str, dict[str, Any]] = {}
    any_stale = bool(karamad_sys.get("is_stale")) if karamad_sys else bool(sum_snap["is_stale"])
    latest_fetched = karamad_sys.get("fetched_at") if karamad_sys else sum_snap["fetched_at"]
    last_error = karamad_sys.get("error") if karamad_sys else sum_snap["error"]

    for b, snap in results:
        bid = int(b["branch_id"])
        bname = str(b.get("branch_name") or f"شعبه {bid}")
        if snap.get("is_stale"):
            any_stale = True
        if snap.get("error") and not last_error:
            last_error = snap.get("error")
        if snap.get("fetched_at") and (not latest_fetched or snap["fetched_at"] > latest_fetched):
            latest_fetched = snap["fetched_at"]

        raw = snap.get("data") or {}
        for v in raw.get("visitors") or []:
            vname = str(v.get("visitor_name") or "").strip()
            if not vname:
                continue
            cur = visitor_totals.setdefault(vname, {"visitor_name": vname, "customer_count": 0, "amount_rial": 0.0})
            cur["customer_count"] += int(v.get("customer_count") or 0)
            cur["amount_rial"] += float(v.get("amount_rial") or 0)

        for c in raw.get("customers") or []:
            row = _karamad_customer_row(c, bid, bname, phones)
            prev = by_ref.get(row["external_ref"])
            if prev is None or row["debt_rial"] > prev["debt_rial"]:
                by_ref[row["external_ref"]] = row

    customers_in = list(by_ref.values())
    visitors_sorted = sorted(visitor_totals.values(), key=lambda x: -x["amount_rial"])
    sync_meta = {
        "fetched_at": latest_fetched,
        "is_stale": any_stale,
        "source": "cache" if (any_stale or karamad_down) else (karamad_sys.get("source") or sum_snap["source"]),
        "error": last_error,
        "systems": systems,
    }
    return customers_in, visitors_sorted, sync_meta


def _load_karamad_branch_rows(
    token: str | None, branch_id: int, *, refresh: bool = False
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    branch_name = f"شعبه {branch_id}"
    sum_snap: dict[str, Any] = {}
    systems: dict[str, Any] = {}
    karamad_sys: dict[str, Any] = {}
    try:
        sum_snap = finance_client.fetch_receivables_summary(token)
        systems = sum_snap.get("systems") or {}
        karamad_sys = systems.get("karamad") or {}
        reconciled = reconcile_finance_summary(sum_snap.get("data")) or {}
        for b in (reconciled.get("karamad") or {}).get("branches") or []:
            if int(b["branch_id"]) == int(branch_id):
                branch_name = str(b.get("branch_name") or branch_name)
                break
    except FinanceApiError:
        pass

    karamad_down = not refresh and karamad_sys.get("source") == "cache"
    snap = finance_client.fetch_branch_debt_detail(
        token, branch_id, force_refresh=refresh, cache_only=karamad_down
    )

    phones = phone_lookup.get_karamad_phones(force_refresh=refresh)
    raw = snap["data"] or {}
    customers_in = [
        _karamad_customer_row(c, branch_id, branch_name, phones)
        for c in (raw.get("customers") or [])
    ]
    branch_meta = {
        "branch_id": branch_id,
        "branch_name": branch_name,
        "total_debt_rial": float(raw.get("total_debt_rial") or 0),
        "debtor_customer_count": int(raw.get("debtor_customer_count") or 0),
        "returned_cheque_nominal_rial": float(raw.get("returned_cheque_nominal_rial") or 0),
        "visitors": raw.get("visitors") or [],
        "aging": raw.get("aging") or [],
        "origin": raw.get("origin") or {},
    }
    sync_meta = {
        "fetched_at": snap["fetched_at"] or karamad_sys.get("fetched_at"),
        "is_stale": bool(snap["is_stale"] or karamad_down),
        "source": "cache" if (snap["is_stale"] or karamad_down) else snap["source"],
        "error": snap["error"] or karamad_sys.get("error"),
        "systems": systems,
    }
    return customers_in, branch_meta, sync_meta


def _load_rahkaran_rows(
    token: str | None, *, refresh: bool = False
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    snap = finance_client.fetch_receivables_summary(token, force_refresh=refresh)
    systems = snap.get("systems") or {}
    rahkaran_sys = systems.get("rahkaran") or {}
    phones = phone_lookup.get_rahkaran_phones(force_refresh=refresh)
    reconciled = reconcile_finance_summary(snap["data"]) or {}
    rahkaran = reconciled.get("rahkaran") or {}
    customers_in = []
    for c in rahkaran.get("customers") or []:
        if is_excluded_rahkaran_customer(c.get("name")):
            continue
        code = str(c.get("code") or "")
        bal = float(c.get("balance_rial") or 0)
        ret = float(c.get("returned_rial") or 0)
        ph = phones.get(code) or {}
        customers_in.append(
            {
                "source_system": "rahkaran",
                "external_ref": code or str(c.get("name") or ""),
                "customer_code": code,
                "customer_name": c.get("name") or "—",
                "branch_id": None,
                "branch_name": "راهکاران",
                "mobile": ph.get("mobile") or "",
                "tel": ph.get("tel") or "",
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
    rahkaran_meta = {
        "balance_rial": float(rahkaran.get("balance_rial") or 0),
        "returned_rial": float(rahkaran.get("returned_rial") or 0),
        "debtor_count": int(rahkaran.get("debtor_count") or 0),
    }
    sync_meta = {
        "fetched_at": rahkaran_sys.get("fetched_at") or snap["fetched_at"],
        "is_stale": bool(rahkaran_sys["is_stale"]) if "is_stale" in rahkaran_sys else snap["is_stale"],
        "source": rahkaran_sys.get("source") or snap["source"],
        "error": rahkaran_sys.get("error") if rahkaran_sys else snap["error"],
        "systems": systems,
    }
    return customers_in, rahkaran_meta, sync_meta


@app.get("/api/collections/receivables/karamad/all")
def receivables_karamad_all(
    search: str | None = None,
    visitor: str | None = None,
    workflow_status: str | None = None,
    outcome_code: str | None = None,
    priority: str | None = None,
    assignee: str | None = None,
    min_debt_rial: float | None = None,
    has_returned_cheque: bool = False,
    sort: str = "debt_desc",
    refresh: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    paginate: bool = True,
    ctx: dict[str, Any] = Depends(require_user),
):
    try:
        customers_in, visitors_sorted, sync_meta = _load_karamad_all_rows(ctx["token"], refresh=refresh)
    except FinanceApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    paged = service.merge_and_filter_customers(
        source_system="karamad",
        raw_customers=customers_in,
        search=search,
        visitor=visitor,
        workflow_status=workflow_status,
        outcome_code=outcome_code,
        priority=priority,
        assignee=assignee,
        min_debt_rial=min_debt_rial,
        has_returned_cheque=has_returned_cheque,
        sort=sort,
        page=page,
        page_size=page_size,
        paginate=paginate,
    )
    return {
        "sync": sync_meta,
        "branch_meta": {
            "branch_id": "all",
            "total_debt_rial": round(sum(r["debt_rial"] for r in customers_in), 2),
            "debtor_customer_count": len(customers_in),
            "visitors": visitors_sorted,
        },
        **paged,
    }


@app.get("/api/collections/receivables/karamad/{branch_id}")
def receivables_karamad_branch(
    branch_id: int,
    search: str | None = None,
    visitor: str | None = None,
    workflow_status: str | None = None,
    outcome_code: str | None = None,
    priority: str | None = None,
    assignee: str | None = None,
    min_debt_rial: float | None = None,
    has_returned_cheque: bool = False,
    sort: str = "debt_desc",
    refresh: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    paginate: bool = True,
    ctx: dict[str, Any] = Depends(require_user),
):
    try:
        customers_in, branch_meta, sync_meta = _load_karamad_branch_rows(
            ctx["token"], branch_id, refresh=refresh
        )
    except FinanceApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    paged = service.merge_and_filter_customers(
        source_system="karamad",
        raw_customers=customers_in,
        search=search,
        visitor=visitor,
        workflow_status=workflow_status,
        outcome_code=outcome_code,
        priority=priority,
        assignee=assignee,
        min_debt_rial=min_debt_rial,
        has_returned_cheque=has_returned_cheque,
        sort=sort,
        page=page,
        page_size=page_size,
        paginate=paginate,
    )
    return {
        "sync": sync_meta,
        "branch_meta": branch_meta,
        **paged,
    }


@app.get("/api/collections/receivables/rahkaran")
def receivables_rahkaran(
    search: str | None = None,
    workflow_status: str | None = None,
    outcome_code: str | None = None,
    priority: str | None = None,
    assignee: str | None = None,
    min_debt_rial: float | None = None,
    has_returned_cheque: bool = False,
    sort: str = "debt_desc",
    refresh: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    paginate: bool = True,
    ctx: dict[str, Any] = Depends(require_user),
):
    try:
        customers_in, rahkaran_meta, sync_meta = _load_rahkaran_rows(ctx["token"], refresh=refresh)
    except FinanceApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    paged = service.merge_and_filter_customers(
        source_system="rahkaran",
        raw_customers=customers_in,
        search=search,
        workflow_status=workflow_status,
        outcome_code=outcome_code,
        priority=priority,
        assignee=assignee,
        min_debt_rial=min_debt_rial,
        has_returned_cheque=has_returned_cheque,
        sort=sort,
        page=page,
        page_size=page_size,
        paginate=paginate,
    )
    return {
        "sync": sync_meta,
        "rahkaran_meta": rahkaran_meta,
        **paged,
    }


def _load_filtered_export_rows(
    *,
    source: str,
    branch_id: str,
    token: str | None,
    search: str | None,
    visitor: str | None,
    workflow_status: str | None,
    outcome_code: str | None,
    priority: str | None,
    assignee: str | None,
    min_debt_rial: float | None,
    has_returned_cheque: bool,
    sort: str,
    refresh: bool,
) -> tuple[str, str, dict[str, Any]]:
    try:
        if source == "rahkaran":
            customers_in, _, _ = _load_rahkaran_rows(token, refresh=refresh)
            src_sys = "rahkaran"
            scope_label = "مشتریان راهکاران"
        elif branch_id == "all":
            customers_in, _, _ = _load_karamad_all_rows(token, refresh=refresh)
            src_sys = "karamad"
            scope_label = "همه شعب هیبرید"
        else:
            customers_in, branch_meta, _ = _load_karamad_branch_rows(token, int(branch_id), refresh=refresh)
            src_sys = "karamad"
            scope_label = str(branch_meta.get("branch_name") or f"شعبه {branch_id}")
    except FinanceApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    res = service.merge_and_filter_customers(
        source_system=src_sys,
        raw_customers=customers_in,
        search=search,
        visitor=visitor if src_sys == "karamad" else None,
        workflow_status=workflow_status,
        outcome_code=outcome_code,
        priority=priority,
        assignee=assignee,
        min_debt_rial=min_debt_rial,
        has_returned_cheque=has_returned_cheque,
        sort=sort,
        paginate=False,
    )
    return src_sys, scope_label, res


@app.get("/api/collections/receivables/export")
def export_receivables_excel(
    source: str = "karamad",
    branch_id: str = "all",
    unit: str = "toman",
    search: str | None = None,
    visitor: str | None = None,
    workflow_status: str | None = None,
    outcome_code: str | None = None,
    priority: str | None = None,
    assignee: str | None = None,
    min_debt_rial: float | None = None,
    has_returned_cheque: bool = False,
    sort: str = "priority_desc",
    refresh: bool = False,
    ctx: dict[str, Any] = Depends(require_user),
):
    src_sys, _, res = _load_filtered_export_rows(
        source=source,
        branch_id=branch_id,
        token=ctx["token"],
        search=search,
        visitor=visitor,
        workflow_status=workflow_status,
        outcome_code=outcome_code,
        priority=priority,
        assignee=assignee,
        min_debt_rial=min_debt_rial,
        has_returned_cheque=has_returned_cheque,
        sort=sort,
        refresh=refresh,
    )
    xlsx_bytes = build_receivables_excel(
        res["items"],
        monthly_summary=res.get("monthly_summary"),
        source=src_sys,
        unit=unit,
    )
    filename = f"collections_{src_sys}_{branch_id}.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/collections/receivables/export/monthly")
def export_monthly_receivables_excel(
    source: str = "karamad",
    branch_id: str = "all",
    unit: str = "toman",
    search: str | None = None,
    visitor: str | None = None,
    workflow_status: str | None = None,
    outcome_code: str | None = None,
    priority: str | None = None,
    assignee: str | None = None,
    min_debt_rial: float | None = None,
    has_returned_cheque: bool = False,
    sort: str = "priority_desc",
    refresh: bool = False,
    ctx: dict[str, Any] = Depends(require_user),
):
    src_sys, scope_label, res = _load_filtered_export_rows(
        source=source,
        branch_id=branch_id,
        token=ctx["token"],
        search=search,
        visitor=visitor,
        workflow_status=workflow_status,
        outcome_code=outcome_code,
        priority=priority,
        assignee=assignee,
        min_debt_rial=min_debt_rial,
        has_returned_cheque=has_returned_cheque,
        sort=sort,
        refresh=refresh,
    )
    xlsx_bytes = build_monthly_breakdown_excel(
        res.get("monthly_summary") or [],
        scope_label=scope_label,
        unit=unit,
    )
    filename = f"collections_monthly_1405_{src_sys}_{branch_id}.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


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
    try:
        return service.get_case_detail(
            case_id, include_admin_audit=(ctx["user"].get("role") == "admin")
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/collections/cases/{case_id}/financial-detail")
def get_case_financial_detail(case_id: int, ctx: dict[str, Any] = Depends(require_user)):
    try:
        detail = service.get_case_detail(case_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    c = detail["case"]
    src = c["source_system"]
    ref = str(c["external_ref"])
    match: dict[str, Any] | None = None

    try:
        if src == "rahkaran":
            rows, _, _ = _load_rahkaran_rows(ctx["token"], refresh=False)
            match = next((r for r in rows if str(r["external_ref"]) == ref), None)
        elif c.get("branch_id") is not None:
            rows, _, _ = _load_karamad_branch_rows(ctx["token"], int(c["branch_id"]), refresh=False)
            match = next((r for r in rows if str(r["external_ref"]) == ref), None)
        else:
            rows, _, _ = _load_karamad_all_rows(ctx["token"], refresh=False)
            match = next((r for r in rows if str(r["external_ref"]) == ref), None)
    except FinanceApiError:
        match = None

    if match:
        prio = compute_auto_priority(match)
        return {
            **match,
            **prio,
            "oldest_unpaid_invoice_date_jalali": prio.get("effective_oldest_debt_jalali")
            or match.get("oldest_unpaid_invoice_date_jalali")
            or "",
            "monthly_breakdown": group_debt_by_month(
                match.get("debt_by_date"),
                ledger_months=match.get("ledger_months"),
            ),
        }

    fallback = {
        "source_system": src,
        "external_ref": ref,
        "customer_code": c.get("customer_code") or "",
        "customer_name": c.get("customer_name") or "",
        "debt_rial": float(c.get("last_debt_rial") or 0),
        "returned_cheque_rial": float(c.get("last_returned_rial") or 0),
        "debt_by_date": [],
        "monthly_breakdown": [],
        "mobile": "",
        "tel": "",
    }
    return {**fallback, **compute_auto_priority(fallback)}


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


@app.patch("/api/collections/actions/{action_id}")
def edit_action(
    action_id: int,
    body: ActionEditBody,
    ctx: dict[str, Any] = Depends(require_officer_or_admin),
):
    try:
        return service.edit_followup_action(action_id, body.model_dump(), ctx["user"])
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.delete("/api/collections/actions/{action_id}")
def delete_action(
    action_id: int,
    body: DeleteReasonBody | None = None,
    ctx: dict[str, Any] = Depends(require_officer_or_admin),
):
    try:
        return service.soft_delete_followup_action(
            action_id, body.reason if body else None, ctx["user"]
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/collections/actions/{action_id}/restore")
def restore_action(action_id: int, ctx: dict[str, Any] = Depends(require_admin)):
    try:
        return service.restore_followup_action(action_id, ctx["user"])
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.delete("/api/collections/cases/{case_id}")
def delete_case(
    case_id: int,
    body: DeleteReasonBody | None = None,
    ctx: dict[str, Any] = Depends(require_officer_or_admin),
):
    try:
        return service.soft_delete_case(case_id, body.reason if body else None, ctx["user"])
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/collections/cases/{case_id}/restore")
def restore_case(case_id: int, ctx: dict[str, Any] = Depends(require_admin)):
    try:
        return service.restore_case(case_id, ctx["user"])
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/collections/admin/audit-history")
def admin_audit_history(limit: int = Query(default=200, ge=1, le=500), ctx: dict[str, Any] = Depends(require_admin)):
    del ctx
    return service.get_admin_audit_history(limit=limit)


@app.post("/api/collections/cases/{case_id}/finance-review")
def finance_review(
    case_id: int,
    body: FinanceReviewBody,
    ctx: dict[str, Any] = Depends(require_manager_or_admin),
):
    try:
        return service.finance_review_case(case_id, body.decision, body.note, ctx["user"])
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
def create_outcome(body: OutcomeCreateBody, ctx: dict[str, Any] = Depends(require_manager_or_admin)):
    try:
        return service.create_custom_outcome(body.model_dump(), ctx["user"])
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.patch("/api/collections/outcomes/{code}")
def update_outcome(code: str, body: OutcomeUpdateBody, ctx: dict[str, Any] = Depends(require_manager_or_admin)):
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


@app.get("/api/collections/reports/by-date")
def reports_by_date(date: str | None = None, ctx: dict[str, Any] = Depends(require_user)):
    del ctx
    return service.get_report_by_date(selected_date=date)


@app.get("/api/collections/reports/by-officer")
def reports_by_officer(
    username: str | None = None,
    period: str = "all",
    ctx: dict[str, Any] = Depends(require_user),
):
    del ctx
    return service.get_report_by_officer(username=username, period=period)


@app.get("/api/collections/reports/by-customer")
def reports_by_customer(
    search: str | None = None,
    case_id: int | None = None,
    ctx: dict[str, Any] = Depends(require_user),
):
    del ctx
    try:
        return service.get_report_by_customer(search=search, case_id=case_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/collections/reports/export")
def export_reports_excel(
    mode: str = "by_date",
    date: str | None = None,
    username: str | None = None,
    period: str = "all",
    search: str | None = None,
    case_id: int | None = None,
    unit: str = "toman",
    ctx: dict[str, Any] = Depends(require_user),
):
    del ctx
    if mode == "by_officer":
        data = service.get_report_by_officer(username=username, period=period)
    elif mode == "by_customer":
        try:
            data = service.get_report_by_customer(search=search, case_id=case_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    else:
        mode = "by_date"
        data = service.get_report_by_date(selected_date=date)

    xlsx_bytes = build_report_excel(mode, data, unit=unit)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="collections_report_{mode}.xlsx"'},
    )
