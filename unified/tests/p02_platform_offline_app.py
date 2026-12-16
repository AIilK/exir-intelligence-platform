"""Offline adapters for the normal Finance and Sales application entry points."""

import os
import sys
from urllib.parse import urlsplit

from fastapi.responses import JSONResponse

if os.environ.get("EXIR_STAGE20C_OFFLINE") != "1":
    raise RuntimeError("Stage 20C fixture profile required")

finance = urlsplit(os.environ["FINANCE_API_URL"])
live = os.environ.get("P02_MODE") == "live"
if finance.scheme != "http" or finance.hostname != "127.0.0.1" or not finance.port:
    raise RuntimeError("isolated Finance origin required")


def outbound_boundary(event, args):
    # Windows asyncio creates its wakeup socket on a dynamically assigned port.
    if event == "socket.connect" and (not isinstance(args[1], tuple) or args[1][0] != "127.0.0.1"):
        raise RuntimeError("Stage 20C blocked outbound connection")


sys.addaudithook(outbound_boundary)
import pyodbc


def no_sql(*args, **kwargs):
    raise RuntimeError("Stage 20C blocked SQL Server connection")


if not live or os.environ["EXIR_STAGE20C_SERVICE"] == "finance":
    pyodbc.connect = no_sql
elif (os.environ.get("P02_LIVE_KIND") not in
      ({"order", "approval", "supply"} if os.environ.get("P02_MANUAL_PILOT_LIMIT") else {"order"})
      or os.environ.get("P02_WORKFLOW_ENABLED") != "0"
      or os.environ.get("P02_BACKGROUND_ENABLED") != "0"):
    raise RuntimeError("Stage 20C controlled order profile required")
FINANCE_GET = {"/", "/api/v1/auth/status", "/api/v1/auth/me", "/api/v1/auth/modules", "/api/v1/reminders"}
AUTH_POST = {"/api/v1/auth/login", "/api/v1/auth/logout"}
SALES_GET = {
    "/api/meta", "/api/stamp", "/api/overview", "/api/monthly", "/api/hybrid", "/api/products",
    "/api/customers", "/api/team", "/api/analysis", "/api/request-days",
}

if os.environ["EXIR_STAGE20C_SERVICE"] == "finance":
    from app.main import app

    def allowed(path, method):
        if path.startswith("/api/v1/p02/"):
            return True  # Existing fixture role, grant and origin checks remain in force.
        return (method == "GET" and path in FINANCE_GET) or (method == "POST" and path in AUTH_POST)
else:
    import pandas as pd
    import app as sales
    app = sales.app
    sales.CONFIG = sales.Path(os.environ["P02_DATABASE"]).with_name("synthetic-sales-config.json")
    row = {field: "Synthetic" for field in sales.loader.TEXT}
    row.update(date="1405/09/01", branch="Synthetic Hybrid", seller_code="1", product_code="2",
               customer_code="3", branch_code="4", supervisor_code="5", qty=10, gross=1_000_000,
               vol_disc=0, payable=1_000_000, inv_no="1", inv_id=1, dist_return=0)
    sample = sales.loader._normalize(pd.DataFrame([row]))
    sales.loader.finish(sample, None)
    if not live:
        sales.STATE.update(data={
        "sales": sample.assign(month="1405/09"), "requests": None, "customers": None,
        "plan_inputs": None,
        "meta": {"month": "1405/09", "month_from": "1405/09/01", "month_to": "1405/09/30",
                 "today": "1405/09/02", "source": "fixture", "core_categories": ["Synthetic"], "months": []},
        }, stamp=1)

    def allowed(path, method):
        return method == "GET" and (path in SALES_GET or path.startswith(("/api/detail/", "/api/internal/p02/")))


@app.middleware("http")
async def evaluation_boundary(request, call_next):
    if not request.client or request.client.host != "127.0.0.1":
        return JSONResponse({"detail": "local evaluation only"}, status_code=404)
    if request.url.path == "/__stage20c_ready":
        return JSONResponse({"status": "ready"})
    if not allowed(request.url.path, request.method):
        return JSONResponse({"detail": "unavailable in offline evaluation"}, status_code=503)
    return await call_next(request)
