"""One approved, bounded ERP source attempt in an isolated evaluation directory."""

from datetime import date
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
import subprocess
from time import monotonic, time

from fastapi import HTTPException

FEEDS = {"order": "KARAMAD", "approval": "APPROVAL_EVIDENCE", "supply": "RAHKARAN"}
EXTRA_APPROVAL_METADATA = (
    "dbo.tblUserFactorFlow", "dbo.tblUserFactorFlowAssign", "dbo.tblFactorDAssign",
    "dbo.tblFactorDConfirmAutoError", "dbo.vwFactorDConfirmed",
)
RELATED_SHAPES = {
    "invoices", "request_lines", "invoice_lines", "recorded_confirmations", "typed_permit_voucher_links", "order_details",
}


class EvaluationStop(RuntimeError):
    pass


class ControlledRead:
    def __init__(self, kind, scope, start, end, after, reference):
        try:
            approved = (
                os.environ["P02_LIVE_KIND"], os.environ["P02_LIVE_SCOPE"],
                date.fromisoformat(os.environ["P02_LIVE_START"]),
                date.fromisoformat(os.environ["P02_LIVE_END"]),
            )
            self.root_limit = self._number("ROOTS", 20)
            self.related_left = self._number("RELATED", 200)
            self.statement_limit = self._number("STATEMENTS", 12)
            duration = self._number("SECONDS", 40)
            self.statement_seconds = self._number("STATEMENT_SECONDS", 10)
            self.interface = self._number("INTERFACE", 2_147_483_647)
            self.address = str(IPv4Address(os.environ["P02_LIVE_ADDRESS"]))
            self.directory = Path(os.environ["P02_LIVE_DIRECTORY"])
            fields = os.environ["P02_LIVE_FIELDS"].split(",")
            permitted = {"documents", "quantities"} if kind != "approval" else {"documents", "approval_actor"}
            if (
                os.environ["P02_MODE"] != "live" or (kind, scope, start, end) != approved
                or after or reference or not 0 <= (end - start).days <= 6
                or not self.directory.is_absolute() or not self.directory.is_dir()
                or set(fields) - permitted or "documents" not in fields
                or any(os.environ.get(f"P02_{flag}_ENABLED") != ("1" if name == kind else "0")
                       for name, flag in FEEDS.items())
            ):
                raise ValueError
            self.fields = frozenset(fields)
            manual = os.environ.get("P02_MANUAL_PILOT_LIMIT")
            if manual is not None and manual not in {str(n) for n in range(2, 11)}:
                raise ValueError
            self.manual_limit = int(manual) if manual else None
            self.metadata = tuple(filter(None, os.environ.get("P02_LIVE_APPROVAL_METADATA", "").split(",")))
            if (kind != "approval" and self.metadata
                or len(self.metadata) != len(set(self.metadata))
                or set(self.metadata) - set(EXTRA_APPROVAL_METADATA)):
                raise ValueError
        except (OSError, KeyError, ValueError):
            raise HTTPException(403, detail="P02_LIVE_PROFILE_DENIED") from None
        self.started = monotonic()
        self.deadline = self.started + duration
        self.metrics = {"status": "started", "connection": {}, "catalog": {}, "statements": []}
        self.truncated = False
        self.marker = "source-attempt"

    @staticmethod
    def _number(key, maximum):
        number = int(os.environ[f"P02_LIVE_{key}"])
        if not 1 <= number <= maximum:
            raise ValueError
        return number

    def claim(self, presented_limit=None):
        if presented_limit != (str(self.manual_limit) if self.manual_limit else None):
            raise HTTPException(403, detail="P02_MANUAL_PROFILE_MISMATCH")
        if self.manual_limit is not None:
            if (self.directory / "source-attempt").exists():
                raise HTTPException(403, detail="P02_MANUAL_PROFILE_MISMATCH")
            lock = self.directory / "manual-source-active"
            try:
                lock.touch(exist_ok=False)
            except FileExistsError:
                raise HTTPException(409, detail="P02_REFRESH_BUSY") from None
            try:
                attempts = [path for path in self.directory.glob("manual-source-attempt-*") if not path.suffix]
                if len(attempts) >= self.manual_limit:
                    raise HTTPException(429, detail="P02_LIVE_BUDGET_EXHAUSTED")
                if any(time() - marker.stat().st_mtime < 30 for marker in attempts):
                    raise HTTPException(429, detail="P02_REFRESH_BACKOFF")
                self.marker = f"manual-source-attempt-{len(attempts)+1}"
                (self.directory / self.marker).touch(exist_ok=False)
            except BaseException:
                lock.unlink()
                raise
            return
        try:
            with (self.directory / "source-attempt").open("x"):
                pass
        except FileExistsError:
            raise HTTPException(429, detail="P02_LIVE_BUDGET_EXHAUSTED") from None

    def seconds(self, maximum):
        left = int(self.deadline - monotonic())
        if left < 1:
            raise EvaluationStop("elapsed_limit")
        return min(maximum, left)

    def verify_route(self, host=None):
        script = (
            f"$route = Find-NetRoute -RemoteIPAddress '{self.address}' -ErrorAction Stop | "
            "Where-Object { $_.PSObject.Properties.Name -contains 'DestinationPrefix' }; "
            f"if (@($route).Count -ne 1 -or $route.InterfaceIndex -ne {self.interface}) {{ exit 2 }}"
        )
        if host:
            if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
                raise EvaluationStop("configured_destination_mismatch")
            script += (
                f"; $ips = @([System.Net.Dns]::GetHostAddresses('{host}')); "
                f"if ($ips.Count -lt 1 -or @($ips | Where-Object {{ $_.IPAddressToString -ne '{self.address}' }}).Count) "
                "{ exit 3 }"
            )
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, timeout=self.seconds(5), check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise EvaluationStop("route_unverified") from None
        if result.returncode == 3:
            raise EvaluationStop("named_host_destination_mismatch")
        if result.returncode:
            raise EvaluationStop("route_unverified")
        self.metrics["connection"]["approved_route"] = True

    def call(self, connection, shape, read, *, related=False):
        if len(self.metrics["statements"]) >= self.statement_limit:
            raise EvaluationStop("statement_limit")
        if related and not self.related_left:
            self.truncated = True
            return []
        connection.timeout = self.seconds(self.statement_seconds)
        sample = {"shape": shape}
        self.metrics["statements"].append(sample)
        start = monotonic()
        try:
            rows = read()
            if rows is not None:
                sample["rows"] = len(rows)
            if related:
                if len(rows) > self.related_left:
                    raise EvaluationStop("related_limit")
                self.related_left -= len(rows)
                if not self.related_left:
                    self.truncated = True
            self.seconds(self.statement_seconds)
            return rows
        finally:
            sample["milliseconds"] = round((monotonic() - start) * 1000)

    def finish(self, status):
        self.metrics["status"] = status
        self.metrics["milliseconds"] = round((monotonic() - self.started) * 1000)
        statements = self.metrics["statements"]
        self.metrics["root_documents"] = sum(row.get("rows", 0) for row in statements if row["shape"] == "root_documents")
        self.metrics["related_rows"] = sum(row.get("rows", 0) for row in statements if row["shape"] in RELATED_SHAPES)
        name = f"{self.marker}.json" if self.manual_limit else "source-summary.json"
        try:
            with (self.directory / name).open("x", encoding="utf-8") as stream:
                json.dump(self.metrics, stream, ensure_ascii=True, indent=2)
        finally:
            if self.manual_limit:
                (self.directory / "manual-source-active").unlink()


def technical_error(exc):
    if isinstance(exc, EvaluationStop):
        return str(exc)
    # The existing helper may include server names in exception text. Extract only a SQLSTATE.
    code = re.search(r"\b(?:08S01|08001|28000|HYT00|HYT01|IM002)\b", str(exc))
    return {"08S01": "connection_lost", "08001": "connection_unavailable", "28000": "authentication_denied",
            "HYT00": "timeout", "HYT01": "timeout", "IM002": "driver_unavailable"}.get(
        code.group() if code else "", "source_unavailable"
    )
