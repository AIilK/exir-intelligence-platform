"""Verify one scheduled batch through the normal EXIR apps with protected local state."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

from p02_live_evaluation import live_server, load_authorization, WINDOWS
from p02_stage20 import PYTHON, ROOT, available_port, process
from p02_v1_verify import temporary_state


INITIALIZE = """
import json, os, sys
from pathlib import Path
from app.auth.store import create_user, init_tables
from app.services.p02.store import Store
setup = json.load(sys.stdin)
init_tables()
operator = create_user('p02-release-check','Release check',setup['password'],['hybridOperations'])
ident = operator['id']
scopes = {p['scope']: ['read', 'work', 'assign', 'draft', 'refresh'] for p in setup['partitions']}
grant = {'role': 'hybrid', 'scopes': scopes, 'fields': setup['fields']}
Path(os.environ['P02_GRANTS']).write_text(json.dumps({'mode':'pilot','users':{ident:grant}}))
Path(os.environ['P02_OPERATIONAL_PLAN']).write_text(json.dumps(
    {'operator_id': ident, 'partitions': setup['partitions']}))
Store(os.environ['P02_DATABASE'],'pilot').initialize()
"""


def exercise(state, profiles, dates, customer=False, continuation=False):
    ports = set()
    while len(ports) < 3:
        ports.add(available_port())
    f, s, u = sorted(ports)
    finance, sales, base = (f"http://127.0.0.1:{port}" for port in (f, s, u))
    partitions = [{"kind": kind, "scope": profile["scope"], "start": dates[0], "end": dates[1]}
                  for kind, profile in profiles.items()]
    password = secrets.token_urlsafe(27)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("P02_", "EXIR_STAGE20C_", "VITE_"))}
    env.update(
        EXIR_P02_CONTROLLED_RUNTIME="1", AUTH_ENABLED="true", SALES_AUTH_ENABLED="true",
        FINANCE_API_URL=finance, FINANCE_API=finance, SALES_API=sales, UNIFIED_HOST="127.0.0.1", UNIFIED_PORT=str(u),
        P02_ALLOWED_ORIGINS=base, P02_MODE="pilot", P02_PILOT_APPROVED="1", P02_UI_ENABLED="1",
        P02_BACKGROUND_ENABLED="1", P02_SOURCE_ENABLED="1", P02_OPERATIONAL_SYNC_ENABLED="1",
        P02_KARAMAD_ENABLED="1", P02_APPROVAL_EVIDENCE_ENABLED="1", P02_RAHKARAN_ENABLED="1" if "supply" in profiles else "0",
        P02_WORKFLOW_ENABLED="1", P02_MANUAL_WORKFLOW_APPROVED="1",
        P02_SYNC_INTERVAL_SECONDS="45", P02_OPERATIONAL_PLAN=str(state/"plan.json"),
        P02_SOURCE_PORT=str(s), P02_SOURCE_SCOPES=",".join(sorted({p["scope"] for p in profiles.values()})),
        P02_KARAMAD_ADDRESS=profiles["order"]["address"], P02_RAHKARAN_ADDRESS=profiles.get("supply", {}).get("address", ""),
        P02_SOURCE_TOKEN=secrets.token_urlsafe(48), DATABASE_URL="sqlite:///"+(state/"auth.sqlite3").as_posix(),
        P02_DATABASE=str(state/"workspace.sqlite3"), P02_GRANTS=str(state/"grants.json"),
    )
    fields = sorted({field for p in profiles.values() for field in p["fields"]} & {"approval_actor", "quantities"})
    if customer:
        fields.append("customer")
        env["P02_CUSTOMER_ENABLED"] = "1"
    check = subprocess.run([str(PYTHON), "-B", "-c", INITIALIZE], cwd=ROOT/"backend", env=env,
                           input=json.dumps({"password": password, "partitions": partitions, "fields": fields}),
                           text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    if check.returncode:
        return {"status": "local_state_initialization_failed"}
    with ExitStack() as stack:
        stack.enter_context(process(live_server("app:app", s), ROOT/"sales/backend", env, sales+"/openapi.json"))
        stack.enter_context(process(live_server("app.main:app", f), ROOT/"backend", env, finance+"/api/v1/auth/status"))
        stack.enter_context(process(["node", "server.mjs"], ROOT/"unified", env, base+"/"))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context()
            context.route("**/*", lambda route: route.continue_()
                          if route.request.url.startswith(base + "/") else route.abort())
            client = context.request
            if not client.post(base+"/api/v1/auth/login", data={"username":"p02-release-check","password":password}).ok:
                return {"status": "normal_auth_failed"}
            if client.get(base+"/api/internal/p02/order").status != 404:
                return {"status": "internal_route_not_isolated"}
            page = context.new_page()
            page.goto(base+"/operations/hybrid?tab=health", wait_until="domcontentloaded")
            page.get_by_role("heading", name="سلامت و پوشش منابع").wait_for()
            finish = time.monotonic() + (125 if continuation else 82)
            statuses = {}
            observations = {kind: set() for kind in profiles}
            while time.monotonic() < finish:
                response = client.get(base+"/api/v1/p02/health")
                if not response.ok:
                    return {"status":"health_failed", "http":response.status}
                for row in response.json()["feeds"]:
                    if row["status"] != "waiting" and not row["refresh_in_progress"]:
                        statuses[row["kind"]] = row["status"]
                        observations[row["kind"]].add(row["attempt_at"])
                if all(len(attempts) >= (2 if continuation else 1) for attempts in observations.values()):
                    break
                time.sleep(1)
            result = {}
            for kind in profiles:
                read = client.get(base+"/api/v1/p02/cases", params={"kind":kind,"limit":50})
                rows = read.json()["items"] if read.ok else []
                evidence = 0
                customer_observed = False
                if rows:
                    detail = client.get(base+"/api/v1/p02/cases/"+rows[0]["case"]["key"])
                    if not detail.ok:
                        return {"status":"detail_failed","source":kind,"http":detail.status}
                    first_case = detail.json()["case"]
                    evidence = len(first_case["evidence"])
                    customer_observed = bool(first_case["customer"])
                result[kind] = {"sync":statuses.get(kind, "not_observed"), "http":read.status, "roots":len(rows),
                                "first_root_evidence":evidence, "first_root_customer":customer_observed,
                                "settled_batches_observed":len(observations[kind])}
            return {"status":"observed", "normal_browser":True, "feeds":result}


def main():
    try:
        directory = Path(os.environ["LOCALAPPDATA"])/"EXIR/P02/Stage20B"
        data, directory = load_authorization(directory/"authorization.json", "P02-20B-2026-12-05", owner_confirmed=True)
        profiles = data["feeds"]
        if not all(p["enabled"] and ("quantities" in p["fields"] or kind == "approval")
                   for kind, p in profiles.items()):
            return {"status":"approved_profile_unavailable"}
        customer = sys.argv[1:] == ["--customer"]
        continuation = sys.argv[1:] == ["--continuation"]
        if sys.argv[1:] and not (customer or continuation):
            return {"status":"invalid_verification_mode"}
        if customer or continuation:
            profiles = {kind: p for kind, p in profiles.items() if kind != "supply"}
        with temporary_state(prefix="p02-operational-", directory=directory) as state:
            return exercise(state, profiles, WINDOWS["initial"], customer=customer, continuation=continuation)
    except Exception as error:
        return {"status":"verification_failed", "category":type(error).__name__}


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=True))
