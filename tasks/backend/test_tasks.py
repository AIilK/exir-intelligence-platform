"""Comprehensive pytest suite for EXIR Tasks backend."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import config
import service
from db import db_session, init_db
from seed import seed_if_empty
from main import app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_tasks.db"
    upload_dir = tmp_path / "uploads"
    chat_upload_dir = tmp_path / "chat_uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    chat_upload_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(config, "DB_PATH", db_file)
    monkeypatch.setattr(config, "UPLOAD_DIR", upload_dir)
    monkeypatch.setattr(config, "CHAT_UPLOAD_DIR", chat_upload_dir)
    monkeypatch.setattr(service, "UPLOAD_DIR", upload_dir)
    monkeypatch.setattr(service, "CHAT_UPLOAD_DIR", chat_upload_dir)

    app.state.db_path = db_file
    init_db(db_file)
    seed_if_empty(db_file)

    with TestClient(app) as tc:
        yield tc


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> dict:
    res = client.post("/api/tasks/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["user"]


def test_health_and_auth_rbac(client: TestClient):
    r_health = client.get("/api/tasks/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    # Unauthenticated blocked
    assert client.get("/api/tasks/items").status_code == 401

    # Wrong password rejected
    assert client.post("/api/tasks/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401

    # Login as admin
    admin_user = _login(client, "admin", "admin123")
    assert admin_user["username"] == "admin"
    assert client.get("/api/tasks/auth/me").status_code == 200

    # Create a viewer user
    depts = client.get("/api/tasks/departments").json()
    fin_id = next(d["id"] for d in depts if d["key"] == "FIN")

    r_viewer = client.post(
        "/api/tasks/users",
        json={
            "username": "viewer1",
            "full_name": "مشاهده‌گر تست",
            "password": "pass1234",
            "role": "viewer",
            "department_id": fin_id,
        },
    )
    assert r_viewer.status_code == 201, r_viewer.text

    # Switch to viewer and verify RBAC restrictions
    _login(client, "viewer1", "pass1234")
    r_create = client.post(
        "/api/tasks/items",
        json={"department_id": fin_id, "title": "تست عدم دسترسی"},
    )
    assert r_create.status_code == 403

    r_create_user = client.post(
        "/api/tasks/users",
        json={"username": "u2", "full_name": "U2", "password": "pass1234", "role": "member"},
    )
    assert r_create_user.status_code == 403


def test_work_item_crud_hierarchy_and_filters(client: TestClient):
    _login(client, "admin", "admin123")
    depts = client.get("/api/tasks/departments").json()
    fin_id = next(d["id"] for d in depts if d["key"] == "FIN")

    # Create Epic
    r_epic = client.post(
        "/api/tasks/items",
        json={
            "department_id": fin_id,
            "item_type": "epic",
            "title": "اپیک بستن حساب‌های آذر ۱۴۰۵",
            "priority": "high",
            "due_date_jalali": "1405/09/30",
            "labels": ["بستن_ماه", "مالی"],
        },
    )
    assert r_epic.status_code == 201, r_epic.text
    epic = r_epic.json()
    assert epic["key"].startswith("FIN-")
    assert epic["due_date_iso"] == "2026-12-21"

    # Create Child Task
    r_task = client.post(
        "/api/tasks/items",
        json={
            "department_id": fin_id,
            "item_type": "task",
            "parent_id": epic["id"],
            "title": "کنترل اسناد تنخواه",
            "priority": "critical",
            "due_date_jalali": "1405/09/25",
        },
    )
    assert r_task.status_code == 201
    task = r_task.json()
    assert task["parent"]["id"] == epic["id"]

    # Create Subtask
    r_sub = client.post(
        "/api/tasks/items",
        json={
            "item_type": "subtask",
            "parent_id": task["id"],
            "title": "تطبیق فاکتورهای پیک",
            "priority": "medium",
        },
    )
    assert r_sub.status_code == 201

    # Verify hierarchy on GET
    task_detail = client.get(f"/api/tasks/items/{task['id']}").json()
    assert len(task_detail["subtasks"]) == 1
    assert task_detail["subtasks"][0]["title"] == "تطبیق فاکتورهای پیک"

    # Update & Filter
    r_upd = client.patch(
        f"/api/tasks/items/{task['id']}",
        json={"title": "کنترل اسناد تنخواه (اصلاحی)", "priority": "high"},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["title"] == "کنترل اسناد تنخواه (اصلاحی)"

    filtered = client.get(f"/api/tasks/items?department_id={fin_id}&search=تنخواه").json()
    assert any(i["id"] == task["id"] for i in filtered)

    # Reorder
    r_reord = client.post("/api/tasks/items/reorder", json={"items": [{"id": task["id"], "position": 0}]})
    assert r_reord.status_code == 200
    assert r_reord.json()["updated"] == 1

    # Delete subtask
    assert client.delete(f"/api/tasks/items/{r_sub.json()['id']}").status_code == 204


def test_workflow_transitions_and_approval_gates(client: TestClient):
    _login(client, "admin", "admin123")
    depts = client.get("/api/tasks/departments").json()
    fin_id = next(d["id"] for d in depts if d["key"] == "FIN")
    wf = client.get(f"/api/tasks/workflows/{fin_id}").json()

    st_by_key = {s["key"]: s for s in wf["statuses"]}
    prog_id = st_by_key["in_progress"]["id"]
    appr_id = st_by_key["approval"]["id"]
    done_id = st_by_key["done"]["id"]

    # Create item in FIN -> auto-enters approval stage via FIN routing graph
    item = client.post(
        "/api/tasks/items",
        json={"department_id": fin_id, "title": "تست گردش‌کار مالی", "priority": "high"},
    ).json()
    assert item["status_id"] == appr_id
    assert item["approval_status"] == "pending"

    # Invalid direct jump approval -> done
    r_bad = client.post(f"/api/tasks/items/{item['id']}/transition", json={"to_status_id": done_id})
    assert r_bad.status_code == 400

    # Member cannot move unapproved item from approval -> in_progress
    _login(client, "niloofar.hyb", "exir1234")
    r_member_prog = client.post(f"/api/tasks/items/{item['id']}/transition", json={"to_status_id": prog_id})
    assert r_member_prog.status_code == 403

    # Dept manager (nowroozi) approves via /approve, then transitions to in_progress and done
    _login(client, "nowroozi", "exir1234")
    r_approved = client.post(f"/api/tasks/items/{item['id']}/approve", json={"note": "تایید شد"})
    assert r_approved.status_code == 200
    assert r_approved.json()["approval_status"] == "approved"

    r_prog = client.post(f"/api/tasks/items/{item['id']}/transition", json={"to_status_id": prog_id})
    assert r_prog.status_code == 200
    assert r_prog.json()["status_key"] == "in_progress"

    r_done = client.post(f"/api/tasks/items/{item['id']}/transition", json={"to_status_id": done_id})
    assert r_done.status_code == 200
    assert r_done.json()["status_key"] == "done"
    assert r_done.json()["completed_at"] is not None


def test_checklists_comments_mentions_attachments_watchers_links(client: TestClient):
    _login(client, "admin", "admin123")
    items = client.get("/api/tasks/items").json()
    item_id = items[0]["id"]
    other_id = items[1]["id"]

    # Checklist
    chk = client.post(f"/api/tasks/items/{item_id}/checklists", json={"title": "بررسی امضا"}).json()
    assert chk["is_done"] is False
    chk_toggled = client.patch(f"/api/tasks/checklists/{chk['id']}", json={"is_done": True}).json()
    assert chk_toggled["is_done"] is True
    assert client.delete(f"/api/tasks/checklists/{chk['id']}").status_code == 204

    # Comment with @mention
    cmt = client.post(
        f"/api/tasks/items/{item_id}/comments",
        json={"body": "لطفاً @nowroozi بررسی بفرمایید"},
    ).json()
    assert "nowroozi" in cmt["mentions"]

    # Watcher toggle
    w1 = client.post(f"/api/tasks/items/{item_id}/watch").json()
    assert isinstance(w1["watching"], bool)

    # Attachment upload & download
    att = client.post(
        f"/api/tasks/items/{item_id}/attachments",
        files={"file": ("report.txt", b"EXIR test attachment", "text/plain")},
    ).json()
    assert att["filename"] == "report.txt"
    dl = client.get(f"/api/tasks/attachments/{att['id']}")
    assert dl.status_code == 200
    assert dl.content == b"EXIR test attachment"

    # Link
    lnk = client.post(
        f"/api/tasks/items/{item_id}/links",
        json={"target_id": other_id, "link_type": "relates_to"},
    ).json()
    assert lnk["target_id"] == other_id
    assert client.delete(f"/api/tasks/links/{lnk['id']}").status_code == 204


def test_sla_evaluation_and_auto_escalation(client: TestClient):
    _login(client, "admin", "admin123")
    depts = client.get("/api/tasks/departments").json()
    fin_id = next(d["id"] for d in depts if d["key"] == "FIN")

    item = client.post(
        "/api/tasks/items",
        json={"department_id": fin_id, "title": "چک برگشتی فوری SLA", "priority": "critical", "sla_hours": 1},
    ).json()

    # Force sla_due_at into the past
    past_iso = (datetime.now(timezone.utc) - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db_session(app.state.db_path) as conn:
        conn.execute("UPDATE work_items SET sla_due_at = ? WHERE id = ?", (past_iso, item["id"]))

    # Dashboard triggers evaluate_slas
    dash = client.get("/api/tasks/dashboard").json()
    assert dash["kpis"]["sla_breached"] >= 1

    updated = client.get(f"/api/tasks/items/{item['id']}").json()
    assert updated["sla_status"] == "breached"
    assert updated["escalated_to_id"] is not None


def test_live_exir_record_quick_create(client: TestClient):
    _login(client, "admin", "admin123")
    records = client.get("/api/tasks/exir-records").json()
    assert len(records) >= 5

    rec = records[0]
    r = client.post(
        "/api/tasks/quick-create-from-record",
        json={"entity_type": rec["entity_type"], "entity_id": rec["entity_id"]},
    )
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["entity_id"] == rec["entity_id"]
    assert created["entity_type"] == rec["entity_type"]


def test_recurring_jalali_runner(client: TestClient):
    _login(client, "admin", "admin123")
    templates = client.get("/api/tasks/recurring").json()
    assert len(templates) >= 3

    tpl = templates[0]
    r_run = client.post(f"/api/tasks/recurring/{tpl['id']}/run")
    assert r_run.status_code == 200, r_run.text
    created = r_run.json()
    assert tpl["title"] in created["title"]
    assert len(created["checklists"]) == len(tpl["checklist"])


def test_dashboard_and_ai_assistant(client: TestClient):
    _login(client, "admin", "admin123")

    dash = client.get("/api/tasks/dashboard").json()
    for key in ("kpis", "by_department", "by_status", "team_workload", "bottleneck_stages", "recent_activity"):
        assert key in dash

    # AI Task Creation in Persian
    r_create = client.post(
        "/api/tasks/ai/chat",
        json={"prompt": "ایجاد تسک فوری برای مالی تا پنجشنبه بررسی مغایرت شاپرکی"},
    )
    assert r_create.status_code == 200, r_create.text
    ai_c = r_create.json()
    assert ai_c["intent"] == "create_task"
    assert ai_c["created_item"] is not None
    assert ai_c["created_item"]["department_key"] == "FIN"
    assert ai_c["created_item"]["priority"] == "critical"
    assert ai_c["created_item"]["title"] == "بررسی مغایرت شاپرکی"

    r_create2 = client.post(
        "/api/tasks/ai/chat",
        json={"prompt": "یک تسک فوری برای مالی بساز تا مغایرت بانک سپه رو تا فردا بررسی کنه"},
    )
    assert r_create2.status_code == 200, r_create2.text
    ai_c2 = r_create2.json()
    assert ai_c2["created_item"]["priority"] == "critical"
    assert ai_c2["created_item"]["title"] == "مغایرت بانک سپه رو بررسی کنه"
    assert "بحرانی" in ai_c2["answer"]
    assert "`" not in ai_c2["answer"]

    # AI Queries
    for prompt, expected_intent in [
        ("تسک‌های معوق مالی و وصول چیه؟", "overdue_query"),
        ("تاییدیه‌های منتظر من", "approvals_query"),
        ("گزارش SLA", "sla_query"),
        ("خلاصه عملکرد امروز", "summary_query"),
    ]:
        r_q = client.post("/api/tasks/ai/chat", json={"prompt": prompt})
        assert r_q.status_code == 200
        assert r_q.json()["intent"] == expected_intent
        assert len(r_q.json()["answer"]) > 10


def test_eight_departments_and_workflow_order(client: TestClient):
    _login(client, "admin", "admin123")
    depts = client.get("/api/tasks/departments").json()
    dept_keys = {d["key"] for d in depts}
    assert dept_keys == {"FIN", "HYB", "B2B", "MKT", "COL", "MRP", "AI", "HR"}

    ai_id = next(d["id"] for d in depts if d["key"] == "AI")
    wf = client.get(f"/api/tasks/workflows/{ai_id}").json()
    status_names = [s["name_fa"] for s in wf["statuses"]]
    assert status_names == ["ثبت شده", "در انتظار تایید و ارجاع", "در حال انجام", "تکمیل شده"]


def test_cross_department_sales_to_ai_routing_loop(client: TestClient):
    _login(client, "admin", "admin123")
    depts = client.get("/api/tasks/departments").json()
    hyb_id = next(d["id"] for d in depts if d["key"] == "HYB")
    ai_id = next(d["id"] for d in depts if d["key"] == "AI")
    users = client.get("/api/tasks/users").json()
    u_by_name = {u["username"]: u for u in users}

    # 1. niloofar.hyb creates task for AI -> starts in approval with rahnama
    _login(client, "niloofar.hyb", "exir1234")
    created = client.post(
        "/api/tasks/items",
        json={
            "source_department_id": hyb_id,
            "department_id": ai_id,
            "title": "اتوماسیون گزارش فروش هیبرید",
            "priority": "medium",
        },
    ).json()
    assert created["status_key"] == "approval"
    assert created["current_approver_id"] == u_by_name["rahnama"]["id"]
    assert created["assignee_id"] is None

    # Wrong approver cannot advance
    r_wrong = client.post(f"/api/tasks/items/{created['id']}/route-advance", json={"action": "approve"})
    assert r_wrong.status_code == 403

    # 2. rahnama approves and sets priority -> advances to saberi
    _login(client, "rahnama", "exir1234")
    step1 = client.post(
        f"/api/tasks/items/{created['id']}/route-advance",
        json={"action": "approve", "priority": "critical", "comment": "اولویت بحرانی تایید شد"},
    ).json()
    assert step1["priority"] == "critical"
    assert step1["current_approver_id"] == u_by_name["saberi"]["id"]

    # 3. saberi approves -> advances to s.mazaheri
    _login(client, "saberi", "exir1234")
    step2 = client.post(
        f"/api/tasks/items/{created['id']}/route-advance",
        json={"action": "approve"},
    ).json()
    assert step2["current_approver_id"] == u_by_name["s.mazaheri"]["id"]

    # 4. s.mazaheri approves, sets deadline, assigns ali.ai -> moves to in_progress
    _login(client, "s.mazaheri", "exir1234")
    step3 = client.post(
        f"/api/tasks/items/{created['id']}/route-advance",
        json={
            "action": "approve",
            "due_date_jalali": "1405/10/10",
            "assignee_id": u_by_name["ali.ai"]["id"],
        },
    ).json()
    assert step3["status_key"] == "in_progress"
    assert step3["assignee_id"] == u_by_name["ali.ai"]["id"]
    assert step3["due_date_jalali"] == "1405/10/10"
    assert step3["current_approver_id"] is None

    # 5. Toggle saberi OFF in HYB->AI graph and verify direct jump rahnama -> s.mazaheri
    _login(client, "admin", "admin123")
    graphs = client.get("/api/tasks/routing-graphs").json()
    hyb_ai = next(g for g in graphs if g["source_department_id"] == hyb_id and g["target_department_id"] == ai_id)
    updated_nodes = []
    for n in hyb_ai["nodes"]:
        nc = dict(n)
        if nc.get("role_type") == "approve_intermediate":
            nc["enabled"] = False
        updated_nodes.append(nc)
    r_upd = client.put(f"/api/tasks/routing-graphs/{hyb_ai['id']}", json={"nodes": updated_nodes})
    assert r_upd.status_code == 200

    _login(client, "niloofar.hyb", "exir1234")
    created2 = client.post(
        "/api/tasks/items",
        json={"source_department_id": hyb_id, "department_id": ai_id, "title": "تست مسیر بدون صابری"},
    ).json()
    _login(client, "rahnama", "exir1234")
    step_skip = client.post(
        f"/api/tasks/items/{created2['id']}/route-advance",
        json={"action": "approve", "priority": "high"},
    ).json()
    assert step_skip["current_approver_id"] == u_by_name["s.mazaheri"]["id"]


def test_role_based_field_permissions(client: TestClient):
    _login(client, "admin", "admin123")
    depts = client.get("/api/tasks/departments").json()
    hyb_id = next(d["id"] for d in depts if d["key"] == "HYB")
    ai_id = next(d["id"] for d in depts if d["key"] == "AI")
    users = client.get("/api/tasks/users").json()
    u_by_name = {u["username"]: u for u in users}

    _login(client, "niloofar.hyb", "exir1234")
    item = client.post(
        "/api/tasks/items",
        json={"source_department_id": hyb_id, "department_id": ai_id, "title": "تست دسترسی فیلدها"},
    ).json()

    # Member cannot change priority, deadline, or assignee
    assert client.patch(f"/api/tasks/items/{item['id']}", json={"priority": "critical"}).status_code == 403
    assert client.patch(f"/api/tasks/items/{item['id']}", json={"due_date_jalali": "1405/10/15"}).status_code == 403
    assert client.patch(f"/api/tasks/items/{item['id']}", json={"assignee_id": u_by_name["ali.ai"]["id"]}).status_code == 403

    # Source manager (rahnama) can change priority, cannot change AI deadline
    _login(client, "rahnama", "exir1234")
    assert client.patch(f"/api/tasks/items/{item['id']}", json={"priority": "high"}).status_code == 200
    assert client.patch(f"/api/tasks/items/{item['id']}", json={"due_date_jalali": "1405/10/15"}).status_code == 403

    # Target manager (s.mazaheri) can change deadline and assign AI member, cannot assign HYB member
    _login(client, "s.mazaheri", "exir1234")
    assert client.patch(f"/api/tasks/items/{item['id']}", json={"due_date_jalali": "1405/10/15"}).status_code == 200
    assert client.patch(f"/api/tasks/items/{item['id']}", json={"assignee_id": u_by_name["sara.ai"]["id"]}).status_code == 200
    assert client.patch(f"/api/tasks/items/{item['id']}", json={"assignee_id": u_by_name["niloofar.hyb"]["id"]}).status_code == 400


def test_team_chat_messages_and_uploads(client: TestClient):
    _login(client, "admin", "admin123")
    users = client.get("/api/tasks/users").json()
    ali = next(u for u in users if u["username"] == "ali.ai")
    niloofar = next(u for u in users if u["username"] == "niloofar.hyb")

    _login(client, "niloofar.hyb", "exir1234")
    contacts = client.get("/api/tasks/chat/contacts").json()
    assert any(c["id"] == ali["id"] for c in contacts)

    # Send text message
    m1 = client.post(
        "/api/tasks/chat/messages",
        data={"recipient_id": str(ali["id"]), "msg_type": "text", "body": "سلام علی جان، وضعیت تسک چطوره؟"},
    )
    assert m1.status_code == 201, m1.text

    # Send voice/file message
    m2 = client.post(
        "/api/tasks/chat/messages",
        data={"recipient_id": str(ali["id"]), "msg_type": "voice", "body": "پیام صوتی"},
        files={"file": ("voice.webm", b"WEBM_AUDIO_BYTES", "audio/webm")},
    )
    assert m2.status_code == 201, m2.text
    msg_id = m2.json()["id"]

    # ali.ai sees unread count, reads messages (marks read), and downloads voice file
    _login(client, "ali.ai", "exir1234")
    unread = client.get("/api/tasks/chat/unread-count").json()["unread"]
    assert unread >= 2

    msgs = client.get(f"/api/tasks/chat/messages?peer_id={niloofar['id']}").json()
    assert any(m["id"] == msg_id for m in msgs)

    r_file = client.get(f"/api/tasks/chat/files/{msg_id}")
    assert r_file.status_code == 200
    assert r_file.content == b"WEBM_AUDIO_BYTES"
