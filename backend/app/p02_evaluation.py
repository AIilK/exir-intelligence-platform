"""Isolated Finance/auth composition and explicit local state setup for Stage 20."""

import argparse
from contextlib import asynccontextmanager
from getpass import getpass
import json
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.engine import make_url

from app.api.v1.p02 import router
from app.auth import guard, store as auth_store
from app.auth.router import router as auth_router
from app.core.config import settings
from app.services.p02.access import MODULE, OPS, Config
from app.services.p02.fixtures import seed
from app.services.p02.store import Store


def isolated_auth_path():
    auth_path = Path(os.environ.get("P02_EVAL_AUTH_DB", ""))
    url = make_url(settings.DATABASE_URL)
    if (
        not settings.auth_enabled or url.get_backend_name() != "sqlite"
        or not auth_path.is_absolute() or not url.database or Path(url.database).resolve() != auth_path.resolve()
    ):
        raise RuntimeError("evaluation requires explicitly isolated auth state")
    return auth_path


def evaluation_config():
    config = Config.from_env()
    auth_path = isolated_auth_path()
    if (
        config.mode not in {"fixture", "live"} or not config.database.is_absolute()
        or auth_path.resolve() in {config.database.resolve(), config.grants.resolve()}
        or any(path.parent.resolve() != auth_path.parent.resolve() for path in (config.database, config.grants))
    ):
        raise RuntimeError("evaluation requires separate absolute auth, state, and grant files in one evaluation directory")
    if config.mode == "live" and (
        not config.live_window() or os.environ.get("P02_SOURCE_ENABLED") != "1"
        or os.environ.get("P02_PILOT_APPROVED") == "1"
    ):
        raise RuntimeError("controlled live evaluation requires an explicit single-feed profile")
    return config, auth_path


@asynccontextmanager
async def lifespan(_):
    config, auth_path = evaluation_config()
    if not auth_path.is_file():
        raise RuntimeError("initialize the evaluation identity store first")
    config.registry()
    state = Store(config.database, config.mode)
    state.initialize()
    if config.mode == "fixture":
        seed(state)
    yield


app = FastAPI(title="EXIR P02 Evaluation", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.middleware("http")(guard.auth_middleware)


@app.middleware("http")
async def loopback(request: Request, call_next):
    if not request.client or request.client.host not in ("127.0.0.1", "::1"):
        return JSONResponse({"detail": "P02_EVALUATION_LOCAL_ONLY"}, status_code=404)
    return await call_next(request)


app.include_router(auth_router, prefix="/api/v1")
app.include_router(router, prefix="/api/v1")


def initialize_identities():
    config, auth_path = evaluation_config()
    if auth_path.exists() or config.grants.exists() or config.database.exists():
        raise RuntimeError("initialization requires fresh evaluation files")
    passwords = {role: getpass(f"New {role} evaluation password: ") for role in ("hybrid", "finance")}
    if any(not 8 <= len(password) <= 128 for password in passwords.values()):
        raise RuntimeError("evaluation passwords need 8–128 characters")
    auth_path.parent.mkdir(parents=True, exist_ok=True)
    auth_store.init_tables()
    users = {}
    for role, password in passwords.items():
        user = auth_store.create_user(f"p02-{role}", "کاربر ارزیابی " + role, password, [MODULE], False)
        scopes = {}
        if config.mode == "fixture":
            scopes = {k: sorted(OPS - {"refresh"}) for k in ("k:101", "r:205")}
        users[str(user["id"])] = {"role": role, "scopes": scopes,
                                  "fields": ["approval_actor", "quantities"] if scopes else []}
    with config.grants.open("x", encoding="utf-8") as file:
        json.dump({"mode": config.mode, "users": users}, file, indent=2)
    Store(config.database, config.mode).initialize()


def main():
    parser = argparse.ArgumentParser(description="Explicit P02 state initialization")
    parser.add_argument("command", choices=["init-evaluation", "init-state"])
    args = parser.parse_args()
    if args.command == "init-evaluation":
        initialize_identities()
    else:
        config = Config.from_env()
        if config.mode == "off":
            raise RuntimeError("P02 mode is disabled")
        # This command creates only the EXIR-owned P02 schema.
        Store(config.database, config.mode).initialize()


if __name__ == "__main__":
    main()

