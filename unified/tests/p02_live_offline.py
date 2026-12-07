"""Controlled-profile browser smoke with the SQL connection replaced locally."""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

from p02_live_evaluation import MAXIMUM, WINDOWS, execute_batch
from p02_stage20 import PYTHON

SIMULATED_SQL = """
from datetime import date
import p02_source as source

class Connection:
    timeout = 10

    def close(self):
        pass

def forbidden(*args, **kwargs):
    raise AssertionError("offline smoke must never connect to ERP")

def rows(_connection, sql, *args):
    observed = date(2026, 12, 1)
    later = date(2027, 1, 1)
    if "tblFactorD WHERE" in sql:
        return [(5, 23, 1405, observed, 1, 11, None, b"version")]
    if "tblFactorF WHERE" in sql:
        return [(20, 5, 90, 1406, later, None, 11)]
    if "tblFactorDConfirm s" in sql:
        return [(5, 3, None, None, 1, 1)]
    if "[Order] WHERE" in sql:
        return [(8, "SAMPLE", 1405, observed, 2, 71, None, b"version")]
    if "pi.ReferenceType=1" in sql:
        return [(8, 24, "PERMIT", observed, 2, 45, "VOUCHER", later, 2)]
    raise AssertionError("unexpected offline SQL shape")

source.sql_source.connect = forbidden
source._connection = lambda *args: Connection()
source._rows = rows
"""


def offline_source(target, port):
    startup = SIMULATED_SQL + """
import sys
import uvicorn
uvicorn.run(sys.argv[1], host="127.0.0.1", port=int(sys.argv[2]),
            proxy_headers=False, access_log=False)
"""
    return [str(PYTHON), "-B", "-c", startup, target, str(port)]


def main():
    profiles = {
        kind: {"enabled": True, "operator": "p02-hybrid", "scope": scope, "address": "192.0.2.1",
               "interface": 10, "fields": ["documents"], "metadata_only": []}
        for kind, scope in (("order", "k:11"), ("approval", "k:11"), ("supply", "r:71"))
    }
    data = {**WINDOWS, "feeds": profiles, "limits": MAXIMUM}
    expected = {"order": "cross_month", "approval": "recorded_confirmations", "supply": "permit_and_voucher"}
    with TemporaryDirectory(prefix="exir-p02-controlled-offline-") as temporary, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for kind, metric in expected.items():
            result = execute_batch(browser, Path(temporary), data, kind, "initial", 0, source_command=offline_source)
            assert result.get("refresh_status") == 200, (
                kind, result.get("refresh_status"), result.get("error_type"), result.get("phase"),
            )
            assert result.get("projection", {}).get(metric) == 1, (kind, result.get("projection_error_type"))
            assert result["source"]["root_documents"] == 1 and result["coverage"] == "complete"
            print(kind, "PASS (offline SQL simulation)", flush=True)
        browser.close()


if __name__ == "__main__":
    main()
