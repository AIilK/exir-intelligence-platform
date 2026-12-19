"""P02 grants are independent of global administrator privileges."""

from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading

from fastapi import HTTPException

from .contracts import SCOPE

MODULE = "hybridOperations"
FLAGS = (
    "UI", "FIXTURE", "KARAMAD", "APPROVAL_EVIDENCE", "APPROVAL_ROUTING",
    "APPROVAL_NOTICES", "EXACT_LINES", "RAHKARAN", "PHYSICAL_LOGISTICS",
    "CROSS_ERP", "CUSTOMER", "WORKFLOW", "REMINDERS", "PROMOTION", "BACKGROUND", "EXTERNAL_AI",
)
LIVE_FEEDS = {"order": "KARAMAD", "approval": "APPROVAL_EVIDENCE", "supply": "RAHKARAN"}
FIXTURE_ONLY = {"APPROVAL_ROUTING", "APPROVAL_NOTICES", "EXACT_LINES", "PHYSICAL_LOGISTICS", "CROSS_ERP", "PROMOTION"}
ROLES = {"hybrid", "finance", "supply", "coordinator", "reviewer"}
OPS = {"read", "work", "assign", "draft", "refresh", "evaluate", "policy"}
FIELDS = {"approval_actor", "quantities", "customer"}
_CURSOR_SECRET = secrets.token_bytes(32)
_GRANTS_LOCK = threading.Lock()


def enabled(flag):
    return os.environ.get(f"P02_{flag}_ENABLED") == "1"


def default_full_env_path() -> Path:
    """Return the workstation-local env file path for full-dashboard P02 mode."""
    local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return local_app / "EXIR" / "P02" / "full" / "p02.env"


def load_full_dashboard_env() -> bool:
    """Load workstation-local P02 full-dashboard settings on startup without touching .env or tests."""
    if "P02_MODE" in os.environ:
        return False
    env_path = default_full_env_path()
    if not env_path.is_file():
        return False
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        k = key.strip()
        if k.startswith("P02_"):
            os.environ.setdefault(k, val.strip())
    return True


@dataclass(frozen=True)
class Config:
    mode: str
    database: Path | None
    grants: Path | None

    @classmethod
    def from_env(cls):
        mode = os.environ.get("P02_MODE", "off")
        if mode not in {"fixture", "live", "pilot"} or not enabled("UI"):
            return cls("off", None, None)
        if mode == "fixture" and not enabled("FIXTURE"):
            return cls("off", None, None)
        if mode == "pilot" and os.environ.get("P02_PILOT_APPROVED") != "1":
            return cls("off", None, None)
        db = Path(os.environ.get("P02_DATABASE", ""))
        grants = Path(os.environ.get("P02_GRANTS", ""))
        if not db.is_absolute() or not grants.is_absolute() or db.resolve() == grants.resolve():
            raise HTTPException(503, detail="P02_CONFIG_REQUIRED")
        return cls(mode, db, grants)

    def allows(self, capability):
        if self.mode == "off" or capability == "EXTERNAL_AI":
            return False
        if self.mode == "live" and os.environ.get("P02_LIVE_KIND"):
            return capability in {"UI", LIVE_FEEDS.get(os.environ["P02_LIVE_KIND"])} and enabled(capability)
        if capability in FIXTURE_ONLY:
            return self.mode == "fixture" and enabled(capability)
        if capability == "BACKGROUND":
            return self.mode == "pilot" and enabled(capability) and os.environ.get("P02_PILOT_APPROVED") == "1"
        return enabled(capability)

    def live_window(self):
        from datetime import date
        kind = os.environ.get("P02_LIVE_KIND")
        if self.mode != "live" or not kind:
            return None
        try:
            scope = os.environ["P02_LIVE_SCOPE"]
            start = date.fromisoformat(os.environ["P02_LIVE_START"])
            end = date.fromisoformat(os.environ["P02_LIVE_END"])
            if (
                kind not in LIVE_FEEDS or not self.allows(LIVE_FEEDS[kind])
                or not re.fullmatch(SCOPE, scope) or (kind == "supply") != scope.startswith("r:")
                or not 0 <= (end - start).days <= 6
            ):
                raise ValueError
            return kind, scope, start, end
        except (ValueError, KeyError) as exc:
            raise HTTPException(503, detail="P02_LIVE_PROFILE_REQUIRED") from exc

    def registry(self):
        try:
            with self.grants.open("rb") as stream:
                raw = stream.read(65_537)
            if len(raw) > 65_536:
                raise ValueError
            body = json.loads(raw)
            if body["mode"] != self.mode or not isinstance(body["users"], dict):
                raise ValueError
            return {int(key): Grant.parse(int(key), value) for key, value in body["users"].items()}
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise HTTPException(503, detail="P02_GRANTS_UNAVAILABLE") from exc


@dataclass(frozen=True)
class Grant:
    user_id: int
    scopes: dict[str, frozenset[str]]
    role: str
    fields: frozenset[str]

    @classmethod
    def parse(cls, user_id, value):
        scopes = value["scopes"]
        role = value["role"]
        fields = frozenset(value.get("fields", []))
        if user_id < 1 or role not in ROLES or not fields <= FIELDS or not isinstance(scopes, dict):
            raise ValueError("invalid grant")
        result = {}
        for scope, ops in scopes.items():
            if not isinstance(ops, list) or not re.fullmatch(SCOPE, scope):
                raise ValueError("invalid scope")
            permitted = frozenset(ops)
            if not permitted <= OPS or "read" not in permitted:
                raise ValueError("invalid operations")
            result[scope] = permitted
        return cls(user_id, result, role, fields)

    def permits(self, operation, scope):
        return operation in self.scopes.get(scope, ())

    def require(self, operation, scope):
        if not self.permits("read", scope):
            raise HTTPException(404, detail="P02_NOT_FOUND")
        if not self.permits(operation, scope):
            raise HTTPException(403, detail="P02_FORBIDDEN")


def authenticated_grant(user, registry):
    if not user or not user.get("is_active") or not user.get("id"):
        raise HTTPException(401, detail="P02_AUTH_REQUIRED")
    grant = registry.get(user["id"])
    if MODULE not in user.get("modules", ()) or not grant or not grant.scopes:
        raise HTTPException(403, detail="P02_FORBIDDEN")
    return grant


def _signature(binding, value):
    message = json.dumps([binding, value], ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    return hmac.new(_CURSOR_SECRET, message.encode(), hashlib.sha256).hexdigest()


def cursor(binding, value):
    return f"{value}.{_signature(binding, value)}"


def cursor_value(binding, token):
    if token is None:
        return None
    value, _, digest = token.rpartition(".")
    if not value or not hmac.compare_digest(_signature(binding, value), digest):
        raise HTTPException(422, detail="P02_CURSOR_INVALID")
    return value


def _default_scopes(users_map: dict) -> list[str]:
    env_scopes = [
        s.strip() for s in os.environ.get("P02_SOURCE_SCOPES", "").split(",")
        if s.strip() and re.fullmatch(SCOPE, s.strip())
    ]
    if env_scopes:
        return list(dict.fromkeys(env_scopes))
    found = {
        s for entry in users_map.values()
        if isinstance(entry, dict) and isinstance(entry.get("scopes"), dict)
        for s in entry["scopes"] if re.fullmatch(SCOPE, str(s))
    }
    return sorted(found)


def sync_user_grant(user_id: int, has_access: bool) -> bool:
    """Sync a user's entry in P02 grants.json when module access changes in user admin."""
    if int(user_id) < 1:
        return False
    try:
        cfg = Config.from_env()
    except HTTPException:
        return False
    if cfg.mode == "off" or not cfg.grants or not cfg.grants.is_file():
        return False

    key = str(int(user_id))
    with _GRANTS_LOCK:
        try:
            body = json.loads(cfg.grants.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(body, dict) or body.get("mode") != cfg.mode or not isinstance(body.get("users"), dict):
            return False

        users_map = body["users"]
        if has_access:
            if key in users_map:
                return False
            scopes = _default_scopes(users_map)
            if not scopes:
                return False
            users_map[key] = {
                "role": "hybrid",
                "scopes": {
                    s: ["read", "work", "assign", "draft", "refresh", "policy"]
                    for s in scopes
                },
                "fields": ["customer", "approval_actor", "quantities"],
            }
        else:
            if key not in users_map:
                return False
            del users_map[key]

        fd, tmp_name = tempfile.mkstemp(dir=cfg.grants.parent, prefix=".grants.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(body, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            os.replace(tmp_name, cfg.grants)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return True

