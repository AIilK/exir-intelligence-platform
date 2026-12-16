"""Unit tests for P02 Field Visits & No-Order projection."""

from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import p02_field
import p02_source


def _make_req():
    return SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-exir-p02-source": "x" * 40},
        scope={},
    )


class ParseIranCoordsTest(unittest.TestCase):
    def test_parses_ascii_and_persian_coords(self):
        self.assertEqual(p02_field.parse_iran_coords("35.7542", "51.4102"), (35.7542, 51.4102))
        self.assertEqual(p02_field.parse_iran_coords("۳۵.۷۵۴۲", "۵۱.۴۱۰۲"), (35.7542, 51.4102))
        self.assertEqual(p02_field.parse_iran_coords(None, None, 35.8, 51.2), (35.8, 51.2))

    def test_rejects_invalid_and_out_of_iran_coords(self):
        self.assertIsNone(p02_field.parse_iran_coords(0, 0))
        self.assertIsNone(p02_field.parse_iran_coords("abc", "51.4"))
        self.assertIsNone(p02_field.parse_iran_coords(10.0, 51.4))
        self.assertIsNone(p02_field.parse_iran_coords(35.7, 90.0))


class BuildFieldReportTest(unittest.TestCase):
    def test_coverage_dedup_chronological_path_and_redaction(self):
        d1 = date(2026, 12, 10)
        d2 = date(2026, 12, 11)
        out = p02_field.build_field_report(
            scopes=["k:8"],
            date_from=d1,
            date_to=d2,
            selected_day=d2,
            selected_visitor_id=None,
            available_days=["2026-12-11", "2026-12-10"],
            branches={8: "هیبرید البرز"},
            visitors={11: {"branch_ref": 8, "code": "V11", "name": "ویزیتور آزمایشی"}},
            no_order_types={2: "موجود داشتن کالا", 3: "اختلاف حساب"},
            sched_summary=[{"branch_ref": 8, "visitor_ref": 11, "planned_count": 4, "gps_planned_count": 3}],
            customer_gps_summary=[{"branch_ref": 8, "total": 10, "with_gps": 6}],
            order_events=[
                {
                    "branch_ref": 8, "visitor_ref": 11, "customer_ref": 100, "date": "2026-12-11",
                    "timestamp": "2026-12-11T10:30:00", "order_count": 1, "order_total_rial": 50_000_000,
                    "customer_code": "C100", "customer_name": "مشتری محرمانه یک", "coords": (35.81, 50.98),
                },
            ],
            no_order_rows=[
                # Same customer as order on 2026-12-11 -> ordered takes precedence in coverage, but event still counts in by_reason
                {
                    "branch_ref": 8, "visitor_ref": 11, "customer_ref": 100, "date": "2026-12-11",
                    "timestamp": "2026-12-11T09:15:00", "type_ref": 2, "reason": "موجود داشتن کالا",
                    "route_name": "مسیر الف", "description": "", "customer_code": "C100",
                    "customer_name": "مشتری محرمانه یک", "coords": (35.81, 50.98),
                },
                {
                    "branch_ref": 8, "visitor_ref": 11, "customer_ref": 101, "date": "2026-12-11",
                    "timestamp": "2026-12-11T09:45:00", "type_ref": 3, "reason": "اختلاف حساب",
                    "route_name": "مسیر الف", "description": "مانده باز", "customer_code": "C101",
                    "customer_name": "مشتری محرمانه دو", "coords": (35.82, 50.99),
                },
            ],
            day_planned_rows=[
                {
                    "branch_ref": 8, "visitor_ref": 11, "customer_ref": 100, "route_name": "مسیر الف",
                    "customer_code": "C100", "customer_name": "مشتری محرمانه یک", "coords": (35.81, 50.98),
                },
                {
                    "branch_ref": 8, "visitor_ref": 11, "customer_ref": 101, "route_name": "مسیر الف",
                    "customer_code": "C101", "customer_name": "مشتری محرمانه دو", "coords": (35.82, 50.99),
                },
                {
                    "branch_ref": 8, "visitor_ref": 11, "customer_ref": 102, "route_name": "مسیر الف",
                    "customer_code": "C102", "customer_name": "مشتری بدون ویزیت", "coords": None,
                },
            ],
            include_customer=False,
        )
        kpis = out["kpis"]
        self.assertEqual(kpis["planned_visits"], 4)
        self.assertEqual(kpis["visited_ordered"], 1)
        self.assertEqual(kpis["visited_no_order"], 1)
        self.assertEqual(kpis["visited_total"], 2)
        self.assertEqual(kpis["unvisited"], 2)
        self.assertEqual(kpis["visit_coverage_pct"], 50.0)
        self.assertEqual(kpis["order_conversion_pct"], 50.0)
        self.assertEqual(kpis["no_order_total"], 2)
        self.assertEqual(kpis["gps_coverage_pct"], 60.0)

        rm = out["route_map"]
        self.assertEqual(rm["ordered_stops"], 1)
        self.assertEqual(rm["no_order_stops"], 1)
        self.assertEqual(rm["unvisited_stops"], 1)
        # Path sequence must order 09:45 (#1) before 10:30 (#2)
        self.assertEqual([p["status"] for p in rm["path"]], ["no_order", "ordered"])
        self.assertEqual([p["seq"] for p in rm["path"]], [1, 2])
        # Customer names must be redacted when include_customer=False
        self.assertTrue(all(st["customer_name"] is None and st["customer_code"] is None for st in rm["stops"]))
        self.assertTrue(all(ev["customer_name"] is None for ev in out["no_order_events"]))

    def test_empty_dataset_zero_denominators_safe(self):
        d = date(2026, 12, 11)
        out = p02_field.build_field_report(
            scopes=["k:1"], date_from=d, date_to=d, selected_day=d, selected_visitor_id=None,
            available_days=[], branches={1: "شعبه"}, visitors={}, no_order_types={},
            sched_summary=[], customer_gps_summary=[], order_events=[], no_order_rows=[], day_planned_rows=[],
            include_customer=True,
        )
        self.assertIsNone(out["kpis"]["visit_coverage_pct"])
        self.assertIsNone(out["kpis"]["order_conversion_pct"])
        self.assertIsNone(out["kpis"]["gps_coverage_pct"])
        self.assertEqual(out["by_reason"], [])
        self.assertEqual(out["route_map"]["stops"], [])

    def test_unique_customer_dedup_across_days_and_choose_default_day(self):
        d1, d2 = date(2026, 12, 10), date(2026, 12, 12)
        out = p02_field.build_field_report(
            scopes=["k:8"], date_from=d1, date_to=d2, selected_day=d1, selected_visitor_id=None,
            available_days=["2026-12-12", "2026-12-11", "2026-12-10"],
            branches={8: "هیبرید البرز"},
            visitors={
                11: {"branch_ref": 8, "code": "V11", "name": "ویزیتور ۱"},
                12: {"branch_ref": 8, "code": "V12", "name": "ویزیتور ۲"},
            },
            no_order_types={},
            sched_summary=[
                {"branch_ref": 8, "visitor_ref": 11, "planned_count": 5, "gps_planned_count": 4},
                {"branch_ref": 8, "visitor_ref": 12, "planned_count": 4, "gps_planned_count": 3},
            ],
            branch_sched_summary=[{"branch_ref": 8, "planned_count": 6}],
            customer_gps_summary=[{"branch_ref": 8, "total": 10, "with_gps": 7}],
            order_events=[
                # Same customer 100 ordered on two different days by V11 & once by V12 -> unique branch ordered = 1
                {
                    "branch_ref": 8, "visitor_ref": 11, "customer_ref": 100, "date": "2026-12-10",
                    "timestamp": "2026-12-10T10:00:00", "order_count": 1, "order_total_rial": 10_000_000,
                    "customer_code": "C100", "customer_name": "مشتری", "coords": (35.8, 50.9),
                },
                {
                    "branch_ref": 8, "visitor_ref": 11, "customer_ref": 100, "date": "2026-12-12",
                    "timestamp": "2026-12-12T09:00:00", "order_count": 1, "order_total_rial": 10_000_000,
                    "customer_code": "C100", "customer_name": "مشتری", "coords": (35.8, 50.9),
                },
                {
                    "branch_ref": 8, "visitor_ref": 12, "customer_ref": 100, "date": "2026-12-10",
                    "timestamp": "2026-12-10T11:00:00", "order_count": 1, "order_total_rial": 10_000_000,
                    "customer_code": "C100", "customer_name": "مشتری", "coords": (35.8, 50.9),
                },
            ],
            no_order_rows=[],
            day_planned_rows=[],
            include_customer=False,
        )
        self.assertEqual(out["kpis"]["planned_visits"], 6)
        self.assertEqual(out["kpis"]["visited_ordered"], 1)
        self.assertEqual(out["kpis"]["unvisited"], 5)

        # Early morning today (4 visits) vs active Thursday (32 visits) -> picks active Thursday
        picked = p02_field.choose_default_day(
            ["2026-12-21", "2026-12-12", "2026-12-11", "2026-12-10"],
            {"2026-12-12": 4, "2026-12-11": 0, "2026-12-10": 32},
            "2026-12-12",
            d2,
        )
        self.assertEqual(picked, date(2026, 12, 10))
        # Once today reaches threshold (>=8 for peak=32), picks today
        picked_active_today = p02_field.choose_default_day(
            ["2026-12-12", "2026-12-10"],
            {"2026-12-12": 12, "2026-12-10": 32},
            "2026-12-12",
            d2,
        )
        self.assertEqual(picked_active_today, date(2026, 12, 12))


class FieldSourceRouteTest(unittest.TestCase):
    def test_route_matches_before_generic_kind_and_enforces_token_and_bounds(self):
        client = TestClient(p02_source.app)
        # Controlled p02_source.app rejects field-visits with 404 even with token
        with patch.dict("os.environ", {
            "P02_SOURCE_ENABLED": "1",
            "P02_KARAMAD_ENABLED": "1",
            "P02_SOURCE_SCOPES": "k:8",
            "P02_SOURCE_TOKEN": "x" * 40,
        }):
            r = client.get(
                "/api/internal/p02/field-visits?scopes=k:8&date_from=2026-12-01&date_to=2026-12-10",
                headers={"x-exir-p02-source": "x" * 40},
            )
            self.assertEqual(r.status_code, 404)

        # Window > 31 days must raise 422
        with patch.dict("os.environ", {
            "P02_SOURCE_ENABLED": "1",
            "P02_KARAMAD_ENABLED": "1",
            "P02_SOURCE_SCOPES": "k:8",
            "P02_SOURCE_TOKEN": "x" * 40,
        }):
            with self.assertRaises(HTTPException) as ctx:
                p02_source.field_visits(
                    _make_req(), scopes="k:8", date_from=date(2026, 11, 1), date_to=date(2026, 12, 10),
                )
            self.assertEqual(ctx.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
