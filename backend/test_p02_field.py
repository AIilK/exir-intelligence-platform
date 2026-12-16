"""Unit tests for Finance P02 /field-visits API & authorization guards."""

from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.api.v1 import p02
from app.services.p02.access import Config, Grant
from app.services.p02.store import Store
from app.services.p02.workspace import Workspace


def _make_workspace(tmp: Path, *, mode: str = "fixture", scopes=None, fields=None):
    db_path = tmp / "p02.sqlite3"
    grants_path = tmp / "grants.json"
    grants_path.write_text(json.dumps({"mode": mode, "users": {}}), encoding="utf-8")
    Store(db_path, mode).initialize()
    sc_map = {sc: ["read", "work"] for sc in (scopes or ["k:1", "k:8"])}
    grant = Grant(user_id=10, role="hybrid", scopes=sc_map, fields=frozenset(fields or []))
    cfg = Config(mode=mode, database=db_path, grants=grants_path)
    return Workspace(Store(db_path, mode), cfg, grant, {10: grant}, lambda ids: set(ids), lambda ids: {10: "کاربر تست"})


class FinanceFieldVisitsTest(unittest.TestCase):
    def test_fixture_returns_full_payload_and_redacts_customer_unless_permitted(self):
        with TemporaryDirectory() as d, patch.dict("os.environ", {"P02_UI_ENABLED": "1", "P02_FIXTURE_ENABLED": "1"}):
            ws_no_cust = _make_workspace(Path(d), mode="fixture", fields=[])
            res = p02.field_visits(ws_no_cust, date_from=date(2026, 12, 1), date_to=date(2026, 12, 10))
            self.assertGreater(len(res["route_map"]["stops"]), 0)
            self.assertTrue(all(st["customer_name"] is None for st in res["route_map"]["stops"]))

            ws_with_cust = _make_workspace(Path(d), mode="fixture", fields=["customer"])
            res2 = p02.field_visits(ws_with_cust, date_from=date(2026, 12, 1), date_to=date(2026, 12, 10))
            self.assertTrue(any(st["customer_name"] for st in res2["route_map"]["stops"]))
            self.assertGreater(len(res2["by_reason"]), 0)

    def test_scope_and_window_validation(self):
        with TemporaryDirectory() as d, patch.dict("os.environ", {"P02_UI_ENABLED": "1", "P02_FIXTURE_ENABLED": "1"}):
            ws = _make_workspace(Path(d), mode="fixture", scopes=["k:1"])
            with self.assertRaises(HTTPException) as ctx:
                p02.field_visits(ws, scope="k:8")
            self.assertEqual(ctx.exception.status_code, 403)

            with self.assertRaises(HTTPException) as ctx2:
                p02.field_visits(ws, date_from=date(2026, 11, 1), date_to=date(2026, 12, 10))
            self.assertEqual(ctx2.exception.status_code, 422)

            ws_supply_only = _make_workspace(Path(d), mode="fixture", scopes=["r:780"])
            with self.assertRaises(HTTPException) as ctx3:
                p02.field_visits(ws_supply_only)
            self.assertEqual(ctx3.exception.status_code, 403)

    def test_pilot_source_unavailable_returns_503(self):
        with TemporaryDirectory() as d, patch.dict("os.environ", {
            "P02_UI_ENABLED": "1",
            "P02_PILOT_APPROVED": "1",
            "P02_KARAMAD_ENABLED": "1",
            "P02_SOURCE_TOKEN": "x" * 40,
            "P02_SOURCE_PORT": "1",
        }):
            ws = _make_workspace(Path(d), mode="pilot", scopes=["k:8"], fields=["customer"])
            with self.assertRaises(HTTPException) as ctx:
                p02.field_visits(ws, scope="k:8", date_from=date(2026, 12, 1), date_to=date(2026, 12, 10))
            self.assertEqual(ctx.exception.status_code, 503)

    def test_pilot_stale_cache_fallback_returns_recent_payload_on_503(self):
        from types import SimpleNamespace
        from app.services.p02 import field_visits as fv

        sample = {"route_map": {"stops": []}, "by_reason": [], "summary": {"visits": 3}}

        class _FakeConn:
            responses = [(200, json.dumps(sample).encode("utf-8")), (503, b""), (503, b"")]

            def __init__(self, *args, **kwargs):
                self._status, self._body = _FakeConn.responses.pop(0)

            def request(self, *args, **kwargs):
                return None

            def getresponse(self):
                return SimpleNamespace(status=self._status, read=lambda *_a: self._body)

            def close(self):
                return None

        with fv._LIVE_CACHE_LOCK:
            fv._LIVE_CACHE.clear()
        try:
            with TemporaryDirectory() as d, patch.dict("os.environ", {
                "P02_UI_ENABLED": "1",
                "P02_PILOT_APPROVED": "1",
                "P02_KARAMAD_ENABLED": "1",
                "P02_SOURCE_TOKEN": "x" * 40,
                "P02_SOURCE_PORT": "8000",
            }), patch.object(fv.http.client, "HTTPConnection", _FakeConn), patch.object(fv, "_LIVE_CACHE_TTL", 0.0):
                ws = _make_workspace(Path(d), mode="pilot", scopes=["k:8"], fields=["customer"])
                first = p02.field_visits(ws, scope="k:8", date_from=date(2026, 12, 1), date_to=date(2026, 12, 10))
                self.assertEqual(first, sample)

                # Cache TTL (0.0) expired, upstream returns 503, but fallback (<900s) preserves last good payload.
                second = p02.field_visits(ws, scope="k:8", date_from=date(2026, 12, 1), date_to=date(2026, 12, 10))
                self.assertEqual(second, sample)

                # Outside fallback TTL (-1.0), 503 raises normally.
                with patch.object(fv, "_LIVE_STALE_FALLBACK_TTL", -1.0):
                    with self.assertRaises(HTTPException) as ctx:
                        p02.field_visits(ws, scope="k:8", date_from=date(2026, 12, 1), date_to=date(2026, 12, 10))
                    self.assertEqual(ctx.exception.status_code, 503)
        finally:
            with fv._LIVE_CACHE_LOCK:
                fv._LIVE_CACHE.clear()


if __name__ == "__main__":
    unittest.main()
