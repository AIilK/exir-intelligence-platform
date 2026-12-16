"""Loopback-only Stage 20 browser evaluation with disposable synthetic state."""

import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import time
import traceback
from urllib.parse import urlparse
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
ROUTE = "/operations/hybrid"
API = "/api/v1/p02"
OPENER = build_opener(ProxyHandler({}))


class ServiceStartupError(RuntimeError):
    def __init__(self, category):
        self.category = category
        super().__init__(category)


def available_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_http(process, url):
    category = "loopback_readiness_timeout"
    for _ in range(120):
        if process.poll() is not None:
            raise ServiceStartupError("service_exited_before_readiness")
        try:
            with OPENER.open(url, timeout=1) as response:
                if response.status == 200:
                    return
        except HTTPError:
            category = "readiness_http_rejected"
        except OSError:
            category = "loopback_readiness_timeout"
        time.sleep(.25)
    raise ServiceStartupError(category)


@contextmanager
def process(args, directory, environment, url, graceful=False):
    stdin = subprocess.PIPE if graceful else subprocess.DEVNULL
    with subprocess.Popen(args, cwd=directory, env=environment, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, stdin=stdin) as child:
        try:
            wait_http(child, url)
            yield
        finally:
            if graceful and child.poll() is None:
                # EOF asks the real Uvicorn process to finish and release SQLite.
                child.stdin.close()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            if child.poll() is None:
                if os.name == "nt":
                    # The Windows venv executable launches a separate Python process.
                    subprocess.run(["taskkill.exe", "/PID", str(child.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                else:
                    child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


@contextmanager
def isolated_fixture():
    backend_port, ui_port = available_port(), available_port()
    while backend_port == ui_port:
        ui_port = available_port()
    backend, ui = f"http://127.0.0.1:{backend_port}", f"http://127.0.0.1:{ui_port}"
    passwords = {role: secrets.token_urlsafe(27) for role in ("hybrid", "finance")}
    with tempfile.TemporaryDirectory(prefix="exir-p02-stage20-") as directory, ExitStack() as stack:
        state = Path(directory)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("P02_", "VITE_"))}
        env.update(
            P02_MODE="fixture", AUTH_ENABLED="true", P02_ISOLATED_PROXY="1", FINANCE_API=backend,
            UNIFIED_PORT=str(ui_port), P02_ALLOWED_ORIGINS=ui,
            DATABASE_URL="sqlite:///" + (state / "auth.sqlite3").as_posix(),
            P02_EVAL_AUTH_DB=str(state / "auth.sqlite3"),
            P02_DATABASE=str(state / "workspace.sqlite3"), P02_GRANTS=str(state / "grants.json"),
        )
        for flag in ("UI", "FIXTURE", "WORKFLOW", "REMINDERS", "APPROVAL_ROUTING", "APPROVAL_NOTICES",
                     "EXACT_LINES", "PHYSICAL_LOGISTICS", "CROSS_ERP", "PROMOTION"):
            env[f"P02_{flag}_ENABLED"] = "1"
        for flag in ("SOURCE", "BACKGROUND", "KARAMAD", "APPROVAL_EVIDENCE", "RAHKARAN", "EXTERNAL_AI"):
            env[f"P02_{flag}_ENABLED"] = "0"
        # Feed generated fixture passwords via stdin into the existing initialization routine.
        setup = "import json,sys; from app import p02_evaluation as p; passwords=iter(json.load(sys.stdin)); p.getpass=lambda _:next(passwords); p.initialize_identities()"
        subprocess.run([str(PYTHON), "-B", "-c", setup], cwd=ROOT / "backend", env=env,
                       input=json.dumps(list(passwords.values())), text=True, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        stack.enter_context(process(python_server("app.p02_evaluation:app", backend_port),
                                    ROOT / "backend", env, backend + "/api/v1/auth/status", graceful=True))
        stack.enter_context(process(["node", "server.mjs"], ROOT / "unified", env, ui + ROUTE))
        print(f"Fixture loopback ports: Unified {ui_port}, Finance {backend_port}", flush=True)
        yield ui, state, passwords


def python_server(target, port):
    start = """
import sys
from threading import Thread
import uvicorn

config = uvicorn.Config(sys.argv[1], host="127.0.0.1", port=int(sys.argv[2]),
                        proxy_headers=False, access_log=False)
server = uvicorn.Server(config)

def wait_for_exit():
    sys.stdin.read()
    server.should_exit = True

Thread(target=wait_for_exit, daemon=True).start()
server.run()
"""
    return [str(PYTHON), "-B", "-c", start, target, str(port)]


class Observation:
    def __init__(self):
        self.failures = {}
        self.errors = 0
        self.console = {}
        self.outside = 0
        self.calls = {}
        self.matrix = {}

    def context(self, browser, base, **kwargs):
        context = browser.new_context(**kwargs)

        def network(route):
            target = urlparse(route.request.url)
            if f"{target.scheme}://{target.netloc}" != base:
                self.outside += 1
                route.abort()
            else:
                route.continue_()

        def response(res):
            path = urlparse(res.url).path
            path = re.sub(r"(?<=/tasks/)[0-9a-f]{32}(?=/|$)", ":task", path)
            path = re.sub(r"(?<=/notices/)\d+(?=/|$)", ":notice", path)
            if path.startswith("/api/"):
                self.calls[path] = self.calls.get(path, 0) + 1
                if res.status >= 400:
                    key = f"{res.status} {path}"
                    self.failures[key] = self.failures.get(key, 0) + 1

        context.route("**/*", network)
        context.set_default_timeout(9000)
        context.on("response", response)
        context.on("weberror", lambda _: setattr(self, "errors", self.errors + 1))
        context.on("console", lambda msg: self.console.update({msg.type: self.console.get(msg.type, 0) + 1})
                   if msg.type in ("error", "warning") else None)
        return context


def sign_in(context, base, role, password):
    page = context.new_page()
    response = page.goto(base + ROUTE)
    assert response and response.ok, 'fixture page did not load'
    page.locator('input[autocomplete="username"]').fill(f"p02-{role}")
    page.locator('input[autocomplete="current-password"]').fill(password)
    page.get_by_role("button", name="ورود", exact=True).click()
    expect(page.locator(".p02")).to_be_visible(timeout=15_000)
    expect(page.get_by_text("محیط ارزیابی · فقط دادهٔ ساختگی")).to_be_visible()
    return page


def smoke(browser, base, passwords, artifacts, observations, prefix):
    desktop = observations.context(browser, base, viewport={"width": 1440, "height": 900})
    page = sign_in(desktop, base, "hybrid", passwords["hybrid"])
    expect(page.locator(".p02")).to_have_attribute("dir", "rtl")
    if prefix == "after":
        expect(page.get_by_role("heading", name="اقدام‌های اولویت‌دار")).to_be_visible()
    page.screenshot(path=artifacts / f"{prefix}-overview.png", animations="disabled")
    page.locator(".p02-tabs").get_by_role("link", name="چرخه عمر سفارش", exact=True).click()
    expect(page).to_have_url(base + ROUTE + "?tab=order")
    page.get_by_role("link", name="نمونه ۱۰۱", exact=True).click()
    expect(page.get_by_text("نمونه ۸۰۲", exact=True)).to_be_visible()
    page.screenshot(path=artifacts / f"{prefix}-order.png", animations="disabled")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_function("document.querySelector('.u-side').getBoundingClientRect().left >= innerWidth - 1")
    page.screenshot(path=artifacts / f"{prefix}-narrow.png", full_page=True, animations="disabled")
    print("SMOKE PASS: authenticated Chromium, RTL DOM, navigation, invoice evidence and screenshots", flush=True)
    desktop.close()


def request(page, path, method="GET", body=None, status=200):
    base = page.url.split(ROUTE)[0]
    response = page.request.fetch(base + API + path, method=method, data=body, headers={"Origin": base})
    assert response.status == status, f"expected HTTP {status}, received {response.status}"
    return response.json()


def tab(page, base, name, key=None):
    suffix = f"?tab={name}"
    if key:
        suffix += f"&case={key}"
    page.goto(base + ROUTE + suffix)
    expect(page.locator(".p02")).to_be_visible()
    if key:
        expect(page.get_by_role("region", name="شواهد پرونده")).to_be_visible()


def evaluate(page, title, scenario, status=200):
    section = page.locator('[aria-label="ارزیابی آزمایشی"]')
    expect(section).to_be_visible()
    if section.evaluate("(el) => el.tagName === 'DETAILS' && !el.open"):
        section.locator("summary").click()
        expect(section).to_have_js_property("open", True)
    with page.expect_response(lambda res: "/evaluate?" in res.url and "scenario=" + scenario in res.url) as reply:
        section.get_by_role("button", name=title, exact=True).click()
    assert reply.value.status == status
    return reply.value.json()


def button(page, title):
    return page.get_by_role("button", name=title, exact=True)


def create_task(page, action, purpose=None, due=None):
    section = page.locator("#p02-next-action")
    if not section.count():
        section = page.locator("section").filter(has=page.get_by_role("heading", name="پیگیری از روی مرجع", exact=True))
    if purpose:
        section.locator("select").first.select_option(purpose)
    submit = button(section, "ذخیرهٔ پیگیری")
    submit.click()
    assert not section.locator('[name="action"]').evaluate("(el) => el.validity.valid")
    section.locator('[name="action"]').fill(action)
    if due:
        section.locator('[name="due"]').fill(due)
    with page.expect_response(lambda res: res.url.endswith(API + "/tasks") and res.request.method == "POST") as reply:
        submit.click()
    assert reply.value.ok
    row = reply.value.json()
    expect(page.get_by_role("link", name="باز کردن پیگیری")).to_be_visible()
    return row


def apply_task(page, path, title):
    with page.expect_response(lambda res: res.url.endswith(API + path) and res.request.method in ("PATCH", "POST")) as reply:
        button(page, title).click()
    assert reply.value.ok
    result = reply.value.json()
    return result


def browser_matrix(browser, base, state, passwords, artifacts, obs, prefix):
    hybrid_context = obs.context(browser, base, viewport={"width": 1440, "height": 900})
    finance_context = obs.context(browser, base, viewport={"width": 1280, "height": 900})
    hybrid_context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
    h = sign_in(hybrid_context, base, "hybrid", passwords["hybrid"])
    f = sign_in(finance_context, base, "finance", passwords["finance"])
    hybrid_id = request(h, "/config")["user_id"]
    finance_id = request(f, "/config")["user_id"]
    task = {}

    def approval():
        tab(h, base, "approval", "approval:1001")
        initial = request(h, "/cases/approval:1001")
        assert initial["pending_role"] is None and initial["case"]["raw_status"] == 0
        expect(h.get_by_text("مشاهده در اکسیر", exact=True)).to_be_visible()
        assert initial["case"]["observed_at"]
        assert evaluate(h, "ایجاد مرحله هیبرید", "pending")["changed"]
        assert request(h, "/cases/approval:1001")["pending_role"] == "hybrid"
        assert not evaluate(h, "ایجاد مرحله هیبرید", "pending")["changed"]
        notices = request(h, "/notices")
        assert notices["unread"] == len(notices["items"]) == 1
        assert len(request(h, "/cases/approval:1001")["episodes"]) == 1
        h.evaluate("dispatchEvent(new Event('p02-notice-refresh'))")
        button(h, "اعلان هیبرید ۱").click()
        button(h, "خواندم").click()
        expect(button(h, "اعلان هیبرید ۰")).to_be_visible()
        assert request(h, "/cases/approval:1001")["pending_role"] == "hybrid"
        assert evaluate(h, "ارجاع به مالی", "handoff")["changed"]
        detail = request(h, "/cases/approval:1001")
        assert detail["pending_role"] == "finance" and detail["episodes"][1]["outcome"] == "handoff"
        assert request(h, "/notices")["unread"] == 0 and request(f, "/notices")["unread"] == 1
        f.reload()
        expect(button(f, "اعلان هیبرید ۱")).to_be_visible()
        assert evaluate(h, "نتیجه تأیید", "approved")["changed"]
        assert evaluate(h, "بازگشایی", "reopened")["changed"]
        assert evaluate(h, "نتیجه رد", "rejected")["changed"]
        detail = request(h, "/cases/approval:1001")
        assert detail["pending_role"] is None and detail["episodes"][0]["outcome"] == "rejected"

    def assistance():
        tab(h, base, "order", "order:1001")
        for intent in ("explain", "links", "missing", "next", "draft"):
            h.get_by_label("نوع بررسی", exact=True).select_option(intent)
            with h.expect_response(lambda res: "/assistance?intent=" + intent in res.url) as reply:
                button(h, "بررسی").click()
            answer = reply.value.json()
            assert reply.value.ok and answer["claims"][0]["evidence_ids"] == ["order:1001"]
            assert all(ref in {"order:1001", "f:8001", "f:8002"} for row in answer["claims"] for ref in row["evidence_ids"])
            assert "verify_effective_quantity" in answer["suggested_action_keys"]
            assert any("باقی‌مانده" in fact for fact in answer["uncertainties"])
            assert (answer["optional_draft_text"] is not None) == (intent == "draft")

    def order():
        tab(h, base, "order", "order:1001")
        expect(h.get_by_text("نمونه ۸۰۱", exact=True)).to_be_visible()
        expect(h.get_by_text("نمونه ۸۰۲", exact=True)).to_be_visible()
        detail = request(h, "/cases/order:1001")
        assert detail["case"]["key"] == "order:1001" and len(detail["case"]["evidence"]) == 2
        assert all(item["date"][:7] != detail["case"]["business_date"][:7] for item in detail["case"]["evidence"])
        assert detail["remaining"] is None and detail["physical_delivery"] is None
        assert evaluate(h, "۶۰ از ۱۰۰ واحد", "partial_order")["remaining"] == "40"
        adjusted = evaluate(h, "تعدیل به ۶۰ واحد", "adjusted")
        assert adjusted["remaining"] == "0" and adjusted["adjustment"]["reference"]
        assert evaluate(h, "تخصیص نامشخص", "unknown")["remaining"] is None
        partial = evaluate(h, "پوشش ناقص اقلام", "partial_source")
        assert partial["remaining"] is None and partial["closure"] is None

    def tasks():
        tab(h, base, "order", "order:1001")
        row = create_task(h, "پیگیری نمونه سفارش", due="2026-12-01T10:00")
        path = "/tasks/" + row["task"]["id"]
        task["path"] = path
        assert row["task"]["case_key"] == "order:1001"
        with h.expect_response(lambda res: res.url.endswith(API + "/tasks") and res.request.method == "POST") as duplicate:
            button(h, "ذخیرهٔ پیگیری").click()
        assert duplicate.value.json()["reused"] and duplicate.value.json()["task"]["id"] == row["task"]["id"]
        h.get_by_role("link", name="باز کردن پیگیری").click()
        expect(button(h, "بر عهده می‌گیرم")).to_be_visible()
        assert apply_task(h, path, "بر عهده می‌گیرم")["assignee"] == hybrid_id
        expect(button(h, "بر عهده می‌گیرم")).to_have_count(0)
        version = request(h, path)["task"]["version"]
        request(h, path, "PATCH", {"version": version, "action": "assign", "assignee": 999999}, status=403)
        button(h, "تخصیص مسئول").click()
        h.get_by_label("همکار مجاز").select_option(str(finance_id))
        assert apply_task(h, path, "تخصیص")["assignee"] == finance_id
        f.goto(base + ROUTE + "?tab=tasks&task=" + row["task"]["id"])
        button(f, "تخصیص مسئول").click()
        f.get_by_label("همکار مجاز").select_option(str(hybrid_id))
        assert apply_task(f, path, "تخصیص")["assignee"] == hybrid_id
        h.reload()
        h.get_by_text("ویرایش اقدام، اولویت و موعد", exact=True).click()
        h.locator('input[name="action"]').fill("پیگیری به‌روز نمونه")
        h.locator('select[name="priority"]').select_option("high")
        h.locator('input[name="due"]').fill("2026-12-02T10:00")
        assert apply_task(h, path, "ویرایش")["priority"] == "high"
        h.get_by_role("heading", name="پیگیری به‌روز نمونه").wait_for()
        h.locator('textarea[name="note"]').fill("هماهنگی نمونه برای بررسی")
        apply_task(h, path + "/notes", "ثبت یادداشت")
        expect(h.get_by_text("هماهنگی نمونه برای بررسی", exact=True)).to_be_visible()
        tomorrow = datetime.now(timezone(timedelta(hours=3, minutes=30))) + timedelta(days=1)
        h.locator('input[name="until"]').fill(tomorrow.strftime("%Y-%m-%dT%H:%M"))
        assert apply_task(h, path, "تعویق")["state"] == "snoozed"
        assert apply_task(h, path, "ادامهٔ پیگیری")["state"] == "open"
        h.locator('textarea[name="note"]').fill("ثبت ادعای نمونه در انتظار شاهد")
        assert apply_task(h, path, "گزارش اقدام · در انتظار شاهد")["state"] == "awaiting_evidence"
        h.reload()
        details = request(h, path)
        assert details["task"]["state"] == "awaiting_evidence"
        assert any(note["author"] == hybrid_id for note in details["notes"])
        assert {"claim", "assign", "edit", "note_added", "snooze", "resume", "report_action"} <= {x["event"] for x in details["audit"]}

    def reminders():
        path = task["path"]
        tab(h, base, "reminders")
        another = hybrid_context.new_page()
        tab(another, base, "reminders")
        expect(button(h, "اعلان هیبرید ۰")).to_be_visible()
        expect(button(another, "اعلان هیبرید ۰")).to_be_visible()
        h.bring_to_front()
        before_refresh = obs.calls.get(API + "/refresh", 0)
        for count in (1, 0):
            with h.expect_response(lambda res: res.url.endswith("/reminders/run")) as reply:
                button(h, "بررسی یادآوری‌های سررسید").click()
            assert reply.value.json()["created"] == count
        expect(button(h, "اعلان هیبرید ۱")).to_be_visible()
        another.bring_to_front()
        another.evaluate("dispatchEvent(new Event('p02-notice-refresh'))")
        expect(button(another, "اعلان هیبرید ۱")).to_be_visible()
        assert sum(bool(page.locator(".p02-sr").text_content()) for page in (h, another)) <= 1
        another.reload()
        expect(button(another, "اعلان هیبرید ۱")).to_be_visible()
        assert not another.locator(".p02-sr").text_content()
        another.close()
        h.bring_to_front()
        notice = request(h, "/notices")["items"][0]
        assert "/" + notice["task_id"] == path.removeprefix("/tasks")
        assert request(f, "/notices")["unread"] == 0
        request(f, f"/notices/{notice['id']}/acknowledge", "POST", status=404)
        button(h, "اعلان هیبرید ۱").click()
        button(h, "خواندم").click()
        expect(button(h, "اعلان هیبرید ۰")).to_be_visible()
        h.get_by_role("link", name="یادآوری پیگیری").click()
        expect(h.get_by_role("heading", name="پیگیری به‌روز نمونه")).to_be_visible()
        assert obs.calls.get(API + "/refresh", 0) == before_refresh

    def correspondence():
        path = task["path"]
        h.goto(base + ROUTE + "?tab=correspondence&task=" + path.split("/")[-1])
        draft = path + "/draft"
        row = apply_task(h, draft, "ساخت پیش‌نویس محلی")
        assert "نمونه ۱۰۱" in row["body"]
        request(h, draft + "/copy?revision=1", status=409)
        apply_task(h, draft, "نسخهٔ ذخیره‌شده را بازبینی کردم")
        button(h, "کپی نسخهٔ بازبینی‌شده").click()
        expect(h.get_by_text("متن بازبینی‌شده کپی شد.")).to_be_visible()
        assert h.evaluate("navigator.clipboard.readText()").replace("\r\n", "\n") == row["body"]
        new_text = "با سلام، لطفاً وضعیت سند نمونه را بررسی کنید."
        h.locator('textarea[name="text"]').fill(new_text)
        assert apply_task(h, draft, "ذخیرهٔ نسخهٔ جدید")["revision"] == 2
        expect(button(h, "کپی نسخهٔ بازبینی‌شده")).to_have_count(0)
        request(h, draft + "/copy?revision=1", status=409)
        apply_task(h, draft, "نسخهٔ ذخیره‌شده را بازبینی کردم")
        assert request(h, draft + "/copy?revision=2")["text"] == new_text
        apply_task(h, draft, "ثبت گزارش کاربر از ارسال")
        expect(h.get_by_text("ارسال به گزارش کاربر", exact=False)).to_be_visible()
        assert apply_task(h, path, "خاتمهٔ پیگیری محلی")["state"] == "closed_local"
        assert request(h, path)["observed_document_state"] == "linked_invoices_observed"
        h.screenshot(path=artifacts / f"{prefix}-correspondence.png")

    def supply():
        tab(h, base, "supply", "supply:2001")
        expect(h.get_by_text("مجوز نمونه", exact=True)).to_be_visible()
        expect(h.get_by_text("حواله نمونه", exact=True)).to_be_visible()
        case = request(h, "/cases/supply:2001")
        assert case["freshness"] == "fresh" and case["physical_delivery"] is None
        assert not evaluate(h, "دریافت نامشخص", "logistics")["receipt"]
        verified = evaluate(h, "شاهد ساختگی ارسال، دریافت و جایگزینی", "logistics_verified")
        assert all(verified[key] for key in ("physical_dispatch", "receipt", "replacement"))
        assert evaluate(h, "ارتباط آزمایشی دامنه‌ها", "cross_scope")["cross_erp"] == "order:1001"
        row = create_task(h, "بررسی دریافت تأمین نمونه")
        assert row["task"]["case_key"] == "supply:2001" and row["task"]["scope"] == "r:205"
        task["supply"] = row["task"]["id"]

    def promotion():
        tab(h, base, "order", "order:1001")
        assert evaluate(h, "ارزیابی مهلت طرح", "promotion")["invoice_deadline"] is None
        tab(h, base, "health")
        h.get_by_label("سیاست", exact=True).select_option("promotion")
        body = {"scope": "k:101", "key": "promotion", "version": 0, "effective_from": "2026-12-01",
                "effective_to": "2027-01-05", "registration_deadline": "2026-12-21", "invoice_deadline": "2026-12-31"}
        request(h, "/policies", "POST", {**body, "effective_to": "2026-11-30"}, status=422)
        for name, value in (("start", "2026-12-01"), ("end", "2027-01-05"), ("register", "2026-12-21"), ("invoice", "2026-12-31")):
            h.locator(f'input[name="{name}"]').fill(value)
        with h.expect_response(lambda res: res.url.endswith(API + "/policies") and res.request.method == "POST") as reply:
            button(h, "ثبت نسخهٔ بعدی").click()
        assert reply.value.ok and reply.value.json()[0]["version"] == 1
        request(h, "/policies", "POST", body, status=409)
        tab(h, base, "order", "order:1001")
        late = evaluate(h, "ارزیابی مهلت طرح", "promotion")
        assert late["action"] == "manual_review" and late["invoice_deadline"] == "2026-12-31" and late["task_id"]
        assert not evaluate(h, "ارزیابی مهلت طرح", "promotion").get("task_id")
        exceptional = create_task(h, "بررسی درخواست استثنایی نمونه", purpose="exception")
        draft = request(h, "/tasks/" + exceptional["task"]["id"] + "/draft", "POST")
        assert "نمونه ۱۰۱" in draft["body"] and "تخفیف" not in draft["body"]

    def recovery():
        tab(h, base, "order", "order:1001")
        case_path = "/cases/order:1001"
        original = request(h, case_path)
        for title, event, freshness in (("اختلال منبع", "fail", "stale"), ("خوانش ناقص", "partial", "partial"),
                                         ("بازیابی منبع", "recover", "fresh"), ("بازیابی منبع", "recover", "fresh")):
            evaluate(h, title, event)
            case = request(h, case_path)
            assert case["freshness"] == freshness and case["case"]["observed_at"] == original["case"]["observed_at"]
            assert case["case"]["state"] == "linked_invoices_observed" and case["remaining"] is None
        feed = next(item for item in request(h, "/health")["feeds"] if item["kind"] == "order")
        assert feed["status"] == "fresh" and feed["success_at"]
        assert request(h, "/notices")["unread"] == 0

    def security():
        request(h, "/cases/order:1002", status=404)
        request(h, "/cases?kind=order&scope=k%3A102", status=404)
        request(h, "/cases?kind=order&after=invalid.cursor", status=422)
        request(h, "/tasks/guessed-id", status=404)
        request(h, "/tasks/guessed-id/draft", status=404)
        request(h, "/refresh", "POST", {"kind": "order", "scope": "k:101", "start": "2026-12-01", "end": "2026-12-31"}, status=403)
        assert h.request.get(base + "/api/internal/p02/order").status == 404
        grants_path = state / "grants.json"
        original = json.loads(grants_path.read_text(encoding="utf-8"))
        limited = json.loads(json.dumps(original))
        limited["users"][str(finance_id)]["scopes"].pop("r:205")
        limited["users"][str(finance_id)]["fields"] = []
        limited["users"][str(finance_id)]["scopes"]["k:101"] = ["read"]
        try:
            grants_path.write_text(json.dumps(limited), encoding="utf-8")
            request(f, "/cases/supply:2001", status=404)
            if "supply" in task:
                request(f, "/tasks/" + task["supply"], status=404)
            order = request(f, "/cases/order:1001")
            assert not order["case"]["request_lines"] and not order["can_work"]
            request(f, "/cases/order:1001/evaluate?scenario=partial_order", "POST", status=403)
            if "path" in task:
                request(f, task["path"] + "/draft", status=403)
            # Keep the separate Finance context active while revoking its synthetic grant.
            limited["users"].pop(str(finance_id))
            grants_path.write_text(json.dumps(limited), encoding="utf-8")
            request(f, "/config", status=403)
        finally:
            grants_path.write_text(json.dumps(original), encoding="utf-8")
        button(f, "خروج").click()
        expect(f.locator('input[autocomplete="username"]')).to_be_visible()
        expect(f.locator(".p02-bell")).to_have_count(0)
        assert f.request.get(base + API + "/notices").status == 401

    checks = [
        ("FT-01", approval), ("FT-02", assistance), ("FT-03", order), ("FT-04", tasks),
        ("FT-05", reminders), ("FT-06", correspondence), ("FT-07", supply), ("FT-08", promotion),
        ("FT-09", recovery), ("FT-10", security),
    ]

    def reliability():
        tab(h, base, "order", "order:1001")
        h.reload()
        expect(h.get_by_text("نمونه ۸۰۲", exact=True)).to_be_visible()
        h.goto(base + ROUTE + "?tab=order&case=order:1002")
        expect(h.locator(".p02").get_by_role("alert")).to_contain_text("مرجع یا قابلیت در دسترس نیست.")
        h.goto(base + ROUTE)
        expect(h.get_by_role("heading", name="اقدام‌های اولویت‌دار")).to_be_visible()
        overview = request(h, "/overview")
        assert overview["metrics"]["active"] == len(request(h, "/tasks?focus=active")["items"])
        if "path" in task:
            assert task["path"].split("/")[-1] in [row["id"] for row in overview["recent"]]
        h.screenshot(path=artifacts / f"{prefix}-overview-populated.png", full_page=True, animations="disabled")
        h.get_by_role("link", name="پیگیری‌های من").click()
        expect(h).to_have_url(base + ROUTE + "?tab=tasks&focus=mine")
        expect(h.get_by_text("حذف فیلتر", exact=True)).to_be_visible()
        tab(h, base, "order", "order:1001")
        h.set_viewport_size({"width": 390, "height": 844})
        h.wait_for_function("document.querySelector('.u-side').getBoundingClientRect().left >= innerWidth - 1")
        expect(h.get_by_role("button", name="منو")).to_be_visible()
        assert h.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert obs.errors == obs.outside == 0

    checks.append(("FT-11", reliability))
    for key, check in checks:
        record(obs, key, check)
    hybrid_context.close()
    finance_context.close()


def record(obs, key, check):
    started = time.monotonic()
    try:
        check()
        result = {"status": "PASS"}
    except Exception as exc:
        frames = [frame for frame in traceback.extract_tb(exc.__traceback__) if frame.filename == __file__]
        result = {"status": "FAIL", "error": type(exc).__name__, "lines": [frame.lineno for frame in frames][-3:]}
    result["seconds"] = round(time.monotonic() - started, 2)
    obs.matrix[key] = result
    print(key, result, flush=True)


def cancellation(browser, base, passwords, obs):
    context = obs.context(browser, base)
    try:
        page = sign_in(context, base, "hybrid", passwords["hybrid"])
        tab(page, base, "approval", "approval:1001")
        assert evaluate(page, "ایجاد مرحله هیبرید", "pending")["changed"]
        assert evaluate(page, "نتیجه لغو", "cancelled")["changed"]
        detail = request(page, "/cases/approval:1001")
        assert detail["pending_role"] is None and detail["episodes"][0]["outcome"] == "cancelled"
    finally:
        context.close()


def final_workflow(browser, base, passwords, obs):
    context = obs.context(browser, base)
    try:
        page = sign_in(context, base, "hybrid", passwords["hybrid"])
        tab(page, base, "order", "order:1001")
        page.get_by_label("شمارهٔ سند", exact=True).fill("۱۰۱")
        with page.expect_response(lambda res: "/cases?" in res.url and "search=" in res.url) as search:
            button(page, "جست‌وجو").click()
        assert [row["case"]["key"] for row in search.value.json()["items"]] == ["order:1001"]
        page.get_by_label("شناسهٔ مرجع پروندهٔ مرتبط").fill("supply:2001")
        page.get_by_label("دلیل و شاهد بررسی").fill("شاهد ساختگی")
        apply_task(page, "/cases/order%3A1001/links", "ثبت ارتباط محلی")
        expect(page.get_by_role("link", name="supply:2001")).to_be_visible()
        row = create_task(page, "اقدام نمونه")
        path = "/tasks/" + row["task"]["id"]
        page.get_by_role("link", name="باز کردن پیگیری").click()
        assert apply_task(page, path, "خاتمهٔ پیگیری محلی")["state"] == "closed_local"
        page.get_by_label("دلیل بازگشایی").fill("دلیل ساختگی")
        assert apply_task(page, path, "بازگشایی پیگیری")["state"] == "open"
        page.reload()
        expect(page.get_by_text("دلیل ساختگی", exact=True)).to_be_visible()
        assert "reopen" in {event["event"] for event in request(page, path)["audit"]}
    finally:
        context.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefix", choices=["before", "after"], default="after")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--final-workflow", action="store_true")
    parser.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    artifacts = args.artifacts or ROOT / "docs" / "sales_intelligence" / "evaluation" / "stage_20"
    artifacts.mkdir(parents=True, exist_ok=True)
    observations = Observation()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            with isolated_fixture() as (base, state, passwords):
                if args.final_workflow:
                    record(observations, "Search, attributed link and reopen", lambda: final_workflow(browser, base, passwords, observations))
                else:
                    smoke(browser, base, passwords, artifacts, observations, args.prefix)
                    if args.full:
                        browser_matrix(browser, base, state, passwords, artifacts, observations, args.prefix)
            if args.full:
                with isolated_fixture() as (base, _, passwords):
                    record(observations, "FT-01 cancellation", lambda: cancellation(browser, base, passwords, observations))
        finally:
            browser.close()
            (artifacts / f"{args.prefix}-browser-summary.json").write_text(
                json.dumps(vars(observations), indent=2), encoding="utf-8",
            )
    if any(item["status"] != "PASS" for item in observations.matrix.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
