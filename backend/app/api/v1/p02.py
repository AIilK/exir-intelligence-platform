"""Finance API for P02. User routes cannot use a service identity."""

from datetime import date as Date
import os
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.auth import guard
from app.auth import store as auth_store
from app.core.config import settings
from app.services.p02.access import FLAGS, MODULE, Config, authenticated_grant
from app.services.p02.assistance import Intent
from app.services.p02.contracts import CaseLink, DraftChange, Kind, Note, PolicyInput, Refresh, SCOPE, TaskChange, TaskCreate
from app.services.p02.store import Store
from app.services.p02.sync import Synchronizer, manual_limit, manual_remaining
from app.services.p02.workspace import Workspace

class PrivateRoute(APIRoute):
    def get_route_handler(self):
        dispatch = super().get_route_handler()

        async def handler(request):
            try:
                response = await dispatch(request)
            except RequestValidationError:
                response = JSONResponse({"detail": "P02_INVALID_INPUT"}, status_code=422)
            except HTTPException as error:
                response = JSONResponse({"detail": error.detail}, status_code=error.status_code)
            except (RuntimeError, sqlite3.Error):
                response = JSONResponse({"detail": "P02_STATE_UNAVAILABLE"}, status_code=503)
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return handler


router = APIRouter(prefix="/p02", tags=["p02"], default_response_class=JSONResponse, route_class=PrivateRoute)
INTERNAL = {"x-exir-internal", "x-exir-internal-key", "x-reconciliation-api-key", "x-exir-p02-source"}
ScopeQuery = Annotated[str, Query(pattern=SCOPE)]
PageSize = Annotated[int, Query(ge=1, le=50)]
PageToken = Annotated[str | None, Query(max_length=1024)]
Scenario = Literal[
    "pending", "handoff", "approved", "rejected", "cancelled", "reopened",
    "partial_order", "adjusted", "unknown", "partial_source", "fail", "partial", "recover",
    "promotion", "logistics", "logistics_verified", "cross_scope",
]


def active_ids(ids):
    return auth_store.active_ids_for_module(ids, MODULE)


def user_names(ids):
    unique = sorted({int(x) for x in ids if isinstance(x, int) and x > 0})
    if not unique:
        return {}
    try:
        with auth_store.SessionLocal() as db:
            rows = db.execute(
                select(auth_store.User.id, auth_store.User.full_name, auth_store.User.username)
                .where(auth_store.User.id.in_(unique))
            ).all()
        return {
            int(uid): (str(full_name or "").strip() or str(username or "").strip())
            for uid, full_name, username in rows
            if str(full_name or "").strip() or str(username or "").strip()
        }
    except SQLAlchemyError:
        return {}


def protect_write(request):
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    origins = {x.strip() for x in os.environ.get("P02_ALLOWED_ORIGINS", "").split(",") if x.strip()}
    if request.headers.get("origin") not in origins or request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, detail="P02_ORIGIN_REQUIRED")


def workspace(request: Request):
    config = Config.from_env()
    if config.mode == "off":
        raise HTTPException(404, detail="P02_DISABLED")
    upstream = getattr(request.state, "user", None)
    if not settings.auth_enabled or not upstream or not upstream.get("id") or INTERNAL.intersection(request.headers):
        raise HTTPException(401, detail="P02_AUTH_REQUIRED")
    protect_write(request)
    # P02 deliberately rechecks the session instead of inheriting the legacy 20-second profile cache.
    user = auth_store.user_for_token(guard.request_token(request))
    registry = config.registry()
    grant = authenticated_grant(user, registry)
    if not config.database.is_file():
        raise HTTPException(503, detail="P02_STATE_UNAVAILABLE")
    req_path = request.url.path.rstrip("/")
    if config.mode == "pilot" and not req_path.endswith("/config") and "/notices" not in req_path:
        from app.automation.p02_job import mark_ui_active
        mark_ui_active(trigger_wakeup=True)
    return Workspace(Store(config.database, config.mode), config, grant, registry, active_ids, user_names)


W = Annotated[Workspace, Depends(workspace)]


@router.get("/config")
async def config(request: Request):
    from app.services.p02 import operational
    w = workspace(request)
    live = w.config.live_window()
    windows = None
    if w.config.mode == "pilot" and operational.enabled():
        _, commands, _ = operational.plan()
        windows = [
            command.model_dump(include={"kind", "scope", "start", "end"})
            for command in commands
            if w.grant.permits("refresh", command.scope) and w.capability(command.kind)
        ]
    return {
        "mode": w.config.mode, "scopes": w.scopes, "role": w.grant.role, "user_id": w.grant.user_id,
        "features": {flag: w.config.allows(flag) for flag in FLAGS},
        "feeds": w.enabled_kinds(), "workflow": w.workflow_enabled(),
        "permissions": {scope: sorted(w.grant.scopes[scope]) for scope in w.scopes},
        "controlled_window": {"kind": live[0], "start": live[2], "end": live[3]} if live else None,
        "operational_windows": windows,
        "sync_only_when_active": os.environ.get("P02_SYNC_ONLY_WHEN_ACTIVE", "1") == "1",
        "sync_idle_seconds": int(os.environ.get("P02_SYNC_IDLE_SECONDS", "420") or "420"),
    }


@router.get("/health")
def health(w: W):
    result = {"mode": w.config.mode, "feeds": w.health()}
    live = w.config.live_window()
    if live and w.grant.permits("refresh", live[1]) and (limit := manual_limit()) is not None:
        with w.store.transaction() as db:
            result["manual_remaining"] = manual_remaining(db, limit)
    return result


@router.get("/overview")
def overview(w: W):
    return w.overview()


@router.get("/morning-brief")
def morning_brief(w: W, include_live: bool = True):
    from app.services.p02.morning_brief import build_morning_brief
    return build_morning_brief(w, include_live_watch=include_live, include_live_field=include_live)


@router.get("/field-visits")
def field_visits(
    w: W,
    scope: Annotated[str | None, Query(pattern=SCOPE)] = None,
    date_from: Date | None = None,
    date_to: Date | None = None,
    day: Date | None = None,
    visitor_id: Annotated[int | None, Query(gt=0)] = None,
):
    from app.services.p02.field_visits import get_field_visits
    return get_field_visits(w, scope=scope, date_from=date_from, date_to=date_to, day=day, visitor_id=visitor_id)


@router.get("/stock-watch")
def stock_watch(
    w: W,
    scope: Annotated[str | None, Query(pattern=SCOPE)] = None,
    date_from: Date | None = None,
    date_to: Date | None = None,
    horizon_days: Annotated[int, Query(ge=30, le=365)] = 180,
):
    from app.services.p02.stock_watch import get_stock_watch
    return get_stock_watch(w, scope=scope, date_from=date_from, date_to=date_to, horizon_days=horizon_days)


@router.get("/supply-tracking")
def supply_tracking(
    w: W,
    date_from: Date | None = None,
    date_to: Date | None = None,
    region: Annotated[str | None, Query(max_length=80)] = None,
    status: Literal["complete", "no_karamad", "no_invoice", "pending_both"] | None = None,
    search: Annotated[str | None, Query(max_length=70)] = None,
    refresh: bool = False,
):
    from app.services.p02.supply_tracking import get_supply_tracking
    return get_supply_tracking(
        w,
        date_from=date_from,
        date_to=date_to,
        region=region,
        status=status,
        search=search,
        refresh=refresh,
    )


@router.get("/supply-tracking/{order_id}/skus")
def supply_tracking_skus(w: W, order_id: int):
    from app.services.p02.supply_tracking import get_supply_order_skus
    return get_supply_order_skus(w, order_id)


@router.get("/cases")
def cases(w: W, kind: Kind, scope: Annotated[str | None, Query(pattern=SCOPE)] = None,
          after: PageToken = None, limit: PageSize = 20,
          focus: Literal["investigate", "pending", "candidate", "confirmed"] | None = None,
          search: Annotated[str | None, Query(max_length=70)] = None,
          min_amount: Annotated[int | None, Query(ge=0)] = None,
          stage: Annotated[str | None, Query(max_length=100)] = None,
          sort: Literal["id", "oldest", "newest", "amount_desc", "remaining_desc"] = "id",
          aging: Literal["new", "overdue"] | None = None,
          risk: Literal["flagged", "returned_cheque", "debt_over_60m", "clean"] | None = None,
          lifecycle: Literal[
              "partial", "awaiting_invoice", "pending_approval", "invoiced",
              "cancelled", "cross_month", "long_open", "incomplete_all",
          ] | None = None):
    return w.list_cases(
        kind, scope, after, limit, focus, search,
        min_amount=min_amount, stage=stage, sort=sort, aging=aging, risk=risk, lifecycle=lifecycle,
    )


@router.get("/approval-summary")
def approval_summary(w: W):
    return w.approval_summary()


@router.get("/order-summary")
def order_summary(w: W, scope: Annotated[str | None, Query(pattern=SCOPE)] = None):
    return w.order_summary(scope)


@router.get("/cases/{key}")
def case(w: W, key: str):
    return w.detail(key)


@router.get("/cases/{key}/assistance")
def assistance(w: W, key: str, intent: Intent = "explain"):
    return w.assistance(key, intent)


@router.get("/cases/{key}/links")
def case_links(w: W, key: str):
    return w.case_links(key)


@router.post("/cases/{key}/links")
def link_cases(w: W, key: str, body: CaseLink):
    return w.link_cases(key, body)


@router.post("/cases/{key}/evaluate")
def evaluate(w: W, key: str, scenario: Scenario):
    return w.evaluate(key, scenario)


@router.post("/refresh")
def refresh(w: W, body: Refresh):
    return Synchronizer(w).refresh(body)


@router.get("/task-summary")
def task_summary(w: W, scope: Annotated[str | None, Query(pattern=SCOPE)] = None):
    return w.task_summary(scope)


@router.get("/tasks")
def tasks(w: W, status: Literal["open","snoozed","awaiting_evidence","closed_local","resolved_erp"] | None = None,
          scope: Annotated[str | None, Query(pattern=SCOPE)] = None, after: PageToken = None, limit: PageSize = 20,
          focus: Literal["active", "mine", "today", "due", "overdue", "unassigned", "with_draft"] | None = None,
          purpose: Literal["invoice", "approval", "supply", "promotion", "exception"] | None = None,
          priority: Literal["normal", "high"] | None = None,
          search: Annotated[str | None, Query(max_length=70)] = None,
          sort: Literal["id", "due_asc", "updated_desc", "priority_due"] = "id"):
    return w.task_list(
        status, scope, after, limit, focus,
        purpose=purpose, priority=priority, search=search, sort=sort,
    )


@router.post("/tasks")
def create_task(w: W, body: TaskCreate):
    return w.create_task(body)


@router.get("/tasks/{key}")
def task(w: W, key: str):
    return w.task_detail(key)


@router.patch("/tasks/{key}")
def change_task(w: W, key: str, body: TaskChange):
    return w.change_task(key, body)


@router.get("/tasks/{key}/assignees")
def assignees(w: W, key: str):
    return w.assignees(key)


@router.post("/tasks/{key}/notes")
def note(w: W, key: str, body: Note):
    return w.note(key, body)


@router.get("/tasks/{key}/draft")
def draft(w: W, key: str):
    return w.draft(key)


@router.post("/tasks/{key}/draft")
def create_draft(
    w: W, key: str,
    template_kind: Literal[
        "auto", "excess_approval", "shortage_supply", "cross_month_promotion", "standard",
    ] = "auto",
    regenerate: bool = False,
):
    return w.draft(key, create=True, template_kind=template_kind, regenerate=regenerate)


@router.patch("/tasks/{key}/draft")
def edit_draft(w: W, key: str, body: DraftChange):
    return w.change_draft(key, body)


@router.get("/tasks/{key}/draft/copy")
def copy_draft(w: W, key: str, revision: Annotated[int, Query(ge=1)]):
    return w.copy_draft(key, revision)


@router.get("/notices")
def notices(w: W, limit: PageSize = 20):
    return w.notices(limit)


@router.post("/notices/{key}/acknowledge")
def acknowledge(w: W, key: int):
    return w.acknowledge(key)


@router.post("/notices/acknowledge-all")
def acknowledge_all(w: W):
    return w.acknowledge_all()


@router.post("/reminders/run")
def reminders(w: W):
    return w.reminders()


@router.get("/policies")
def policies(w: W, scope: ScopeQuery):
    return w.policies(scope)


@router.post("/policies")
def publish_policy(w: W, body: PolicyInput):
    return w.policies(body.scope, body)

