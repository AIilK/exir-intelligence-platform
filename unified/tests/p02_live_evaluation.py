"""Run explicitly approved P02 live cohorts without logging protected records."""

import argparse
from contextlib import ExitStack
from datetime import date
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import re
from secrets import token_urlsafe
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from playwright.sync_api import expect, sync_playwright

from p02_stage20 import API, PYTHON, ROOT, ROUTE, ServiceStartupError, available_port, process

FLAGS = {
    "UI", "SOURCE", "FIXTURE", "WORKFLOW", "REMINDERS", "APPROVAL_ROUTING", "APPROVAL_NOTICES",
    "EXACT_LINES", "PHYSICAL_LOGISTICS", "CROSS_ERP", "PROMOTION", "BACKGROUND", "EXTERNAL_AI",
    "KARAMAD", "APPROVAL_EVIDENCE", "RAHKARAN",
}
FEEDS = {"order": "KARAMAD", "approval": "APPROVAL_EVIDENCE", "supply": "RAHKARAN"}
OBJECTS = {
    "order": {"dbo.tblFactorD", "dbo.tblFactorF"},
    "approval": {"dbo.tblFactorD", "dbo.tblFactorDConfirm", "dbo.tblFactorFlow"},
    "supply": {"SLS3.Order", "SLS3.OrderItemProductDetail", "LGS3.IssuePermitItem",
               "LGS3.IssuePermit", "LGS3.InventoryVoucherItem", "LGS3.InventoryVoucher",
               "LGS3.InventoryVoucherSpecification"},
}
LINE_OBJECTS = {"order": {"dbo.tblFactorDLines", "dbo.tblFactorFLines"}, "supply": {"LGS3.Part"}}
APPROVAL_METADATA = {"dbo.tblUserFactorFlow", "dbo.tblUserFactorFlowAssign", "dbo.tblFactorDAssign",
                     "dbo.tblFactorDConfirmAutoError", "dbo.vwFactorDConfirmed"}
SUPPLEMENTAL_OBJECTS = OBJECTS["order"] | {
    "dbo.tblFactorDAssign", "dbo.vwFactorDConfirmed", "dbo.tblFactorB", "dbo.tblExit",
}
WINDOWS = {"initial": ["2026-11-28", "2026-12-04"], "comparison": ["2026-11-23", "2026-11-29"]}
MAXIMUM = {"roots": 20, "related": 200, "statements": 12, "seconds": 40, "statement_seconds": 10, "retries": 0}
ARTIFACTS = ROOT / "docs" / "sales_intelligence" / "evaluation" / "stage_20b"
SOURCE_STATES = {
    "ok", "source_unavailable", "elapsed_limit", "statement_limit", "related_limit", "route_unverified",
    "named_host_destination_mismatch", "configured_destination_mismatch", "identity_or_read_only_mismatch",
    "object_permissions_denied", "approved_catalog_unavailable", "invoice_relationship_unverified",
    "relationship_columns_unverified", "connection_lost", "connection_unavailable", "authentication_denied",
    "timeout", "driver_unavailable",
}
QUERY_SHAPES = {
    "read_committed", "identity", "object_grants", "scoped_catalog", "relationship_columns",
    "root_documents", "root_recheck", "invoices", "request_lines", "invoice_lines",
    "recorded_confirmations", "typed_permit_voucher_links", "order_details", "supplemental_aggregates",
}


class RejectedProfile(ValueError):
    pass


def check(condition):
    if not condition:
        raise RejectedProfile("invalid or incomplete private authorization")


def load_authorization(path, label, *, owner_confirmed=False, include_supplement=False):
    private = (Path(os.environ["LOCALAPPDATA"]) / "EXIR" / "P02" / "Stage20B").resolve(strict=True)
    check(path.resolve() == private / "authorization.json" and path.stat().st_size < 16_384)
    # Reject a file placed outside the protected owner-only template directory.
    script = (
        "$a=Get-Acl -LiteralPath $env:P02_CHECK_DIR; "
        "$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User; "
        "$rules=$a.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]); "
        "if(!$a.AreAccessRulesProtected -or @($rules | Where-Object { "
        "$_.IdentityReference -ne $sid }).Count -ne 0) {exit 2}"
    )
    result = subprocess.run(
        ["pwsh.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, "P02_CHECK_DIR": str(private)}, capture_output=True, timeout=8, check=False,
    )
    check(result.returncode == 0)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    check((data["approved"] is True or owner_confirmed) and data["approval_label"] == label and len(label.strip()) >= 3)
    check(bool(data["official_screens"]))
    check(type(data["retention_hours"]) is int and 1 <= data["retention_hours"] <= 24)
    check(type(data["comparison_enabled"]) is bool and all(data[k] == v for k, v in WINDOWS.items()))
    check(set(data["limits"]) == set(MAXIMUM))
    for key, maximum in MAXIMUM.items():
        value = data["limits"][key]
        check(type(value) is int and (value == 0 if key == "retries" else 1 <= value <= maximum))
    check(set(data["feeds"]) == set(FEEDS))
    branches = set()
    for kind, profile in data["feeds"].items():
        check(type(profile["enabled"]) is bool)
        if not profile["enabled"]:
            continue
        prefix = "r" if kind == "supply" else "k"
        check(re.fullmatch(prefix + r":[1-9][0-9]{0,14}", profile["scope"]) is not None)
        if kind != "supply":
            check(int(profile["scope"][2:]) <= 2_147_483_647)
            branches.add(profile["scope"])
        check(profile["operator"] in {"p02-hybrid", "p02-finance"})
        check(str(IPv4Address(profile["address"])) == profile["address"])
        check(type(profile["interface"]) is int and 1 <= profile["interface"] <= 2_147_483_647)
        fields = set(profile["fields"])
        allowed = {"documents", "approval_actor" if kind == "approval" else "quantities"}
        check("documents" in fields and fields <= allowed)
        optional = LINE_OBJECTS.get(kind, set())
        required = OBJECTS[kind] | (optional if "quantities" in fields else set())
        check(required <= set(profile["data_objects"]) <= OBJECTS[kind] | optional)
        check(set(profile["metadata_only"]) <= (APPROVAL_METADATA if kind == "approval" else set()))
    check(len(branches) <= 1 and any(profile["enabled"] for profile in data["feeds"].values()))
    supplement = data.get("supplemental_karamad", {})
    if include_supplement:
        check(bool(supplement))
        supplement["enabled"] = True
    if supplement:
        check(type(supplement["enabled"]) is bool)
    if supplement.get("enabled"):
        check(data["feeds"]["order"]["enabled"] and supplement["scope_from"] == "order"
              and supplement["window"] == "initial" and set(supplement["data_objects"]) == SUPPLEMENTAL_OBJECTS
              and supplement["limits"] == MAXIMUM)
    return data, private


def state_environment(directory, ports, kind, profile, dates, limits):
    finance, sales, unified = ports
    origin = f"http://127.0.0.1:{unified}"
    inherited = {key: value for key, value in os.environ.items() if not key.startswith(("P02_", "VITE_"))}
    flags = {f"P02_{flag}_ENABLED": "1" if flag in {"UI", "SOURCE", FEEDS[kind]} else "0" for flag in FLAGS}
    return {
        **inherited, **flags, "P02_MODE": "live", "P02_PILOT_APPROVED": "0", "P02_MANUAL_WORKFLOW_APPROVED": "0",
        "AUTH_ENABLED": "true", "P02_ISOLATED_PROXY": "1", "P02_ALLOWED_ORIGINS": origin,
        "DATABASE_URL": "sqlite:///" + (directory / "auth.sqlite3").as_posix(),
        "P02_EVAL_AUTH_DB": str(directory / "auth.sqlite3"),
        "P02_DATABASE": str(directory / "workspace.sqlite3"), "P02_GRANTS": str(directory / "grants.json"),
        "P02_SOURCE_SCOPES": profile["scope"], "P02_SOURCE_TOKEN": token_urlsafe(40), "P02_SOURCE_PORT": str(sales),
        "P02_LIVE_SCOPE": profile["scope"], "P02_LIVE_KIND": kind, "P02_LIVE_DIRECTORY": str(directory),
        "P02_LIVE_ADDRESS": profile["address"], "P02_LIVE_INTERFACE": str(profile["interface"]),
        "P02_LIVE_START": dates[0], "P02_LIVE_END": dates[1], "P02_LIVE_FIELDS": ",".join(profile["fields"]),
        "P02_LIVE_APPROVAL_METADATA": ",".join(profile["metadata_only"]),
        **{f"P02_LIVE_{key.upper()}": str(limits[key]) for key in limits},
        "UNIFIED_PORT": str(unified), "FINANCE_API": f"http://127.0.0.1:{finance}",
    }


def initialize(directory, env, profile):
    passwords = {role: token_urlsafe(30) for role in ("hybrid", "finance")}
    setup = (
        "import json,sys; from app import p02_evaluation as p; pw=iter(json.load(sys.stdin)); "
        "p.getpass=lambda _:next(pw); p.initialize_identities()"
    )
    subprocess.run([str(PYTHON), "-B", "-c", setup], cwd=ROOT / "backend", env=env,
                   input=json.dumps(list(passwords.values())), text=True, check=True, timeout=25,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    grants_path = directory / "grants.json"
    grants = json.loads(grants_path.read_text(encoding="utf-8"))
    role = profile["operator"].removeprefix("p02-")
    grant = next(entry for entry in grants["users"].values() if entry["role"] == role)
    grant["scopes"] = {profile["scope"]: ["read", "refresh"]}
    grant["fields"] = [field for field in profile["fields"] if field != "documents"]
    grants_path.write_text(json.dumps(grants), encoding="utf-8")
    return passwords[role]


def check_projection(page, base, kind, expected, scope):
    begin = monotonic()
    response = page.request.get(base + API + "/cases", params={"kind": kind})
    rows = response.json()["items"]
    assert response.ok and len(rows) == expected
    counts = {"roots": expected}
    # Each detail reads the persisted projection. No source request is made.
    for row in rows:
        key = row["case"]["key"]
        detail = page.request.get(base + API + "/cases/" + key)
        assert detail.ok
        view = detail.json()
        case = view["case"]
        assert case["scope"] == scope and case["kind"] == kind and case["observed_at"]
        assert all(view[field] is None for field in ("pending_role", "remaining", "physical_delivery"))
        assert not any(view[field] for field in ("can_work", "can_draft", "can_evaluate"))
        evidence = case["evidence"]
        kinds = {doc["kind"] for doc in evidence}
        counters = {
            "linked": "invoice" in kinds,
            "complete_no_link": case["state"] == "no_link_observed" and case["coverage"] == "complete",
            "cross_month": any(doc["kind"] == "invoice" and doc["date"]
                               and doc["date"][:7] != case["business_date"][:7] for doc in evidence),
            "invoice_fanout": sum(doc["kind"] == "invoice" for doc in evidence) > 1,
            "recorded_confirmations": "confirmation" in kinds,
            "permit_and_voucher": {"permit", "outbound_voucher"} <= kinds,
        }
        for metric, condition in counters.items():
            counts[metric] = counts.get(metric, 0) + bool(condition)
    counts["local_api_milliseconds"] = round((monotonic() - begin) * 1000)
    page.goto(base + ROUTE + "?tab=" + kind)
    if rows:
        page.locator(".p02-table").first.locator("tbody a").first.click()
        expect(page.get_by_role("region", name="شواهد پرونده")).to_be_visible()
        assert page.locator('[aria-label="ارزیابی آزمایشی"]').count() == 0
    else:
        expect(page.get_by_text("مشاهده‌ای در این دامنه موجود نیست.")).to_be_visible()
    return counts


def numeric_fields(record, names):
    return {key: record[key] for key in names if isinstance(record.get(key), int)}


def safe_source_metrics(path):
    record = json.loads(path.read_text(encoding="utf-8"))
    allowed = numeric_fields(record, ("milliseconds", "root_documents", "related_rows", "projected_roots"))
    allowed["status"] = record["status"] if record["status"] in SOURCE_STATES else "source_unavailable"
    if record.get("coverage") in ("complete", "partial"):
        allowed["coverage"] = record["coverage"]
    allowed["connection"] = numeric_fields(record.get("connection", {}), (
        "approved_route", "attempted", "open_milliseconds", "database_matches", "principal_matches",
        "destination_matches", "read_only_checks_passed", "named_instance_matches",
    ))
    allowed["catalog"] = numeric_fields(record.get("catalog", {}), (
        "approved_objects", "visible_objects", "objects_with_indexes", "relationship_columns", "indexed_columns",
    ))
    allowed["statements"] = [
        {"shape": row["shape"], **numeric_fields(row, ("rows", "milliseconds"))}
        for row in record.get("statements", []) if row.get("shape") in QUERY_SHAPES
    ]
    return allowed


def exercise(browser, base, directory, password, kind, profile, private, batch, review_minutes):
    context = browser.new_context()
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
    try:
        page = context.new_page()
        page.goto(base + ROUTE)
        page.locator('input[autocomplete="username"]').fill(profile["operator"])
        page.locator('input[autocomplete="current-password"]').fill(password)
        page.get_by_role("button", name="ورود", exact=True).click()
        expect(page.get_by_text("شواهد زنده · خوانش کنترل‌شده")).to_be_visible(timeout=15_000)
        page.goto(base + ROUTE + "?tab=health")
        control = page.get_by_role("button", name="خواندن نمونهٔ مجاز", exact=True)
        expect(control).to_be_enabled()
        config = page.request.get(base + API + "/config").json()
        assert config["feeds"] == [kind] and not config["workflow"]
        assert not any(config["features"][flag] for flag in ("FIXTURE", "WORKFLOW", "REMINDERS", "BACKGROUND", "EXTERNAL_AI"))
        assert not (directory / "source-attempt").exists()
        assert page.request.get(base + "/api/internal/p02/" + kind).status == 404
        with (private / f"{batch}.consumed").open("x", encoding="utf-8") as ledger:
            ledger.write("Authorized invocation reserved. This cohort is single use.\n")
        start = monotonic()
        with page.expect_response(lambda response: response.url.endswith(API + "/refresh"), timeout=45_000) as result:
            control.click()
        response = result.value
        record = {"refresh_status": response.status, "refresh_milliseconds": round((monotonic() - start) * 1000)}
        source_metrics = directory / "source-summary.json"
        if source_metrics.is_file():
            record["source"] = safe_source_metrics(source_metrics)
        if response.ok:
            try:
                payload = response.json()
                assert not payload["next_cursor"]
                record["coverage"] = payload["coverage"]
                record["finance_timings"] = payload["finance_timings"]
                record["projection"] = check_projection(page, base, kind, payload["count"], profile["scope"])
            except Exception as error:
                record["projection_error_type"] = type(error).__name__
            if review_minutes and "projection" in record:
                print(f"{batch}: official comparison window open for {review_minutes} minute(s)", flush=True)
                for _ in range(review_minutes * 2):
                    if page.is_closed():
                        break
                    page.wait_for_timeout(30_000)
        return record
    finally:
        context.close()


def live_server(target, port):
    return [str(PYTHON), "-B", "-m", "uvicorn", target, "--host", "127.0.0.1", "--port", str(port),
            "--no-proxy-headers", "--no-access-log"]


def execute_batch(browser, private, data, kind, cohort, review_minutes, *, source_command=live_server):
    batch = f"{cohort}-{kind}"
    profile = data["feeds"][kind]
    if (private / f"{batch}.consumed").exists():
        return {"status": "previously_consumed"}
    phase = "identity_setup"
    try:
        with TemporaryDirectory(prefix="run-", dir=private) as temporary, ExitStack() as stack:
            directory = Path(temporary)
            ports = set()
            while len(ports) < 3:
                ports.add(available_port())
            finance, sales, unified = sorted(ports)
            env = state_environment(directory, (finance, sales, unified), kind, profile, data[cohort], data["limits"])
            password = initialize(directory, env, profile)
            phase = "sales_startup"
            stack.enter_context(process(source_command("p02_source:app", sales),
                                        ROOT / "sales" / "backend", env, f"http://127.0.0.1:{sales}/status"))
            phase = "finance_startup"
            stack.enter_context(process(live_server("app.p02_evaluation:app", finance),
                                        ROOT / "backend", env, f"http://127.0.0.1:{finance}/api/v1/auth/status"))
            base = f"http://127.0.0.1:{unified}"
            phase = "unified_startup"
            stack.enter_context(process(["node", "server.mjs"], ROOT / "unified", env, base + ROUTE))
            phase = "browser"
            return exercise(browser, base, directory, password, kind, profile, private, batch, review_minutes)
    except Exception as error:
        # Browser exceptions may embed the protected DOM. Keep only the exception class.
        record = {"status": "failed", "error_type": type(error).__name__, "phase": phase}
        if isinstance(error, ServiceStartupError):
            record["category"] = error.category
        return record


def save(batch, record):
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    metrics_path = ARTIFACTS / "live-query-metrics.json"
    connection_path = ARTIFACTS / "connection-summary.json"
    for path, item in ((metrics_path, record), (connection_path, record.get("source", {}).get("connection", {}))):
        prior = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if record.get("status") != "previously_consumed":
            previous = prior.get("batches", {}).get(batch)
            if path == metrics_path and previous and previous.get("status") == "failed":
                prior.setdefault("recovery_history", {}).setdefault(batch, []).append(previous)
            prior.setdefault("batches", {})[batch] = item
            if path == metrics_path:
                sources = [entry.get("source", {}) for entry in prior["batches"].values()]
                prior.update(status="Authorized cohorts attempted",
                             sql_statements=sum(len(source.get("statements", [])) for source in sources),
                             root_documents=sum(source.get("root_documents", 0) for source in sources),
                             related_rows=sum(source.get("related_rows", 0) for source in sources))
            else:
                prior.update(approval_status="Private authorization verified for configured batches",
                             database_connections_attempted=sum(
                                 bool(entry.get("attempted")) for entry in prior["batches"].values()
                             ))
            path.write_text(json.dumps(prior, indent=2), encoding="utf-8")


def comparison_needed(kind, record):
    projection = record.get("projection")
    if projection is None:  # Connectivity or control failures require diagnosis before another cohort.
        return False
    required = {"order": ("linked", "complete_no_link", "cross_month", "invoice_fanout"),
                "approval": ("recorded_confirmations",), "supply": ("permit_and_voucher",)}
    return any(not projection.get(name) for name in required[kind])


def supplemental_karamad(private, data):
    batch = "initial-order-supplemental"
    try:
        with (private / f"{batch}.consumed").open("x"):
            pass
    except FileExistsError:
        return
    try:
        with TemporaryDirectory(prefix="run-", dir=private) as temporary:
            directory = Path(temporary)
            env = state_environment(directory, (0, 0, 0), "order", data["feeds"]["order"], data["initial"],
                                    data["supplemental_karamad"]["limits"])
            env["P02_LIVE_FIELDS"] = "documents"
            result = subprocess.run([str(PYTHON), "-B", "-m", "p02_supplement"], cwd=ROOT / "sales" / "backend",
                                    env=env, capture_output=True, timeout=48, check=True)
            raw = json.loads(result.stdout)
            counts = numeric_fields(raw, ("roots", "with_assignment", "in_confirmed_view",
                                          "with_related_return", "with_exit_reference"))
            if raw.get("coverage") in ("complete", "partial"):
                counts["coverage"] = raw["coverage"]
            record = {"source": safe_source_metrics(directory / "source-summary.json"), "aggregate_evidence": counts}
    except Exception as error:
        record = {"status": "failed", "error_type": type(error).__name__}
    save(batch, record)
    print(f"{batch}: {record.get('source', {}).get('status', record.get('status', 'unknown'))}", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--authorization", type=Path, required=True)
    parser.add_argument("--confirm-label", required=True)
    parser.add_argument("--owner-confirmed", action="store_true",
                        help="Use explicit approval received directly from the owner without changing the private file.")
    parser.add_argument("--include-approved-supplement", action="store_true")
    parser.add_argument("--review-minutes", type=int, choices=range(0, 16), default=0)
    args = parser.parse_args()
    try:
        data, private = load_authorization(args.authorization, args.confirm_label,
                                           owner_confirmed=args.owner_confirmed,
                                           include_supplement=args.include_approved_supplement)
        check(not args.review_minutes or bool(data["official_operator"].strip()))
        assert all(date.fromisoformat(start) <= date.fromisoformat(end) for start, end in WINDOWS.values())
    except Exception:
        raise SystemExit("Private authorization rejected. Check the Stage 20B guide.") from None
    if not (ROOT / "unified" / "dist" / "index.html").is_file():
        raise SystemExit("Build Unified before the controlled run.")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not args.review_minutes)
        for kind, profile in data["feeds"].items():
            if not profile["enabled"]:
                continue
            initial = execute_batch(browser, private, data, kind, "initial", args.review_minutes)
            save(f"initial-{kind}", initial)
            print(f"initial-{kind}: {initial.get('refresh_status', initial.get('status', 'unknown'))}", flush=True)
            if data["comparison_enabled"] and comparison_needed(kind, initial):
                comparison = execute_batch(browser, private, data, kind, "comparison", args.review_minutes)
                save(f"comparison-{kind}", comparison)
                print(f"comparison-{kind}: {comparison.get('refresh_status', comparison.get('status', 'unknown'))}", flush=True)
        browser.close()
    if data.get("supplemental_karamad", {}).get("enabled"):
        supplemental_karamad(private, data)


if __name__ == "__main__":
    main()
