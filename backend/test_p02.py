"""Stage 20: isolated domain, workflow, security and API tests."""

import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI, HTTPException, Request

from app.api.v1 import p02
from app.services.p02.access import Config, Grant, authenticated_grant
from app.services.p02.contracts import Case, CaseLink, DraftChange, PolicyInput, Refresh, SourceLine, TaskChange, TaskCreate
from app.services.p02.fixtures import seed, sample_quantity
from app.services.p02.lifecycle import Allocation, reconcile_quantity, repeated_products
from app.services.p02.store import Store, at_offset, timestamp
from app.services.p02.sync import Feed, Synchronizer, load_feed
from app.services.p02.workspace import Workspace

OP = ["read", "work", "assign", "draft", "refresh", "evaluate", "policy"]
MODE = {
    "P02_MODE": "fixture", "P02_UI_ENABLED": "1", "P02_FIXTURE_ENABLED": "1",
    "P02_WORKFLOW_ENABLED": "1", "P02_REMINDERS_ENABLED": "1", "P02_EXACT_LINES_ENABLED": "1",
    "P02_APPROVAL_ROUTING_ENABLED": "1", "P02_APPROVAL_NOTICES_ENABLED": "1", "P02_PROMOTION_ENABLED": "1",
    "P02_ALLOWED_ORIGINS": "http://127.0.0.1:5180",
}


class HistoricalCoverageTest(unittest.TestCase):

    def test_historical_windows_have_no_gaps(self):
        from app.services.p02 import operational

        first = date(2024, 12, 12)
        today = date(2026, 12, 6)

        windows = operational.historical_windows(
            "order", "k:4", first.isoformat(), today,
        )

        self.assertEqual(windows[0].start, first)
        self.assertEqual(windows[-1].end, today)

        for window in windows:
            self.assertLessEqual(
                (window.end - window.start).days, 31,
            )
            self.assertEqual(window.scope, "k:4")

        for previous, following in zip(windows, windows[1:]):
            self.assertEqual(
                following.start,
                previous.end + timedelta(days=1),
            )

        self.assertEqual(
            sum((w.end - w.start).days + 1 for w in windows),
            (today - first).days + 1,
        )

    def test_completed_windows_survive_day_change(self):
        from app.services.p02 import operational

        first = "2024-12-12"
        today = date(2026, 12, 6)

        before = operational.historical_windows(
            "order", "k:4", first, today,
        )

        after = operational.historical_windows(
            "order", "k:4", first,
            today + timedelta(days=1),
        )

        for window in before:
            if (window.end - window.start).days == 31:
                self.assertIn(window, after)

    def test_historical_plan_preserves_other_feeds(self):
        from app.services.p02 import operational

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plan.json"

            path.write_text(json.dumps({
                "operator_id": 1,
                "partitions": [
                    {
                        "kind": "order",
                        "scope": "k:4",
                        "history_start": "2024-12-12",
                    },
                    {
                        "kind": "approval",
                        "scope": "k:4",
                        "lookback_days": 7,
                    },
                    {
                        "kind": "supply",
                        "scope": "r:862",
                        "lookback_days": 7,
                    },
                ],
                "reminder_operators": [1],
            }), encoding="utf-8")

            with patch.dict(
                "os.environ",
                {"P02_OPERATIONAL_PLAN": str(path)},
                clear=True,
            ), patch.object(
                operational,
                "utc_now",
                return_value=datetime(
                    2026, 12, 6, 10,
                    tzinfo=timezone.utc,
                ),
            ):
                operator, commands, recipients = operational.plan()

            self.assertEqual(operator, 1)
            self.assertEqual(recipients, {1})

            self.assertEqual(
                {c.kind for c in commands},
                {"order", "approval", "supply"},
            )

            orders = [
                c for c in commands if c.kind == "order"
            ]

            self.assertEqual(
                orders[0].start, date(2024, 12, 12),
            )
            self.assertEqual(
                orders[-1].end, date(2026, 12, 6),
            )

    def test_invalid_historical_ranges_are_rejected(self):
        from app.services.p02 import operational

        for start in ("2027-01-01", "1900-01-01", "invalid"):
            with self.assertRaises(ValueError):
                operational.historical_windows(
                    "order", "k:4", start,
                    date(2026, 12, 6),
                )


class FixtureHarness(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = {
            **MODE, "P02_DATABASE": str(self.root / "fixture.sqlite3"),
            "P02_GRANTS": str(self.root / "grants.json"),
        }
        patcher = patch.dict("os.environ", env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = Config.from_env()
        self.store = Store(self.config.database, "fixture")
        self.store.initialize()
        seed(self.store)
        self.registry = {
            1: Grant.parse(1, {"role": "hybrid", "scopes": {"k:101": OP}, "fields": ["quantities"]}),
            2: Grant.parse(2, {"role": "finance", "scopes": {"k:101": OP}}),
            3: Grant.parse(3, {"role": "supply", "scopes": {"r:205": OP}}),
        }
        self.w = self.work(1)

    def work(self, actor):
        return Workspace(self.store, self.config, self.registry[actor], self.registry, set)


class FixtureTest(FixtureHarness):

    def test_operational_overview_candidate_count_matches_list(self):
        from app.services.p02.fixtures import baseline

        data = baseline()[2].model_dump()

        data["approval_snapshot"] = {
            "gross": "100",
            "discount": "0",
            "vat": "0",
            "total": "100",
            "confirmed_in_view": False,
            "flows": [{
                "id": 23,
                "code": 101,
                "name": "supervisor",
                "priority": 1,
                "limit_price": "-1",
                "active": True,
                "all_line": True,
            }],
            "routing_candidate": {
                "flow_id": 23,
                "name": "supervisor",
                "priority": 1,
                "configured_users": 1,
            },
        }

        case = Case.model_validate(data)

        other = case.model_copy(update={
            "key": "approval:900002",
            "scope": "k:102",
        })

        with patch.dict("os.environ", {
            "P02_MODE": "live",
            "P02_UI_ENABLED": "1",
            "P02_APPROVAL_EVIDENCE_ENABLED": "1",
            "P02_LIVE_KIND": "",
            "P02_DATABASE": str(
                self.root / "isolated-live.sqlite3"
            ),
        }):
            config = Config.from_env()
            store = Store(config.database, config.mode)
            store.initialize()

            with store.transaction(write=True) as db:
                for item in (case, other):
                    partition = f"test:{item.scope}:approval"

                    db.execute(
                        """INSERT INTO feeds
                        (partition_key,scope,kind,status)
                        VALUES(?,?,?,'fresh')""",
                        (partition, item.scope, "approval"),
                    )

                    store.observe(db, item, partition)

            viewer = Workspace(
                store, config, self.registry[1],
                self.registry, set,
            )

            metrics = viewer.overview()["metrics"]

            rows = viewer.list_cases(
                "approval", None, None, 20,
                focus="candidate",
            )["items"]

            self.assertEqual(metrics["candidate"], 1)
            self.assertEqual(metrics["candidate"], len(rows))
            self.assertIsNone(metrics["pending"])
            self.assertEqual(
                rows[0]["case"].scope, "k:101"
            )

            with store.transaction(write=True) as db:
                db.execute("UPDATE feeds SET status='failed'")

            self.assertEqual(
                viewer.overview()["metrics"]["candidate"], 0,
            )

            self.assertFalse(
                viewer.list_cases(
                    "approval", None, None, 20,
                    focus="candidate",
                )["items"]
            )

            with patch.dict("os.environ", {
                "P02_APPROVAL_EVIDENCE_ENABLED": "0"
            }):
                self.assertIsNone(
                    viewer.overview()["metrics"]["candidate"]
                )


    def test_document_search_reopen_and_attributed_relationship(self):
        rows = self.w.list_cases("order", None, None, 20, search="١٠١")["items"]
        self.assertEqual([row["case"].key for row in rows], ["order:1001"])
        self.assertFalse(self.w.list_cases("order", None, None, 20, search="%")["items"])
        body = TaskCreate(case="order:1001", purpose="invoice", next_action="review", reason="review reason",
                          evidence_ref="f:8001", due_at=datetime(2026, 12, 5, 21, tzinfo=timezone.utc))
        task = self.w.create_task(body)["task"]
        notes = self.w.task_detail(task["id"])["notes"]
        self.assertEqual({note["category"] for note in notes}, {"reason", "evidence_ref"})
        task = self.w.change_task(task["id"], TaskChange(version=task["version"], action="claim"))
        with patch("app.services.p02.workspace.timestamp", wraps=timestamp) as clock:
            clock.side_effect = lambda value=None: timestamp(value or datetime(2026, 12, 6, 11, tzinfo=timezone.utc))
            self.assertEqual(len(self.w.task_list(None, None, None, 20, "today")["items"]), 1)
        key = task["id"]
        task = self.w.change_task(key, TaskChange(version=task["version"], action="close_local"))
        reopen = TaskChange(version=task["version"], action="reopen", note="New decision")
        restarted = self.work(1)
        self.assertEqual(restarted.change_task(key, reopen)["state"], "open")
        self.assertEqual(restarted.task_detail(key)["notes"][0]["body"], "New decision")
        with self.assertRaises(HTTPException):
            restarted.change_task(key, reopen)
        link = CaseLink(target="supply:2001", reason="Review of both official documents")
        with self.assertRaises(HTTPException) as denied:
            self.w.link_cases("order:1001", link)
        self.assertEqual(denied.exception.status_code, 404)
        combined = Grant.parse(1, {"role":"hybrid", "scopes":{"k:101":OP, "r:205":["read"]}})
        member = Workspace(restarted.store, self.config, combined, {1:combined}, set)
        self.assertTrue(member.link_cases("order:1001", link)["created"])
        self.assertEqual(member.case_links("order:1001")[0]["author"], 1)
        self.assertFalse(self.w.case_links("order:1001"))
        self.assertFalse(self.work(3).case_links("supply:2001"))

    def test_approval_private_fields_are_detail_only(self):
        from app.services.p02.fixtures import baseline

        data = baseline()[2].model_dump()

        data["approval_snapshot"] = {
            "gross": "100",
            "discount": "0",
            "vat": "0",
            "total": "100",
            "confirmed_in_view": False,
            "flows": [{
                "id": 23, "code": 101, "name": "supervisor",
                "priority": 1, "limit_price": "-1",
                "active": True, "all_line": True,
            }],
            "routing_candidate": {
                "flow_id": 23, "name": "supervisor",
                "priority": 1, "configured_users": 1,
                "user_refs": [77],
                "user_names": {77: "Test Reviewer"},
            },
        }

        data["customer"] = {
            "ref": 101, "code": "TEST", "name": "Test Customer"
        }

        data["customer_finance"] = {
            "credit": "1000",
            "branch_returned_count": 1,
            "branch_returned_amount": "100",
        }

        data["request_finance"] = {
            "document_total": "100",
            "paid": "30",
            "remain": "70",
        }

        case = Case.model_validate(data)

        with self.store.transaction(write=True) as db:
            self.store.observe(db, case, "fixture:k:101:approval")

        permitted = Grant.parse(1, {
            "role": "hybrid",
            "scopes": {"k:101": ["read"]},
            "fields": ["customer", "approval_actor"],
        })

        viewer = Workspace(
            self.store, self.config, permitted,
            {1: permitted}, set,
        )

        with patch.dict("os.environ", {"P02_CUSTOMER_ENABLED": "1"}):
            hidden = self.w.detail(case.key)["case"]

            self.assertIsNone(hidden.request_finance)
            self.assertIsNone(hidden.customer_finance)
            self.assertEqual(
                hidden.approval_snapshot.routing_candidate.user_refs, [],
            )

            self.assertFalse(
                hidden.approval_snapshot.routing_candidate.user_names
            )

            visible = viewer.detail(case.key)["case"]

            self.assertEqual(
                visible.customer_finance.branch_returned_count, 1
            )

            self.assertEqual(
                visible.approval_snapshot.routing_candidate.user_names,
                {77: "Test Reviewer"},
            )

            self.assertEqual(
                visible.request_finance.remain, Decimal("70"),
            )
            self.assertEqual(
                visible.approval_snapshot.routing_candidate.user_refs, [77],
            )

            listed = viewer.list_cases(
                "approval", None, None, 5,
            )["items"][0]["case"]

            self.assertIsNone(listed.request_finance)
            self.assertIsNone(listed.customer_finance)
            self.assertEqual(
                listed.approval_snapshot.routing_candidate.user_refs, [],
            )

    def test_customer_projection_is_detail_only_scoped_and_individually_granted(self):
        from app.services.p02.contracts import Customer
        from app.services.p02.fixtures import baseline

        current = baseline()[0].model_copy(update={"customer": Customer(ref=101, code="fixture", name="fixture")})
        previous = current.model_copy(update={"key": "order:1009", "business_date": date(2026, 12, 1)})
        other_scope = previous.model_copy(update={"key": "order:1010", "scope": "k:102"})
        with self.store.transaction(write=True) as db:
            for case in (current, previous, other_scope):
                self.store.observe(db, case, f"fixture:{case.scope}:order")
        permitted = Grant.parse(1, {"role":"hybrid", "scopes":{"k:101":["read"],"k:102":["read"]}, "fields":["customer"]})
        reviewer = Workspace(self.store, self.config, permitted, {1:permitted}, set)
        self.assertIsNone(reviewer.detail(current.key)["case"].customer)
        with patch.dict("os.environ", {"P02_CUSTOMER_ENABLED":"1"}):
            self.assertIsNone(self.w.detail(current.key)["case"].customer)
            detail = reviewer.detail(current.key)
            self.assertEqual(detail["case"].customer.ref, 101)
            self.assertEqual([row["key"] for row in detail["customer_history"]], [previous.key])
            self.assertTrue(all(row["case"].customer is None for row in reviewer.list_cases("order", None, None, 5)["items"]))

    def test_scoped_projection_and_fields(self):
        one = self.w.list_cases("order", None, None, 1)
        self.assertEqual([x["case"].key for x in one["items"]], ["order:1001"])
        self.assertIsNone(one["next_cursor"])
        self.assertIsNone(self.w.detail("order:1001")["remaining"])
        self.assertEqual(len(self.w.detail("order:1001")["case"].evidence), 2)
        self.assertFalse(self.work(2).detail("order:1001")["case"].request_lines)
        for key in ("order:1002", "supply:2001"):
            with self.assertRaises(HTTPException) as error:
                self.w.detail(key)
            self.assertEqual(error.exception.status_code, 404)
        self.assertEqual(self.work(3).detail("supply:2001")["case"].scope, "r:205")

    def test_versioned_tasks_drafts_and_idempotent_creation(self):
        body = TaskCreate(case="order:1001", purpose="invoice", next_action="fixture action",
                          command_id="3fb559ed-e505-4ed1-ad75-3a105ea0c834")
        task = self.w.create_task(body)["task"]
        self.assertTrue(self.w.create_task(body)["reused"])
        self.assertTrue(self.w.create_task(body.model_copy(update={"command_id": None}))["reused"])
        key = task["id"]
        task = self.w.change_task(key, TaskChange(version=task["version"], action="claim"))
        with self.assertRaises(HTTPException):
            self.w.change_task(key, TaskChange(version=1, action="close_local"))
        with self.assertRaises(HTTPException):
            self.w.change_task(key, TaskChange(version=task["version"], action="assign", assignee=3))
        self.w.draft(key, create=True)
        with self.assertRaises(HTTPException):
            self.w.copy_draft(key, 1)
        self.w.change_draft(key, DraftChange(version=1, action="review"))
        self.assertTrue(self.w.copy_draft(key, 1)["text"])
        self.w.change_draft(key, DraftChange(version=1, action="edit", text="new synthetic revision"))
        with self.assertRaises(HTTPException):
            self.w.copy_draft(key, 2)
        task = self.w.change_task(key, TaskChange(version=task["version"], action="report_action", note="fixture note"))
        self.assertEqual(task["state"], "awaiting_evidence")
        task = self.w.change_task(key, TaskChange(version=task["version"], action="close_local"))
        self.assertEqual(task["state"], "closed_local")
        self.assertEqual(self.w.create_task(body)["task"]["id"], key)
        self.assertNotEqual(self.w.create_task(body.model_copy(update={"command_id": None}))["task"]["id"], key)

    def test_reminders_assignment_restart_and_revocation(self):
        task = self.w.create_task(TaskCreate(
            case="order:1001", purpose="invoice", next_action="fixture", due_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
        ))["task"]
        self.assertEqual(self.w.reminders()["created"], 0)
        self.w.change_task(task["id"], TaskChange(version=task["version"], action="claim"))
        self.assertEqual(self.w.reminders()["created"], 1)
        new = Workspace(Store(self.config.database, "fixture"), self.config, self.registry[1], self.registry, set)
        self.assertEqual(new.reminders()["created"], 0)
        item = new.notices(20)["items"][0]
        self.assertEqual(self.work(2).notices(20)["unread"], 0)
        limited = Grant.parse(1, {"role": "hybrid", "scopes": {"k:101": ["read"]}})
        self.assertEqual(Workspace(self.store, self.config, limited, self.registry, set).notices(20)["unread"], 0)
        new.acknowledge(item["id"])
        self.assertEqual(new.notices(20)["unread"], 0)

    def test_approval_fixture_handoff_replay_and_visibility(self):
        self.assertTrue(self.w.evaluate("approval:1001", "pending")["changed"])
        self.assertFalse(self.w.evaluate("approval:1001", "pending")["changed"])
        self.assertEqual(self.w.notices(20)["unread"], 1)
        self.w.evaluate("approval:1001", "handoff")
        self.assertEqual(self.w.notices(20)["unread"], 0)
        self.assertEqual(self.work(2).notices(20)["unread"], 1)
        self.w.evaluate("approval:1001", "approved")
        self.assertIsNone(self.w.detail("approval:1001")["pending_role"])
        self.assertTrue(self.w.evaluate("approval:1001", "reopened")["changed"])
        self.assertEqual(self.w.detail("approval:1001")["pending_role"], "hybrid")

    def test_fixture_promotion_rules_and_unknown_deadline(self):
        self.assertIsNone(self.w.evaluate("order:1001", "promotion")["invoice_deadline"])
        policy = PolicyInput(
            scope="k:101", key="promotion", version=0,
            effective_from=date(2026, 12, 1), effective_to=date(2027, 1, 5),
            registration_deadline=date(2026, 12, 21), invoice_deadline=date(2026, 12, 31),
        )
        self.w.policies("k:101", policy)
        self.assertTrue(self.w.evaluate("order:1001", "promotion").get("task_id"))
        self.assertIsNone(self.w.evaluate("order:1001", "promotion").get("task_id"))
        with self.assertRaises(HTTPException):
            self.w.policies("k:101", policy)

    def test_abort_rolls_back_observation_and_audit(self):
        with self.assertRaises(RuntimeError):
            with self.store.transaction(write=True) as db:
                self.store.audit(db, "k:101", "demo", 1, "rollback")
                raise RuntimeError("synthetic transaction interruption")
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit").fetchone()[0], 0)
        with self.assertRaises(RuntimeError):
            Store(self.config.database, "live").initialize()

    def test_signed_cursor_scope(self):
        view = self.w.detail("order:1001")["case"]
        with self.store.transaction(write=True) as db:
            self.store.observe(db, view.model_copy(update={"key": "order:1101"}), "fixture:k:101:order")
        token = self.w.list_cases("order", None, None, 1)["next_cursor"]
        self.assertTrue(token)
        self.assertEqual(self.w.list_cases("order", None, token, 1)["items"][0]["case"].key, "order:1101")
        with self.assertRaises(HTTPException):
            self.work(2).list_cases("order", None, token, 1)

    def test_erp_refresh_is_prohibited_in_fixture(self):
        command = Refresh(kind="order", scope="k:101", start=date(2026, 12, 1), end=date(2026, 12, 31))
        def unexpected(*_):
            self.fail("fixture must not call source")
        with self.assertRaises(HTTPException):
            Synchronizer(self.w, unexpected).refresh(command)

    def test_overview_counts_match_scope_role_and_focus(self):
        approval_key = "approval:1001"
        self.w.evaluate(approval_key, "pending")
        self.assertEqual(self.w.overview()["metrics"]["pending"], 1)
        self.assertEqual(self.work(2).overview()["metrics"]["pending"], 0)
        self.assertEqual([x["case"].key for x in self.w.list_cases("approval", None, None, 5, "pending")["items"]],
                         [approval_key])
        self.w.evaluate(approval_key, "handoff")
        self.assertEqual(self.w.overview()["metrics"]["pending"], 0)
        self.assertEqual(self.work(2).overview()["metrics"]["pending"], 1)
        task = self.w.create_task(TaskCreate(
            case="order:1001", purpose="invoice", next_action="fixture action",
            due_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
        ))["task"]
        self.w.change_task(task["id"], TaskChange(version=task["version"], action="claim"))
        summary = self.w.overview()
        self.assertEqual({key: summary["metrics"][key] for key in ("active", "mine", "due", "overdue")},
                         {"active": 1, "mine": 1, "due": 0, "overdue": 1})
        self.assertEqual([x["id"] for x in self.w.task_list(None, None, None, 20, "overdue")["items"]], [task["id"]])
        self.assertEqual(self.work(2).overview()["metrics"]["mine"], 0)
        self.assertEqual(self.work(3).overview()["metrics"]["active"], 0)
        self.assertEqual(self.work(3).overview()["queue"], [])
        self.assertEqual(self.work(3).overview()["recent"], [])
        self.assertEqual([x["id"] for x in summary["recent"]], [task["id"]])
        with patch.dict("os.environ", {"P02_APPROVAL_ROUTING_ENABLED": "0"}):
            self.assertIsNone(self.w.overview()["metrics"]["pending"])

    def test_fixture_recovery_retains_last_success_and_observation(self):
        key = "order:1001"
        original = self.w.detail(key)["case"].observed_at
        self.w.evaluate(key, "recover")
        last_success = self.w.health()[0]["success_at"]
        self.assertIsNotNone(last_success)
        self.w.evaluate(key, "fail")
        self.assertEqual(self.w.health()[0]["success_at"], last_success)
        self.assertEqual(self.w.overview()["metrics"]["investigate"], 1)
        self.assertEqual(self.w.list_cases("order", None, None, 5, "investigate")["items"][0]["case"].key, key)
        self.w.evaluate(key, "partial")
        self.assertEqual(self.w.health()[0]["success_at"], last_success)
        self.w.evaluate(key, "recover")
        self.assertEqual(self.w.overview()["metrics"]["investigate"], 0)
        self.assertEqual(self.w.detail(key)["case"].observed_at, original)

    def test_repeated_sku_is_reported_without_allocating_or_leaking_lines(self):
        key = "order:1001"
        line = SourceLine(document_id=1001, row=2, product=1, quantity=Decimal("3"), unit="عدد")
        case = self.w.detail(key)["case"]
        updated = case.model_copy(update={"request_lines": [*case.request_lines, line]})
        self.assertTrue(repeated_products(updated.request_lines))
        with self.store.transaction(write=True) as db:
            self.store.observe(db, updated, "fixture:k:101:order")
        self.assertIsNone(self.w.detail(key)["remaining"])
        self.assertTrue(any("تکراری" in entry for entry in self.w.assistance(key, "missing").uncertainties))
        self.assertFalse(any("تکراری" in entry for entry in self.work(2).assistance(key, "missing").uncertainties))


class ContractsTest(unittest.TestCase):
    def test_quantity_rules_and_units(self):
        self.assertEqual(reconcile_quantity(sample_quantity("partial_order"))["remaining"], "40")
        adjusted = reconcile_quantity(sample_quantity("adjusted"))
        self.assertEqual(adjusted["remaining"], "0")
        self.assertEqual(adjusted["closure"], "complete")
        for scenario in ("unknown", "partial_source"):
            self.assertIsNone(reconcile_quantity(sample_quantity(scenario))["remaining"])
        evidence = sample_quantity("partial_order")
        evidence.allocations.append(Allocation(id="return", effect="return", unit="عدد", quantity=Decimal("3")))
        self.assertEqual(reconcile_quantity(evidence)["invoiced"], "60")
        evidence.allocations.append(Allocation(id="void", reverses="demo-1", effect="void", unit="عدد", quantity=Decimal("25")))
        self.assertEqual(reconcile_quantity(evidence)["invoiced"], "35")
        evidence.allocations.append(Allocation(id="wrong", unit="carton", quantity=Decimal("1")))
        self.assertIsNone(reconcile_quantity(evidence)["remaining"])

    def test_off_and_live_flags_fail_closed(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(Config.from_env().mode, "off")
        with patch.dict("os.environ", {f"P02_{x}_ENABLED": "1" for x in p02.FLAGS}, clear=True):
            config = Config("live", None, None)
            for flag in ("APPROVAL_ROUTING", "APPROVAL_NOTICES", "EXACT_LINES", "PHYSICAL_LOGISTICS",
                         "CROSS_ERP", "EXTERNAL_AI", "PROMOTION", "BACKGROUND"):
                self.assertFalse(config.allows(flag))

    def test_administrator_and_system_do_not_supply_scope(self):
        for user in (
            {"id": 8, "is_active": True, "is_admin": True, "modules": ["hybridOperations"]},
            {"id": 0, "is_active": True, "is_admin": True, "modules": []},
        ):
            with self.assertRaises(HTTPException):
                authenticated_grant(user, {})

    def test_customer_finance_evidence_contract(self):
        from app.services.p02.contracts import CustomerFinanceEvidence

        result = CustomerFinanceEvidence.model_validate({
            "credit": "1000",
            "branch_returned_count": 2,
            "branch_returned_amount": "300",
        })

        self.assertEqual(result.branch_returned_count, 2)

        for invalid in (
            {"branch_returned_count": 0,
             "branch_returned_amount": "100"},
            {"branch_returned_count": 1,
             "branch_returned_amount": None},
            {"credit": "-1"},
            {},
        ):
            with self.assertRaises(ValueError):
                CustomerFinanceEvidence.model_validate(invalid)

    def test_request_finance_contract(self):
        from app.services.p02.contracts import RequestFinance

        result = RequestFinance.model_validate({
            "document_total": "100",
            "paid": "30",
            "remain": "70",
        })

        self.assertEqual(result.remain, Decimal("70"))

        with self.assertRaises(ValueError):
            RequestFinance.model_validate({
                "document_total": "100",
                "paid": "30",
                "remain": "99",
            })

    def test_candidate_contract_rejects_inconsistent_routing(self):
        from app.services.p02.contracts import ApprovalSnapshot

        data = {
            "gross": "300",
            "discount": "60",
            "vat": "24",
            "total": "264",
            "confirmed_in_view": False,
            "flows": [{
                "id": 23,
                "code": 101,
                "name": "supervisor",
                "priority": 1,
                "limit_price": "-1",
                "active": True,
                "all_line": True,
            }],
            "routing_candidate": {
                "flow_id": 23,
                "name": "supervisor",
                "priority": 1,
                "configured_users": 1,
            },
        }

        result = ApprovalSnapshot.model_validate(data)
        self.assertEqual(result.routing_candidate.flow_id, 23)

        data["confirmed_in_view"] = True

        with self.assertRaises(ValueError):
            ApprovalSnapshot.model_validate(data)

        data["confirmed_in_view"] = False
        data["routing_candidate"]["flow_id"] = 999

        with self.assertRaises(ValueError):
            ApprovalSnapshot.model_validate(data)

    def test_operational_approval_snapshot_contract(self):
        data = {
            "key": "approval:5",
            "kind": "approval",
            "scope": "k:12",
            "number": "5",
            "business_date": "2026-12-01",
            "observed_at": "2026-12-01T10:00:00+00:00",
            "coverage": "complete",
            "state": "recorded",
            "approval_snapshot": {
                "gross": "3000",
                "discount": "600",
                "vat": "240",
                "total": "2640",
                "confirmed_in_view": False,
                "flows": [],
            },
        }

        result = Case.model_validate(data)

        self.assertEqual(
            result.approval_snapshot.total,
            Decimal("2640"),
        )

        data.update(
            key="order:5",
            kind="order",
            state="no_link_observed",
        )

        with self.assertRaises(ValueError):
            Case.model_validate(data)

    def test_large_operational_case_contract(self):
        data = {
            "key": "order:5",
            "kind": "order",
            "scope": "k:11",
            "number": "5",
            "business_date": "2026-12-01",
            "observed_at": "2026-12-01T10:00:00+00:00",
            "coverage": "complete",
            "state": "no_link_observed",
            "request_lines": [
                {
                    "document_id": 5,
                    "row": n,
                    "product": 101,
                    "quantity": "1",
                }
                for n in range(1, 451)
            ],
        }

        case = Case.model_validate(data)
        self.assertEqual(len(case.request_lines), 450)

        data["request_lines"] = data["request_lines"] * 5

        with self.assertRaises(ValueError):
            Case.model_validate(data)

    def test_source_page_rejects_bad_scope_and_incomplete_absence(self):
        now = datetime.now(timezone.utc)
        record = Case(key="order:7", scope="k:102", kind="order", number="fixture", observed_at=now,
                      business_date=date(2026, 12, 8), coverage="complete", state="no_link_observed")
        request = Refresh(kind="order", scope="k:101", start=date(2026, 12, 1), end=date(2026, 12, 31))
        with self.assertRaises(ValueError):
            Synchronizer._verify(request, 0, Feed(items=[record], after=None, coverage="complete", observed_at=now))
        with self.assertRaises(ValueError):
            Case.model_validate({**record.model_dump(), "coverage": "partial"})


class RefreshTest(unittest.TestCase):

    def test_open_approval_scan_and_daily_reminders(self):
        from app.services.p02 import operational

        env = {
            "P02_OPERATIONAL_SYNC_ENABLED": "1",
            "P02_APPROVAL_OPEN_SCAN": "1",
            "P02_APPROVAL_DAILY_ENABLED": "1",
            "P02_APPROVAL_EVIDENCE_ENABLED": "1",
            "P02_BACKGROUND_ENABLED": "1",
            "P02_PILOT_APPROVED": "1",
        }

        with tempfile.TemporaryDirectory() as folder, patch.dict(
            "os.environ", env, clear=True
        ):
            store = Store(Path(folder) / "open.sqlite3", "pilot")
            store.initialize()

            config = Config("pilot", store.path, None)

            grant = Grant.parse(1, {
                "role": "reviewer",
                "scopes": {"k:101": ["read", "refresh"]},
            })

            viewer = Workspace(
                store, config, grant, {1: grant}, set
            )

            command = Refresh(
                kind="approval", scope="k:101",
                start=date(2026, 12, 1),
                end=date(2026, 12, 6),
            )

            def reader(_command, after, size=20):
                now = datetime.now(timezone.utc)
                items = []

                for native_id in (5, 6):
                    snapshot = {
                        "gross": "100",
                        "discount": "0",
                        "vat": "0",
                        "total": "100",
                        "confirmed_in_view": False,
                        "flows": [{
                            "id": 23,
                            "code": 101,
                            "name": "supervisor",
                            "priority": 1,
                            "limit_price": "-1",
                            "active": True,
                            "all_line": True,
                        }],
                    }

                    if native_id == 5:
                        snapshot["routing_candidate"] = {
                            "flow_id": 23,
                            "name": "supervisor",
                            "priority": 1,
                            "configured_users": 1,
                        }

                    items.append(Case.model_validate({
                        "key": f"approval:{native_id}",
                        "number": str(native_id),
                        "scope": "k:101",
                        "kind": "approval",
                        "business_date": "2026-09-01",
                        "raw_status": 0,
                        "observed_at": now,
                        "coverage": "complete",
                        "state": "recorded",
                        "approval_snapshot": snapshot,
                    }))

                return Feed(
                    items=items, after=None,
                    coverage="complete", observed_at=now
                )

            def empty(*args):
                return Feed(
                    items=[], after=None, coverage="complete",
                    observed_at=datetime.now(timezone.utc)
                )

            with patch.object(
                operational, "plan",
                return_value=(1, [command], {1})
            ):
                result = Synchronizer(viewer, reader).refresh(
                    command, resume=True
                )

                self.assertEqual(result["cycle_status"], "fresh")

                rows = viewer.list_cases(
                    "approval", None, None, 20,
                    focus="candidate"
                )["items"]

                self.assertEqual(len(rows), 2)
                self.assertEqual(
                    viewer.overview()["metrics"]["candidate"], 2
                )

                self.assertEqual(viewer.daily_approval_reminders(), 2)
                self.assertEqual(viewer.daily_approval_reminders(), 0)
                notice_page = viewer.notices(20)
                self.assertEqual(notice_page["unread"], 2)
                self.assertIsNotNone(notice_page["items"][0]["case_number"])
                self.assertEqual(viewer.acknowledge_all()["acknowledged"], 2)
                self.assertEqual(viewer.notices(20)["unread"], 0)

                with store.transaction(write=True) as db:
                    db.execute("UPDATE feeds SET retry_at=NULL")

                Synchronizer(viewer, empty).refresh(
                    command, resume=True
                )

                self.assertFalse(
                    viewer.list_cases(
                        "approval", None, None, 20,
                        focus="candidate"
                    )["items"]
                )

                self.assertEqual(
                    viewer.detail("approval:5")["freshness"], "stale"
                )

                self.assertEqual(viewer.daily_approval_reminders(), 0)
                self.assertFalse(viewer.notices(20)["items"])

                with store.transaction() as db:
                    self.assertEqual(
                        db.execute("SELECT COUNT(*) FROM cases").fetchone()[0],
                        2,
                    )

    def test_open_approval_scan_accepts_and_isolates_confirmed_requests(self):
        from app.services.p02 import operational

        env = {
            "P02_OPERATIONAL_SYNC_ENABLED": "1",
            "P02_APPROVAL_OPEN_SCAN": "1",
            "P02_APPROVAL_EVIDENCE_ENABLED": "1",
            "P02_BACKGROUND_ENABLED": "1",
            "P02_PILOT_APPROVED": "1",
        }

        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", env, clear=True):
            store = Store(Path(folder) / "open_confirmed.sqlite3", "pilot")
            store.initialize()
            config = Config("pilot", store.path, None)
            grant = Grant.parse(1, {"role": "reviewer", "scopes": {"k:101": ["read", "refresh"]}})
            viewer = Workspace(store, config, grant, {1: grant}, set)
            command = Refresh(kind="approval", scope="k:101", start=date(2026, 12, 1), end=date(2026, 12, 6))

            def reader(_command, after, size=20):
                now = datetime.now(timezone.utc)
                base_flow = [{
                    "id": 23, "code": 101, "name": "supervisor",
                    "priority": 1, "limit_price": "-1", "active": True, "all_line": True,
                }]
                items = [
                    Case.model_validate({
                        "key": "approval:11", "number": "11", "scope": "k:101", "kind": "approval",
                        "business_date": "2026-09-01", "raw_status": 0, "observed_at": now, "coverage": "complete",
                        "state": "recorded",
                        "approval_snapshot": {
                            "gross": "100", "discount": "0", "vat": "0", "total": "100",
                            "confirmed_in_view": False, "flows": base_flow,
                            "routing_candidate": {"flow_id": 23, "name": "supervisor", "priority": 1, "configured_users": 1},
                        },
                    }),
                    Case.model_validate({
                        "key": "approval:12", "number": "12", "scope": "k:101", "kind": "approval",
                        "business_date": "2026-09-01", "raw_status": 0, "observed_at": now, "coverage": "complete",
                        "state": "recorded",
                        "approval_snapshot": {
                            "gross": "200", "discount": "0", "vat": "0", "total": "200",
                            "confirmed_in_view": True, "flows": base_flow, "routing_candidate": None,
                        },
                    }),
                ]
                return Feed(items=items, after=None, coverage="complete", observed_at=now)

            def empty(*args):
                return Feed(items=[], after=None, coverage="complete", observed_at=datetime.now(timezone.utc))

            with patch.object(operational, "plan", return_value=(1, [command], {1})):
                result = Synchronizer(viewer, reader).refresh(command, resume=True)
                self.assertEqual(result["cycle_status"], "fresh")

                candidate_keys = [r["case"].key for r in viewer.list_cases("approval", None, None, 20, focus="candidate")["items"]]
                confirmed_keys = [r["case"].key for r in viewer.list_cases("approval", None, None, 20, focus="confirmed")["items"]]
                stage_confirmed_keys = [
                    r["case"].key for r in viewer.list_cases("approval", None, None, 20, focus="candidate", stage="confirmed")["items"]
                ]

                self.assertEqual(candidate_keys, ["approval:11"])
                self.assertEqual(confirmed_keys, ["approval:12"])
                self.assertEqual(stage_confirmed_keys, ["approval:12"])

                with store.transaction(write=True) as db:
                    db.execute("UPDATE feeds SET retry_at=NULL")

                Synchronizer(viewer, empty).refresh(command, resume=True)
                self.assertEqual(viewer.list_cases("approval", None, None, 20, focus="candidate")["items"], [])
                self.assertEqual(viewer.list_cases("approval", None, None, 20, focus="confirmed")["items"], [])

    def test_recurring_transient_failure_grace_preserves_fresh_cases_until_third_failure(self):
        from app.services.p02 import operational

        env = {
            "P02_OPERATIONAL_SYNC_ENABLED": "1",
            "P02_APPROVAL_OPEN_SCAN": "1",
            "P02_APPROVAL_EVIDENCE_ENABLED": "1",
            "P02_BACKGROUND_ENABLED": "1",
            "P02_PILOT_APPROVED": "1",
        }

        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", env, clear=True):
            store = Store(Path(folder) / "grace.sqlite3", "pilot")
            store.initialize()
            config = Config("pilot", store.path, None)
            grant = Grant.parse(1, {"role": "reviewer", "scopes": {"k:101": ["read", "refresh"]}})
            viewer = Workspace(store, config, grant, {1: grant}, set)
            command = Refresh(kind="approval", scope="k:101", start=date(2026, 12, 1), end=date(2026, 12, 6))

            def good_reader(_command, after, size=20):
                now = datetime.now(timezone.utc)
                return Feed(
                    items=[
                        Case.model_validate({
                            "key": "approval:51", "number": "51", "scope": "k:101", "kind": "approval",
                            "business_date": "2026-09-01", "raw_status": 0, "observed_at": now, "coverage": "complete",
                            "state": "recorded",
                            "approval_snapshot": {
                                "gross": "100", "discount": "0", "vat": "0", "total": "100",
                                "confirmed_in_view": False,
                                "flows": [{"id": 23, "code": 101, "name": "supervisor", "priority": 1, "limit_price": "-1", "active": True, "all_line": True}],
                                "routing_candidate": {"flow_id": 23, "name": "supervisor", "priority": 1, "configured_users": 1},
                            },
                        }),
                    ],
                    after=None, coverage="complete", observed_at=now,
                )

            def failing_reader(*args):
                raise OSError("temporary timeout")

            with patch.object(operational, "plan", return_value=(1, [command], {1})):
                self.assertEqual(Synchronizer(viewer, good_reader).refresh(command, resume=True)["cycle_status"], "fresh")
                with store.transaction() as db:
                    initial_complete = db.execute(
                        "SELECT value FROM metadata WHERE key='approval-scan-complete:k:101'",
                    ).fetchone()[0]

                # Failures #1 and #2 stay within grace window: status stays 'fresh' and list_cases stays populated.
                for attempt in (1, 2):
                    with store.transaction(write=True) as db:
                        db.execute("UPDATE feeds SET retry_at=NULL")
                    with self.assertRaises(HTTPException) as ctx:
                        Synchronizer(viewer, failing_reader).refresh(command, resume=True)
                    self.assertEqual(ctx.exception.status_code, 503)
                    self.assertEqual(
                        [r["case"].key for r in viewer.list_cases("approval", None, None, 20, focus="candidate")["items"]],
                        ["approval:51"],
                    )
                    with store.transaction() as db:
                        feed_row = db.execute("SELECT status FROM feeds WHERE scope='k:101'").fetchone()
                        self.assertEqual(feed_row["status"], "fresh")
                        complete_after = db.execute(
                            "SELECT value FROM metadata WHERE key='approval-scan-complete:k:101'",
                        ).fetchone()[0]
                        self.assertEqual(complete_after, initial_complete)
                        last_audit = db.execute("SELECT event FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0]
                        self.assertEqual(last_audit, "source_transient_failed")

                # Failure #3 flips feed status to 'failed' and drops the stale feed from live candidate queue.
                with store.transaction(write=True) as db:
                    db.execute("UPDATE feeds SET retry_at=NULL")
                with self.assertRaises(HTTPException) as ctx:
                    Synchronizer(viewer, failing_reader).refresh(command, resume=True)
                self.assertEqual(ctx.exception.status_code, 503)
                with store.transaction() as db:
                    self.assertEqual(db.execute("SELECT status FROM feeds WHERE scope='k:101'").fetchone()["status"], "failed")
                    self.assertEqual(db.execute("SELECT event FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0], "source_failed")
                self.assertEqual(viewer.list_cases("approval", None, None, 20, focus="candidate")["items"], [])

    def test_operational_sync_stays_idle_without_active_ui_and_wakes_on_activity(self):
        import os
        from starlette.requests import Request
        from app.api.v1 import p02 as p02_api
        from app.automation import p02_job
        from app.services.p02 import operational

        p02_job.reset_ui_activity()
        try:
            with tempfile.TemporaryDirectory() as folder, patch.dict(
                "os.environ",
                {
                    "P02_MODE": "pilot",
                    "P02_PILOT_APPROVED": "1",
                    "P02_UI_ENABLED": "1",
                    "P02_OPERATIONAL_SYNC_ENABLED": "1",
                    "P02_BACKGROUND_ENABLED": "1",
                    "P02_KARAMAD_ENABLED": "1",
                    "P02_APPROVAL_EVIDENCE_ENABLED": "1",
                    "P02_SYNC_ONLY_WHEN_ACTIVE": "1",
                    "P02_SYNC_IDLE_SECONDS": "420",
                    "EXIR_P02_CONTROLLED_RUNTIME": "1",
                },
                clear=True,
            ):
                db_path = Path(folder) / "idle.sqlite3"
                grants_path = Path(folder) / "grants.json"
                plan_path = Path(folder) / "plan.json"
                Store(db_path, "pilot").initialize()
                grants_path.write_text(json.dumps({
                    "mode": "pilot",
                    "users": {"1": {"role": "hybrid", "scopes": {"k:1": ["read", "refresh"]}, "fields": []}},
                }), encoding="utf-8")
                plan_path.write_text(json.dumps({
                    "operator_id": 1,
                    "reminder_operators": [1],
                    "partitions": [{"kind": "approval", "scope": "k:1", "lookback_days": 14}],
                }), encoding="utf-8")
                os.environ["P02_DATABASE"] = str(db_path)
                os.environ["P02_GRANTS"] = str(grants_path)
                os.environ["P02_OPERATIONAL_PLAN"] = str(plan_path)

                with patch.object(p02_job.Synchronizer, "refresh") as mock_refresh, \
                     patch.object(p02_api, "active_ids", return_value={1}):
                    idle_res = p02_job.run_operational()
                    self.assertEqual(idle_res["status"], "idle")
                    self.assertEqual(idle_res["pages_committed"], 0)
                    mock_refresh.assert_not_called()

                    # Global /config and /notices must NOT mark UI active
                    def make_req(path_str: str) -> Request:
                        req = Request({"type": "http", "method": "GET", "path": path_str, "headers": []})
                        req.state.user = {"id": 1}
                        return req

                    with patch.object(p02_api.settings, "auth_enabled", True), \
                         patch.object(p02_api.guard, "request_token", return_value="tok"), \
                         patch.object(p02_api.auth_store, "user_for_token", return_value={"id": 1, "is_active": True, "modules": ["hybridOperations"]}):
                        p02_api.workspace(make_req("/api/v1/p02/config"))
                        p02_api.workspace(make_req("/api/v1/p02/notices"))
                        self.assertFalse(p02_job.is_ui_active())

                        # Visiting an actual P02 operational route marks UI active
                        p02_api.workspace(make_req("/api/v1/p02/overview"))
                        self.assertTrue(p02_job.is_ui_active())

                    # Now run_operational runs normally instead of staying idle
                    mock_refresh.return_value = {"cycle_status": "fresh"}
                    active_res = p02_job.run_operational()
                    self.assertEqual(active_res["status"], "complete")
                    mock_refresh.assert_called_once()

                # Also verify order recurring cooldown is >= 540s (~600s) vs approval ~300s
                store = Store(db_path, "pilot")
                config = Config("pilot", db_path, grants_path)
                grant = config.registry()[1]
                viewer = Workspace(store, config, grant, {1: grant}, set)
                cmd_order = Refresh(kind="order", scope="k:1", start=date(2026, 12, 1), end=date(2026, 12, 6))
                with patch.object(operational, "plan", return_value=(1, [cmd_order], {1})):
                    res = Synchronizer(
                        viewer,
                        lambda *a: Feed(items=[], after=None, coverage="complete", observed_at=datetime.now(timezone.utc)),
                    ).refresh(cmd_order, resume=True)
                    self.assertEqual(res["cycle_status"], "fresh")
                    with store.transaction() as db:
                        row = db.execute("SELECT retry_at, success_at FROM feeds WHERE kind='order'").fetchone()
                        delta_s = (datetime.fromisoformat(row["retry_at"]) - datetime.fromisoformat(row["success_at"])).total_seconds()
                        self.assertGreaterEqual(delta_s, 550)
                        self.assertLessEqual(delta_s, 650)
        finally:
            p02_job.reset_ui_activity()



    def test_approval_burst_preserves_round_robin(self):
        from app.automation.p02_job import approval_pages

        calls = []

        def refresh(command):
            calls.append(command)
            return {"cycle_status": "syncing"}

        commands = list(range(21))

        pages, offset = approval_pages(
            commands, 0, refresh, clock=lambda: 0,
        )

        self.assertEqual(pages, 12)
        self.assertEqual(calls, list(range(12)))
        self.assertEqual(offset, 12)

        calls.clear()

        pages, offset = approval_pages(
            commands, offset, refresh, clock=lambda: 0,
        )

        self.assertEqual(calls, list(range(12, 21)) + [0, 1, 2])
        self.assertEqual(offset, 3)

    def test_approval_burst_skips_completed_and_failed_feeds(self):
        from app.automation.p02_job import approval_pages

        calls = []

        def refresh(command):
            calls.append(command)

            if command == "failed":
                raise HTTPException(503)

            return {"cycle_status": "fresh"}

        pages, offset = approval_pages(
            ["fresh", "failed"], 0, refresh,
            clock=lambda: 0,
        )

        self.assertEqual(calls, ["fresh", "failed"])
        self.assertEqual(pages, 1)

    def test_approval_burst_stops_starting_work_after_deadline(self):
        from app.automation.p02_job import approval_pages

        times = iter([0, 1, 26])
        calls = []

        def refresh(command):
            calls.append(command)
            return {"cycle_status": "syncing"}

        pages, offset = approval_pages(
            ["a", "b"], 0, refresh,
            clock=lambda: next(times),
        )

        self.assertEqual(pages, 1)
        self.assertEqual(calls, ["a"])
        self.assertEqual(offset, 1)


    def test_operational_checkpoint_narrowing_coverage_and_retry(self):
        from app.services.p02 import operational

        env = {"P02_OPERATIONAL_SYNC_ENABLED": "1", "P02_KARAMAD_ENABLED": "1", "P02_BACKGROUND_ENABLED": "1",
               "P02_PILOT_APPROVED": "1"}
        with tempfile.TemporaryDirectory() as root, patch.dict("os.environ", env, clear=True):
            store = Store(Path(root)/"state.sqlite3", "pilot")
            store.initialize()
            config = Config("pilot", store.path, None)
            grant = Grant.parse(1, {"role":"hybrid", "scopes":{"k:101":["read","refresh"]}})
            command = Refresh(kind="order", scope="k:101", start=date(2026,12,1), end=date(2026,12,4))

            def read(reference, next_reference, coverage):
                def reader(_command, after, size=20):
                    self.assertLess(after, reference)
                    now = datetime.now(timezone.utc)
                    item = Case(key=f"order:{reference}", scope="k:101", kind="order", number="fixture",
                                business_date=command.start, observed_at=now, coverage=coverage, state="unknown")
                    return Feed(items=[item], after=next_reference, coverage=coverage, observed_at=now)
                return reader

            def refresh(reader):
                member = Workspace(Store(store.path, "pilot"), config, grant, {1:grant}, set)
                return Synchronizer(member, reader).refresh(command, resume=True)["cycle_status"]

            def state_and_reset():
                with store.transaction(write=True) as db:
                    row = dict(db.execute("SELECT * FROM feeds").fetchone())
                    db.execute("UPDATE feeds SET retry_at=NULL")
                return row

            with patch.object(operational, "plan", return_value=(1, [command], set())):
                self.assertEqual(refresh(read(5, 5, "complete")), "syncing")
                self.assertIsNone(state_and_reset()["success_at"])
                self.assertEqual(refresh(read(7, 7, "partial")), "partial")
                self.assertEqual(state_and_reset()["checkpoint"], 5)
                retry = read(7, 7, "partial")

                def narrow(request, after, page_size):
                    self.assertEqual((after, page_size), (5, 1))
                    return retry(request, after, page_size)

                self.assertEqual(refresh(narrow), "partial")
                self.assertEqual(state_and_reset()["checkpoint"], 5)
                self.assertIsNone(state_and_reset()["success_at"])

                recovered = read(7, 7, "complete")

                def recovered_narrow(request, after, page_size):
                    self.assertEqual((after, page_size), (5, 1))
                    return recovered(request, after, page_size)

                self.assertEqual(refresh(recovered_narrow), "syncing")
                self.assertEqual(state_and_reset()["checkpoint"], 7)
                self.assertEqual(refresh(read(8, None, "complete")), "fresh")
                self.assertTrue(state_and_reset()["success_at"])
                self.assertEqual(refresh(read(5, 5, "complete")), "syncing")
                with self.assertRaises(HTTPException):
                    refresh(lambda *_: (_ for _ in ()).throw(OSError("synthetic interruption")))
                self.assertEqual(state_and_reset()["checkpoint"], 5)
                self.assertEqual(refresh(read(8, None, "complete")), "fresh")
                self.assertTrue(state_and_reset()["success_at"])
                with self.assertRaises(HTTPException) as denied:
                    member = Workspace(store, config, grant, {1:grant}, set)
                    Synchronizer(member).refresh(command.model_copy(update={"end": date(2026,12,5)}))
                self.assertEqual(denied.exception.status_code, 403)

    def test_controlled_explicit_refresh_is_single_cohort_and_single_use(self):
        flags = {"P02_KARAMAD_ENABLED": "1", "P02_WORKFLOW_ENABLED": "1",
                 "P02_LIVE_KIND": "order", "P02_LIVE_SCOPE": "k:101",
                 "P02_LIVE_START": "2026-12-01", "P02_LIVE_END": "2026-12-07",
                 "P02_LIVE_ROOTS": "2", "P02_LIVE_RELATED": "5", "P02_LIVE_FIELDS": "documents"}
        with tempfile.TemporaryDirectory() as root, patch.dict("os.environ", flags, clear=True):
            config = Config("live", Path(root) / "state.sqlite3", None)
            store = Store(config.database, "live")
            store.initialize()
            grant = Grant.parse(1, {"role": "hybrid", "scopes": {"k:101": ["read", "refresh"]}})
            workspace = Workspace(store, config, grant, {1: grant}, set)
            command = Refresh(kind="order", scope="k:101", start=date(2026, 12, 1), end=date(2026, 12, 7))
            self.assertFalse(workspace.workflow_enabled())
            self.assertIsNone(workspace.overview()["metrics"]["pending"])
            with patch("app.services.p02.sync.http.client.HTTPConnection") as unused:
                workspace.list_cases("order", None, None, 10)
                workspace.health()
                unused.assert_not_called()
            def reader(_command, _after):
                return Feed(items=[], after=None, coverage="complete", observed_at=datetime.now(timezone.utc))

            refresh = Synchronizer(workspace, reader)
            for denied in ({"reference": 7}, {"cursor": "foreign.cursor"}, {"end": date(2026, 12, 6)}):
                with self.assertRaises(HTTPException) as error:
                    refresh.refresh(command.model_copy(update=denied))
                self.assertEqual(error.exception.status_code, 403)
            self.assertEqual(refresh.refresh(command)["count"], 0)
            with self.assertRaises(HTTPException) as error:
                Synchronizer(workspace, reader).refresh(command)
            self.assertEqual(error.exception.status_code, 429)

            with patch.dict("os.environ", {"P02_MANUAL_PILOT_LIMIT": "2"}):
                with self.assertRaises(HTTPException) as error:
                    Synchronizer(workspace, reader).refresh(command)
                self.assertEqual(error.exception.status_code, 403)
                new_store = Store(Path(root) / "pilot.sqlite3", "live")
                new_store.initialize()
                pilot = Workspace(new_store, config, grant, {1: grant}, set)
                self.assertEqual(Synchronizer(pilot, reader).refresh(command)["count"], 0)
                with self.assertRaises(HTTPException) as error:
                    Synchronizer(pilot, reader).refresh(command)
                self.assertEqual(error.exception.detail, "P02_REFRESH_BACKOFF")
                with new_store.transaction(write=True) as db:
                    db.execute("UPDATE feeds SET attempt_at='2000-01-01T00:00:00+00:00'")
                self.assertEqual(Synchronizer(pilot, reader).refresh(command)["count"], 0)
                with self.assertRaises(HTTPException) as error:
                    Synchronizer(pilot, reader).refresh(command)
                self.assertEqual(error.exception.detail, "P02_LIVE_BUDGET_EXHAUSTED")

    def test_controlled_projection_rejects_cursor_and_unapproved_fields(self):
        at = datetime.now(timezone.utc)
        case = Case(key="order:7", scope="k:101", kind="order", number="fixture", business_date=date(2026, 12, 1),
                    observed_at=at, coverage="partial", state="unknown",
                    request_lines=[SourceLine(document_id=7, row=1, product=5, quantity=Decimal("3"))])
        with patch.dict("os.environ", {"P02_LIVE_ROOTS": "2", "P02_LIVE_RELATED": "3", "P02_LIVE_FIELDS": "documents"}):
            for feed in (Feed(items=[case], after=None, coverage="partial", observed_at=at),
                         Feed(items=[], after=7, coverage="partial", observed_at=at)):
                with self.assertRaises(ValueError):
                    Synchronizer._verify_controlled(feed)

    def test_internal_sales_transport_is_bounded_and_closes(self):
        command = Refresh(kind="order", scope="k:101", start=date(2026, 12, 1), end=date(2026, 12, 31))
        token = "fixture-" + "0" * 28
        empty_page = Feed(items=[], after=None, coverage="complete", observed_at=datetime.now(timezone.utc))
        with patch.dict("os.environ", {"P02_SOURCE_TOKEN": token, "P02_SOURCE_PORT": "8130"}, clear=True):
            with patch("app.services.p02.sync.http.client.HTTPConnection") as factory:
                conn = factory.return_value
                response = conn.getresponse.return_value
                response.status = 200
                response.read.return_value = empty_page.model_dump_json().encode()
                self.assertEqual(load_feed(command, 7), empty_page)
                factory.assert_called_once_with("127.0.0.1", 8130, timeout=40)
                conn.request.assert_called_once_with(
                    "GET", "/api/internal/p02/order?scope=k%3A101&start=2026-12-01&end=2026-12-31&after=7",
                    headers={"X-Exir-P02-Source": token, "Accept": "application/json"},
                )
                response.read.assert_called_once_with(1_048_577)
                conn.close.assert_called_once()
                conn.close.reset_mock()
                conn.getresponse.side_effect = TimeoutError
                with self.assertRaises(TimeoutError):
                    load_feed(command, 7)
                conn.close.assert_called_once()

    def test_fenced_refresh_partial_page_and_recovery(self):
        with tempfile.TemporaryDirectory() as root, patch.dict("os.environ", {"P02_KARAMAD_ENABLED": "1"}, clear=True):
            config = Config("live", Path(root) / "state.sqlite3", None)
            store = Store(config.database, "live")
            store.initialize()
            grant = Grant.parse(1, {"role": "hybrid", "scopes": {"k:101": ["read", "refresh"]}})
            w = Workspace(store, config, grant, {1: grant}, set)
            command = Refresh(kind="order", scope="k:101", start=date(2026, 12, 1), end=date(2026, 12, 31))

            def page(ref, complete, after):
                now = datetime.now(timezone.utc)
                covered = "complete" if complete else "partial"
                case = Case(key=f"order:{ref}", scope="k:101", kind="order", number="fixture",
                            business_date=date(2026, 12, 8), observed_at=now, coverage=covered,
                            state="no_link_observed" if complete else "unknown")
                return Feed(items=[case], after=after, coverage=covered, observed_at=now)

            def reader(_command, _after):
                # If the service holds a transaction during the source read, this cannot open a concurrent writer.
                with store.transaction(write=True):
                    pass
                return page(7, True, 7)

            first = Synchronizer(w, reader).refresh(command)
            continued = command.model_copy(update={"cursor": first["next_cursor"]})
            partial = Synchronizer(w, lambda *_: page(8, False, 8)).refresh(continued)
            self.assertIsNone(partial["next_cursor"])
            with store.transaction(write=True) as db:
                feed = db.execute("SELECT * FROM feeds").fetchone()
                self.assertEqual(feed["checkpoint"], 7)
                db.execute("UPDATE feeds SET retry_at=NULL,owner='other',lease_until=?", (at_offset(90),))
            with self.assertRaises(HTTPException):
                Synchronizer(w, reader).refresh(continued)
            with self.assertRaises(HTTPException):
                Synchronizer(w)._commit(feed["partition_key"], "stale-owner", None, 1)
            with store.transaction(write=True) as db:
                db.execute("UPDATE feeds SET lease_until=?,owner=NULL", (timestamp(),))
            with self.assertRaises(HTTPException):
                Synchronizer(w, lambda *_: (_ for _ in ()).throw(OSError("fixture unavailable"))).refresh(continued)
            self.assertEqual(w.detail("order:7")["freshness"], "stale")
            self.assertEqual(w.detail("order:7")["case"].state, "unknown")
            with store.transaction(write=True) as db:
                db.execute("UPDATE feeds SET retry_at=NULL")
            Synchronizer(w, lambda *_: page(8, True, None)).refresh(continued)
            self.assertEqual(w.detail("order:8")["case"].state, "no_link_observed")


class ApiTest(FixtureHarness):
    async def request(self, method, path, headers=()):
        host = b"127.0.0.1"
        app = FastAPI()

        @app.middleware("http")
        async def pretend_existing_session(request: Request, call_next):
            request.state.user = {"id": 1}
            return await call_next(request)

        app.include_router(p02.router, prefix="/api/v1")
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1", "method": method, "path": path, "raw_path": path.encode("ascii"),
            "scheme": "http", "root_path": "", "query_string": b"", "headers": [(b"host", host), *headers],
            "client": ("127.0.0.1", 9000), "server": ("127.0.0.1", 8010),
        }
        messages = []
        delivered = False

        async def receive():
            nonlocal delivered
            if delivered:
                await asyncio.Event().wait()
            delivered = True
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        await asyncio.wait_for(app(scope, receive, send), timeout=5)
        return messages[0]["status"], json.loads(b"".join(x.get("body", b"") for x in messages[1:]))

    def test_real_route_guards_recheck_user_and_origin(self):
        config_body = {"mode": "fixture", "users": {"1": {
            "role": "hybrid", "scopes": {"k:101": OP}, "fields": [],
        }}}
        self.config.grants.write_text(json.dumps(config_body), encoding="utf-8")
        user = {"id": 1, "is_active": True, "modules": ["hybridOperations"]}
        config = "/api/v1/p02/config"
        with patch.object(p02.settings, "auth_enabled", True), patch.object(p02.auth_store, "user_for_token", return_value=user):
            self.assertEqual(asyncio.run(self.request("GET", config))[0], 200)
            self.assertEqual(asyncio.run(self.request("GET", config, [(b"x-exir-internal", b"generic")]))[0], 401)
            self.assertEqual(asyncio.run(self.request("POST", "/api/v1/p02/reminders/run"))[0], 403)
        with patch.object(p02.settings, "auth_enabled", True), patch.object(p02.auth_store, "user_for_token", return_value=None):
            self.assertEqual(asyncio.run(self.request("GET", config))[0], 401)

    def test_slice1_approval_ledger_filters_sort_and_redaction(self):
        from app.services.p02.access import Config
        from app.services.p02.contracts import Case

        now = datetime.now(timezone.utc)
        flows = [{"id": 23, "code": 101, "name": "سرپرست تهران", "priority": 1, "limit_price": "-1", "active": True, "all_line": True}]
        base_case = {
            "key": "approval:9001", "scope": "k:101", "kind": "approval", "number": "6520",
            "business_date": "2026-12-06", "created_at": "2026-12-05T10:00:00+03:30",
            "observed_at": now.isoformat(), "raw_status": 0, "coverage": "complete", "state": "recorded",
            "customer": {"ref": 55, "code": "11100089", "name": "گالری عطر سیب", "dl_ref": 897},
            "approval_snapshot": {
                "branch_name": "هیبرید تهران", "line_name": "پادینا", "payment_type": "نقد",
                "visitor_code": "548", "visitor_name": "اسماعیل خانی", "description": "فوری",
                "gross": "2200000000", "discount": "0", "vat": "0", "total": "2200000000",
                "confirmed_in_view": False, "flows": flows,
                "routing_candidate": {"flow_id": 23, "name": "سرپرست تهران", "priority": 1, "configured_users": 1,
                                      "user_refs": [110], "user_names": {110: "سهیلا داغستانی"}},
            },
            "customer_finance": {
                "credit": "500000000", "branch_returned_count": 0, "branch_returned_amount": "0",
                "ledger_balance_rial": "750000000", "in_collection_count": 1, "in_collection_amount": "90000000",
                "total_returned_count": 1, "total_returned_amount": "66000000",
                "open_approved_count": 1, "open_approved_amount": "150000000",
            },
            "prior_orders": [{"ref": "f:701", "number": "961", "business_date": "2026-12-01", "total": "1150000000"}],
            "evidence": [{"kind": "confirmation", "ref": "confirmation:9001:20", "number": "20", "actor_ref": 95, "actor_name": "قاسمی"}],
            "request_lines": [{
                "document_id": 9001, "row": 1, "product": 500, "product_code": "11002", "product_name": "سرم مو",
                "quantity": "6", "unit_price": "3200000", "discount": "0", "vat": "0", "line_total": "19200000", "is_bonus": False,
            }],
        }
        c1 = Case.model_validate(base_case)
        c2 = Case.model_validate({
            **base_case,
            "key": "approval:9002", "number": "6521",
            "created_at": "2026-12-06T12:00:00+03:30",
            "approval_snapshot": {**base_case["approval_snapshot"], "total": "500000000", "confirmed_in_view": True, "routing_candidate": None},
            "customer": {"ref": 56, "code": "11100090", "name": "گالری ماهرخ", "dl_ref": 898},
            "customer_finance": {"ledger_balance_rial": "-50000000", "total_returned_count": 0, "total_returned_amount": "0"},
        })
        pilot_db = self.config.database.parent / "pilot-slice1.sqlite"
        pilot_store = Store(pilot_db, "pilot")
        pilot_store.initialize()
        with pilot_store.transaction(write=True) as db:
            pilot_store.observe(db, c1, "pilot:k:101:approval")
            pilot_store.observe(db, c2, "pilot:k:101:approval")

        pilot_cfg = Config("pilot", pilot_db, self.config.grants)
        restricted = Grant.parse(1, {"role": "hybrid", "scopes": {"k:101": ["read"]}, "fields": []})
        viewer = Grant.parse(2, {"role": "hybrid", "scopes": {"k:101": ["read"]}, "fields": ["customer", "approval_actor", "quantities"]})
        w_res = Workspace(pilot_store, pilot_cfg, restricted, {1: restricted}, set)
        w_view = Workspace(pilot_store, pilot_cfg, viewer, {2: viewer}, set)

        with patch.dict("os.environ", {
            "P02_MODE": "pilot", "P02_UI_ENABLED": "1", "P02_PILOT_APPROVED": "1",
            "P02_APPROVAL_EVIDENCE_ENABLED": "1", "P02_CUSTOMER_ENABLED": "1",
        }):
            # Redaction for restricted grant
            det_res = w_res.detail("approval:9001")
            self.assertIsNone(det_res["case"].evidence[0].actor_name)
            self.assertEqual(det_res["case"].prior_orders, [])
            self.assertIsNone(det_res["decision_flags"]["has_returned_cheque"])
            self.assertIsNone(det_res["decision_flags"]["debt_over_60m"])

            # Full visibility + decision flags for granted viewer
            det_view = w_view.detail("approval:9001")
            self.assertEqual(det_view["case"].evidence[0].actor_name, "قاسمی")
            self.assertEqual(det_view["case"].prior_orders[0].number, "961")
            self.assertEqual(det_view["case"].request_lines[0].product_name, "سرم مو")
            self.assertTrue(det_view["decision_flags"]["has_returned_cheque"])
            self.assertTrue(det_view["decision_flags"]["debt_over_60m"])
            self.assertEqual(det_view["decision_flags"]["amount_tier"], "over_200m")

            # List filters and sorting
            over_100 = w_view.list_cases("approval", None, None, 10, focus="candidate", min_amount=1_000_000_000, sort="oldest")
            self.assertEqual([x["case"].key for x in over_100["items"]], ["approval:9001"])
            self.assertIsNone(over_100["items"][0]["case"].customer)
            self.assertEqual(over_100["items"][0]["case"].prior_orders, [])
            self.assertTrue(over_100["items"][0]["decision_flags"]["debt_over_60m"])

            confirmed = w_view.list_cases("approval", None, None, 10, focus="confirmed", sort="newest")
            self.assertEqual([x["case"].key for x in confirmed["items"]], ["approval:9002"])
            self.assertFalse(confirmed["items"][0]["decision_flags"]["debt_over_60m"])

            by_cust = w_view.list_cases("approval", None, None, 10, search="عطر سیب", sort="amount_desc")
            self.assertEqual([x["case"].key for x in by_cust["items"]], ["approval:9001"])
            self.assertEqual(w_res.list_cases("approval", None, None, 10, search="عطر سیب")["items"], [])

            # Slice 1 completion: customer_summary redaction vs visibility, stage_since, aging/risk filters, summary, rich notices & ack-all
            self.assertIsNone(w_res.list_cases("approval", None, None, 10)["items"][0]["customer_summary"])
            list_item = over_100["items"][0]
            self.assertEqual(list_item["customer_summary"], {"name": "گالری عطر سیب", "code": "11100089"})
            self.assertIsNotNone(list_item["stage_since"])

            flagged = w_view.list_cases("approval", None, None, 10, focus="candidate", risk="flagged")
            self.assertEqual([x["case"].key for x in flagged["items"]], ["approval:9001"])
            self.assertEqual(w_res.list_cases("approval", None, None, 10, focus="candidate", risk="flagged")["items"], [])

            overdue = w_view.list_cases("approval", None, None, 10, focus="candidate", aging="overdue")
            self.assertEqual([x["case"].key for x in overdue["items"]], ["approval:9001"])
            self.assertEqual(w_view.list_cases("approval", None, None, 10, focus="candidate", aging="new")["items"], [])

            summary = w_view.approval_summary()
            self.assertTrue(summary["enabled"])
            self.assertEqual(summary["total_pending"], 1)
            self.assertEqual(summary["over_200m"], 1)
            self.assertEqual(summary["flagged_risk"], 1)
            self.assertEqual(summary["by_branch"][0]["branch_name"], "هیبرید تهران")
            self.assertIsNone(w_res.approval_summary()["flagged_risk"])

    def test_slice2_order_lifecycle_supply_summary_and_redaction(self):
        from datetime import timedelta
        from app.services.p02.access import Config
        from app.services.p02.contracts import Case

        now = datetime.now(timezone.utc)
        old_dt = (now - timedelta(days=5)).isoformat()
        # Partial order with branch stock shortage on item 10 and Jalali cross-month invoice
        # 2026-11-20 = 1405-08-29 (Aban), 2026-11-25 = 1405-09-04 (Azar)
        partial_order = Case.model_validate({
            "key": "order:6001", "scope": "k:101", "kind": "order", "number": "5896",
            "business_date": "2026-11-20", "created_at": "2026-11-20T09:00:00+03:30",
            "observed_at": now.isoformat(), "raw_status": 1, "coverage": "complete", "state": "linked_invoices_observed",
            "customer": {"ref": 77, "code": "12900139", "name": "گالری کیش"},
            "order_snapshot": {
                "branch_name": "هیبرید تهران", "line_name": "پادینا", "payment_type": "نقد",
                "visitor_name": "مزرعانی", "confirmed_in_view": True,
                "request_gross": "300000000", "request_discount": "0", "request_vat": "0",
                "request_total": "300000000", "invoiced_total": "200000000", "remaining_amount": "100000000",
                "branch_stock": {10: "1", 20: "10"},
            },
            "evidence": [{"kind": "invoice", "ref": "f:8001", "number": "961", "date": "2026-11-25", "total": "200000000"}],
            "request_lines": [
                {"document_id": 6001, "row": 1, "product": 10, "product_code": "G10", "product_name": "سرم مو",
                 "quantity": "10", "line_total": "200000000", "is_bonus": False},
                {"document_id": 6001, "row": 2, "product": 20, "product_code": "G20", "product_name": "ماسک مو",
                 "quantity": "5", "line_total": "100000000", "is_bonus": True},
            ],
            "invoice_lines": [
                {"document_id": 8001, "row": 1, "product": 10, "product_code": "G10", "product_name": "سرم مو",
                 "quantity": "6", "line_total": "120000000"},
                {"document_id": 8001, "row": 2, "product": 20, "product_code": "G20", "product_name": "ماسک مو",
                 "quantity": "5", "line_total": "80000000"},
            ],
        })
        # Confirmed awaiting_invoice order open > 72h and from previous Jalali month (Aban 1405)
        awaiting_order = Case.model_validate({
            "key": "order:6002", "scope": "k:101", "kind": "order", "number": "5897",
            "business_date": "2026-11-18", "created_at": old_dt,
            "observed_at": now.isoformat(), "raw_status": 0, "coverage": "complete", "state": "no_link_observed",
            "customer": {"ref": 78, "code": "12900140", "name": "گالری البرز"},
            "order_snapshot": {
                "branch_name": "هیبرید تهران", "confirmed_in_view": True,
                "request_total": "150000000", "invoiced_total": "0", "remaining_amount": "150000000",
                "branch_stock": {},
            },
            "evidence": [],
        })
        # Complete invoiced order (matched)
        matched_order = Case.model_validate({
            "key": "order:6003", "scope": "k:101", "kind": "order", "number": "5898",
            "business_date": "2026-12-05", "created_at": now.isoformat(),
            "observed_at": now.isoformat(), "raw_status": 1, "coverage": "complete", "state": "linked_invoices_observed",
            "order_snapshot": {
                "branch_name": "هیبرید تهران", "confirmed_in_view": True,
                "request_total": "50000000", "invoiced_total": "50000000", "remaining_amount": "0",
            },
            "evidence": [{"kind": "invoice", "ref": "f:8002", "number": "962", "date": "2026-12-05", "total": "50000000"}],
            "request_lines": [{"document_id": 6003, "row": 1, "product": 10, "quantity": "2"}],
            "invoice_lines": [{"document_id": 8002, "row": 1, "product": 10, "quantity": "2"}],
        })
        supply_case = Case.model_validate({
            "key": "supply:7001", "scope": "r:780", "kind": "supply", "number": "410",
            "business_date": "2026-12-02", "observed_at": now.isoformat(),
            "raw_status": 2, "coverage": "complete", "state": "recorded",
            "supply_snapshot": {
                "customer_name": "هیبرید غرب (پادینا)- تهران", "state_label": "تأییدشده",
                "permitted_by_part": {33: "8"}, "issued_by_part": {33: "3"},
            },
            "evidence": [{"kind": "permit", "ref": "p:1", "number": "201", "date": "2026-12-02", "raw_status": 1}],
            "request_lines": [{"document_id": 7001, "row": 1, "product": 33, "product_code": "P33", "product_name": "کرم مو", "quantity": "10", "unit": "عدد"}],
        })

        pilot_db = self.config.database.parent / "pilot-slice2.sqlite"
        pilot_store = Store(pilot_db, "pilot")
        pilot_store.initialize()
        with pilot_store.transaction(write=True) as db:
            for c in (partial_order, awaiting_order, matched_order):
                pilot_store.observe(db, c, "pilot:k:101:order")
            pilot_store.observe(db, supply_case, "pilot:r:780:supply")

        pilot_cfg = Config("pilot", pilot_db, self.config.grants)
        restricted = Grant.parse(1, {"role": "hybrid", "scopes": {"k:101": ["read"], "r:780": ["read"]}, "fields": []})
        viewer = Grant.parse(2, {"role": "hybrid", "scopes": {"k:101": ["read"], "r:780": ["read"]}, "fields": ["customer", "approval_actor", "quantities"]})
        w_res = Workspace(pilot_store, pilot_cfg, restricted, {1: restricted}, set)
        w_view = Workspace(pilot_store, pilot_cfg, viewer, {2: viewer}, set)

        with patch.dict("os.environ", {
            "P02_MODE": "pilot", "P02_UI_ENABLED": "1", "P02_PILOT_APPROVED": "1",
            "P02_KARAMAD_ENABLED": "1", "P02_RAHKARAN_ENABLED": "1", "P02_CUSTOMER_ENABLED": "1",
        }):
            # Detail comparison + redaction invariants
            det = w_view.detail("order:6001")
            self.assertIsNone(det["remaining"])
            self.assertEqual(det["order_status"]["lifecycle"], "partial")
            self.assertTrue(det["order_status"]["is_cross_month"])
            self.assertEqual(det["order_status"]["cross_month_kind"], "invoiced_next_month")
            self.assertEqual(det["order_status"]["shortage_items_count"], 1)
            self.assertEqual(det["order_status"]["stock_shortage_items_count"], 1)
            self.assertEqual(det["order_comparison"][0]["remaining_qty"], "4")
            self.assertFalse(det["order_comparison"][0]["stock_covers_remaining"])

            # Restricted user sees no lines, no comparison, no stock counts, no customer
            det_res = w_res.detail("order:6001")
            self.assertIsNone(det_res["remaining"])
            self.assertIsNone(det_res["case"].customer)
            self.assertEqual(det_res["case"].request_lines, [])
            self.assertNotIn("order_comparison", det_res)
            self.assertIsNone(det_res["order_status"]["shortage_items_count"])
            self.assertEqual(det_res["case"].order_snapshot.branch_stock, {})

            # Order summary and lifecycle list filters match
            summary = w_view.order_summary()
            self.assertEqual(summary["total_orders"], 3)
            self.assertEqual(summary["partial_orders"], 1)
            self.assertEqual(summary["awaiting_invoice"], 1)
            self.assertEqual(summary["cross_month"], 2)  # partial_order + awaiting_order (prev Jalali month)
            self.assertEqual(summary["long_open"], 2)
            self.assertEqual(summary["total_remaining_rial"], "250000000")

            partial_list = w_view.list_cases("order", None, None, 10, lifecycle="partial", sort="remaining_desc")
            self.assertEqual([x["case"].key for x in partial_list["items"]], ["order:6001"])
            self.assertIsNone(partial_list["items"][0]["case"].customer)
            self.assertEqual(partial_list["items"][0]["customer_summary"]["name"], "گالری کیش")
            self.assertNotIn("order_comparison", partial_list["items"][0])

            ov = w_view.overview()
            self.assertEqual(ov["metrics"]["partial_orders"], 1)
            self.assertEqual(ov["metrics"]["cross_month"], 2)

            # Supply comparison + redaction
            sdet = w_view.detail("supply:7001")
            self.assertEqual(sdet["supply_status"]["customer_name"], "هیبرید غرب (پادینا)- تهران")
            self.assertEqual(sdet["supply_comparison"][0]["remaining_qty"], "7")
            self.assertEqual(sdet["supply_comparison"][0]["status"], "partial_issued")
            self.assertNotIn("supply_comparison", w_res.detail("supply:7001"))

    def test_slice3_tasks_user_names_summary_filters_and_smart_drafts(self):
        from datetime import timedelta
        from app.services.p02.access import Config
        from app.services.p02.contracts import Case, CaseLink, DraftChange, Note, TaskChange, TaskCreate

        now = datetime.now(timezone.utc)
        order_case = Case.model_validate({
            "key": "order:7101", "scope": "k:101", "kind": "order", "number": "5901",
            "business_date": "2026-11-20", "created_at": "2026-11-20T09:00:00+03:30",
            "observed_at": now.isoformat(), "raw_status": 1, "coverage": "complete", "state": "linked_invoices_observed",
            "customer": {"ref": 88, "code": "12900200", "name": "گالری یاس"},
            "order_snapshot": {
                "branch_name": "هیبرید تهران", "line_name": "پادینا",
                "request_total": "300000000", "invoiced_total": "200000000", "remaining_amount": "100000000",
                "branch_stock": {10: "1"},
            },
            "evidence": [{"kind": "invoice", "ref": "f:8101", "number": "971", "date": "2026-11-25", "total": "200000000"}],
            "request_lines": [{"document_id": 7101, "row": 1, "product": 10, "product_code": "G10", "product_name": "سرم مو", "quantity": "10", "line_total": "300000000"}],
            "invoice_lines": [{"document_id": 8101, "row": 1, "product": 10, "quantity": "6", "line_total": "200000000"}],
        })
        supply_case = Case.model_validate({
            "key": "supply:7201", "scope": "r:780", "kind": "supply", "number": "420",
            "business_date": "2026-12-02", "observed_at": now.isoformat(),
            "raw_status": 2, "coverage": "complete", "state": "recorded",
            "supply_snapshot": {"customer_name": "هیبرید غرب (پادینا)- تهران", "state_label": "تأییدشده", "permitted_by_part": {33: "5"}, "issued_by_part": {33: "0"}},
            "request_lines": [{"document_id": 7201, "row": 1, "product": 33, "product_code": "P33", "product_name": "کرم مو", "quantity": "10"}],
        })
        pilot_db = self.config.database.parent / "pilot-slice3.sqlite"
        pilot_store = Store(pilot_db, "pilot")
        pilot_store.initialize()
        with pilot_store.transaction(write=True) as db:
            pilot_store.observe(db, order_case, "pilot:k:101:order")
            pilot_store.observe(db, supply_case, "pilot:r:780:supply")

        pilot_cfg = Config("pilot", pilot_db, self.config.grants)
        full_grant = Grant.parse(1, {"role": "hybrid", "scopes": {"k:101": ["read", "work", "assign", "draft"], "r:780": ["read", "work", "assign", "draft"]}, "fields": ["customer", "approval_actor", "quantities"]})
        fin_grant = Grant.parse(2, {"role": "finance", "scopes": {"k:101": ["read", "work", "assign", "draft"]}, "fields": ["quantities"]})
        res_grant = Grant.parse(3, {"role": "hybrid", "scopes": {"k:101": ["read", "work", "assign", "draft"]}, "fields": []})
        registry = {1: full_grant, 2: fin_grant, 3: res_grant}
        names_fn = lambda ids: {k: v for k, v in {1: "سهیلا داغستانی", 2: "امیر مالی", 3: "کاربر محدود"}.items() if k in ids}
        active_fn = lambda ids: set(ids)

        w1 = Workspace(pilot_store, pilot_cfg, full_grant, registry, active_fn, names_fn)
        w2 = Workspace(pilot_store, pilot_cfg, fin_grant, registry, active_fn, names_fn)
        w3 = Workspace(pilot_store, pilot_cfg, res_grant, registry, active_fn, names_fn)

        with patch.dict("os.environ", {
            "P02_MODE": "pilot", "P02_UI_ENABLED": "1", "P02_PILOT_APPROVED": "1",
            "P02_KARAMAD_ENABLED": "1", "P02_RAHKARAN_ENABLED": "1",
            "P02_WORKFLOW_ENABLED": "1", "P02_MANUAL_WORKFLOW_APPROVED": "1",
            "P02_CUSTOMER_ENABLED": "1",
        }):
            overdue_due = now - timedelta(hours=3)
            t1 = w1.create_task(TaskCreate(case="order:7101", purpose="invoice", next_action="پیگیری کسری سرم", priority="high", due_at=overdue_due))["task"]
            t2 = w1.create_task(TaskCreate(case="order:7101", purpose="promotion", next_action="تمدید پروموشن آبان"))["task"]
            self.assertEqual(t1["created_by_name"], "سهیلا داغستانی")

            # Link case author name check
            w1.link_cases("order:7101", CaseLink(target="supply:7201", reason="تطبیق دستی"))
            self.assertEqual(w1.case_links("order:7101")[0]["author_name"], "سهیلا داغستانی")

            # Assignee display names & assign workflow
            avail = {x["id"]: x for x in w1.assignees(t1["id"])}
            self.assertEqual(avail[2]["name"], "امیر مالی")
            t1 = w1.change_task(t1["id"], TaskChange(version=t1["version"], action="assign", assignee=2))
            self.assertEqual(t1["assignee_name"], "امیر مالی")
            w2.note(t1["id"], Note(version=t1["version"], category="shortage", text="کسری ۴ عدد سرم مو تایید شد"))

            # Task detail resolved names + case_summary + note/audit author/actor names
            td = w1.task_detail(t1["id"])
            self.assertEqual(td["case_summary"]["number"], "5901")
            self.assertEqual(td["case_summary"]["customer_name"], "گالری یاس")
            self.assertEqual(td["notes"][0]["author_name"], "امیر مالی")
            self.assertEqual(td["audit"][0]["actor_name"], "امیر مالی")

            # Summary & filters match
            tsum = w1.task_summary()
            self.assertEqual(tsum["active"], 2)
            self.assertEqual(tsum["unassigned"], 1)
            self.assertEqual(w2.task_summary()["overdue"], 1)

            listed = w1.task_list(None, None, None, 10, focus="unassigned")
            self.assertEqual([x["id"] for x in listed["items"]], [t2["id"]])
            # Customer search works for w1 (customer grant) and stays empty for w3 (no customer grant)
            self.assertEqual(len(w1.task_list(None, None, None, 10, search="گالری یاس", sort="priority_due")["items"]), 2)
            self.assertEqual(w3.task_list(None, None, None, 10, search="گالری یاس")["items"], [])

            # Smart draft generation respects template, customer & quantity grants, and regeneration requires review
            d1 = w1.draft(t1["id"], create=True, template_kind="shortage_supply")
            self.assertIn("5901", d1["body"])
            self.assertIn("گالری یاس", d1["body"])
            self.assertIn("سرم مو", d1["body"])
            self.assertIn("10,000,000 تومان", d1["body"])
            self.assertEqual(d1["created_by_name"], "سهیلا داغستانی")

            # Regeneration creates revision 2 (unreviewed) and blocks copy until reviewed
            d2 = w1.draft(t1["id"], create=True, template_kind="cross_month_promotion", regenerate=True)
            self.assertEqual(d2["revision"], 2)
            self.assertIsNone(d2["reviewed_at"])
            self.assertIn("پروموشن", d2["body"])
            with self.assertRaises(HTTPException):
                w1.copy_draft(t1["id"], 2)
            d2 = w1.change_draft(t1["id"], DraftChange(version=2, action="review"))
            self.assertEqual(d2["reviewed_by_name"], "سهیلا داغستانی")
            self.assertEqual(w1.task_summary()["with_draft"], 1)

            # Restricted user (w3) drafting cannot expose customer name or line quantities
            d_res = w3.draft(t2["id"], create=True, template_kind="cross_month_promotion")
            self.assertIn("5901", d_res["body"])
            self.assertNotIn("گالری یاس", d_res["body"])
            self.assertNotIn("سرم مو", d_res["body"])

    def test_sync_user_grant_adds_preserves_and_removes(self):
        from app.services.p02.access import Config, authenticated_grant, sync_user_grant

        grants_file = self.config.database.parent / "sync-grants.json"
        grants_file.write_text(json.dumps({
            "mode": "pilot",
            "users": {
                "1": {"role": "hybrid", "scopes": {"k:1": ["read", "work"]}, "fields": ["customer"]},
            },
        }), encoding="utf-8")

        env = {
            "P02_MODE": "pilot",
            "P02_UI_ENABLED": "1",
            "P02_PILOT_APPROVED": "1",
            "P02_DATABASE": str(self.config.database),
            "P02_GRANTS": str(grants_file),
            "P02_SOURCE_SCOPES": "k:1,k:2",
        }
        with patch.dict("os.environ", env):
            self.assertTrue(sync_user_grant(7, True))
            cfg = Config.from_env()
            grant = authenticated_grant({"id": 7, "is_active": True, "modules": ["hybridOperations"]}, cfg.registry())
            self.assertEqual(set(grant.scopes.keys()), {"k:1", "k:2"})
            self.assertIn("policy", grant.scopes["k:1"])

            # Existing user grant is preserved rather than overwritten
            self.assertFalse(sync_user_grant(1, True))
            kept = authenticated_grant({"id": 1, "is_active": True, "modules": ["hybridOperations"]}, cfg.registry())
            self.assertEqual(set(kept.scopes.keys()), {"k:1"})

            # Revoking module access removes the user grant
            self.assertTrue(sync_user_grant(7, False))
            with self.assertRaises(HTTPException) as ctx:
                authenticated_grant({"id": 7, "is_active": True, "modules": ["hybridOperations"]}, cfg.registry())
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertFalse(sync_user_grant(7, False))

        with patch.dict("os.environ", {**env, "P02_MODE": "off"}):
            self.assertFalse(sync_user_grant(8, True))





