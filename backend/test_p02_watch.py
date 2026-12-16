"""Unit tests for Finance P02 /stock-watch API & authorization guards."""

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


def _make_ws(tmp: Path, *, mode: str = "fixture", scopes=None, fields=None):
    db_path = tmp / "p02.sqlite3"
    grants_path = tmp / "grants.json"
    grants_path.write_text(json.dumps({"mode": mode, "users": {}}), encoding="utf-8")
    Store(db_path, mode).initialize()
    sc_map = {sc: ["read", "work"] for sc in (scopes or ["k:1", "k:8", "r:780"])}
    grant = Grant(user_id=10, role="hybrid", scopes=sc_map, fields=frozenset(fields or []))
    cfg = Config(mode=mode, database=db_path, grants=grants_path)
    return Workspace(Store(db_path, mode), cfg, grant, {10: grant}, lambda ids: set(ids), lambda ids: {10: "کاربر تست"})


class FinanceStockWatchTest(unittest.TestCase):
    def test_fixture_returns_shortage_expiry_and_redacts_customer(self):
        with TemporaryDirectory() as d, patch.dict("os.environ", {"P02_UI_ENABLED": "1", "P02_FIXTURE_ENABLED": "1"}):
            ws = _make_ws(Path(d), mode="fixture", fields=[])
            res = p02.stock_watch(ws, date_from=date(2026, 12, 1), date_to=date(2026, 12, 12))
            self.assertGreater(res["shortage"]["kpis"]["shortage_skus"], 0)
            self.assertEqual(res["expiry"]["status"], "ok")
            self.assertTrue(all(o["customer_name"] is None for o in res["shortage"]["at_risk_orders"]))

            ws2 = _make_ws(Path(d), mode="fixture", fields=["customer"])
            res2 = p02.stock_watch(ws2, date_from=date(2026, 12, 1), date_to=date(2026, 12, 12))
            self.assertTrue(any(o["customer_name"] for o in res2["shortage"]["at_risk_orders"]))

    def test_scope_window_and_unavailable_guards(self):
        with TemporaryDirectory() as d, patch.dict("os.environ", {"P02_UI_ENABLED": "1", "P02_FIXTURE_ENABLED": "1"}):
            ws = _make_ws(Path(d), mode="fixture", scopes=["k:1"])
            with self.assertRaises(HTTPException) as ctx:
                p02.stock_watch(ws, scope="k:8")
            self.assertEqual(ctx.exception.status_code, 403)
            with self.assertRaises(HTTPException) as ctx2:
                p02.stock_watch(ws, date_from=date(2026, 11, 1), date_to=date(2026, 12, 12))
            self.assertEqual(ctx2.exception.status_code, 422)

        with TemporaryDirectory() as d, patch.dict("os.environ", {
            "P02_UI_ENABLED": "1", "P02_PILOT_APPROVED": "1", "P02_KARAMAD_ENABLED": "1",
            "P02_SOURCE_TOKEN": "x" * 40, "P02_SOURCE_PORT": "1",
        }):
            ws_pilot = _make_ws(Path(d), mode="pilot", scopes=["k:8"], fields=["customer"])
            with self.assertRaises(HTTPException) as ctx3:
                p02.stock_watch(ws_pilot, scope="k:8", date_from=date(2026, 12, 1), date_to=date(2026, 12, 12))
            self.assertEqual(ctx3.exception.status_code, 503)

    def test_pilot_stale_cache_fallback_returns_recent_payload_on_503(self):
        from types import SimpleNamespace
        from app.services.p02 import stock_watch as sw

        sample = {"shortage": {"kpis": {"shortage_skus": 2}, "at_risk_orders": []}, "expiry": {"status": "ok"}}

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

        with sw._LIVE_CACHE_LOCK:
            sw._LIVE_CACHE.clear()
        try:
            with TemporaryDirectory() as d, patch.dict("os.environ", {
                "P02_UI_ENABLED": "1", "P02_PILOT_APPROVED": "1", "P02_KARAMAD_ENABLED": "1",
                "P02_SOURCE_TOKEN": "x" * 40, "P02_SOURCE_PORT": "8000",
            }), patch.object(sw.http.client, "HTTPConnection", _FakeConn), patch.object(sw, "_LIVE_CACHE_TTL", 0.0):
                ws_pilot = _make_ws(Path(d), mode="pilot", scopes=["k:8"], fields=["customer"])
                first = p02.stock_watch(ws_pilot, scope="k:8", date_from=date(2026, 12, 1), date_to=date(2026, 12, 12))
                self.assertEqual(first, sample)

                second = p02.stock_watch(ws_pilot, scope="k:8", date_from=date(2026, 12, 1), date_to=date(2026, 12, 12))
                self.assertEqual(second, sample)

                with patch.object(sw, "_LIVE_STALE_FALLBACK_TTL", -1.0):
                    with self.assertRaises(HTTPException) as ctx:
                        p02.stock_watch(ws_pilot, scope="k:8", date_from=date(2026, 12, 1), date_to=date(2026, 12, 12))
                    self.assertEqual(ctx.exception.status_code, 503)
        finally:
            with sw._LIVE_CACHE_LOCK:
                sw._LIVE_CACHE.clear()


if __name__ == "__main__":
    unittest.main()
