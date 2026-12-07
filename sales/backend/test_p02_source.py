"""Pure source-shape checks with synthetic projections. No SQL or app startup."""

from datetime import date
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException, Request

import p02_source as p02
import p02_supplement
from p02_controlled import ControlledRead, EvaluationStop

AT = "2026-12-02T00:00:00+00:00"
D = date(2026, 12, 1)
F = date(2027, 1, 1)
SYNTHETIC_TOKEN = "x" * 40


def controlled_env(directory, roots="2", related="2", statements="6"):
    return {
        "P02_MODE": "live", "P02_LIVE_KIND": "order", "P02_LIVE_SCOPE": "k:11",
        "P02_LIVE_START": "2026-12-01", "P02_LIVE_END": "2026-12-07",
        "P02_LIVE_ROOTS": roots, "P02_LIVE_RELATED": related, "P02_LIVE_STATEMENTS": statements,
        "P02_LIVE_SECONDS": "40", "P02_LIVE_STATEMENT_SECONDS": "10", "P02_LIVE_INTERFACE": "10",
        "P02_LIVE_ADDRESS": "192.0.2.1", "P02_LIVE_DIRECTORY": str(directory),
        "P02_LIVE_FIELDS": "documents,quantities",
        "P02_KARAMAD_ENABLED": "1", "P02_APPROVAL_EVIDENCE_ENABLED": "0", "P02_RAHKARAN_ENABLED": "0",
    }


class SourceTest(unittest.TestCase):
    def test_manual_pilot_persists_budget_and_lock_across_reader_instances(self):
        with TemporaryDirectory() as directory, patch.dict(
            "os.environ", {**controlled_env(directory), "P02_MANUAL_PILOT_LIMIT": "2"}, clear=True,
        ):
            def reader():
                return ControlledRead("order", "k:11", D, date(2026, 12, 7), 0, None)

            with self.assertRaises(HTTPException):
                reader().claim("3")
            first = reader()
            first.claim("2")
            with self.assertRaises(HTTPException) as busy:
                reader().claim("2")
            self.assertEqual(busy.exception.status_code, 409)
            first.finish("ok")
            with self.assertRaises(HTTPException) as cooldown:
                reader().claim("2")
            self.assertEqual(cooldown.exception.detail, "P02_REFRESH_BACKOFF")
            os.utime(Path(directory) / "manual-source-attempt-1", (1, 1))
            second = reader()
            second.claim("2")
            second.finish("source_unavailable")
            with self.assertRaises(HTTPException) as spent:
                reader().claim("2")
            self.assertEqual(spent.exception.detail, "P02_LIVE_BUDGET_EXHAUSTED")

    def test_supplement_outputs_only_bounded_reference_counts(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", controlled_env(directory), clear=True):
            connection = Mock()
            def select(cn, control, shape, sql, *parameters):
                self.assertIs(cn, connection)
                if shape == "object_grants":
                    return [(1, 0, 0, 0, 0, 0)] * 4
                self.assertEqual(shape, "supplemental_aggregates")
                self.assertIn("TOP (2)", sql)
                self.assertIn("r.FactorFRef=f.ID AND r.BranchRef=f.BranchRef", sql)
                self.assertIn("e.ID=f.ExitRef", sql)
                self.assertEqual(parameters, (11, D, date(2026, 12, 7)))
                return [(2, 1, 0, 0, 1)]
            stdout = StringIO()
            with patch.object(p02_supplement, "_connection", return_value=connection), \
                    patch.object(p02_supplement, "_select", side_effect=select), redirect_stdout(stdout):
                p02_supplement.main()
            self.assertEqual(json.loads(stdout.getvalue()),
                             {"roots": 2, "with_assignment": 1, "in_confirmed_view": 0,
                              "with_related_return": 0, "with_exit_reference": 1, "coverage": "partial"})
            connection.close.assert_called_once()

    def test_controlled_profile_scope_and_single_attempt_survive_restart(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", controlled_env(directory), clear=True):
            for scope, end, after, reference in (("k:12", date(2026, 12, 7), 0, None),
                                                   ("k:11", F, 0, None), ("k:11", date(2026, 12, 7), 4, None),
                                                   ("k:11", date(2026, 12, 7), 0, 4)):
                with self.assertRaises(HTTPException):
                    ControlledRead("order", scope, D, end, after, reference)
            control = ControlledRead("order", "k:11", D, date(2026, 12, 7), 0, None)
            control.claim()
            self.assertTrue((Path(directory) / "source-attempt").is_file())
            with self.assertRaises(HTTPException) as error:
                ControlledRead("order", "k:11", D, date(2026, 12, 7), 0, None).claim()
            self.assertEqual(error.exception.status_code, 429)

    def test_controlled_batches_bind_window_and_share_related_limit(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", controlled_env(directory), clear=True):
            end = date(2026, 12, 7)
            control = ControlledRead("order", "k:11", D, end, 0, None)
            connection = SimpleNamespace(timeout=None)
            root = [(5, 23, 1405, D, 1, 11, None, b"version")]
            invoice = [(20, 5, 90, 1406, F, None, 11)]

            def select(_connection, sql, *params):
                if "FROM dbo.tblFactorD WHERE" in sql:
                    self.assertIn("TOP (2)", sql)
                    self.assertEqual(params[:4], (11, D, end, 0))
                    return root
                if "FROM dbo.tblFactorF WHERE" in sql:
                    self.assertIn("TOP (2)", sql)
                    return invoice
                self.assertIn("FROM dbo.tblFactorDLines", sql)
                self.assertIn("TOP (1)", sql)
                return [(5, 1, 2, "30")]

            with patch.object(p02, "_rows", side_effect=select):
                items, after, coverage = p02._karamad(connection, "order", "k:11", D, end, 0, None, AT, control)
            self.assertIsNone(after)
            self.assertEqual(coverage, "partial")
            self.assertEqual(items[0]["evidence"][0]["date"], F.isoformat())
            self.assertFalse(items[0]["invoice_lines"])
            self.assertEqual([s["shape"] for s in control.metrics["statements"]],
                             ["root_documents", "invoices", "request_lines", "root_recheck"])
            self.assertLessEqual(connection.timeout, 10)

    def test_controlled_statement_ceiling_denies_before_running_sql(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", controlled_env(directory, statements="1"), clear=True):
            control = ControlledRead("order", "k:11", D, date(2026, 12, 7), 0, None)
            connection = SimpleNamespace(timeout=None)
            control.call(connection, "shape", lambda: [])
            with self.assertRaises(EvaluationStop):
                control.call(connection, "other", lambda: self.fail("unapproved SQL"))

    def test_catalog_requires_trusted_indexed_invoice_fk_and_read_only_grants(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", controlled_env(directory), clear=True):
            objects = ("dbo.tblFactorD", "dbo.tblFactorF")
            connection = SimpleNamespace(timeout=None)
            read_only = [(1, 0, 0, 0, 0, 0)] * 2
            for grants, invoice, message in (
                ([(1, 0, 0, 0, 0, 1)] * 2, (2, 2, 1, 1), "object_permissions_denied"),
                (read_only, (2, 2, 0, 1), "invoice_relationship_unverified"),
                (read_only, (2, 2, 1, 0), "invoice_relationship_unverified"),
            ):
                control = ControlledRead("order", "k:11", D, date(2026, 12, 7), 0, None)
                catalog = [(objects[0], 1, 1, 0, 0), (objects[1], *invoice)]
                with patch.object(p02, "_rows", side_effect=[grants, catalog]):
                    with self.assertRaisesRegex(EvaluationStop, message):
                        p02._verify_objects(connection, control, "order", objects)

    def test_customer_finance_evidence_projection(self):
        rows = [
            (5, 10, 100, 2, 40, 0),
            (6, 20, 200, 0, 0, 0),
            (7, 30, 300, 1, 0, 0),
            (8, 40, 400, 1, 50, 1),
            (9, 50, 500, 0, 0, 0),
            (9, 50, 500, 0, 0, 0),
            (10, None, 600, 0, 0, 0),
        ]

        result = p02._project_customer_finance(
            rows, [5, 6, 7, 8, 9, 10]
        )

        self.assertEqual(result[5]["branch_returned_count"], 2)
        self.assertEqual(result[5]["branch_returned_amount"], "40")
        self.assertEqual(result[6]["branch_returned_count"], 0)

        self.assertIsNone(result[7]["branch_returned_count"])
        self.assertIsNone(result[8]["branch_returned_count"])
        self.assertIsNone(result[10]["branch_returned_count"])
        self.assertNotIn(9, result)

        with self.assertRaises(ValueError):
            p02._project_customer_finance(
                [(99, 10, 100, 0, 0, 0)], [5]
            )

    def test_request_finance_rejects_ambiguous_or_wrong_values(self):
        rows = [
            (5, 100, 100, 30, 70),
            (6, 100, 100, 30, 90),
            (7, 100, 100, 30, 70),
            (7, 100, 100, 30, 70),
            (8, 100, 100, None, 100),
        ]

        with patch.object(p02, "_rows", return_value=rows):
            result = p02._request_finance(
                object(), 12, [5, 6, 7, 8],
            )

        self.assertEqual(set(result), {5})
        self.assertEqual(result[5]["paid"], "30")
        self.assertEqual(result[5]["remain"], "70")

    def test_approval_display_names_are_scoped(self):
        candidate = {"user_refs": [10, 20]}

        items = [{
            "approval_snapshot": {
                "routing_candidate": candidate,
            }
        }]

        with patch.object(
            p02, "_rows",
            side_effect=[[(12, "Branch A")],
                         [(10, "User A"), (20, "User B")]],
        ):
            p02._attach_display_names(object(), 12, items)

        self.assertEqual(
            items[0]["approval_snapshot"]["branch_name"], "Branch A"
        )

        self.assertEqual(
            candidate["user_names"], {10: "User A", 20: "User B"}
        )

    def test_candidate_user_references_match_configured_count(self):
        candidate = {"flow_id": 43, "configured_users": 2}

        items = [{
            "approval_snapshot": {
                "routing_candidate": candidate,
            }
        }]

        with patch.object(
            p02, "_rows", return_value=[(43, 10), (43, 20)]
        ):
            p02._attach_candidate_users(object(), 12, items)

        self.assertEqual(candidate["user_refs"], [10, 20])

        candidate.pop("user_refs")

        with patch.object(
            p02, "_rows", return_value=[(43, 10)]
        ):
            p02._attach_candidate_users(object(), 12, items)

        self.assertNotIn("user_refs", candidate)

    def test_routing_candidate_after_two_recorded_confirmations(self):
        item = {
            "raw_status": 0,
            "coverage": "complete",
            "approval_snapshot": {
                "confirmed_in_view": False,
                "flows": [
                    {"id": 41, "active": True, "name": "local", "priority": 1},
                    {"id": 42, "active": True, "name": "supervisor", "priority": 2},
                    {"id": 43, "active": True, "name": "management", "priority": 3},
                ],
            },
            "evidence": [
                {
                    "kind": "confirmation",
                    "number": str(n),
                    "timestamp": "2026-12-01T10:00:00",
                    "flow_active": True,
                }
                for n in (41, 42)
            ],
        }

        rules = [
            (41, "candidate", 1, 0),
            (42, "candidate", 1, 0),
            (43, "candidate", 2, 0),
        ]

        result = p02._candidate_from_rules(item, rules)

        self.assertEqual(result["flow_id"], 43)
        self.assertEqual(result["configured_users"], 2)

        item["approval_snapshot"]["confirmed_in_view"] = True
        self.assertIsNone(p02._candidate_from_rules(item, rules))

        item["approval_snapshot"]["confirmed_in_view"] = False
        item["raw_status"] = 1
        self.assertIsNone(p02._candidate_from_rules(item, rules))

    def test_routing_candidate_filters_alternative_line(self):
        item = {
            "raw_status": 0,
            "coverage": "complete",
            "approval_snapshot": {
                "confirmed_in_view": False,
                "flows": [
                    {"id": 11, "active": True, "name": "chain", "priority": 1},
                    {"id": 23, "active": True, "name": "supervisor", "priority": 1},
                ],
            },
            "evidence": [],
        }

        result = p02._candidate_from_rules(
            item, [(11, "excluded", 2, 0), (23, "candidate", 1, 0)],
        )

        self.assertEqual(result["flow_id"], 23)

        for rules in (
            [(11, "candidate", 2, 0), (23, "candidate", 1, 0)],
            [(11, "excluded", 2, 0), (23, "unknown", 1, 0)],
            [(11, "excluded", 2, 0), (23, "candidate", 1, 1)],
            [(11, "excluded", 2, 0), (23, "candidate", 0, 0)],
            [(23, "candidate", 1, 0)],
        ):
            self.assertIsNone(
                p02._candidate_from_rules(item, rules)
            )

        item["coverage"] = "partial"

        self.assertIsNone(
            p02._candidate_from_rules(
                item, [(11, "excluded", 2, 0), (23, "candidate", 1, 0)],
            )
        )

    def test_approval_snapshot_preserves_erp_amount_and_rules(self):
        rules = [
            (41, 1, "local", 1, -1, True, True),
            (42, 2, "supervisor", 2, 1000000000, True, True),
        ]

        rows = [
            (5, 3000, 600, 240, 2640, None, 0),
            (6, 4000, 800, 320, 3520, None, 1),
        ]

        with patch.object(
            p02, "_rows", side_effect=[rules, rows],
        ):
            result = p02._approval_snapshots(
                object(), 12, [5, 6],
            )

        self.assertEqual(result[5]["total"], "2640")
        self.assertFalse(result[5]["confirmed_in_view"])
        self.assertTrue(result[6]["confirmed_in_view"])
        self.assertEqual(
            result[5]["flows"][1]["limit_price"],
            "1000000000",
        )

    def test_approval_snapshot_rejects_incomplete_scope(self):
        with patch.object(
            p02, "_rows", side_effect=[[], []],
        ):
            with self.assertRaises(ValueError):
                p02._approval_snapshots(object(), 12, [5])

    def test_child_keyset_reads_all_450_rows(self):
        rows = [
            (5, n, 101, "1")
            for n in range(1, 451)
        ]

        with patch.object(
            p02,
            "_rows",
            side_effect=[
                rows[:200],
                rows[200:400],
                rows[400:],
            ],
        ) as mocked:
            result = p02._paged_rows(
                object(),
                "SELECT TOP (200) FactorRef,[Row],GoodsRef,TotalT "
                "FROM dbo.tblFactorDLines WHERE FactorRef=?",
                (5,),
                ("FactorRef", "[Row]"),
                float("inf"),
            )

        self.assertEqual(result, rows)
        self.assertEqual(mocked.call_count, 3)

        self.assertEqual(
            mocked.call_args_list[1].args[2:],
            (5, 5, 5, 200),
        )

        self.assertEqual(
            mocked.call_args_list[2].args[2:],
            (5, 5, 5, 400),
        )

    def test_child_keyset_rejects_duplicate_key(self):
        rows = [
            (5, n, 101, "1")
            for n in range(1, 201)
        ]

        with patch.object(
            p02,
            "_rows",
            side_effect=[rows, [rows[-1]]],
        ):
            with self.assertRaisesRegex(
                ValueError,
                "Unstable child pagination key",
            ):
                p02._paged_rows(
                    object(),
                    "SELECT TOP (200) FactorRef,[Row] "
                    "FROM dbo.tblFactorDLines WHERE FactorRef=?",
                    (5,),
                    ("FactorRef", "[Row]"),
                    float("inf"),
                )

    def test_large_order_is_not_truncated(self):
        root = [(5, 23, 1405, D, 0, 11, None, b"version")]

        demand = [
            (5, n, 101, "1")
            for n in range(1, 451)
        ]

        def read(_connection, sql, *params):
            if "FROM dbo.tblFactorD WHERE" in sql:
                return root
            if "FROM dbo.tblFactorF WHERE" in sql:
                return []
            if "FROM dbo.tblFactorDLines" in sql:
                return demand[:201]
            raise AssertionError("Unexpected query")

        with patch.dict(
            "os.environ",
            {"P02_OPERATIONAL_SYNC_ENABLED": "1"},
            clear=True,
        ), patch.object(
            p02, "_rows", side_effect=read,
        ), patch.object(
            p02,
            "_read_large_order",
            return_value=([], demand, []),
        ) as recovered:

            items, after, coverage = p02._karamad(
                object(), "order", "k:11", D, D,
                0, None, AT, page_size=1,
            )

        recovered.assert_called_once()
        self.assertEqual(coverage, "complete")
        self.assertEqual(len(items), 1)
        self.assertEqual(len(items[0]["request_lines"]), 450)
        self.assertIsNone(after)

    def test_operational_page_preserves_complete_prefix(self):
        roots = [
            (n, n, 1405, D, 0, 11, None, b"version")
            for n in range(1, 21)
        ]

        lines = [
            (n, line, 101, "1")
            for n in range(1, 21)
            for line in range(1, 13)
        ]

        def read(_connection, sql, *params):
            if "FROM dbo.tblFactorD WHERE" in sql:
                return roots
            if "FROM dbo.tblFactorF WHERE" in sql:
                return []
            if "FROM dbo.tblFactorDLines" in sql:
                return lines[:201]
            raise AssertionError("Unexpected query")

        with patch.dict(
            "os.environ",
            {"P02_OPERATIONAL_SYNC_ENABLED": "1"},
            clear=True,
        ), patch.object(p02, "_rows", side_effect=read):
            items, after, coverage = p02._karamad(
                object(), "order", "k:11", D, D,
                0, None, AT,
            )

        self.assertEqual(len(items), 16)
        self.assertEqual(after, 16)
        self.assertEqual(coverage, "complete")
        self.assertTrue(
            all(len(item["request_lines"]) == 12 for item in items)
        )

    def test_invoice_clipping_respects_parent_order(self):
        roots = [(1,), (2,)]
        invoices = [(900, 1), (100, 2)]

        billed = [
            (100, n) for n in range(1, 201)
        ] + [(900, 1)]

        prefix = p02._complete_order_prefix(
            roots, invoices, [], billed,
        )

        self.assertEqual(prefix, [])

    def test_fk_fanout_without_display_code_date_or_goods_matching(self):
        requests = [(5, 23, 1405, D, 1, 11, None), (6, 23, 1406, D, None, 11, None)]
        invoices = [(20, 5, 90, 1406, F, None, 11), (21, 5, 91, 1406, F, None, 11)]
        items, coverage = p02._verified_invoice_projection(
            requests, invoices, True, "complete", AT, "k:11",
            [(5, 1, 10, 4.0), (5, 2, 10, 5.0)], [(21, 1, 10, "4.25")],
        )
        self.assertEqual(coverage, "complete")
        self.assertEqual([x["ref"] for x in items[0]["evidence"]], ["f:20", "f:21"])
        self.assertEqual(items[0]["evidence"][0]["date"], F.isoformat())
        self.assertEqual([x["row"] for x in items[0]["request_lines"]], [1, 2])
        self.assertEqual(items[0]["invoice_lines"][0]["quantity"], "4.25")
        self.assertIsNone(items[0]["invoice_lines"][0]["unit"])
        self.assertEqual(items[1]["state"], "no_link_observed")
        self.assertIsNone(items[1]["raw_status"])

    def test_partial_or_mismatched_target_scope_does_not_assert_absence(self):
        headers = [(5, 23, 1405, D, 1, 11, None)]
        for invoice, covering in (
            ([(20, 5, 90, 1406, F, None, 12)], "complete"),
            ([], "partial"),
        ):
            items, coverage = p02._verified_invoice_projection(headers, invoice, False, covering, AT, "k:11")
            self.assertEqual(coverage, "partial")
            self.assertEqual(items[0]["state"], "unknown")
            self.assertFalse(items[0]["evidence"])

    def test_supply_query_requires_typed_part_qualified_references(self):
        header = [(8, "SAMPLE", 1405, D, 2, 71, None, b"rowversion")]
        matched = [(8, 24, "PERMIT", D, 2, 45, "VOUCHER", F, 2)]

        def projection(_connection, sql, *params):
            if "FROM SLS3.[Order]" in sql:
                self.assertIn("CustomerRef=?", sql)
                self.assertEqual(params[0], 71)
                return header
            if "JOIN LGS3.Part part" in sql:
                return [(8, 41, 101, "17.5", 12)]
            self.assertIn("pi.ReferenceType=1 AND pi.PartRef=d.PartRef", sql)
            self.assertIn("vi.ReferenceType=4 AND vi.PartRef=pi.PartRef", sql)
            self.assertIn("spec.Direction=2", sql)
            self.assertIn("spec.IsReturn=0", sql)
            return matched

        with patch.object(p02, "_rows", side_effect=projection):
            items, after, coverage = p02._supply(object(), "r:71", D, F, 0, None, AT)
        self.assertIsNone(after)
        self.assertEqual(coverage, "complete")
        self.assertEqual([x["kind"] for x in items[0]["evidence"]], ["permit", "outbound_voucher"])
        self.assertEqual(items[0]["request_lines"][0]["unit"], "rk-major:12")
        self.assertNotIn("receipt", items[0])
        self.assertNotIn("physical_dispatch", items[0])

    def test_generic_internal_credential_and_non_loopback_are_denied(self):
        def request(header, addr):
            return Request({"type": "http", "headers": [header], "client": (addr, 1111)})

        with patch.dict("os.environ", {"P02_SOURCE_TOKEN": SYNTHETIC_TOKEN, "P02_SOURCE_ENABLED": "1",
                                      "P02_SOURCE_SCOPES": "k:11", "P02_KARAMAD_ENABLED": "1"}, clear=True):
            token = SYNTHETIC_TOKEN.encode()
            for header, addr in (
                ((b"x-exir-internal-key", token), "127.0.0.1"),
                ((b"x-exir-p02-source", token), "192.0.2.1"),
            ):
                with self.assertRaises(HTTPException):
                    p02._authorize(request(header, addr), "order", "k:11")
            with self.assertRaises(HTTPException):
                p02._authorize(request((b"x-exir-p02-source", token), "127.0.0.1"), "order", "k:12")
            p02._authorize(request((b"x-exir-p02-source", token), "127.0.0.1"), "order", "k:11")

    def test_approval_lines_actor_names_meta_ledger_and_prior_orders(self):
        from decimal import Decimal

        items = [{
            "key": "approval:101",
            "customer": {"ref": 55, "code": "111", "name": "Test Customer"},
            "approval_snapshot": {"total": "2500000000"},
            "evidence": [
                {"kind": "confirmation", "ref": "confirmation:101:23", "number": "23", "actor_ref": 110},
            ],
        }]

        def fake_rows(_conn, sql, *params):
            if "FROM dbo.tblUser" in sql:
                return [(110, "Soheila")]
            if "FROM dbo.tblFactorD d" in sql and "tblPaymentType" in sql:
                return [(101, "Padina", "Cash", "320", "Visitor X", "Urgent")]
            if "FROM dbo.tblFactorDLines dl" in sql:
                return [(101, 1, 9001, "G-1", "Sample Serum", "6", "320000", "20000", "30000", "330000", 0)]
            if "JOIN dbo.tblCustomer c" in sql:
                return [(101, 55, 897)]
            if "FROM dbo.tblVoucherLines" in sql:
                return [(897, Decimal("850000000"))]
            if "FROM dbo.tblChequeD" in sql:
                return [(897, 2, Decimal("120000000"), 1, Decimal("45000000"), 0)]
            if "EXISTS (SELECT 1 FROM dbo.vwFactorDConfirmed" in sql:
                return [(55, 1, Decimal("300000000"))]
            if "FROM dbo.tblFactorF f" in sql:
                return [(55, 701, "961", D, Decimal("1150000000"))]
            return []

        with patch.object(p02, "_verify_object"), patch.object(p02, "_rows", side_effect=fake_rows):
            p02._attach_confirmation_actor_names(object(), items)
            p02._attach_approval_header_meta(object(), 1, [101], items)
            p02._attach_approval_lines(object(), 1, [101], items)
            p02._enrich_customer_ledger_and_exposure(object(), 1, [101], items)
            p02._attach_prior_orders(object(), 1, [101], items)

        self.assertEqual(items[0]["evidence"][0]["actor_name"], "Soheila")
        self.assertEqual(items[0]["approval_snapshot"]["line_name"], "Padina")
        self.assertEqual(items[0]["approval_snapshot"]["payment_type"], "Cash")
        self.assertEqual(items[0]["approval_snapshot"]["visitor_name"], "Visitor X")
        self.assertEqual(items[0]["request_lines"][0]["product_name"], "Sample Serum")
        self.assertEqual(items[0]["request_lines"][0]["line_total"], "330000")
        self.assertEqual(items[0]["customer"]["dl_ref"], 897)
        self.assertEqual(items[0]["customer_finance"]["ledger_balance_rial"], "850000000")
        self.assertEqual(items[0]["customer_finance"]["in_collection_count"], 2)
        self.assertEqual(items[0]["customer_finance"]["total_returned_count"], 1)
        self.assertEqual(items[0]["customer_finance"]["open_approved_count"], 1)
        self.assertEqual(items[0]["prior_orders"][0]["number"], "961")

    def test_open_scan_scopes_to_active_fiscal_year(self):
        seen_sql = []

        def fake_rows(_conn, sql, *params):
            seen_sql.append(sql)
            return []

        with patch.dict("os.environ", {"P02_OPERATIONAL_SYNC_ENABLED": "1", "P02_APPROVAL_OPEN_SCAN": "1"}), \
                patch.object(p02, "_rows", side_effect=fake_rows):
            items, after, coverage = p02._karamad(object(), "approval", "k:1", D, F, 0, None, AT)

        self.assertEqual(items, [])
        self.assertIsNone(after)
        self.assertEqual(coverage, "complete")
        self.assertTrue(any("dbo.tblFiscalYear" in sql and "FactorStatus=0" in sql and "vwFactorDConfirmed" in sql for sql in seen_sql))

    def test_routing_candidates_allow_customer_visitor_checks_and_limit_equality(self):
        seen_sql = []

        def fake_rows(_conn, sql, *params):
            seen_sql.append(sql)
            return [(101, 27, "candidate", 1, 0)]

        items = [{
            "key": "approval:101", "raw_status": 0, "coverage": "complete", "evidence": [],
            "approval_snapshot": {"confirmed_in_view": False, "flows": [{"id": 27, "active": True, "name": "سرپرست تهران", "priority": 3}]},
        }]
        with patch.object(p02, "_rows", side_effect=fake_rows):
            p02._attach_routing_candidates(object(), 9, [101], items)

        sql = seen_sql[0]
        self.assertNotIn("CheckCustomer=1", sql)
        self.assertNotIn("CheckVisitor=1", sql)
        self.assertNotIn("d.FactorPriceP=f.LimitPrice", sql)
        self.assertEqual(items[0]["approval_snapshot"]["routing_candidate"]["flow_id"], 27)

    def test_order_metadata_line_details_and_branch_stock(self):
        from decimal import Decimal

        items = [{
            "key": "order:501",
            "evidence": [{"kind": "invoice", "ref": "f:801", "number": "961", "date": D.isoformat()}],
            "request_lines": [
                {"document_id": 501, "row": 1, "product": 10, "quantity": "5", "unit": None},
                {"document_id": 501, "row": 2, "product": 20, "quantity": "3", "unit": None},
            ],
            "invoice_lines": [
                {"document_id": 801, "row": 1, "product": 10, "quantity": "2", "unit": None},
            ],
        }]

        def fake_rows(_conn, sql, *params):
            if "FROM dbo.tblFactorD d WITH (NOLOCK)" in sql:
                return [(501, "هیبرید تهران", "جوو", "چک ۹۰ روز", "320", "مهدی مزرعانی", "توضیح",
                         Decimal("1000000"), Decimal("100000"), Decimal("90000"), Decimal("990000"), 1)]
            if "FROM dbo.tblFactorF f WITH (NOLOCK)" in sql:
                return [(801, 501, Decimal("400000"))]
            if "FROM dbo.tblGoods" in sql:
                return [(10, "P-10", "سرم آبرسان"), (20, "P-20", "شامپو کراتین")]
            if "FROM dbo.tblFactorDLines dl" in sql:
                return [
                    (501, 1, Decimal("120000"), Decimal("10000"), Decimal("10000"), Decimal("600000"), 0),
                    (501, 2, Decimal("130000"), Decimal("0"), Decimal("0"), Decimal("390000"), 1),
                ]
            if "FROM dbo.tblFactorFLines fl" in sql:
                return [(801, 1, Decimal("120000"), Decimal("0"), Decimal("0"), Decimal("400000"), 0)]
            if "FROM dbo.vwStockFull s" in sql:
                return [(10, Decimal("1")), (20, Decimal("15"))]
            return []

        with patch.object(p02, "_verify_object"), patch.object(p02, "_rows", side_effect=fake_rows):
            p02._attach_order_metadata_and_amounts(object(), 1, [501], items)
            p02._attach_order_line_details(object(), 1, [501], items)
            p02._attach_order_branch_stock(object(), 1, items)

        snap = items[0]["order_snapshot"]
        self.assertEqual(snap["branch_name"], "هیبرید تهران")
        self.assertEqual(snap["invoiced_total"], "400000")
        self.assertEqual(snap["remaining_amount"], "590000")
        self.assertEqual(snap["branch_stock"], {10: "1", 20: "15"})
        self.assertEqual(items[0]["evidence"][0]["total"], "400000")
        self.assertEqual(items[0]["request_lines"][0]["product_name"], "سرم آبرسان")
        self.assertEqual(items[0]["request_lines"][1]["is_bonus"], True)
        self.assertEqual(items[0]["invoice_lines"][0]["line_total"], "400000")

    def test_supply_enrichment_attaches_customer_parts_and_permits(self):
        from decimal import Decimal

        items = [{
            "key": "supply:701",
            "raw_status": 2,
            "evidence": [{"kind": "permit", "ref": "p:1", "number": "101", "date": D.isoformat(), "raw_status": 1}],
            "request_lines": [
                {"document_id": 701, "row": 1, "product": 33, "quantity": "10", "unit": "rk-major:1"},
            ],
            "invoice_lines": [],
        }]

        def fake_rows(_conn, sql, *params):
            if "FROM SLS3.Customer c" in sql:
                return [("هیبرید مازندران - جوو",)]
            if "FROM LGS3.Part pt" in sql:
                return [(33, "RK-33", "کرم مو", "عدد")]
            if "JOIN LGS3.InventoryVoucherItem vi" in sql:
                return [(701, 33, Decimal("4"))]
            if "JOIN LGS3.IssuePermitItem pi" in sql:
                return [(701, 33, Decimal("6"))]
            return []

        with patch.object(p02, "_verify_object"), patch.object(p02, "_rows", side_effect=fake_rows):
            p02._attach_supply_details(object(), 1464, [701], items)

        ssnap = items[0]["supply_snapshot"]
        self.assertEqual(ssnap["customer_name"], "هیبرید مازندران - جوو")
        self.assertEqual(ssnap["state_label"], "تأییدشده")
        self.assertEqual(ssnap["permitted_by_part"], {33: "6"})
        self.assertEqual(ssnap["issued_by_part"], {33: "4"})
        self.assertEqual(items[0]["request_lines"][0]["product_name"], "کرم مو")
        self.assertEqual(items[0]["request_lines"][0]["unit"], "عدد")

    def test_controlled_mode_skips_order_snapshot_and_enrichment(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", controlled_env(directory), clear=True):
            end = date(2026, 12, 7)
            control = ControlledRead("order", "k:11", D, end, 0, None)
            connection = SimpleNamespace(timeout=None)
            root = [(5, 23, 1405, D, 1, 11, None, b"version")]
            invoice = [(20, 5, 90, 1405, D, None, 11)]

            def select(_connection, sql, *params):
                if "FROM dbo.tblFactorD WHERE" in sql:
                    return root
                if "FROM dbo.tblFactorF WHERE" in sql:
                    return invoice
                return [(5, 1, 2, "30")]

            with patch.object(p02, "_rows", side_effect=select):
                items, _, _ = p02._karamad(connection, "order", "k:11", D, end, 0, None, AT, control)
            self.assertNotIn("order_snapshot", items[0])





