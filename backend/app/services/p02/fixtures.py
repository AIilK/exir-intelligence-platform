"""Synthetic references can never be written to a live-mode store."""

from datetime import date
from decimal import Decimal

from .contracts import Case, Evidence, SourceLine
from .lifecycle import Adjustment, Allocation, Fulfillment
from .store import timestamp, utc_now

FIXTURE_SCOPES = ("k:101", "k:102", "r:205")


def baseline():
    now = utc_now()
    azar = date(2026, 12, 12)
    dey = date(2027, 1, 1)
    return [
        Case(key="order:1001", scope="k:101", kind="order", number="نمونه ۱۰۱",
             business_date=azar, fiscal_period=1405, observed_at=now, raw_status=1,
             state="linked_invoices_observed", coverage="complete",
             evidence=[Evidence(kind="invoice", ref="f:8001", number="نمونه ۸۰۱", date=dey),
                       Evidence(kind="invoice", ref="f:8002", number="نمونه ۸۰۲", date=dey)],
             request_lines=[SourceLine(document_id=1001, row=1, product=1, quantity=Decimal("100"), unit="عدد")],
             invoice_lines=[SourceLine(document_id=8001, row=1, product=1, quantity=Decimal("25"), unit="عدد"),
                            SourceLine(document_id=8002, row=1, product=1, quantity=Decimal("35"), unit="عدد")]),
        Case(key="order:1002", scope="k:102", kind="order", number="نمونه ۱۰۲",
             business_date=azar, observed_at=now, raw_status=None, state="no_link_observed", coverage="complete"),
        Case(key="approval:1001", scope="k:101", kind="approval", number="نمونه ۱۰۱",
             business_date=azar, observed_at=now, raw_status=0, state="recorded", coverage="complete"),
        Case(key="supply:2001", scope="r:205", kind="supply", number="نمونه تأمین ۲۰۵",
             business_date=azar, observed_at=now, state="recorded", coverage="complete",
             evidence=[Evidence(kind="permit", ref="p:2101", number="مجوز نمونه"),
                       Evidence(kind="outbound_voucher", ref="v:2201", number="حواله نمونه", raw_status=2)]),
    ]


def seed(store):
    if store.mode != "fixture":
        raise RuntimeError("fixtures require isolated mode")
    with store.transaction(write=True) as db:
        for case in baseline():
            if not db.execute("SELECT 1 FROM cases WHERE case_key=?", (case.key,)).fetchone():
                store.observe(db, case, f"fixture:{case.scope}:{case.kind}")


def sample_quantity(scenario):
    return Fulfillment(
        original=Decimal("100"), effective=Decimal("60" if scenario == "adjusted" else "100"),
        unit="عدد", complete=scenario != "partial_source", authoritatively_allocated=scenario != "unknown",
        adjustment=Adjustment(kind="quantity_change", reference="adjustment-demo", resulting_effective=Decimal("60"))
        if scenario == "adjusted" else None,
        official_outcome="complete" if scenario == "adjusted" else None,
        allocations=[Allocation(id="demo-1", unit="عدد", quantity=Decimal("25")),
                     Allocation(id="demo-2", unit="عدد", quantity=Decimal("35"))],
    )


def set_fixture_freshness(db, case, scenario):
    partition = f"fixture:{case.scope}:{case.kind}"
    now = timestamp()
    db.execute(
        """INSERT INTO feeds(partition_key,scope,kind,status,attempt_at,success_at) VALUES(?,?,?,?,?,?)
        ON CONFLICT(partition_key) DO UPDATE SET status=excluded.status,attempt_at=excluded.attempt_at,
        success_at=COALESCE(excluded.success_at,feeds.success_at)""",
        (partition, case.scope, case.kind, {"fail": "failed", "partial": "partial", "recover": "fresh"}[scenario],
         now, now if scenario == "recover" else None),
    )

