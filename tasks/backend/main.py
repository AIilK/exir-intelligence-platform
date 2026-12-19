"""FastAPI application for EXIR Tasks (Port 8030)."""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

# Ensure tasks/backend is on sys.path when invoked from project root
_BACKEND_DIR = Path(__file__).resolve().parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

import ai_assistant
import auth_store
import config
from db import db_session, init_db, utc_now_iso
import exir_client
from seed import seed_if_empty
import service


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    db_path = getattr(app.state, "db_path", None) or config.DB_PATH
    app.state.db_path = db_path
    init_db(db_path)
    seed_if_empty(db_path)
    yield


app = FastAPI(title="EXIR Tasks API", version="1.0.0", lifespan=lifespan)
app.state.db_path = config.DB_PATH

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5200",
        "http://127.0.0.1:5200",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _db_path(request: Request) -> Path:
    return Path(getattr(request.app.state, "db_path", config.DB_PATH))


def get_current_user(request: Request) -> dict[str, Any]:
    token = request.cookies.get(config.COOKIE_NAME)
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
    with db_session(_db_path(request)) as conn:
        user = auth_store.get_user_by_session(conn, token)
    if not user:
        raise HTTPException(status_code=401, detail="نشست کاربری نامعتبر یا منقضی شده است")
    return user


def _handle_service_error(exc: service.ServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------

class LoginIn(BaseModel):
    username: str
    password: str


class UserCreateIn(BaseModel):
    username: str
    full_name: str
    password: str
    email: str = ""
    role: str = "member"
    department_id: int | None = None
    avatar_color: str = "#0D6E6E"


class UserUpdateIn(BaseModel):
    full_name: str | None = None
    email: str | None = None
    role: str | None = None
    department_id: int | None = None
    avatar_color: str | None = None
    is_active: bool | None = None
    password: str | None = None


class DeptUpdateIn(BaseModel):
    sla_default_hours: int


class StatusCreateIn(BaseModel):
    key: str | None = None
    name_fa: str
    category: str = "todo"
    color: str = "#64748B"
    wip_limit: int | None = None
    position: int | None = None
    is_initial: bool = False
    is_final: bool = False


class StatusUpdateIn(BaseModel):
    name_fa: str | None = None
    category: str | None = None
    color: str | None = None
    wip_limit: int | None = None
    position: int | None = None
    is_initial: bool | None = None
    is_final: bool | None = None


class TransitionCreateIn(BaseModel):
    from_status_id: int
    to_status_id: int
    name_fa: str | None = None
    required_role: str | None = None
    requires_approval: bool = False
    requires_comment: bool = False


class WorkItemCreateIn(BaseModel):
    department_id: int | None = None
    source_department_id: int | None = None
    status_id: int | None = None
    item_type: str = "task"
    parent_id: int | None = None
    title: str
    description: str = ""
    priority: str = "medium"
    assignee_id: int | None = None
    due_date_jalali: str | None = None
    due_date_iso: str | None = None
    start_date_jalali: str | None = None
    start_date_iso: str | None = None
    sla_hours: int | None = None
    labels: list[str] = []
    entity_type: str | None = None
    entity_id: str | None = None
    entity_title: str | None = None
    entity_meta: dict[str, Any] | str | None = None
    entity_meta_json: str | None = None
    entity_url: str | None = None


class WorkItemUpdateIn(BaseModel):
    title: str | None = None
    description: str | None = None
    priority: str | None = None
    item_type: str | None = None
    assignee_id: int | None = None
    parent_id: int | None = None
    due_date_jalali: str | None = None
    due_date_iso: str | None = None
    start_date_jalali: str | None = None
    start_date_iso: str | None = None
    sla_hours: int | None = None
    labels: list[str] | None = None
    position: int | None = None


class TransitionIn(BaseModel):
    to_status_id: int
    comment: str = ""


class ReorderIn(BaseModel):
    items: list[dict[str, Any]]


class ApprovalActionIn(BaseModel):
    note: str = ""


class ChecklistCreateIn(BaseModel):
    title: str
    assignee_id: int | None = None
    due_date_jalali: str | None = None


class ChecklistToggleIn(BaseModel):
    is_done: bool


class CommentCreateIn(BaseModel):
    body: str


class LinkCreateIn(BaseModel):
    target_id: int
    link_type: str = "relates_to"


class QuickCreateFromRecordIn(BaseModel):
    entity_type: str
    entity_id: str
    department_id: int | None = None
    title: str | None = None
    description: str | None = None
    priority: str | None = None
    item_type: str | None = None
    due_date_jalali: str | None = None
    assignee_id: int | None = None
    labels: list[str] | None = None


class RecurringCreateIn(BaseModel):
    department_id: int | None = None
    title: str
    description: str = ""
    item_type: str = "task"
    priority: str = "medium"
    assignee_id: int | None = None
    cadence: str = "monthly_jalali"
    day_of_month: int | None = None
    checklist: list[str] = []
    sla_hours: int = 48
    is_active: bool = True
    next_run_jalali: str | None = None


class RecurringUpdateIn(BaseModel):
    department_id: int | None = None
    title: str | None = None
    description: str | None = None
    item_type: str | None = None
    priority: str | None = None
    assignee_id: int | None = None
    cadence: str | None = None
    day_of_month: int | None = None
    checklist: list[str] | None = None
    sla_hours: int | None = None
    is_active: bool | None = None
    next_run_jalali: str | None = None


class AiChatIn(BaseModel):
    prompt: str


class RoutingGraphCreateIn(BaseModel):
    name_fa: str
    source_department_id: int | None = None
    target_department_id: int
    nodes: list[dict[str, Any]] = []
    is_active: bool = True


class RoutingGraphUpdateIn(BaseModel):
    name_fa: str | None = None
    source_department_id: int | None = None
    target_department_id: int | None = None
    nodes: list[dict[str, Any]] | None = None
    is_active: bool | None = None


class RouteAdvanceIn(BaseModel):
    action: str
    comment: str = ""
    priority: str | None = None
    due_date_jalali: str | None = None
    assignee_id: int | None = None


# ---------------------------------------------------------------------------
# Health & Auth Routes
# ---------------------------------------------------------------------------

@app.get("/api/tasks/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "exir-tasks"}


@app.post("/api/tasks/auth/login")
def login(payload: LoginIn, request: Request, response: Response) -> dict[str, Any]:
    with db_session(_db_path(request)) as conn:
        user = auth_store.authenticate_user(conn, payload.username, payload.password)
        if not user:
            raise HTTPException(status_code=401, detail="نام کاربری یا رمز عبور اشتباه است")
        token = auth_store.create_session(conn, int(user["id"]))

    response.set_cookie(
        key=config.COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=config.SESSION_TTL_DAYS * 86400,
        path="/",
    )
    return {"user": user}


@app.post("/api/tasks/auth/logout")
def logout(request: Request, response: Response) -> dict[str, bool]:
    token = request.cookies.get(config.COOKIE_NAME)
    with db_session(_db_path(request)) as conn:
        auth_store.delete_session(conn, token)
    response.delete_cookie(key=config.COOKIE_NAME, path="/")
    return {"ok": True}


@app.get("/api/tasks/auth/me")
def get_me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"user": user}


# ---------------------------------------------------------------------------
# Users & RBAC Routes
# ---------------------------------------------------------------------------

@app.get("/api/tasks/users")
def list_users(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    with db_session(_db_path(request)) as conn:
        rows = conn.execute(
            """
            SELECT u.*, d.key AS department_key, d.name_fa AS department_name_fa
            FROM users u
            LEFT JOIN departments d ON d.id = u.department_id
            ORDER BY u.id ASC
            """
        ).fetchall()
        return [auth_store.serialize_user(r) for r in rows]


@app.post("/api/tasks/users", status_code=201)
def create_user(
    payload: UserCreateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not auth_store.can_manage_users(user):
        raise HTTPException(status_code=403, detail="شما مجوز مدیریت کاربران را ندارید")
    if payload.role not in auth_store.ROLES:
        raise HTTPException(status_code=400, detail="نقش کاربری نامعتبر است")
    if len(payload.password) < 4:
        raise HTTPException(status_code=400, detail="رمز عبور باید حداقل ۴ کاراکتر باشد")

    uname = payload.username.strip()
    if not uname:
        raise HTTPException(status_code=400, detail="نام کاربری الزامی است")

    now_iso = utc_now_iso()
    with db_session(_db_path(request)) as conn:
        existing = conn.execute("SELECT id FROM users WHERE username = ?", (uname,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="این نام کاربری قبلاً ثبت شده است")
        cur = conn.execute(
            """
            INSERT INTO users
                (username, full_name, email, role, department_id, avatar_color, password_hash, auth_source, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'local', 1, ?, ?)
            """,
            (
                uname,
                payload.full_name.strip(),
                payload.email.strip(),
                payload.role,
                payload.department_id,
                payload.avatar_color,
                auth_store.hash_password(payload.password),
                now_iso,
                now_iso,
            ),
        )
        row = conn.execute(
            """
            SELECT u.*, d.key AS department_key, d.name_fa AS department_name_fa
            FROM users u
            LEFT JOIN departments d ON d.id = u.department_id
            WHERE u.id = ?
            """,
            (cur.lastrowid,),
        ).fetchone()
        return auth_store.serialize_user(row)


@app.patch("/api/tasks/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not auth_store.can_manage_users(user):
        raise HTTPException(status_code=403, detail="شما مجوز ویرایش کاربران را ندارید")

    data = payload.model_dump(exclude_unset=True)
    if "role" in data and data["role"] not in auth_store.ROLES:
        raise HTTPException(status_code=400, detail="نقش کاربری نامعتبر است")

    with db_session(_db_path(request)) as conn:
        existing = conn.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="کاربر یافت نشد")
        fields: list[str] = []
        vals: list[Any] = []
        for col in ("full_name", "email", "role", "department_id", "avatar_color"):
            if col in data:
                fields.append(f"{col} = ?")
                vals.append(data[col])
        if "is_active" in data:
            fields.append("is_active = ?")
            vals.append(1 if data["is_active"] else 0)
        if data.get("password"):
            fields.append("password_hash = ?")
            vals.append(auth_store.hash_password(data["password"]))

        if fields:
            fields.append("updated_at = ?")
            vals.append(utc_now_iso())
            vals.append(user_id)
            conn.execute(f"UPDATE users SET {', '.join(fields)} WHERE id = ?", vals)

        row = conn.execute(
            """
            SELECT u.*, d.key AS department_key, d.name_fa AS department_name_fa
            FROM users u
            LEFT JOIN departments d ON d.id = u.department_id
            WHERE u.id = ?
            """,
            (user_id,),
        ).fetchone()
        return auth_store.serialize_user(row)


# ---------------------------------------------------------------------------
# Departments & Workflows Routes
# ---------------------------------------------------------------------------

@app.get("/api/tasks/departments")
def list_departments(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    with db_session(_db_path(request)) as conn:
        return service.list_departments(conn)


@app.patch("/api/tasks/departments/{dept_id}")
def update_department(
    dept_id: int,
    payload: DeptUpdateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.update_department(conn, dept_id, payload.sla_default_hours, user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.get("/api/tasks/workflows/{department_id}")
def get_workflow(
    department_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.get_workflow_by_department(conn, department_id)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/workflows/{workflow_id}/statuses", status_code=201)
def add_workflow_status(
    workflow_id: int,
    payload: StatusCreateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.add_workflow_status(conn, workflow_id, payload.model_dump(), user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.patch("/api/tasks/workflows/statuses/{status_id}")
def update_workflow_status(
    status_id: int,
    payload: StatusUpdateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.update_workflow_status(
                conn, status_id, payload.model_dump(exclude_unset=True), user
            )
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.delete("/api/tasks/workflows/statuses/{status_id}", status_code=204)
def delete_workflow_status(
    status_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    try:
        with db_session(_db_path(request)) as conn:
            service.delete_workflow_status(conn, status_id, user)
            return Response(status_code=204)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/workflows/{workflow_id}/transitions", status_code=201)
def add_workflow_transition(
    workflow_id: int,
    payload: TransitionCreateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.add_workflow_transition(conn, workflow_id, payload.model_dump(), user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.delete("/api/tasks/workflows/transitions/{transition_id}", status_code=204)
def delete_workflow_transition(
    transition_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    try:
        with db_session(_db_path(request)) as conn:
            service.delete_workflow_transition(conn, transition_id, user)
            return Response(status_code=204)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


# ---------------------------------------------------------------------------
# Work Items Routes
# ---------------------------------------------------------------------------

@app.get("/api/tasks/items")
def list_items(
    request: Request,
    department_id: int | None = None,
    status_id: int | None = None,
    status_key: str | None = None,
    item_type: str | None = None,
    priority: str | None = None,
    assignee_id: int | None = None,
    parent_id: int | None = None,
    epic_id: int | None = None,
    label: str | None = None,
    sla_status: str | None = None,
    approval_status: str | None = None,
    search: str | None = None,
    overdue_only: bool = False,
    sort_by: str = "position",
    sort_dir: str = "asc",
    user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    filters = {
        "department_id": department_id,
        "status_id": status_id,
        "status_key": status_key,
        "item_type": item_type,
        "priority": priority,
        "assignee_id": assignee_id,
        "parent_id": parent_id,
        "epic_id": epic_id,
        "label": label,
        "sla_status": sla_status,
        "approval_status": approval_status,
        "search": search,
        "overdue_only": overdue_only,
        "sort_by": sort_by,
        "sort_dir": sort_dir,
    }
    with db_session(_db_path(request)) as conn:
        return service.list_work_items(conn, filters, user=user)


@app.post("/api/tasks/items", status_code=201)
def create_item(
    payload: WorkItemCreateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.create_work_item(conn, payload.model_dump(), user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/items/reorder")
def reorder_items(
    payload: ReorderIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.reorder_work_items(conn, payload.items, user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.get("/api/tasks/items/{item_id}")
def get_item(
    item_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.get_work_item(conn, item_id, user=user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.patch("/api/tasks/items/{item_id}")
def update_item(
    item_id: int,
    payload: WorkItemUpdateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.update_work_item(
                conn, item_id, payload.model_dump(exclude_unset=True), user
            )
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.delete("/api/tasks/items/{item_id}", status_code=204)
def delete_item(
    item_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    try:
        with db_session(_db_path(request)) as conn:
            service.delete_work_item(conn, item_id, user)
            return Response(status_code=204)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/items/{item_id}/transition")
def transition_item(
    item_id: int,
    payload: TransitionIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.transition_work_item(conn, item_id, payload.to_status_id, payload.comment, user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/items/{item_id}/approve")
def approve_item(
    item_id: int,
    payload: ApprovalActionIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.approve_work_item(conn, item_id, payload.note, user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/items/{item_id}/reject")
def reject_item(
    item_id: int,
    payload: ApprovalActionIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.reject_work_item(conn, item_id, payload.note, user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


# ---------------------------------------------------------------------------
# Sub-resources: Checklists, Comments, Attachments, Watchers, Links
# ---------------------------------------------------------------------------

@app.post("/api/tasks/items/{item_id}/checklists", status_code=201)
def add_checklist(
    item_id: int,
    payload: ChecklistCreateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.add_checklist_item(conn, item_id, payload.model_dump(), user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.patch("/api/tasks/checklists/{checklist_id}")
def toggle_checklist(
    checklist_id: int,
    payload: ChecklistToggleIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.toggle_checklist_item(conn, checklist_id, payload.is_done, user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.delete("/api/tasks/checklists/{checklist_id}", status_code=204)
def delete_checklist(
    checklist_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    try:
        with db_session(_db_path(request)) as conn:
            service.delete_checklist_item(conn, checklist_id, user)
            return Response(status_code=204)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/items/{item_id}/comments", status_code=201)
def add_comment(
    item_id: int,
    payload: CommentCreateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.add_comment(conn, item_id, payload.body, user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/items/{item_id}/attachments", status_code=201)
async def upload_attachment(
    item_id: int,
    request: Request,
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    data = await file.read()
    try:
        with db_session(_db_path(request)) as conn:
            return service.save_attachment(
                conn, item_id, file.filename or "upload.bin", file.content_type, data, user
            )
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.get("/api/tasks/attachments/{attachment_id}")
def download_attachment(
    attachment_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> FileResponse:
    try:
        with db_session(_db_path(request)) as conn:
            meta, path = service.get_attachment(conn, attachment_id)
        return FileResponse(
            path=path,
            filename=meta["filename"],
            media_type=meta.get("content_type") or "application/octet-stream",
        )
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/items/{item_id}/watch")
def toggle_watch(
    item_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.toggle_watcher(conn, item_id, user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/items/{item_id}/links", status_code=201)
def add_link(
    item_id: int,
    payload: LinkCreateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.add_link(conn, item_id, payload.target_id, payload.link_type, user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.delete("/api/tasks/links/{link_id}", status_code=204)
def delete_link(
    link_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    try:
        with db_session(_db_path(request)) as conn:
            service.delete_link(conn, link_id, user)
            return Response(status_code=204)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


# ---------------------------------------------------------------------------
# Approvals, Live EXIR Records, Recurring, Dashboard, Notifications, AI
# ---------------------------------------------------------------------------

@app.get("/api/tasks/approvals")
def list_approvals(
    request: Request,
    status: str | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    with db_session(_db_path(request)) as conn:
        return service.list_approvals(conn, status_filter=status)


@app.get("/api/tasks/exir-records")
def list_exir_records(
    category: str | None = None,
    q: str | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    return exir_client.list_live_records(category=category, q=q)


@app.post("/api/tasks/quick-create-from-record", status_code=201)
def quick_create_from_record(
    payload: QuickCreateFromRecordIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    overrides = payload.model_dump(exclude={"entity_type", "entity_id"}, exclude_none=True)
    try:
        with db_session(_db_path(request)) as conn:
            return service.quick_create_from_record(
                conn, payload.entity_type, payload.entity_id, overrides, user
            )
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.get("/api/tasks/recurring")
def list_recurring(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    with db_session(_db_path(request)) as conn:
        return service.list_recurring_templates(conn)


@app.post("/api/tasks/recurring", status_code=201)
def create_recurring(
    payload: RecurringCreateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.create_recurring_template(conn, payload.model_dump(), user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.patch("/api/tasks/recurring/{template_id}")
def update_recurring(
    template_id: int,
    payload: RecurringUpdateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.update_recurring_template(
                conn, template_id, payload.model_dump(exclude_unset=True), user
            )
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/recurring/run-due")
def run_due_recurring(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.run_due_recurring_templates(conn, user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/recurring/{template_id}/run")
def run_recurring(
    template_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.run_recurring_template(conn, template_id, user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.get("/api/tasks/dashboard")
def get_dashboard(
    request: Request,
    department_id: int | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    with db_session(_db_path(request)) as conn:
        return service.get_dashboard(conn, department_id=department_id)


@app.get("/api/tasks/notifications")
def list_notifications(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    with db_session(_db_path(request)) as conn:
        return service.list_notifications(conn, int(user["id"]))


@app.post("/api/tasks/notifications/read-all")
def mark_all_notifications_read(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    with db_session(_db_path(request)) as conn:
        return service.mark_all_notifications_read(conn, int(user["id"]))


@app.post("/api/tasks/notifications/{notif_id}/read")
def mark_notification_read(
    notif_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.mark_notification_read(conn, notif_id, int(user["id"]))
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/ai/chat")
def ai_chat(
    payload: AiChatIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return ai_assistant.handle_ai_query(payload.prompt, user, db_path=_db_path(request))
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.post("/api/tasks/items/{item_id}/route-advance")
def route_advance_item(
    item_id: int,
    payload: RouteAdvanceIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.route_advance_item(
                conn, item_id, payload.model_dump(exclude_unset=True), user
            )
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.get("/api/tasks/routing-graphs")
def list_routing_graphs(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    with db_session(_db_path(request)) as conn:
        return service.list_routing_graphs(conn)


@app.post("/api/tasks/routing-graphs", status_code=201)
def create_routing_graph(
    payload: RoutingGraphCreateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.create_routing_graph(conn, payload.model_dump(), user)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.put("/api/tasks/routing-graphs/{graph_id}")
def update_routing_graph(
    graph_id: int,
    payload: RoutingGraphUpdateIn,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        with db_session(_db_path(request)) as conn:
            return service.update_routing_graph(
                conn, graph_id, payload.model_dump(exclude_unset=True), user
            )
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.delete("/api/tasks/routing-graphs/{graph_id}", status_code=204)
def delete_routing_graph(
    graph_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    try:
        with db_session(_db_path(request)) as conn:
            service.delete_routing_graph(conn, graph_id, user)
            return Response(status_code=204)
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.get("/api/tasks/chat/contacts")
def list_chat_contacts(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    with db_session(_db_path(request)) as conn:
        return service.list_chat_contacts(conn, int(user["id"]))


@app.get("/api/tasks/chat/messages")
def list_chat_messages(
    peer_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    with db_session(_db_path(request)) as conn:
        return service.list_chat_messages(conn, int(user["id"]), peer_id)


@app.post("/api/tasks/chat/messages", status_code=201)
async def send_chat_message(
    request: Request,
    recipient_id: int = Form(...),
    msg_type: str = Form("text"),
    body: str = Form(""),
    file: UploadFile | None = File(None),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    data: bytes | None = None
    fname: str | None = None
    ctype: str | None = None
    if file is not None:
        data = await file.read()
        fname = file.filename
        ctype = file.content_type
    try:
        with db_session(_db_path(request)) as conn:
            return service.send_chat_message(
                conn,
                int(user["id"]),
                recipient_id,
                msg_type,
                body,
                filename=fname,
                content_type=ctype,
                data=data,
            )
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.get("/api/tasks/chat/files/{msg_id}")
def get_chat_file(
    msg_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> FileResponse:
    try:
        with db_session(_db_path(request)) as conn:
            meta, path = service.get_chat_file(conn, msg_id, int(user["id"]))
        return FileResponse(
            path=path,
            filename=meta.get("file_name") or "file",
            media_type=meta.get("content_type") or "application/octet-stream",
        )
    except service.ServiceError as exc:
        raise _handle_service_error(exc)


@app.get("/api/tasks/chat/unread-count")
def get_chat_unread_count(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, int]:
    with db_session(_db_path(request)) as conn:
        return service.get_chat_unread_count(conn, int(user["id"]))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=config.PORT)
