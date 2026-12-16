"""Verify the V1 manual refresh with a scoped fixture or the approved live pair."""

import argparse
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from playwright.sync_api import expect, sync_playwright

from p02_live_evaluation import (MAXIMUM, WINDOWS, check_projection, initialize, live_server,
                                 load_authorization, safe_source_metrics, state_environment)
from p02_live_offline import SIMULATED_SQL
from p02_stage20 import API, ROOT, PYTHON, ROUTE, available_port, process

OUT = ROOT / "docs/sales_intelligence/evaluation/release_v1"


@contextmanager
def temporary_state(*, prefix, directory=None):
    temp = TemporaryDirectory(prefix=prefix, dir=directory)
    try:
        yield Path(temp.name)
    finally:
        # Windows can briefly retain SQLite handles after the owned process tree exits.
        for retry in range(20):
            try:
                temp.cleanup()
                break
            except OSError:
                if retry == 19:
                    raise
                sleep(.25)


def run(state, ledger, profile, synthetic):
    ports = set()
    while len(ports) < 3:
        ports.add(available_port())
    f,s,u = sorted(ports)
    finance,sales,base = (f"http://127.0.0.1:{port}" for port in (f,s,u))
    env=state_environment(state,(f,s,u),"order",profile,WINDOWS["initial"],MAXIMUM)
    env.pop("P02_ISOLATED_PROXY")
    env.update(EXIR_STAGE20C_OFFLINE="1",FINANCE_API_URL=finance,SALES_API=sales,
               UNIFIED_HOST="127.0.0.1",SALES_AUTH_ENABLED="true",P02_MANUAL_PILOT_LIMIT="2",
               P02_LIVE_DIRECTORY=str(ledger))
    password=initialize(state,env,profile)
    with ExitStack() as stack:
        for service,directory,port,check in (
            ("finance",ROOT/"backend",f,finance+"/api/v1/auth/status"),
            ("sales",ROOT/"sales/backend",s,sales+"/__stage20c_ready"),
        ):
            args=live_server("p02_platform_offline_app:app",port)+["--app-dir",str(Path(__file__).parent)]
            if synthetic and service=="sales":
                startup=SIMULATED_SQL + """
import sys, uvicorn
sys.path.insert(0,sys.argv[1])
uvicorn.run('p02_platform_offline_app:app',host='127.0.0.1',port=int(sys.argv[2]),
            proxy_headers=False, access_log=False)
"""
                args=[str(PYTHON),"-B","-c",startup,str(Path(__file__).parent),str(port)]
            stack.enter_context(process(args,directory,{**env,"EXIR_STAGE20C_SERVICE":service},check))
        stack.enter_context(process(["node","server.mjs"],ROOT/"unified",env,base+"/"))
        with sync_playwright() as pw:
            browser=pw.chromium.launch()
            context=browser.new_context()
            context.route("**/*",lambda route: route.continue_() if route.request.url.startswith(base+"/") else route.abort())
            page=context.new_page()
            assert context.request.post(base+"/api/v1/auth/login",
                                        data={"username":profile["operator"],"password":password}).ok
            page.goto(base+ROUTE+"?tab=health")
            expect(page.get_by_text("شواهد زنده · خوانش کنترل‌شده")).to_be_visible(timeout=15000)
            assert not list(ledger.glob("manual-source-attempt-*"))
            assert context.request.get(base+"/api/internal/p02/order").status==404
            assert not page.get_by_role("link",name="پیگیری‌ها و وظایف").count()
            records=[]
            for attempt in (1,2):
                button=page.get_by_role("button",name="تازه‌سازی شواهد")
                with page.expect_response(lambda response: response.url.endswith(API+"/refresh"),timeout=48000) as response:
                    button.click()
                reply=response.value
                assert reply.status==200, reply.status
                payload=reply.json()
                metrics=safe_source_metrics(ledger/f"manual-source-attempt-{attempt}.json")
                projected=check_projection(page,base,"order",payload["count"],profile["scope"])
                records.append({"http":reply.status,"coverage":payload["coverage"],"projection":projected,
                                "source":metrics,"finance_timings":payload["finance_timings"]})
                OUT.mkdir(parents=True,exist_ok=True)
                path=OUT/("manual-offline.json" if synthetic else "manual-live.json")
                path.write_text(json.dumps(records,indent=2),encoding="utf-8")
                print("Verified refresh",attempt,"roots",payload["count"],flush=True)
                page.goto(base+ROUTE+"?tab=health")
                if attempt==1:
                    if synthetic:
                        immediate=context.request.post(base+API+"/refresh",headers={"Origin":base},data={
                            "kind":"order","scope":profile["scope"],"start":WINDOWS["initial"][0],
                            "end":WINDOWS["initial"][1],
                        })
                        assert immediate.status==429
                    page.wait_for_timeout(31000)
            expect(page.get_by_role("button",name="تازه‌سازی شواهد")).to_be_disabled()
            assert len(list(ledger.glob("manual-source-attempt-*.json")))==2
            context.close()
            browser.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--approved-live-pair",action="store_true")
    args=parser.parse_args()
    if args.approved_live_pair:
        private=Path(os.environ["LOCALAPPDATA"])/"EXIR/P02/Stage20B"
        approved,private=load_authorization(private/"authorization.json","P02-20B-2026-12-05",owner_confirmed=True)
        profile=approved["feeds"]["order"]
        if not profile["enabled"] or set(profile["fields"])!={"documents","quantities"}:
            raise SystemExit("Approved private order scope unavailable")
        ledger=private/"p02-v1-approved-pair"
        ledger.mkdir()  # Exclusive workload allocation. Preserve this across failures and reruns.
        with temporary_state(prefix="v1-run-",directory=private) as state:
            run(state,ledger,profile,False)
    else:
        profile={"operator":"p02-hybrid","scope":"k:11","address":"192.0.2.1","interface":10,
                 "fields":["documents"],"metadata_only":[]}
        with temporary_state(prefix="p02-v1-smoke-") as state:
            ledger=state/"ledger"
            ledger.mkdir()
            run(state,ledger,profile,True)


if __name__=="__main__":
    main()
