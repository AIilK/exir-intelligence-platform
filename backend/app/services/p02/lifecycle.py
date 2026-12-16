"""State rules depend on typed, covered evidence. No ERP writes live here."""

from collections import Counter
from decimal import Decimal
from typing import Literal

from .contracts import Model
from .store import Store, timestamp


class Allocation(Model):
    id: str
    unit: str
    quantity: Decimal
    eligible: bool = True
    effect: Literal["invoice", "void", "reversal", "return"] = "invoice"
    reverses: str | None = None


class Adjustment(Model):
    kind: Literal["quantity_change", "partial_cancellation"]
    reference: str
    resulting_effective: Decimal


class Fulfillment(Model):
    effective: Decimal | None = None
    original: Decimal | None = None
    unit: str | None = None
    complete: bool
    authoritatively_allocated: bool
    allocations: list[Allocation]
    adjustment: Adjustment | None = None
    official_outcome: Literal["complete", "cancelled"] | None = None


class SupplyOutcome(Model):
    dispatch_ref: str | None = None
    receipt_ref: str | None = None
    replacement_ref: str | None = None
    cross_erp_case: str | None = None


def reconcile_quantity(evidence: Fulfillment):
    allocations = {item.id: item for item in evidence.allocations}
    fact = evidence.effective
    if (
        not evidence.complete or not evidence.authoritatively_allocated or fact is None or fact < 0
        or not evidence.unit or len(allocations) != len(evidence.allocations)
        or any(item.unit != evidence.unit or item.quantity < 0 for item in allocations.values())
        or (evidence.adjustment and evidence.adjustment.resulting_effective != fact)
    ):
        return {"state": "unknown", "invoiced": None, "remaining": None, "overfill": None, "closure": None}
    eligible = [part for part in allocations.values() if part.eligible]
    amounts = {part.id: part.quantity for part in eligible if part.effect == "invoice"}
    for part in eligible:
        if part.effect in {"void", "reversal"}:
            if part.reverses not in amounts or amounts[part.reverses] < part.quantity:
                return {"state": "unknown", "invoiced": None, "remaining": None, "overfill": None, "closure": None}
            amounts[part.reverses] -= part.quantity
    invoiced = sum(amounts.values(), Decimal(0))
    remaining = max(fact - invoiced, Decimal(0))
    overfill = max(invoiced - fact, Decimal(0))
    state = "overfill" if overfill else "matched" if not remaining else "partial" if invoiced else "unbilled"
    return {
        "state": state, "original": str(evidence.original) if evidence.original is not None else None,
        "effective": str(fact), "unit": evidence.unit, "invoiced": str(invoiced),
        "remaining": str(remaining), "overfill": str(overfill),
        "returned": str(sum((part.quantity for part in eligible if part.effect == "return"), Decimal(0))),
        "adjustment": evidence.adjustment.model_dump(mode="json") if evidence.adjustment else None,
        "closure": evidence.official_outcome if evidence.official_outcome == "cancelled" or state == "matched" else None,
    }


class ApprovalEvent(Model):
    key: str
    action: Literal["pending", "handoff", "approved", "rejected", "cancelled", "reopened"]
    role: Literal["hybrid", "finance"] | None = None


def apply_verified_approval(db, case, event, eligible_recipient, notices, actor):
    """The caller must supply independently verified events. Stage 19 uses fixtures only."""
    active = db.execute(
        "SELECT * FROM approval_episodes WHERE case_key=? AND ended_at IS NULL", (case.key,),
    ).fetchone()
    if db.execute("SELECT 1 FROM source_events WHERE event_key=?", (event.key,)).fetchone():
        return False
    last = db.execute(
        "SELECT * FROM approval_episodes WHERE case_key=? ORDER BY sequence DESC LIMIT 1", (case.key,),
    ).fetchone()
    starts = event.action in {"pending", "handoff", "reopened"}
    if starts and not event.role:
        raise ValueError("verified role required")
    if event.action == "handoff" and (not active or event.role == active["role"]):
        raise ValueError("handoff requires a different verified role")
    if event.action == "pending" and last:
        raise ValueError("existing request requires a handoff or reopen")
    if event.action == "reopened" and (not last or active or last["outcome"] not in {"approved", "rejected", "cancelled"}):
        raise ValueError("reopen requires a recorded terminal episode")
    if not starts and not active:
        raise ValueError("outcome requires an active episode")
    now = timestamp()
    db.execute(
        "INSERT INTO source_events VALUES(?,?,?,?,?)", (event.key, case.key, event.action, event.role, now),
    )
    if active:
        db.execute(
            "UPDATE approval_episodes SET ended_at=?,outcome=? WHERE case_key=? AND sequence=?",
            (now, event.action, case.key, active["sequence"]),
        )
        db.execute(
            """UPDATE notices SET seen_at=COALESCE(seen_at,?) WHERE case_key=?
               AND kind='approval' AND occurrence=?""",
            (now, case.key, f"{case.key}:approval:{active['sequence']}"),
        )
        if event.action == "approved":
            db.execute(
                """UPDATE tasks SET state='resolved_erp', version=version+1, updated_at=?
                    WHERE case_key=? AND purpose='approval' AND state IN ('open','snoozed','awaiting_evidence')""",
                (now, case.key),
            )
    if starts:
        sequence = (last["sequence"] if last else 0) + 1
        db.execute(
            "INSERT INTO approval_episodes(case_key,sequence,role,opened_at) VALUES(?,?,?,?)",
            (case.key, sequence, event.role, now),
        )
        if notices and eligible_recipient:
            Store.notice(db, eligible_recipient, case.scope, case.key, f"{case.key}:approval:{sequence}", "approval")
    Store.audit(db, case.scope, case.key, actor, f"fixture_approval_{event.action}")
    return True


def repeated_products(lines):
    counts = Counter((item.document_id, item.product) for item in lines)
    return any(count > 1 for count in counts.values())

