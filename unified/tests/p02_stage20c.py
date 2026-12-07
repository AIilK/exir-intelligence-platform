"""Exercise the normal EXIR app composition with disposable offline state."""
import argparse
import asyncio
from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import statistics
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from playwright.async_api import async_playwright
from playwright.sync_api import sync_playwright

from p02_live_evaluation import (MAXIMUM, WINDOWS, exercise, initialize, live_server,
                                 load_authorization, state_environment)
from p02_stage20 import ROOT, PYTHON, available_port, process
from p02_v1_verify import temporary_state

OUT = Path(os.environ.get("P02_STAGE20C_ARTIFACTS", ROOT / "docs/sales_intelligence/evaluation/stage_20c"))


def save(name, value):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")


def setup(env, passwords):
    script = """
import json,sys
from app import p02_evaluation as p
from app.auth import store
from app.services.p02.fixtures import baseline
from app.services.p02.store import Store
pw = json.load(sys.stdin)
values = iter([pw['hybrid'], pw['finance']])
p.getpass = lambda _: next(values)
p.initialize_identities()
roles = store.list_users()
store.create_user('p02-offline-admin','Synthetic setup admin',pw['admin'],[],True)
for user in roles:
    store.update_user(user['id'], modules=['hybridOperations','sales','salesOverview','salesHybrid','salesTeam','salesProducts','salesCustomers','salesAnalysis'])
store.create_user('p02-legacy','Legacy synthetic',pw['legacy'],['sales','salesOverview','salesHybrid'])
conf,_ = p.evaluation_config()
grants = json.loads(conf.grants.read_text())
for role in grants['users'].values():
    if role['role']=='finance':
        role.update(scopes={'k:102':['read']},fields=[])
conf.grants.write_text(json.dumps(grants))
projection = Store(conf.database, 'fixture')
sample = baseline()[0]
with projection.transaction(write=True) as db:
    for number in range(1100, 1500):
        case = sample.model_copy(update={'key':f'order:{number}','number':f'Fixture {number}'})
        projection.observe(db,case,'fixture:k:101:order')
"""
    subprocess.run([str(PYTHON), "-B", "-c", script], cwd=ROOT/"backend", env=env,
                   input=json.dumps(passwords), text=True, check=True)


async def evaluate(base, passwords):
    results = {}
    metrics = {}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()

        async def identity(role):
            context = await browser.new_context()
            await context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base+"/") else route.abort())
            reply = await context.request.post(base+"/api/v1/auth/login",
                                                 data={"username":f"p02-{role}","password":passwords[role]})
            assert reply.ok, reply.status
            return context

        hybrid, finance, legacy = [await identity(role) for role in passwords]
        api = "/api/v1/p02"
        checks = (
            (hybrid, api+"/cases/order:1001", 200), (finance, api+"/cases/order:1001", 404),
            (finance, api+"/cases/order:1002", 200), (legacy, api+"/config", 403),
            (hybrid, "/api/internal/p02/order", 404), (hybrid, "/api/v1/whatsapp", 503),
        )
        for context, path, expected in checks:
            response = await context.request.get(base+path)
            assert response.status == expected, (path, response.status)
        assert not (await (await finance.request.get(base+api+"/cases/order:1002")).json())["case"]["request_lines"]
        forged = await legacy.request.get(base+api+"/config", headers={"x-exir-internal-key":"invalid"})
        assert forged.status in (401,403)
        results["security"] = "PASS"
        page = await hybrid.new_page()
        errors = []
        page.on("pageerror", lambda _: errors.append("pageerror"))
        start = perf_counter()
        await page.goto(base+"/operations/hybrid?tab=order", wait_until="domcontentloaded")
        await page.get_by_text("نمونه ۱۰۱", exact=True).first.click(timeout=12000)
        await page.get_by_text("نمونه ۸۰۱", exact=True).first.wait_for(timeout=10000)
        metrics["p02_browser_observation_ms"] = round((perf_counter()-start)*1000)
        assert await page.locator("html").get_attribute("dir") == "rtl"
        await page.reload(wait_until="domcontentloaded")
        await page.get_by_text("نمونه ۸۰۱", exact=True).first.wait_for(timeout=10000)
        results["/operations/hybrid"] = {"status":"PASS","exercise":"opened fixture case and linked invoice, reloaded; observed RTL"}

        routes = {"/sales":"/api/overview","/hybrid":"/api/hybrid","/team":"/api/team",
                  "/products":"/api/products","/customers":"/api/customers","/analysis":"/api/analysis"}
        for route, endpoint in routes.items():
            observed = []
            def record(response):
                if response.url.split("?")[0] == base+endpoint:
                    observed.append(response)
            page.on("response", record)
            await page.goto(base+route, wait_until="domcontentloaded")
            for _ in range(25):
                if observed:
                    break
                await asyncio.sleep(.2)
            page.remove_listener("response", record)
            status = observed[-1].status if observed else None
            check = await hybrid.request.get(base+endpoint)
            result = {"browser_http":status,"api_http":check.status,"endpoint":endpoint,
                      "status":"PASS" if status==200 and check.ok else "FAIL"}
            results[route] = result
            save("legacy-dashboard-results.json", results)
        populated = await (await hybrid.request.get(base+"/api/overview")).json()
        empty = await (await hybrid.request.get(base+"/api/overview",params={"branch":"No matching synthetic branch"})).json()
        assert populated["kpis"]["net"] == 1_000_000 and empty["kpis"]["net"] == 0
        results["/sales"]["filter_api"] = "PASS"

        for level in (1,2,5,10):
            contexts = [await identity("hybrid" if i%2==0 else "finance") for i in range(level)]
            samples = []
            async def read(context, n):
                for _ in range(10):
                    start = perf_counter()
                    key = "1001" if n%2==0 else "1002"
                    response = await context.request.get(base+api+"/cases/order:"+key)
                    payload = await response.json()
                    assert response.ok and payload["case"]["key"].endswith(key)
                    samples.append((1000*(perf_counter()-start),len(await response.body())))
            await asyncio.gather(*(read(c,i) for i,c in enumerate(contexts)))
            for c in contexts:
                await c.close()
            timings = sorted(t for t,_ in samples)
            metrics[str(level)] = {"requests":len(samples),"median_ms":round(statistics.median(timings),2),
                                   "p95_ms":round(timings[(95*len(timings)-1)//100],2) if len(timings)>=20 else None,
                                   "max_body_bytes":max(b for _,b in samples),"errors":0}
            save("performance-metrics.json",metrics)
        await page.goto(base+"/operations/hybrid", wait_until="domcontentloaded")
        await page.get_by_role("button", name="خروج", exact=True).first.click(timeout=10000)
        await page.locator('input[autocomplete="username"]').wait_for(timeout=10000)
        assert (await hybrid.request.get(base+api+"/config")).status == 401
        assert not errors, errors
        await browser.close()
    return results,metrics


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--approved-live-order", action="store_true")
    parser.add_argument("--rollback-only", action="store_true")
    args = parser.parse_args()
    if args.approved_live_order:
        run_live_order()
        return
    start = perf_counter()
    with temporary_state(prefix="exir-stage20c-") as state, ExitStack() as stack:
        ports = set()
        while len(ports)<3:
            ports.add(available_port())
        f,s,u = sorted(ports)
        finance,sales,base = (f"http://127.0.0.1:{port}" for port in (f,s,u))
        passwords = {role:secrets.token_urlsafe(27) for role in ("hybrid","finance","legacy")}
        env = {k:v for k,v in os.environ.items() if not k.startswith(("P02_","EXIR_STAGE20C_"))}
        env.update(EXIR_STAGE20C_OFFLINE="1", AUTH_ENABLED="true", SALES_AUTH_ENABLED="true",
                   FINANCE_API_URL=finance, FINANCE_API=finance, SALES_API=sales,
                   UNIFIED_HOST="127.0.0.1", UNIFIED_PORT=str(u), P02_ALLOWED_ORIGINS=base,
                   P02_MODE="fixture", P02_UI_ENABLED="1", P02_FIXTURE_ENABLED="1", P02_WORKFLOW_ENABLED="1",
                   P02_SOURCE_ENABLED="0", P02_BACKGROUND_ENABLED="0",
                   DATABASE_URL="sqlite:///"+(state/"auth.sqlite3").as_posix(), P02_EVAL_AUTH_DB=str(state/"auth.sqlite3"),
                   P02_DATABASE=str(state/"workspace.sqlite3"), P02_GRANTS=str(state/"grants.json"))
        setup(env,{**passwords,"admin":secrets.token_urlsafe(27)})
        for name, folder, port, check in (
            ("finance",ROOT/"backend",f,finance+"/api/v1/auth/status"),
            ("sales",ROOT/"sales/backend",s,sales+"/api/stamp"),
        ):
            # Sales readiness uses a local non-API path below.
            if name=="sales":
                check=sales+"/__stage20c_ready"
            command = live_server("p02_platform_offline_app:app",port)+["--app-dir",str(Path(__file__).parent)]
            stack.enter_context(process(command,folder,{**env,"EXIR_STAGE20C_SERVICE":name},check))
        stack.enter_context(process(["node","server.mjs"],ROOT/"unified",env,base+"/"))
        startup = round(1000*(perf_counter()-start))
        results,metrics=({}, {}) if args.rollback_only else asyncio.run(evaluate(base,passwords))
        with closing(sqlite3.connect(state/"workspace.sqlite3")) as original, closing(sqlite3.connect(state/"restore.sqlite3")) as restored:
            original.backup(restored)
            assert restored.execute("PRAGMA integrity_check").fetchone()==("ok",)
            assert restored.execute("SELECT COUNT(*) FROM cases").fetchone()==original.execute("SELECT COUNT(*) FROM cases").fetchone()
            metrics["synthetic_cases"]=restored.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
        if args.rollback_only or os.environ.get("EXIR_VERIFY_P02_ROLLBACK") == "1":
            verify_disabled(stack, env, passwords["hybrid"])
            results["feature_disable_rollback"]="PASS"
        metrics["startup_ms"]=startup
        results["backup_restore"]="PASS"
        if args.rollback_only:
            path = OUT.parent/"release_v1"/"rollback.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({**results,"legacy_overview_http":200,"p02_config_http":404},indent=2),encoding="utf-8")
            return
        save("legacy-dashboard-results.json",results)
        save("performance-metrics.json",metrics)


def verify_disabled(stack, env, password):
    finance_port, unified_port = available_port(), available_port()
    while finance_port == unified_port:
        unified_port = available_port()
    finance, base = f"http://127.0.0.1:{finance_port}", f"http://127.0.0.1:{unified_port}"
    disabled = {**env,"P02_UI_ENABLED":"0","FINANCE_API":finance,"UNIFIED_PORT":str(unified_port),
                "EXIR_STAGE20C_SERVICE":"finance"}
    command = live_server("p02_platform_offline_app:app",finance_port)+["--app-dir",str(Path(__file__).parent)]
    stack.enter_context(process(command,ROOT/"backend",disabled,finance+"/api/v1/auth/status"))
    stack.enter_context(process(["node","server.mjs"],ROOT/"unified",disabled,base+"/"))
    with sync_playwright() as pw:
        client = pw.request.new_context()
        assert client.post(base+"/api/v1/auth/login",data={"username":"p02-hybrid","password":password}).ok
        response = client.get(base+"/api/v1/p02/config")
        assert response.status == 404, response.status
        assert client.get(base+"/api/overview").json()["kpis"]["net"] == 1_000_000
        client.dispose()


def run_live_order():
    private = Path(os.environ["LOCALAPPDATA"])/"EXIR/P02/Stage20B"
    approved, private = load_authorization(private/"authorization.json", "P02-20B-2026-12-05", owner_confirmed=True)
    profile = approved["feeds"]["order"]
    if not profile["enabled"] or set(profile["fields"]) != {"documents", "quantities"}:
        raise SystemExit("Approved private order scope unavailable")
    batch = "stage20c-initial-order"
    if (private/f"{batch}.consumed").exists():
        raise SystemExit("Stage 20C allocation already consumed")
    with TemporaryDirectory(prefix="stage20c-",dir=private) as temp, ExitStack() as stack:
        state = Path(temp)
        ports = set()
        while len(ports)<3:
            ports.add(available_port())
        f,s,u = sorted(ports)
        finance,sales,base = (f"http://127.0.0.1:{port}" for port in (f,s,u))
        env = state_environment(state,(f,s,u),"order",profile,WINDOWS["initial"],MAXIMUM)
        env.pop("P02_ISOLATED_PROXY")
        env.update(EXIR_STAGE20C_OFFLINE="1", FINANCE_API_URL=finance, SALES_API=sales,
                   UNIFIED_HOST="127.0.0.1", SALES_AUTH_ENABLED="true")
        password = initialize(state,env,profile)
        for name, folder, port, check in (
            ("finance",ROOT/"backend",f,finance+"/api/v1/auth/status"),
            ("sales",ROOT/"sales/backend",s,sales+"/__stage20c_ready"),
        ):
            args = live_server("p02_platform_offline_app:app",port)+["--app-dir",str(Path(__file__).parent)]
            stack.enter_context(process(args,folder,{**env,"EXIR_STAGE20C_SERVICE":name},check))
        stack.enter_context(process(["node","server.mjs"],ROOT/"unified",env,base+"/"))
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            result = exercise(browser,base,state,password,"order",profile,private,batch,0)
            browser.close()
        save("live-order.json",result)
        print("Stage 20C live order result",result.get("refresh_status"),bool(result.get("projection")),flush=True)
        if result.get("refresh_status") != 200 or not result.get("projection"):
            raise SystemExit(1)


if __name__=="__main__":
    main()
