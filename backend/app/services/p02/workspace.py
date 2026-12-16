"""Scoped reads and transactional coordination for Hybrid Operations."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from uuid import uuid4

from fastapi import HTTPException

try:
    import jdatetime
except ImportError:
    jdatetime = None

from . import fixtures
from .access import cursor, cursor_value
from .assistance import Investigation
from .contracts import Case, TaskCreate
from .drafts import template
from .lifecycle import ApprovalEvent, SupplyOutcome, apply_verified_approval, reconcile_quantity
from .store import at_offset, timestamp, utc_now

OPEN = ("open", "snoozed", "awaiting_evidence")
TEHRAN = timezone(timedelta(hours=3, minutes=30))
STALE_SECONDS = 900


def missing():
    raise HTTPException(404, detail="P02_NOT_FOUND")


def conflict():
    raise HTTPException(409, detail="P02_CONFLICT")


def forbidden():
    raise HTTPException(403, detail="P02_FORBIDDEN")


def instant(value):
    try:
        return timestamp(value) if value is not None else None
    except ValueError as exc:
        raise HTTPException(422, detail="P02_TIMEZONE_REQUIRED") from exc


def placeholders(values):
    return ",".join("?" for _ in values)


def _tehran_naive_cutoff(seconds_ago):
    return (utc_now().astimezone(TEHRAN) - timedelta(seconds=seconds_ago)).replace(tzinfo=None).isoformat()[:19]


def _parse_tehran_dt(raw):
    if not raw:
        return None
    text = str(raw).strip()
    try:
        if len(text) == 10:
            return datetime.combine(date.fromisoformat(text), time.min, TEHRAN)
        dt = datetime.fromisoformat(text)
        return dt.replace(tzinfo=TEHRAN) if dt.tzinfo is None else dt.astimezone(TEHRAN)
    except ValueError:
        return None


def _jalali_ym(d):
    if d is None:
        return None
    if jdatetime is not None:
        jd = jdatetime.date.fromgregorian(date=d)
        return (jd.year, jd.month)
    # Gregorian-to-Jalali fallback when jdatetime is unavailable.
    gy, gm, gd = d.year, d.month, d.day
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + (365 * gy) + ((gy2 + 3) // 4) - ((gy2 + 99) // 100) + ((gy2 + 399) // 400) + gd + g_d_m[gm - 1]
    jy = -1595 + (33 * (days // 12053))
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    jm = 1 + (days // 31) if days < 186 else 7 + ((days - 186) // 30)
    return (jy, jm)


def _evaluate_order(case, freshness, can_quantities, now_tehran=None):
    """Deterministically derive order fulfillment status, cross-month state, and SKU comparison."""
    now_dt = now_tehran or utc_now().astimezone(TEHRAN)
    snap = case.order_snapshot
    invoice_events = [ev for ev in case.evidence if ev.kind == "invoice"]
    comparison = []
    if can_quantities and (case.request_lines or case.invoice_lines):
        req_by_sku = defaultdict(lambda: {
            "code": None, "name": None, "qty": Decimal("0"),
            "amt": Decimal("0"), "count": 0, "bonus": False,
        })
        inv_by_sku = defaultdict(lambda: {
            "code": None, "name": None, "qty": Decimal("0"), "amt": Decimal("0"),
        })
        for line in case.request_lines:
            slot = req_by_sku[line.product]
            slot["code"] = slot["code"] or line.product_code
            slot["name"] = slot["name"] or line.product_name
            slot["qty"] += line.quantity if line.quantity is not None else Decimal("0")
            slot["amt"] += line.line_total if line.line_total is not None else Decimal("0")
            slot["count"] += 1
            slot["bonus"] = slot["bonus"] or bool(line.is_bonus)
        for line in case.invoice_lines:
            slot = inv_by_sku[line.product]
            slot["code"] = slot["code"] or line.product_code
            slot["name"] = slot["name"] or line.product_name
            slot["qty"] += line.quantity if line.quantity is not None else Decimal("0")
            slot["amt"] += line.line_total if line.line_total is not None else Decimal("0")

        stock_map = snap.branch_stock if snap is not None else {}
        rank_map = {"shortage": 0, "unbilled": 1, "overfill": 2, "invoice_only": 3, "matched": 4}
        for product_id in sorted(set(req_by_sku) | set(inv_by_sku)):
            rq = req_by_sku.get(product_id)
            iv = inv_by_sku.get(product_id)
            req_qty = rq["qty"] if rq else Decimal("0")
            inv_qty = iv["qty"] if iv else Decimal("0")
            req_amt = rq["amt"] if rq else Decimal("0")
            inv_amt = iv["amt"] if iv else Decimal("0")
            rem_qty = max(req_qty - inv_qty, Decimal("0"))
            over_qty = max(inv_qty - req_qty, Decimal("0"))
            rem_amt = max(req_amt - inv_amt, Decimal("0"))
            if req_qty > inv_qty and inv_qty > 0:
                item_status = "shortage"
            elif req_qty > 0 and inv_qty == 0:
                item_status = "unbilled"
            elif inv_qty > req_qty and req_qty > 0:
                item_status = "overfill"
            elif req_qty == 0 and inv_qty > 0:
                item_status = "invoice_only"
            else:
                item_status = "matched"
            stock = stock_map.get(product_id)
            comparison.append({
                "product": product_id,
                "product_code": (rq and rq["code"]) or (iv and iv["code"]),
                "product_name": (rq and rq["name"]) or (iv and iv["name"]),
                "requested_qty": str(req_qty),
                "invoiced_qty": str(inv_qty),
                "remaining_qty": str(rem_qty),
                "overfill_qty": str(over_qty),
                "requested_amount": str(req_amt),
                "invoiced_amount": str(inv_amt),
                "remaining_amount": str(rem_amt),
                "branch_stock": str(stock) if stock is not None else None,
                "stock_covers_remaining": (stock >= rem_qty) if (rem_qty > 0 and stock is not None) else None,
                "has_bonus_line": rq["bonus"] if rq else False,
                "repeated_in_request": (rq["count"] > 1) if rq else False,
                "status": item_status,
            })
        comparison.sort(key=lambda row: (rank_map.get(row["status"], 9), row["product"]))

    has_shortage = False
    if invoice_events:
        if comparison:
            has_shortage = any(row["status"] in {"shortage", "unbilled"} for row in comparison)
        elif snap is not None and snap.remaining_amount is not None:
            has_shortage = snap.remaining_amount > 0

    if case.raw_status == 2:
        lifecycle = "cancelled"
    elif invoice_events:
        lifecycle = "partial" if has_shortage else "invoiced"
    elif case.coverage == "partial" or freshness != "fresh":
        lifecycle = "unknown"
    elif case.raw_status == 0 and snap is not None and snap.confirmed_in_view is True:
        lifecycle = "awaiting_invoice"
    elif case.raw_status == 0 and snap is not None and snap.confirmed_in_view is False:
        lifecycle = "pending_approval"
    else:
        lifecycle = "uninvoiced"

    req_ym = _jalali_ym(case.business_date)
    inv_dates = [ev.date for ev in invoice_events if ev.date is not None]
    last_inv_date = max(inv_dates) if inv_dates else None
    cross_month_kind = None
    if req_ym is not None:
        if any(_jalali_ym(dt) > req_ym for dt in inv_dates):
            cross_month_kind = "invoiced_next_month"
        elif (
            lifecycle in {"pending_approval", "awaiting_invoice", "uninvoiced", "partial"}
            and _jalali_ym(now_dt.date()) > req_ym
        ):
            cross_month_kind = "open_from_prev_month"

    start_dt = (
        case.created_at.replace(tzinfo=TEHRAN) if case.created_at and case.created_at.tzinfo is None
        else case.created_at.astimezone(TEHRAN) if case.created_at
        else datetime.combine(case.business_date, time.min, TEHRAN)
    )
    age_hours = max(0, int((now_dt - start_dt).total_seconds() // 3600))
    is_long_open = lifecycle in {"pending_approval", "awaiting_invoice", "uninvoiced", "partial"} and age_hours >= 72

    req_total = snap.request_total if snap is not None else None
    inv_total = snap.invoiced_total if snap is not None else None
    rem_amount = snap.remaining_amount if snap is not None else None
    if req_total is not None and inv_total is not None and req_total > 0:
        fill_rate_pct = min(100, max(0, int((inv_total * 100) // req_total)))
    elif can_quantities and comparison:
        tot_req_qty = sum((Decimal(r["requested_qty"]) for r in comparison), Decimal("0"))
        tot_inv_qty = sum((Decimal(r["invoiced_qty"]) for r in comparison), Decimal("0"))
        fill_rate_pct = min(100, max(0, int((tot_inv_qty * 100) // tot_req_qty))) if tot_req_qty > 0 else None
    else:
        fill_rate_pct = None

    shortage_items_count = (
        sum(1 for row in comparison if row["status"] in {"shortage", "unbilled"})
        if can_quantities and comparison else (0 if can_quantities and case.request_lines else None)
    )
    stock_shortage_items_count = (
        sum(
            1 for row in comparison
            if row["status"] in {"shortage", "unbilled"} and row["stock_covers_remaining"] is False
        )
        if can_quantities and comparison else None
    )

    if lifecycle == "cancelled":
        probable_cause = "سفارش در کارآمد باطل شده است"
    elif lifecycle == "unknown":
        probable_cause = "نیازمند خوانش تازه یا پوشش کامل از کارآمد"
    elif lifecycle == "pending_approval":
        probable_cause = "در انتظار تکمیل مراحل تأیید در کارآمد"
    elif lifecycle == "awaiting_invoice":
        probable_cause = "تأیید کامل شده و آماده صدور فاکتور در شعبه است"
    elif lifecycle == "uninvoiced":
        probable_cause = "فاکتوری در بازه خوانش برای این درخواست ثبت نشده است"
    elif lifecycle == "partial":
        if stock_shortage_items_count:
            probable_cause = f"تحویل/فاکتور جزئی به علت کمبود موجودی انبار شعبه در {stock_shortage_items_count} قلم"
        elif shortage_items_count:
            probable_cause = "تفاوت تعداد در فاکتور ثبت‌شده مشاهده شد (نیاز به بررسی علت در شعبه)"
        else:
            probable_cause = "مبلغ فاکتور کمتر از مبلغ درخواست است؛ وضعیت بسته شدن در کارآمد بررسی شود"
    else:
        probable_cause = "مطابقت کامل اقلام درخواست با فاکتورهای مشاهده‌شده"

    order_status = {
        "lifecycle": lifecycle,
        "cross_month_kind": cross_month_kind,
        "is_cross_month": cross_month_kind is not None,
        "age_hours": age_hours,
        "is_long_open": is_long_open,
        "invoice_count": len(invoice_events),
        "last_invoice_date": last_inv_date.isoformat() if last_inv_date else None,
        "request_total": str(req_total) if req_total is not None else None,
        "invoiced_total": str(inv_total) if inv_total is not None else None,
        "remaining_amount": str(rem_amount) if rem_amount is not None else None,
        "fill_rate_pct": fill_rate_pct,
        "shortage_items_count": shortage_items_count,
        "stock_shortage_items_count": stock_shortage_items_count,
        "probable_cause": probable_cause,
    }
    return order_status, comparison


def _evaluate_supply(case, can_quantities):
    """Deterministically summarize Rahkaran factory order permits and outbound vouchers."""
    snap = case.supply_snapshot
    permit_count = sum(1 for ev in case.evidence if ev.kind == "permit")
    voucher_count = sum(1 for ev in case.evidence if ev.kind == "outbound_voucher")
    comparison = []
    if can_quantities and case.request_lines:
        by_part = defaultdict(lambda: {
            "code": None, "name": None, "unit": None, "ordered": Decimal("0"),
        })
        for line in case.request_lines:
            slot = by_part[line.product]
            slot["code"] = slot["code"] or line.product_code
            slot["name"] = slot["name"] or line.product_name
            slot["unit"] = slot["unit"] or line.unit
            slot["ordered"] += line.quantity if line.quantity is not None else Decimal("0")
        perm_map = snap.permitted_by_part if snap is not None else {}
        iss_map = snap.issued_by_part if snap is not None else {}
        for part_id, info in sorted(by_part.items()):
            ordered = info["ordered"]
            permitted = perm_map.get(part_id, Decimal("0"))
            issued = iss_map.get(part_id, Decimal("0"))
            remaining = max(ordered - issued, Decimal("0"))
            if permitted == 0 and ordered > 0:
                status = "pending_permit"
            elif permitted > 0 and issued == 0:
                status = "permitted_not_issued"
            elif issued < ordered:
                status = "partial_issued"
            else:
                status = "fully_issued"
            comparison.append({
                "product": part_id,
                "product_code": info["code"],
                "product_name": info["name"],
                "unit": info["unit"],
                "ordered_qty": str(ordered),
                "permitted_qty": str(permitted),
                "issued_qty": str(issued),
                "remaining_qty": str(remaining),
                "status": status,
            })

    tot_ord = sum((Decimal(r["ordered_qty"]) for r in comparison), Decimal("0")) if comparison else Decimal("0")
    tot_iss = sum((Decimal(r["issued_qty"]) for r in comparison), Decimal("0")) if comparison else Decimal("0")
    supply_status = {
        "customer_name": snap.customer_name if snap is not None else None,
        "state_label": snap.state_label if snap is not None else None,
        "permit_count": permit_count,
        "voucher_count": voucher_count,
        "ordered_items_count": len(comparison) if can_quantities else None,
        "unissued_items_count": (
            sum(1 for r in comparison if Decimal(r["remaining_qty"]) > 0)
            if can_quantities else None
        ),
        "fill_rate_pct": (
            min(100, max(0, int((tot_iss * 100) // tot_ord)))
            if can_quantities and tot_ord > 0 else None
        ),
    }
    return supply_status, comparison


class Workspace:
    def __init__(self, store, config, grant, registry, active_ids, user_names=None):
        self.store = store
        self.config = config
        self.grant = grant
        self.registry = registry
        self.active_ids = active_ids
        self.user_names = user_names or (lambda _ids: {})

    def _resolve_names(self, ids):
        unique = sorted({int(x) for x in ids if isinstance(x, int) and x > 0})
        return self.user_names(unique) if unique else {}

    @property
    def scopes(self):
        return sorted(self.grant.scopes)

    def workflow_enabled(self):
        import os
        return self.config.allows("WORKFLOW") and (
            self.config.mode == "fixture" or os.environ.get("P02_MANUAL_WORKFLOW_APPROVED") == "1"
        )

    def capability(self, kind):
        if self.config.mode == "fixture":
            return True
        return self.config.allows({"order": "KARAMAD", "approval": "APPROVAL_EVIDENCE", "supply": "RAHKARAN"}[kind])

    def _case(self, db, key, op="read"):
        row = db.execute(
            f"""SELECT c.*,f.status AS feed_status FROM cases c LEFT JOIN feeds f USING(partition_key)
                WHERE c.case_key=? AND c.scope IN ({placeholders(self.scopes)})""",
            (key, *self.scopes),
        ).fetchone()
        if not row or not self.capability(row["kind"]):
            missing()
        self.grant.require(op, row["scope"])
        return row

    def _case_freshness(self, db, row, case):
        stale = row["observed_at"] < at_offset(-STALE_SECONDS) and self.config.mode != "fixture"
        freshness = "stale" if stale or row["feed_status"] == "failed" else (
            "partial" if case.coverage == "partial" or row["feed_status"] == "partial" else "fresh"
        )
        if (
            self._open_scan_enabled()
            and case.kind == "approval"
            and case.raw_status == 0
            and case.approval_snapshot is not None
            and not case.approval_snapshot.confirmed_in_view
        ):
            predicate, args = self._open_approval_predicate()
            current = db.execute(
                f"""SELECT 1 FROM cases c
                JOIN feeds f USING(partition_key)
                WHERE c.case_key=? {predicate}""",
                (case.key, *args),
            ).fetchone()
            if not current:
                freshness = "stale"
        return freshness

    def _view(self, db, row, detail=True):
        case = Case.model_validate_json(row["source_json"])
        freshness = self._case_freshness(db, row, case)
        can_customer = "customer" in self.grant.fields and self.config.allows("CUSTOMER")
        can_quantities = "quantities" in self.grant.fields

        decision_flags = None
        stage_since = None
        customer_summary = None
        order_status = None
        order_comparison = None
        supply_status = None
        supply_comparison = None

        if case.kind in {"approval", "order"} and can_customer and case.customer is not None:
            customer_summary = {"name": case.customer.name, "code": case.customer.code}

        if case.kind == "approval":
            snap = case.approval_snapshot
            if snap is not None and snap.last_confirmation_at is not None:
                stage_since = snap.last_confirmation_at.isoformat()
            else:
                conf_times = [ev.timestamp for ev in case.evidence if ev.kind == "confirmation" and ev.timestamp is not None]
                if conf_times:
                    stage_since = max(conf_times).isoformat()
                elif case.created_at is not None:
                    stage_since = case.created_at.isoformat()
            tier = None
            if snap is not None:
                if snap.total >= Decimal("2000000000"):
                    tier = "over_200m"
                elif snap.total >= Decimal("1000000000"):
                    tier = "over_100m"
                else:
                    tier = "under_100m"
            has_returned_cheque = None
            debt_over_60m = None
            if freshness == "fresh" and can_customer:
                cf = case.customer_finance
                if cf is not None:
                    ret = cf.total_returned_count if cf.total_returned_count is not None else cf.branch_returned_count
                    if ret is not None:
                        has_returned_cheque = ret > 0
                    if cf.ledger_balance_rial is not None:
                        debt_over_60m = cf.ledger_balance_rial >= Decimal("600000000")
            decision_flags = {
                "amount_tier": tier,
                "awaiting_invoice": bool(case.raw_status == 0 and snap and snap.confirmed_in_view),
                "has_returned_cheque": has_returned_cheque,
                "debt_over_60m": debt_over_60m,
            }
        elif case.kind == "order":
            order_status, comparison = _evaluate_order(case, freshness, can_quantities)
            if detail and can_quantities:
                order_comparison = comparison
        elif case.kind == "supply":
            supply_status, s_comparison = _evaluate_supply(case, can_quantities)
            if detail and can_quantities:
                supply_comparison = s_comparison

        updates = {}
        if "approval_actor" not in self.grant.fields:
            updates["evidence"] = [ev.model_copy(update={"actor_ref": None, "actor_name": None}) for ev in case.evidence]
        if not can_quantities:
            updates.update(request_lines=[], invoice_lines=[])
            if case.order_snapshot is not None:
                updates["order_snapshot"] = case.order_snapshot.model_copy(update={"branch_stock": {}})
            if case.supply_snapshot is not None:
                updates["supply_snapshot"] = case.supply_snapshot.model_copy(
                    update={"permitted_by_part": {}, "issued_by_part": {}}
                )
        if not can_customer or not detail:
            updates["customer"] = None
            updates["request_finance"] = None
            updates["customer_finance"] = None
            updates["prior_orders"] = []

        if freshness != "fresh":
            updates["customer_finance"] = None

        if case.approval_snapshot is not None:
            candidate = case.approval_snapshot.routing_candidate

            if candidate is not None:
                if freshness != "fresh":
                    candidate = None
                elif not detail or "approval_actor" not in self.grant.fields:
                    candidate = candidate.model_copy(update={"user_refs": [], "user_names": {}})

                updates["approval_snapshot"] = case.approval_snapshot.model_copy(
                    update={"routing_candidate": candidate}
                )
        if not detail:
            updates.update(evidence=[], request_lines=[], invoice_lines=[], prior_orders=[])
        if freshness != "fresh" and case.state == "no_link_observed":
            updates["state"] = "unknown"
        case = case.model_copy(update=updates)
        may_work = self.workflow_enabled() and self.grant.permits("work", case.scope)
        result = {
            "case": case, "freshness": freshness,
            "can_work": may_work, "can_draft": may_work and self.grant.permits("draft", case.scope),
            "can_evaluate": self.config.mode == "fixture" and self.grant.permits("evaluate", case.scope),
            "can_refresh": self.config.mode in {"live", "pilot"} and self.grant.permits("refresh", case.scope),
            "approval_stage": None, "pending_role": None, "remaining": None, "physical_delivery": None,
            **({"decision_flags": decision_flags} if decision_flags is not None else {}),
            **({"stage_since": stage_since} if case.kind == "approval" else {}),
            **({"customer_summary": customer_summary} if case.kind in {"approval", "order"} else {}),
            **({"order_status": order_status} if order_status is not None else {}),
            **({"order_comparison": order_comparison} if order_comparison is not None else {}),
            **({"supply_status": supply_status} if supply_status is not None else {}),
            **({"supply_comparison": supply_comparison} if supply_comparison is not None else {}),
        }
        if case.customer is not None:
            rows = db.execute(
                """SELECT case_key AS key,json_extract(source_json,'$.number') AS number,
                          json_extract(source_json,'$.business_date') AS business_date
                   FROM cases WHERE scope=? AND kind='order' AND case_key<>?
                     AND json_extract(source_json,'$.customer.ref')=?
                     AND json_extract(source_json,'$.business_date')<?
                   ORDER BY business_date DESC,case_key DESC LIMIT 10""",
                (case.scope, "order:" + case.key.split(":")[1], case.customer.ref, case.business_date.isoformat()),
            ).fetchall() if self.capability("order") else []
            result["customer_history"] = [dict(previous) for previous in rows]
        if detail and case.kind == "approval" and self.config.allows("APPROVAL_ROUTING"):
            episodes = db.execute(
                """SELECT sequence,role,opened_at,ended_at,outcome FROM approval_episodes
                   WHERE case_key=? ORDER BY sequence DESC LIMIT 50""", (case.key,),
            ).fetchall()
            result["episodes"] = [dict(x) for x in episodes]
            if episodes and not episodes[0]["ended_at"] and freshness == "fresh":
                result["pending_role"] = episodes[0]["role"]
                result["approval_stage"] = episodes[0]["sequence"]
        return result

    @staticmethod
    def _matches_order_lifecycle(status, lifecycle):
        if not lifecycle:
            return True
        if lifecycle == "cross_month":
            return status["is_cross_month"]
        if lifecycle == "long_open":
            return status["is_long_open"]
        if lifecycle == "incomplete_all":
            return status["lifecycle"] in {"partial", "awaiting_invoice", "pending_approval", "uninvoiced"}
        return status["lifecycle"] == lifecycle

    def list_cases(self, kind, requested_scope, token, limit, focus=None, search=None,
                   min_amount=None, stage=None, sort="id", aging=None, risk=None, lifecycle=None):
        if not self.capability(kind):
            return {"items": [], "disabled": True, "next_cursor": None}
        scopes = self.scopes
        if requested_scope:
            self.grant.require("read", requested_scope)
            scopes = [requested_scope]
        search = (search or "").strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
        effective_focus = "confirmed" if (kind == "approval" and stage == "confirmed" and focus == "candidate") else focus
        binding = [self.config.mode, self.grant.user_id, f"cases:{kind}", scopes, focus, search, min_amount, stage, sort, aging, risk, lifecycle]
        after = cursor_value(binding, token)
        predicate, args = self._case_focus(effective_focus)
        if kind == "approval" and min_amount is not None:
            predicate += " AND CAST(COALESCE(json_extract(c.source_json,'$.approval_snapshot.total'),0) AS REAL)>=?"
            args = (*args, float(min_amount))
        if kind == "approval" and stage:
            if stage == "unassigned":
                predicate += """ AND json_extract(c.source_json,'$.approval_snapshot.routing_candidate.flow_id') IS NULL
                    AND COALESCE(json_extract(c.source_json,'$.approval_snapshot.confirmed_in_view'),0)=0"""
            elif stage == "confirmed":
                predicate += """ AND json_extract(c.source_json,'$.raw_status')=0
                    AND json_extract(c.source_json,'$.approval_snapshot.confirmed_in_view')=1"""
            else:
                predicate += " AND instr(COALESCE(json_extract(c.source_json,'$.approval_snapshot.routing_candidate.name'),''),?)>0"
                args = (*args, stage)
        if kind == "approval" and aging:
            if aging == "new":
                predicate += " AND substr(COALESCE(json_extract(c.source_json,'$.created_at'),json_extract(c.source_json,'$.business_date')),1,19)>=?"
                args = (*args, _tehran_naive_cutoff(86400))
            elif aging == "overdue":
                predicate += " AND substr(COALESCE(json_extract(c.source_json,'$.approval_snapshot.last_confirmation_at'),json_extract(c.source_json,'$.created_at'),json_extract(c.source_json,'$.business_date')),1,19)<=?"
                args = (*args, _tehran_naive_cutoff(48 * 3600))
        if kind == "approval" and risk:
            if "customer" not in self.grant.fields or not self.config.allows("CUSTOMER"):
                predicate += " AND 1=0"
            else:
                ret_expr = "COALESCE(json_extract(c.source_json,'$.customer_finance.total_returned_count'),json_extract(c.source_json,'$.customer_finance.branch_returned_count'),0)"
                bal_expr = "json_extract(c.source_json,'$.customer_finance.ledger_balance_rial')"
                if risk == "returned_cheque":
                    predicate += f" AND {ret_expr}>0"
                elif risk == "debt_over_60m":
                    predicate += f" AND {bal_expr} IS NOT NULL AND CAST({bal_expr} AS REAL)>=600000000"
                elif risk == "flagged":
                    predicate += f" AND ({ret_expr}>0 OR ({bal_expr} IS NOT NULL AND CAST({bal_expr} AS REAL)>=600000000))"
                elif risk == "clean":
                    predicate += f" AND {ret_expr}=0 AND {bal_expr} IS NOT NULL AND CAST({bal_expr} AS REAL)<600000000"
        if search:
            fa_num = search.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
            ar_num = search.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
            fa_txt = search.replace("ي", "ی").replace("ك", "ک")
            ar_txt = search.replace("ی", "ي").replace("ک", "ك")
            search_clauses = [
                "c.case_key=?",
                "instr(json_extract(c.source_json,'$.number'),?)>0",
                "instr(json_extract(c.source_json,'$.number'),?)>0",
                "instr(json_extract(c.source_json,'$.number'),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.approval_snapshot.branch_name'),''),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.approval_snapshot.branch_name'),''),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.approval_snapshot.visitor_name'),''),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.approval_snapshot.visitor_name'),''),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.order_snapshot.branch_name'),''),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.order_snapshot.branch_name'),''),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.order_snapshot.visitor_name'),''),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.order_snapshot.visitor_name'),''),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.supply_snapshot.customer_name'),''),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.supply_snapshot.customer_name'),''),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.evidence'),''),?)>0",
            ]
            search_args = [
                search, search, fa_num, ar_num,
                fa_txt, ar_txt, fa_txt, ar_txt,
                fa_txt, ar_txt, fa_txt, ar_txt,
                fa_txt, ar_txt, search,
            ]
            if "customer" in self.grant.fields and self.config.allows("CUSTOMER"):
                search_clauses.extend([
                    "instr(COALESCE(json_extract(c.source_json,'$.customer.name'),''),?)>0",
                    "instr(COALESCE(json_extract(c.source_json,'$.customer.name'),''),?)>0",
                    "instr(COALESCE(json_extract(c.source_json,'$.customer.code'),''),?)>0",
                ])
                search_args.extend([fa_txt, ar_txt, search])
            predicate += " AND (" + " OR ".join(search_clauses) + ")"
            args = (*args, *search_args)
        order_clauses = {
            "oldest": "COALESCE(json_extract(c.source_json,'$.created_at'),json_extract(c.source_json,'$.business_date')) ASC, c.case_key ASC",
            "newest": "COALESCE(json_extract(c.source_json,'$.created_at'),json_extract(c.source_json,'$.business_date')) DESC, c.case_key DESC",
            "amount_desc": "CAST(COALESCE(json_extract(c.source_json,'$.approval_snapshot.total'),json_extract(c.source_json,'$.order_snapshot.request_total'),0) AS REAL) DESC, c.case_key DESC",
            "remaining_desc": "CAST(COALESCE(json_extract(c.source_json,'$.order_snapshot.remaining_amount'),0) AS REAL) DESC, c.case_key DESC",
        }
        with self.store.transaction() as db:
            if kind == "order" and (lifecycle is not None or sort in {"amount_desc", "remaining_desc"}):
                try:
                    offset = int(after or 0)
                except ValueError as exc:
                    raise HTTPException(422, detail="P02_CURSOR_INVALID") from exc
                if offset < 0:
                    raise HTTPException(422, detail="P02_CURSOR_INVALID")
                rows = db.execute(
                    f"""SELECT c.*,f.status AS feed_status FROM cases c LEFT JOIN feeds f USING(partition_key)
                       WHERE c.scope IN ({placeholders(scopes)}) AND c.kind='order' {predicate}""",
                    (*scopes, *args),
                ).fetchall()
                can_quantities = "quantities" in self.grant.fields
                now_tehran = utc_now().astimezone(TEHRAN)
                evaluated = []
                for row in rows:
                    case = Case.model_validate_json(row["source_json"])
                    freshness = self._case_freshness(db, row, case)
                    status, _ = _evaluate_order(case, freshness, can_quantities, now_tehran)
                    if self._matches_order_lifecycle(status, lifecycle):
                        evaluated.append((row, case, status))
                if sort == "oldest":
                    evaluated.sort(key=lambda item: (str(item[1].created_at or item[1].business_date), item[1].key))
                elif sort == "newest":
                    evaluated.sort(key=lambda item: (str(item[1].created_at or item[1].business_date), item[1].key), reverse=True)
                elif sort == "amount_desc":
                    evaluated.sort(
                        key=lambda item: (
                            Decimal(item[2]["request_total"] or "0"),
                            item[1].key,
                        ),
                        reverse=True,
                    )
                elif sort == "remaining_desc":
                    evaluated.sort(
                        key=lambda item: (
                            Decimal(item[2]["remaining_amount"] or "0"),
                            item[1].key,
                        ),
                        reverse=True,
                    )
                else:
                    evaluated.sort(key=lambda item: item[1].key)
                page_rows = [item[0] for item in evaluated[offset:offset + limit]]
                next_token = cursor(binding, str(offset + limit)) if len(evaluated) > offset + limit else None
                return {
                    "items": [self._view(db, row, detail=False) for row in page_rows],
                    "next_cursor": next_token,
                }
            if sort == "id":
                rows = db.execute(
                    f"""SELECT c.*,f.status AS feed_status FROM cases c LEFT JOIN feeds f USING(partition_key)
                       WHERE c.scope IN ({placeholders(scopes)}) AND c.kind=? AND c.case_key>? {predicate}
                       ORDER BY c.case_key LIMIT ?""",
                    (*scopes, kind, after or "", *args, limit + 1),
                ).fetchall()
                next_token = cursor(binding, rows[limit - 1]["case_key"]) if len(rows) > limit else None
            else:
                try:
                    offset = int(after or 0)
                except ValueError as exc:
                    raise HTTPException(422, detail="P02_CURSOR_INVALID") from exc
                if offset < 0:
                    raise HTTPException(422, detail="P02_CURSOR_INVALID")
                rows = db.execute(
                    f"""SELECT c.*,f.status AS feed_status FROM cases c LEFT JOIN feeds f USING(partition_key)
                       WHERE c.scope IN ({placeholders(scopes)}) AND c.kind=? {predicate}
                       ORDER BY {order_clauses[sort]} LIMIT ? OFFSET ?""",
                    (*scopes, kind, *args, limit + 1, offset),
                ).fetchall()
                next_token = cursor(binding, str(offset + limit)) if len(rows) > limit else None
            return {
                "items": [self._view(db, row, detail=False) for row in rows[:limit]],
                "next_cursor": next_token,
            }

    def approval_summary(self):
        if self.config.mode == "fixture" or not self.capability("approval"):
            return {
                "enabled": False, "total_pending": 0, "over_100m": 0, "over_200m": 0,
                "new_24h": 0, "overdue_48h": 0, "flagged_risk": None, "by_branch": [],
            }
        k_scopes = [s for s in self.scopes if s.startswith("k:")]
        if not k_scopes:
            return {
                "enabled": True, "total_pending": 0, "over_100m": 0, "over_200m": 0,
                "new_24h": 0, "overdue_48h": 0, "flagged_risk": None, "by_branch": [],
            }
        can_customer = "customer" in self.grant.fields and self.config.allows("CUSTOMER")
        now_tehran = utc_now().astimezone(TEHRAN)
        new_cutoff = now_tehran - timedelta(hours=24)
        overdue_cutoff = now_tehran - timedelta(hours=48)
        predicate, args = self._case_focus("candidate")
        with self.store.transaction() as db:
            branch_rows = db.execute(
                f"""SELECT scope, MAX(json_extract(source_json,'$.approval_snapshot.branch_name')) AS bname
                    FROM cases WHERE scope IN ({placeholders(k_scopes)}) AND kind='approval'
                    GROUP BY scope""",
                (*k_scopes,),
            ).fetchall()
            branch_names = {r["scope"]: r["bname"] for r in branch_rows if r["bname"]}
            rows = db.execute(
                f"""SELECT c.scope, c.source_json
                    FROM cases c LEFT JOIN feeds f USING(partition_key)
                    WHERE c.scope IN ({placeholders(k_scopes)}) AND c.kind='approval' {predicate}""",
                (*k_scopes, *args),
            ).fetchall()
        counts = {s: 0 for s in k_scopes}
        total_pending = len(rows)
        over_100m = 0
        over_200m = 0
        new_24h = 0
        overdue_48h = 0
        flagged_risk = 0 if can_customer else None
        for row in rows:
            counts[row["scope"]] = counts.get(row["scope"], 0) + 1
            data = json.loads(row["source_json"])
            snap = data.get("approval_snapshot") or {}
            if snap.get("branch_name") and row["scope"] not in branch_names:
                branch_names[row["scope"]] = snap["branch_name"]
            total_val = Decimal(str(snap.get("total") or "0"))
            if total_val >= Decimal("1000000000"):
                over_100m += 1
            if total_val >= Decimal("2000000000"):
                over_200m += 1
            created_dt = _parse_tehran_dt(data.get("created_at") or data.get("business_date"))
            if created_dt and created_dt >= new_cutoff:
                new_24h += 1
            stage_dt = _parse_tehran_dt(snap.get("last_confirmation_at")) or created_dt
            if stage_dt and stage_dt <= overdue_cutoff:
                overdue_48h += 1
            if can_customer:
                cf = data.get("customer_finance") or {}
                ret = cf.get("total_returned_count")
                if ret is None:
                    ret = cf.get("branch_returned_count") or 0
                bal = cf.get("ledger_balance_rial")
                if (ret or 0) > 0 or (bal is not None and Decimal(str(bal)) >= Decimal("600000000")):
                    flagged_risk += 1
        by_branch = [
            {"scope": s, "branch_name": branch_names.get(s), "count": counts[s]}
            for s in sorted(k_scopes, key=lambda sc: (-counts[sc], int(sc[2:])))
        ]
        return {
            "enabled": True,
            "total_pending": total_pending,
            "over_100m": over_100m,
            "over_200m": over_200m,
            "new_24h": new_24h,
            "overdue_48h": overdue_48h,
            "flagged_risk": flagged_risk,
            "by_branch": by_branch,
        }

    def order_summary(self, requested_scope=None):
        if self.config.mode == "fixture" or not self.capability("order"):
            return {
                "enabled": False, "total_orders": 0, "partial_orders": 0,
                "awaiting_invoice": 0, "pending_approval": 0, "cross_month": 0,
                "long_open": 0, "invoiced_complete": 0, "total_remaining_rial": "0",
                "by_branch": [],
            }
        k_scopes = [s for s in self.scopes if s.startswith("k:")]
        if requested_scope:
            self.grant.require("read", requested_scope)
            k_scopes = [requested_scope] if requested_scope in k_scopes else []
        if not k_scopes:
            return {
                "enabled": True, "total_orders": 0, "partial_orders": 0,
                "awaiting_invoice": 0, "pending_approval": 0, "cross_month": 0,
                "long_open": 0, "invoiced_complete": 0, "total_remaining_rial": "0",
                "by_branch": [],
            }
        can_quantities = "quantities" in self.grant.fields
        now_tehran = utc_now().astimezone(TEHRAN)
        with self.store.transaction() as db:
            rows = db.execute(
                f"""SELECT c.*,f.status AS feed_status FROM cases c LEFT JOIN feeds f USING(partition_key)
                    WHERE c.scope IN ({placeholders(k_scopes)}) AND c.kind='order'""",
                (*k_scopes,),
            ).fetchall()
        branch_names = {}
        stats = {
            s: {"total": 0, "partial": 0, "awaiting_invoice": 0, "cross_month": 0}
            for s in k_scopes
        }
        totals = {
            "total_orders": 0, "partial_orders": 0, "awaiting_invoice": 0,
            "pending_approval": 0, "cross_month": 0, "long_open": 0, "invoiced_complete": 0,
        }
        total_remaining = Decimal("0")
        for row in rows:
            case = Case.model_validate_json(row["source_json"])
            freshness = self._case_freshness(db, row, case)
            status, _ = _evaluate_order(case, freshness, can_quantities, now_tehran)
            scope = case.scope
            if case.order_snapshot and case.order_snapshot.branch_name:
                branch_names[scope] = case.order_snapshot.branch_name
            b = stats[scope]
            b["total"] += 1
            totals["total_orders"] += 1
            lc = status["lifecycle"]
            if lc == "partial":
                b["partial"] += 1
                totals["partial_orders"] += 1
            elif lc == "awaiting_invoice":
                b["awaiting_invoice"] += 1
                totals["awaiting_invoice"] += 1
            elif lc == "pending_approval":
                totals["pending_approval"] += 1
            elif lc == "invoiced":
                totals["invoiced_complete"] += 1
            if status["is_cross_month"]:
                b["cross_month"] += 1
                totals["cross_month"] += 1
            if status["is_long_open"]:
                totals["long_open"] += 1
            if lc in {"partial", "awaiting_invoice", "pending_approval", "uninvoiced"} and status["remaining_amount"]:
                total_remaining += Decimal(status["remaining_amount"])
        all_k = [s for s in self.scopes if s.startswith("k:")]
        by_branch = [
            {
                "scope": s,
                "branch_name": branch_names.get(s),
                "total": stats.get(s, {}).get("total", 0),
                "partial": stats.get(s, {}).get("partial", 0),
                "awaiting_invoice": stats.get(s, {}).get("awaiting_invoice", 0),
                "cross_month": stats.get(s, {}).get("cross_month", 0),
            }
            for s in sorted(
                all_k,
                key=lambda sc: (
                    -(stats.get(sc, {}).get("partial", 0) + stats.get(sc, {}).get("awaiting_invoice", 0)),
                    -stats.get(sc, {}).get("total", 0),
                    int(sc[2:]),
                ),
            )
        ]
        return {
            "enabled": True,
            **totals,
            "total_remaining_rial": str(total_remaining),
            "by_branch": by_branch,
        }

    def detail(self, key):
        with self.store.transaction() as db:
            return self._view(db, self._case(db, key))

    def case_links(self, key):
        with self.store.transaction() as db:
            anchor = self._case(db, key)
            if anchor["kind"] not in {"order", "supply"}:
                return []
            source, target = ("order_key", "supply_key") if anchor["kind"] == "order" else ("supply_key", "order_key")
            other_kind = "supply" if anchor["kind"] == "order" else "order"
            if not self.capability(other_kind):
                return []
            rows = db.execute(
                f"""SELECT c.case_key AS target, l.author,l.at,l.reason
                    FROM case_links l JOIN cases c ON c.case_key=l.{target}
                    WHERE l.{source}=? AND c.scope IN ({placeholders(self.scopes)})
                    ORDER BY l.at DESC LIMIT 100""", (key, *self.scopes),
            ).fetchall()
        names = self._resolve_names([row["author"] for row in rows])
        return [{**dict(row), "author_name": names.get(row["author"])} for row in rows]

    def link_cases(self, key, body):
        if not self.workflow_enabled():
            forbidden()
        reason = body.reason.strip()
        if not reason:
            raise HTTPException(422, detail="P02_LINK_REASON_REQUIRED")
        with self.store.transaction(write=True) as db:
            anchor = self._case(db, key, "work")
            target = self._case(db, body.target, "read")
            if {anchor["kind"], target["kind"]} != {"order", "supply"}:
                raise HTTPException(422, detail="P02_LINK_KINDS_REQUIRED")
            order, supply = (key, body.target) if anchor["kind"] == "order" else (body.target, key)
            added = db.execute("INSERT OR IGNORE INTO case_links VALUES(?,?,?,?,?)",
                               (order, supply, self.grant.user_id, timestamp(), reason)).rowcount
            if not added:
                conflict()
            self.store.audit(db, anchor["scope"], key, self.grant.user_id, "operator_link_recorded")
            self.store.audit(db, target["scope"], body.target, self.grant.user_id, "operator_link_recorded")
        return {"created": True}

    def assistance(self, key, intent):
        return Investigation(self.detail(key)).answer(intent)

    def _open_scan_enabled(self):
        import os
        from . import operational
        return (
            self.config.mode == "pilot"
            and self.capability("approval")
            and operational.enabled()
            and os.environ.get("P02_APPROVAL_OPEN_SCAN") == "1"
        )

    def _open_approval_predicate(self):
        return """AND c.kind='approval'
            AND f.status IN ('fresh','syncing')
            AND c.observed_at>=?
            AND c.partition_key=json_array(
                c.scope,'approval','open','open',NULL
            )
            AND json_extract(c.source_json,'$.coverage')='complete'
            AND json_extract(c.source_json,'$.raw_status')=0
            AND json_extract(
                c.source_json,
                '$.approval_snapshot.confirmed_in_view'
            )=0
            AND EXISTS (
                SELECT 1 FROM metadata m
                WHERE m.key='approval-scan-complete:'||c.scope
                  AND c.observed_at>=m.value
            )""", (at_offset(-STALE_SECONDS),)

    def _case_focus(self, focus):
        if focus == "investigate":
            stale = None if self.config.mode == "fixture" else at_offset(-STALE_SECONDS)
            return """AND (f.status IN ('failed','partial') OR json_extract(c.source_json,'$.coverage')='partial'
                OR json_extract(c.source_json,'$.state')='unknown' OR (? IS NOT NULL AND c.observed_at<?))""", (stale, stale)
        if focus == "candidate" and self._open_scan_enabled():
            return self._open_approval_predicate()

        if focus == "candidate":
            if (
                self.config.mode == "fixture"
                or not self.config.allows("APPROVAL_EVIDENCE")
            ):
                return "AND 1=0", ()

            return """AND c.kind='approval'
                AND c.observed_at>=?
                AND COALESCE(f.status,'fresh') IN ('fresh','syncing')
                AND json_extract(c.source_json,'$.coverage')='complete'
                AND json_extract(c.source_json,'$.raw_status')=0
                AND json_extract(
                    c.source_json,
                    '$.approval_snapshot.routing_candidate.flow_id'
                ) IS NOT NULL""", (at_offset(-STALE_SECONDS),)

        if focus == "confirmed":
            if self.config.mode == "fixture" or not self.config.allows("APPROVAL_EVIDENCE"):
                return "AND 1=0", ()
            if self._open_scan_enabled():
                return """AND c.kind='approval'
                    AND f.status IN ('fresh','syncing')
                    AND c.observed_at>=?
                    AND c.partition_key=json_array(
                        c.scope,'approval','open','open',NULL
                    )
                    AND json_extract(c.source_json,'$.coverage')='complete'
                    AND json_extract(c.source_json,'$.raw_status')=0
                    AND json_extract(c.source_json,'$.approval_snapshot.confirmed_in_view')=1
                    AND EXISTS (
                        SELECT 1 FROM metadata m
                        WHERE m.key='approval-scan-complete:'||c.scope
                          AND c.observed_at>=m.value
                    )""", (at_offset(-STALE_SECONDS),)
            return """AND c.kind='approval'
                AND c.observed_at>=?
                AND COALESCE(f.status,'fresh') IN ('fresh','syncing')
                AND json_extract(c.source_json,'$.coverage')='complete'
                AND json_extract(c.source_json,'$.raw_status')=0
                AND json_extract(c.source_json,'$.approval_snapshot.confirmed_in_view')=1""", (at_offset(-STALE_SECONDS),)
        if focus == "pending":
            if not self.config.allows("APPROVAL_ROUTING"):
                return "AND 1=0", ()
            return """AND c.kind='approval' AND COALESCE(f.status,'fresh')='fresh'
                AND json_extract(c.source_json,'$.coverage')='complete'
                AND EXISTS (SELECT 1 FROM approval_episodes e
                    WHERE e.case_key=c.case_key AND e.ended_at IS NULL AND e.role=?)""", (self.grant.role,)
        return "", ()

    def _task_focus(self, focus, now, soon):
        if focus == "mine":
            return "AND t.state IN ('open','snoozed','awaiting_evidence') AND t.assignee=?", (self.grant.user_id,)
        if focus in ("due", "overdue"):
            comparison = "BETWEEN ? AND ?" if focus == "due" else "< ?"
            dates = (now, soon) if focus == "due" else (now,)
            return f"AND t.state IN ('open','awaiting_evidence') AND t.assignee=? AND t.due_at {comparison}", (self.grant.user_id, *dates)
        if focus == "today":
            local_day = datetime.fromisoformat(now).astimezone(TEHRAN).date()
            start = datetime.combine(local_day, time.min, TEHRAN)
            return """AND t.state IN ('open','awaiting_evidence') AND t.assignee=?
                      AND t.due_at>=? AND t.due_at<?""", (self.grant.user_id, timestamp(start), timestamp(start + timedelta(days=1)))
        if focus == "active":
            return "AND t.state IN ('open','snoozed','awaiting_evidence')", ()
        if focus == "unassigned":
            return "AND t.state IN ('open','snoozed','awaiting_evidence') AND t.assignee IS NULL", ()
        if focus == "with_draft":
            return "AND EXISTS (SELECT 1 FROM drafts d WHERE d.task_id=t.id)", ()
        return "", ()

    def _task_case_context(self, source_json, can_customer):
        if not source_json:
            return {}
        data = json.loads(source_json)
        asnap = data.get("approval_snapshot") or {}
        osnap = data.get("order_snapshot") or {}
        ssnap = data.get("supply_snapshot") or {}
        cust = data.get("customer") or {}
        return {
            "case_number": data.get("number"),
            "branch_name": asnap.get("branch_name") or osnap.get("branch_name") or ssnap.get("customer_name"),
            "customer_name": cust.get("name") if can_customer else None,
            "case_total": asnap.get("total") or osnap.get("request_total"),
            "case_remaining": osnap.get("remaining_amount"),
        }

    def _latest_drafts(self, db, task_ids):
        ids = [tid for tid in task_ids if tid]
        if not ids:
            return {}
        rows = db.execute(
            f"""SELECT task_id, revision, reviewed_at, reported_sent_at
                FROM drafts WHERE task_id IN ({placeholders(ids)})
                ORDER BY revision DESC""",
            (*ids,),
        ).fetchall()
        out = {}
        for r in rows:
            if r["task_id"] not in out:
                out[r["task_id"]] = (
                    "sent" if r["reported_sent_at"]
                    else "reviewed" if r["reviewed_at"]
                    else "draft"
                )
        return out

    def task_list(self, state, scope, token, limit, focus=None, purpose=None, priority=None, search=None, sort="id"):
        scopes = self.scopes
        if scope:
            self.grant.require("read", scope)
            scopes = [scope]
        search = (search or "").strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
        binding = [self.config.mode, self.grant.user_id, "tasks", scopes, state, focus, purpose, priority, search, sort]
        after = cursor_value(binding, token) or ""
        now = timestamp()
        predicate, args = self._task_focus(focus, now, at_offset(86400))
        if purpose:
            predicate += " AND t.purpose=?"
            args = (*args, purpose)
        if priority:
            predicate += " AND t.priority=?"
            args = (*args, priority)
        can_customer = "customer" in self.grant.fields and self.config.allows("CUSTOMER")
        if search:
            fa_num = search.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
            ar_num = search.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
            fa_txt = search.replace("ي", "ی").replace("ك", "ک")
            ar_txt = search.replace("ی", "ي").replace("ک", "ك")
            clauses = [
                "instr(t.next_action,?)>0",
                "instr(t.next_action,?)>0",
                "t.case_key=?",
                "instr(json_extract(c.source_json,'$.number'),?)>0",
                "instr(json_extract(c.source_json,'$.number'),?)>0",
                "instr(json_extract(c.source_json,'$.number'),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.approval_snapshot.branch_name'),json_extract(c.source_json,'$.order_snapshot.branch_name'),json_extract(c.source_json,'$.supply_snapshot.customer_name'),''),?)>0",
                "instr(COALESCE(json_extract(c.source_json,'$.approval_snapshot.branch_name'),json_extract(c.source_json,'$.order_snapshot.branch_name'),json_extract(c.source_json,'$.supply_snapshot.customer_name'),''),?)>0",
            ]
            s_args = [fa_txt, ar_txt, search, search, fa_num, ar_num, fa_txt, ar_txt]
            if can_customer:
                clauses.extend([
                    "instr(COALESCE(json_extract(c.source_json,'$.customer.name'),''),?)>0",
                    "instr(COALESCE(json_extract(c.source_json,'$.customer.name'),''),?)>0",
                    "instr(COALESCE(json_extract(c.source_json,'$.customer.code'),''),?)>0",
                ])
                s_args.extend([fa_txt, ar_txt, search])
            predicate += " AND (" + " OR ".join(clauses) + ")"
            args = (*args, *s_args)

        kinds = self.enabled_kinds()
        with self.store.transaction() as db:
            if sort == "id":
                rows = db.execute(
                    f"""SELECT t.*,c.kind,c.source_json FROM tasks t JOIN cases c USING(case_key)
                    WHERE t.scope IN ({placeholders(scopes)}) AND t.id>? AND (? IS NULL OR t.state=?)
                    AND c.kind IN ({placeholders(kinds)}) {predicate} ORDER BY t.id LIMIT ?""",
                    (*scopes, after, state, state, *kinds, *args, limit + 1),
                ).fetchall()
                next_token = cursor(binding, rows[limit - 1]["id"]) if len(rows) > limit else None
            else:
                try:
                    offset = int(after or 0)
                except ValueError as exc:
                    raise HTTPException(422, detail="P02_CURSOR_INVALID") from exc
                if offset < 0:
                    raise HTTPException(422, detail="P02_CURSOR_INVALID")
                sort_sql = {
                    "due_asc": "t.due_at IS NULL, t.due_at ASC, t.updated_at DESC, t.id ASC",
                    "updated_desc": "t.updated_at DESC, t.id ASC",
                    "priority_due": (
                        "CASE WHEN t.state IN ('open','awaiting_evidence') AND t.due_at IS NOT NULL AND t.due_at<? THEN 0 ELSE 1 END,"
                        "CASE t.priority WHEN 'high' THEN 0 ELSE 1 END,"
                        "t.due_at IS NULL, t.due_at ASC, t.updated_at DESC, t.id ASC"
                    ),
                }[sort]
                sort_args = (now,) if sort == "priority_due" else ()
                rows = db.execute(
                    f"""SELECT t.*,c.kind,c.source_json FROM tasks t JOIN cases c USING(case_key)
                    WHERE t.scope IN ({placeholders(scopes)}) AND (? IS NULL OR t.state=?)
                    AND c.kind IN ({placeholders(kinds)}) {predicate}
                    ORDER BY {sort_sql} LIMIT ? OFFSET ?""",
                    (*scopes, state, state, *kinds, *args, *sort_args, limit + 1, offset),
                ).fetchall()
                next_token = cursor(binding, str(offset + limit)) if len(rows) > limit else None
            page_rows = rows[:limit]
            draft_map = self._latest_drafts(db, [r["id"] for r in page_rows])
        names = self._resolve_names([u for r in page_rows for u in (r["assignee"], r["created_by"])])
        return {
            "items": [
                self.task_view(
                    row, names=names,
                    case_ctx=self._task_case_context(row["source_json"], can_customer),
                    draft_info=draft_map.get(row["id"], "none"),
                    now=now,
                )
                for row in page_rows
            ],
            "next_cursor": next_token,
        }

    def task_summary(self, requested_scope=None):
        scopes = self.scopes
        if requested_scope:
            self.grant.require("read", requested_scope)
            scopes = [requested_scope]
        kinds = self.enabled_kinds()
        now = timestamp()
        soon = at_offset(86400)
        args = (*scopes, *kinds)
        base_where = f"""FROM tasks t JOIN cases c USING(case_key)
            WHERE t.scope IN ({placeholders(scopes)}) AND c.kind IN ({placeholders(kinds)})"""
        metrics = {}
        with self.store.transaction() as db:
            for key in ("active", "mine", "today", "due", "overdue", "unassigned", "with_draft"):
                pred, vals = self._task_focus(key, now, soon)
                metrics[key] = db.execute(f"SELECT COUNT(*) {base_where} {pred}", (*args, *vals)).fetchone()[0] if kinds else 0
            metrics["closed"] = db.execute(
                f"SELECT COUNT(*) {base_where} AND t.state IN ('closed_local','resolved_erp')", args,
            ).fetchone()[0] if kinds else 0
            b_rows = db.execute(
                f"""SELECT t.scope,
                           SUM(CASE WHEN t.state IN ('open','snoozed','awaiting_evidence') THEN 1 ELSE 0 END) AS active_cnt,
                           SUM(CASE WHEN t.state IN ('open','awaiting_evidence') AND t.due_at IS NOT NULL AND t.due_at<? THEN 1 ELSE 0 END) AS overdue_cnt,
                           MAX(COALESCE(
                               json_extract(c.source_json,'$.approval_snapshot.branch_name'),
                               json_extract(c.source_json,'$.order_snapshot.branch_name'),
                               json_extract(c.source_json,'$.supply_snapshot.customer_name')
                           )) AS bname
                    {base_where}
                    GROUP BY t.scope
                    ORDER BY active_cnt DESC, t.scope ASC""",
                (now, *args),
            ).fetchall() if kinds else []
        by_branch = [
            {
                "scope": r["scope"],
                "branch_name": r["bname"],
                "active": int(r["active_cnt"] or 0),
                "overdue": int(r["overdue_cnt"] or 0),
            }
            for r in b_rows
        ]
        return {**metrics, "by_branch": by_branch}

    def overview(self):
        now = timestamp()
        soon = at_offset(86400)
        kinds = self.enabled_kinds()
        args = (*self.scopes, *kinds)
        task_where = f"""FROM tasks t JOIN cases c USING(case_key)
            WHERE t.scope IN ({placeholders(self.scopes)}) AND c.kind IN ({placeholders(kinds)})"""
        case_where = f"""FROM cases c LEFT JOIN feeds f USING(partition_key)
            WHERE c.scope IN ({placeholders(self.scopes)}) AND c.kind IN ({placeholders(kinds)})"""
        with self.store.transaction() as db:
            metrics = {}
            for focus in ("active", "mine", "today", "due", "overdue", "unassigned", "with_draft"):
                predicate, values = self._task_focus(focus, now, soon)
                metrics[focus] = db.execute(f"SELECT COUNT(*) {task_where} {predicate}", (*args, *values)).fetchone()[0]
            queue = db.execute(
                f"""SELECT t.*,c.kind,c.source_json {task_where} AND t.state IN ('open','awaiting_evidence')
                ORDER BY CASE WHEN t.assignee=? THEN 0 ELSE 1 END,
                         CASE WHEN t.due_at<=? THEN 0 ELSE 1 END,
                         CASE t.priority WHEN 'high' THEN 0 ELSE 1 END,
                         t.due_at IS NULL,t.due_at,t.updated_at DESC,t.id LIMIT 6""",
                (*args, self.grant.user_id, now),
            ).fetchall()
            recent = db.execute(
                f"""SELECT t.id,t.next_action,t.state,t.updated_at {task_where}
                ORDER BY t.updated_at DESC,t.id LIMIT 5""", args,
            ).fetchall()
            investigate, values = self._case_focus("investigate")
            review_where = f"{case_where} {investigate}"
            metrics["investigate"] = db.execute(f"SELECT COUNT(*) {review_where}", (*args, *values)).fetchone()[0] if kinds else None
            review = db.execute(
                f"SELECT c.*,f.status AS feed_status {review_where} ORDER BY c.observed_at DESC,c.case_key LIMIT 6",
                (*args, *values),
            ).fetchall()
            review = [self._view(db, row, detail=False) for row in review]
            metrics["candidate"] = None
            metrics["confirmed"] = None

            if (
                self.config.mode != "fixture"
                and self.capability("approval")
            ):
                predicate, values = self._case_focus("candidate")
                metrics["candidate"] = db.execute(
                    f"SELECT COUNT(*) {case_where} {predicate}",
                    (*args, *values),
                ).fetchone()[0]
                c_predicate, c_values = self._case_focus("confirmed")
                metrics["confirmed"] = db.execute(
                    f"SELECT COUNT(*) {case_where} {c_predicate}",
                    (*args, *c_values),
                ).fetchone()[0]

            metrics["pending"] = None
            if self.config.allows("APPROVAL_ROUTING"):
                pending, values = self._case_focus("pending")
                metrics["pending"] = db.execute(
                    f"SELECT COUNT(*) {case_where} {pending}", (*args, *values),
                ).fetchone()[0]
            queue_drafts = self._latest_drafts(db, [r["id"] for r in queue])
        can_customer = "customer" in self.grant.fields and self.config.allows("CUSTOMER")
        queue_names = self._resolve_names([u for r in queue for u in (r["assignee"], r["created_by"])])
        if self.config.mode != "fixture" and self.capability("order"):
            ord_sum = self.order_summary()
            metrics["partial_orders"] = ord_sum["partial_orders"]
            metrics["awaiting_invoice"] = ord_sum["awaiting_invoice"]
            metrics["cross_month"] = ord_sum["cross_month"]
        return {
            "metrics": metrics,
            "queue": [
                self.task_view(
                    row, names=queue_names,
                    case_ctx=self._task_case_context(row["source_json"], can_customer),
                    draft_info=queue_drafts.get(row["id"], "none"),
                    now=now,
                )
                for row in queue
            ],
            "recent": [dict(row) for row in recent], "review": review, "feeds": self.health(),
        }

    def enabled_kinds(self):
        return [kind for kind in ("order", "approval", "supply") if self.capability(kind)]

    def task_view(self, row, names=None, case_ctx=None, draft_info=None, now=None):
        data = dict(row)
        data.pop("source_json", None)
        names = names if names is not None else self._resolve_names([data.get("assignee"), data.get("created_by")])
        now = now or timestamp()
        due_at = data.get("due_at")
        is_active_due = data.get("state") in ("open", "awaiting_evidence") and bool(due_at)
        is_overdue = bool(is_active_due and due_at < now)
        is_due_today = False
        if is_active_due:
            due_dt = _parse_tehran_dt(due_at)
            now_dt = _parse_tehran_dt(now)
            if due_dt and now_dt:
                is_due_today = due_dt.date() == now_dt.date()
        return {
            **data,
            "assignee_name": names.get(data.get("assignee")) if data.get("assignee") else None,
            "created_by_name": names.get(data.get("created_by")) if data.get("created_by") else None,
            **(case_ctx or {}),
            **({"draft_status": draft_info} if draft_info is not None else {}),
            "is_overdue": is_overdue,
            "is_due_today": is_due_today,
            "can_change": self.workflow_enabled() and self.may_change(row),
            "can_assign": self.grant.permits("assign", row["scope"]),
        }

    def _task(self, db, task_id):
        row = db.execute(
            f"SELECT * FROM tasks WHERE id=? AND scope IN ({placeholders(self.scopes)})",
            (task_id, *self.scopes),
        ).fetchone()
        if not row:
            missing()
        self._case(db, row["case_key"])
        return row

    def may_change(self, row):
        scope = row["scope"]
        return self.grant.permits("work", scope) and (
            row["assignee"] == self.grant.user_id
            or (row["assignee"] is None and row["owner_role"] == self.grant.role)
            or self.grant.permits("assign", scope)
        )

    def _require_work(self, row):
        self.grant.require("work", row["scope"])
        if not self.workflow_enabled() or not self.may_change(row):
            forbidden()

    def create_task(self, body):
        if not self.workflow_enabled():
            forbidden()
        due = instant(body.due_at)
        with self.store.transaction(write=True) as db:
            row = self._case(db, body.case, "work")
            return self._create_task(db, row, body, due)

    def _create_task(self, db, row, body, due):
        primary = {"order": "invoice", "approval": "approval", "supply": "supply"}[row["kind"]]
        if body.purpose not in {primary, "exception", "promotion"}:
            raise HTTPException(422, detail="P02_PURPOSE_NOT_SUPPORTED")
        if body.purpose == "promotion" and row["kind"] != "order":
            forbidden()
        fields = {"reason": body.reason, "description": body.description, "evidence_ref": body.evidence_ref}
        fingerprint = hashlib.sha256(body.model_dump_json(exclude={k for k, value in fields.items() if value is None}).encode()).hexdigest()
        if body.command_id:
            replay = db.execute(
                "SELECT fingerprint,task_id FROM task_creations WHERE actor=? AND command_id=?",
                (self.grant.user_id, body.command_id),
            ).fetchone()
            if replay:
                if replay["fingerprint"] != fingerprint:
                    conflict()
                return {"task": self.task_view(self._task(db, replay["task_id"])), "reused": True}
        existing = db.execute(
            """SELECT * FROM tasks WHERE case_key=? AND purpose=?
               AND state IN ('open','snoozed','awaiting_evidence')""", (body.case, body.purpose),
        ).fetchone()
        if existing:
            self._remember_task_creation(db, body.command_id, fingerprint, existing["id"])
            return {"task": self.task_view(existing), "reused": True}
        if body.evidence_ref and body.evidence_ref not in {
            item.ref for item in Case.model_validate_json(row["source_json"]).evidence
        }:
            raise HTTPException(422, detail="P02_TASK_EVIDENCE_UNAVAILABLE")
        key = uuid4().hex
        now = timestamp()
        db.execute(
            """INSERT INTO tasks(id,case_key,scope,purpose,next_action,priority,due_at,
                                 owner_role,created_by,state,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,'open',?,?)""",
            (key, body.case, row["scope"], body.purpose, body.next_action, body.priority,
             due, self.grant.role, self.grant.user_id, now, now),
        )
        self.store.audit(db, row["scope"], key, self.grant.user_id, "task_created")
        for category, content in fields.items():
            if content and content.strip():
                db.execute("INSERT INTO notes(task_id,author,at,category,body) VALUES(?,?,?,?,?)",
                           (key, self.grant.user_id, now, category, content.strip()))
        self._remember_task_creation(db, body.command_id, fingerprint, key)
        return {"task": self.task_view(self._task(db, key)), "reused": False}

    def _remember_task_creation(self, db, command_id, fingerprint, key):
        if command_id:
            db.execute("INSERT INTO task_creations VALUES(?,?,?,?)", (self.grant.user_id, command_id, fingerprint, key))

    def task_detail(self, key):
        with self.store.transaction() as db:
            row = self._task(db, key)
            notes = db.execute(
                "SELECT id,author,at,category,body FROM notes WHERE task_id=? ORDER BY id DESC LIMIT 100", (key,),
            ).fetchall()
            audit = db.execute(
                "SELECT event,actor,at FROM audit WHERE scope=? AND target=? ORDER BY id DESC LIMIT 100",
                (row["scope"], key),
            ).fetchall()
            case_row = self._case(db, row["case_key"])
            case = self._view(db, case_row)
            draft_map = self._latest_drafts(db, [key])
        names = self._resolve_names([
            row["assignee"], row["created_by"],
            *(x["author"] for x in notes),
            *(x["actor"] for x in audit),
        ])
        cobj = case["case"]
        ctx = self._task_case_context(case_row["source_json"], cobj.customer is not None)
        case_summary = {
            "key": cobj.key,
            "kind": cobj.kind,
            "number": cobj.number,
            "business_date": cobj.business_date.isoformat(),
            "branch_name": ctx.get("branch_name"),
            "customer_name": cobj.customer.name if cobj.customer else None,
            "total": ctx.get("case_total"),
            "remaining_amount": ctx.get("case_remaining"),
        }
        return {
            "task": self.task_view(row, names=names, case_ctx=ctx, draft_info=draft_map.get(key, "none")),
            "notes": [{**dict(x), "author_name": names.get(x["author"])} for x in notes],
            "audit": [{**dict(x), "actor_name": names.get(x["actor"])} for x in audit],
            "case_summary": case_summary,
            "can_draft": self.workflow_enabled() and self.may_change(row) and self.grant.permits("draft", row["scope"]),
            "observed_document_state": cobj.state, "source_freshness": case["freshness"],
        }

    def _eligible(self, scope, ids=None):
        grants = [
            grant for grant in self.registry.values()
            if grant.permits("work", scope) and (ids is None or grant.user_id in ids)
        ]
        active = self.active_ids([g.user_id for g in grants])
        return {g.user_id: g for g in grants if g.user_id in active}

    def assignees(self, key):
        with self.store.transaction() as db:
            row = self._task(db, key)
            self._require_work(row)
            self.grant.require("assign", row["scope"])
        eligible = list(self._eligible(row["scope"]).values())
        names = self._resolve_names([g.user_id for g in eligible])
        return [{"id": g.user_id, "role": g.role, "name": names.get(g.user_id)} for g in eligible]

    def change_task(self, key, body):
        with self.store.transaction(write=True) as db:
            row = self._task(db, key)
            self._require_work(row)
            if row["version"] != body.version:
                conflict()
            fields = {}
            now = timestamp()
            if body.action == "reopen":
                if row["state"] != "closed_local" or db.execute(
                    """SELECT 1 FROM tasks WHERE case_key=? AND purpose=?
                       AND state IN ('open','snoozed','awaiting_evidence')""",
                    (row["case_key"], row["purpose"]),
                ).fetchone():
                    conflict()
                if not body.note or not body.note.strip():
                    raise HTTPException(422, detail="P02_REOPEN_REASON_REQUIRED")
                fields["state"] = "open"
            elif row["state"] not in OPEN:
                conflict()
            elif body.action == "claim":
                if row["assignee"] not in (None, self.grant.user_id) or row["owner_role"] != self.grant.role:
                    conflict()
                fields["assignee"] = self.grant.user_id
            elif body.action == "assign":
                self.grant.require("assign", row["scope"])
                selected = self._eligible(row["scope"], {body.assignee}).get(body.assignee)
                if selected is None:
                    forbidden()
                fields.update(assignee=selected.user_id, owner_role=selected.role)
            elif body.action == "edit":
                if "due_at" in body.model_fields_set:
                    fields["due_at"] = instant(body.due_at)
                fields.update({k: getattr(body, k) for k in ("next_action", "priority") if getattr(body, k) is not None})
                if not fields:
                    raise HTTPException(422, detail="P02_CHANGE_REQUIRED")
            else:
                state = row["state"]
                if body.action == "snooze" and state in ("open", "awaiting_evidence") and body.until:
                    until = instant(body.until)
                    if not now < until <= at_offset(30 * 86400):
                        raise HTTPException(422, detail="P02_SNOOZE_WINDOW")
                    fields.update(state="snoozed", previous_state=state, snoozed_until=until)
                elif body.action == "resume" and state == "snoozed":
                    fields.update(state=row["previous_state"] or "open", previous_state=None, snoozed_until=None)
                elif body.action == "report_action" and state == "open" and body.note:
                    fields["state"] = "awaiting_evidence"
                elif body.action == "close_local":
                    fields.update(state="closed_local", previous_state=None, snoozed_until=None)
                else:
                    conflict()
            self._write_task(db, row, fields, body.version, body.action, body.note,
                             "reported_outcome" if body.action == "report_action" else "coordination")
            return self.task_view(self._task(db, key))

    def _write_task(self, db, row, fields, version, action, note=None, category="coordination"):
        # Column names only come from the command dispatch above.
        changes = ",".join(f"{key}=?" for key in fields)
        if changes:
            changes += ","
        changed = db.execute(
            f"UPDATE tasks SET {changes} updated_at=?,version=version+1 WHERE id=? AND version=?",
            (*fields.values(), timestamp(), row["id"], version),
        ).rowcount
        if changed != 1:
            conflict()
        if note:
            db.execute(
                "INSERT INTO notes(task_id,author,at,category,body) VALUES(?,?,?,?,?)",
                (row["id"], self.grant.user_id, timestamp(), category, note),
            )
        self.store.audit(db, row["scope"], row["id"], self.grant.user_id, action)

    def note(self, key, body):
        with self.store.transaction(write=True) as db:
            row = self._task(db, key)
            self._require_work(row)
            self._write_task(db, row, {}, body.version, "note_added", body.text, body.category)
            return self.task_view(self._task(db, key))

    def _draft_task(self, db, key):
        row = self._task(db, key)
        self._require_work(row)
        self.grant.require("draft", row["scope"])
        return row

    @staticmethod
    def _draft(db, key):
        return db.execute("SELECT * FROM drafts WHERE task_id=? ORDER BY revision DESC LIMIT 1", (key,)).fetchone()

    def _draft_view(self, row):
        if not row:
            return None
        data = dict(row)
        names = self._resolve_names([data.get("created_by"), data.get("reviewed_by")])
        data["created_by_name"] = names.get(data.get("created_by")) if data.get("created_by") else None
        data["reviewed_by_name"] = names.get(data.get("reviewed_by")) if data.get("reviewed_by") else None
        return data

    def draft(self, key, create=False, template_kind="auto", regenerate=False):
        with self.store.transaction(write=create) as db:
            task = self._draft_task(db, key)
            row = self._draft(db, key)
            if create and (row is None or regenerate):
                detail_view = self._view(db, self._case(db, task["case_key"]), detail=True)
                case = detail_view["case"]
                notes = [
                    dict(n)
                    for n in db.execute(
                        "SELECT id,author,at,category,body FROM notes WHERE task_id=? ORDER BY id DESC LIMIT 20",
                        (key,),
                    ).fetchall()
                ]
                body_text = template(
                    case,
                    task["purpose"],
                    template_kind=template_kind,
                    order_comparison=detail_view.get("order_comparison"),
                    order_status=detail_view.get("order_status"),
                    supply_comparison=detail_view.get("supply_comparison"),
                    notes=notes,
                    include_customer=case.customer is not None,
                    include_quantities="quantities" in self.grant.fields,
                )
                next_rev = (row["revision"] + 1) if row else 1
                db.execute(
                    "INSERT INTO drafts(task_id,revision,body,created_by,created_at) VALUES(?,?,?,?,?)",
                    (key, next_rev, body_text, self.grant.user_id, timestamp()),
                )
                audit_ev = "draft_regenerated" if row else "draft_created"
                self.store.audit(db, task["scope"], key, self.grant.user_id, audit_ev)
                row = self._draft(db, key)
            return self._draft_view(row)

    def change_draft(self, key, body):
        with self.store.transaction(write=True) as db:
            task = self._draft_task(db, key)
            row = self._draft(db, key)
            if not row or row["revision"] != body.version:
                conflict()
            now = timestamp()
            if body.action == "edit" and body.text:
                db.execute(
                    "INSERT INTO drafts(task_id,revision,body,created_by,created_at) VALUES(?,?,?,?,?)",
                    (key, body.version + 1, body.text, self.grant.user_id, now),
                )
            elif body.action == "review":
                db.execute(
                    """UPDATE drafts SET reviewed_by=?,reviewed_at=? WHERE task_id=? AND revision=?
                       AND reviewed_at IS NULL""", (self.grant.user_id, now, key, body.version),
                )
            elif body.action == "reported_sent" and row["reviewed_at"]:
                db.execute(
                    "UPDATE drafts SET reported_sent_at=COALESCE(reported_sent_at,?) WHERE task_id=? AND revision=?",
                    (now, key, body.version),
                )
            else:
                conflict()
            self.store.audit(db, task["scope"], key, self.grant.user_id, "draft_" + body.action)
            return self._draft_view(self._draft(db, key))

    def copy_draft(self, key, revision):
        with self.store.transaction() as db:
            self._draft_task(db, key)
            row = self._draft(db, key)
            if not row or row["revision"] != revision or not row["reviewed_at"]:
                conflict()
            return {"text": row["body"], "revision": row["revision"]}


    def _daily_approval_enabled(self):
        import os
        from . import operational

        if (
            not self._open_scan_enabled()
            or not self.config.allows("BACKGROUND")
            or os.environ.get("P02_APPROVAL_DAILY_ENABLED") != "1"
            or self.grant.role not in {"hybrid", "reviewer"}
        ):
            return False

        try:
            _, _, recipients = operational.plan()
        except HTTPException:
            return False

        return (
            self.grant.user_id in recipients
            and self.grant.user_id in self.active_ids([self.grant.user_id])
        )

    def daily_approval_reminders(self):
        if not self._daily_approval_enabled():
            return 0

        scopes = [
            scope for scope in self.scopes
            if self.grant.permits("read", scope)
        ]

        if not scopes:
            return 0

        today = utc_now().astimezone(TEHRAN).date().isoformat()
        predicate, args = self._open_approval_predicate()

        with self.store.transaction(write=True) as db:
            rows = db.execute(
                f"""SELECT c.case_key,c.scope
                FROM cases c JOIN feeds f USING(partition_key)
                WHERE c.scope IN ({placeholders(scopes)})
                AND f.status='fresh'
                {predicate}
                AND NOT EXISTS (
                    SELECT 1 FROM notices n
                    WHERE n.recipient=?
                    AND n.occurrence=c.case_key||':candidate_daily:'||?
                )
                ORDER BY c.case_key LIMIT 100""",
                (*scopes, *args, self.grant.user_id, today),
            ).fetchall()

            for row in rows:
                self.store.notice(
                    db, self.grant.user_id,
                    row["scope"], row["case_key"],
                    row["case_key"] + ":candidate_daily:" + today,
                    "candidate_daily",
                )

        return len(rows)

    def _notice_where(self):
        legacy, legacy_args = self._legacy_notice_where()

        if not self._daily_approval_enabled():
            return legacy, legacy_args

        predicate, args = self._open_approval_predicate()
        today = utc_now().astimezone(TEHRAN).date().isoformat()

        extra = f"""
            n.kind='candidate_daily'
            AND n.recipient=?
            AND n.scope=c.scope
            AND c.scope IN ({placeholders(self.scopes)})
            AND n.occurrence=c.case_key||':candidate_daily:'||?
            AND EXISTS (
                SELECT 1 FROM feeds f
                WHERE f.partition_key=c.partition_key
                {predicate}
            )
        """

        return (
            f"(({legacy}) OR ({extra}))",
            (*legacy_args, self.grant.user_id,
             *self.scopes, today, *args),
        )

    def _legacy_notice_where(self):
        reminder_scopes = [scope for scope in self.scopes if self.grant.permits("work", scope)]
        if not self.workflow_enabled() or not self.config.allows("REMINDERS"):
            reminder_scopes = []
        return (
            f"""n.recipient=? AND n.scope IN ({placeholders(self.scopes)}) AND c.kind IN ({placeholders(self.enabled_kinds())})
                AND ((n.kind='reminder' AND n.scope IN ({placeholders(reminder_scopes)})
                     AND t.assignee=n.recipient AND t.state IN ('open','awaiting_evidence'))
                  OR (? AND n.kind='approval' AND EXISTS (
                    SELECT 1 FROM approval_episodes e WHERE e.case_key=n.case_key AND e.ended_at IS NULL
                      AND e.role=? AND n.occurrence=e.case_key||':approval:'||e.sequence)))""",
            (self.grant.user_id, *self.scopes, *self.enabled_kinds(), *reminder_scopes,
             self.config.allows("APPROVAL_NOTICES") and self.config.allows("APPROVAL_ROUTING"), self.grant.role),
        )

    def notices(self, limit):
        condition, args = self._notice_where()
        can_customer = "customer" in self.grant.fields and self.config.allows("CUSTOMER")
        with self.store.transaction() as db:
            join = "FROM notices n JOIN cases c USING(case_key) LEFT JOIN tasks t ON t.id=n.task_id"
            total = db.execute(f"SELECT count(*) {join} WHERE {condition} AND n.seen_at IS NULL", args).fetchone()[0]
            rows = db.execute(
                f"""SELECT n.id,n.case_key,n.task_id,n.kind,n.created_at,n.seen_at,c.source_json
                {join} WHERE {condition} ORDER BY n.id DESC LIMIT ?""", (*args, limit),
            ).fetchall()
        items = []
        for row in rows:
            item = {k: row[k] for k in ("id", "case_key", "task_id", "kind", "created_at", "seen_at")}
            data = json.loads(row["source_json"])
            snap = data.get("approval_snapshot") or {}
            cand = snap.get("routing_candidate") or {}
            cust = data.get("customer") or {}
            item.update({
                "case_number": data.get("number"),
                "branch_name": snap.get("branch_name"),
                "total": snap.get("total"),
                "stage_name": cand.get("name"),
                "customer_name": cust.get("name") if can_customer else None,
            })
            items.append(item)
        return {"items": items, "unread": total}

    def acknowledge(self, notice):
        condition, args = self._notice_where()
        with self.store.transaction(write=True) as db:
            allowed = db.execute(
                f"""SELECT n.id FROM notices n JOIN cases c USING(case_key) LEFT JOIN tasks t ON t.id=n.task_id
                WHERE {condition} AND n.id=?""", (*args, notice),
            ).fetchone()
            if not allowed:
                missing()
            db.execute("UPDATE notices SET seen_at=COALESCE(seen_at,?) WHERE id=?", (timestamp(), notice))
        return {"ok": True}

    def acknowledge_all(self):
        condition, args = self._notice_where()
        with self.store.transaction(write=True) as db:
            ids = [
                row[0]
                for row in db.execute(
                    f"""SELECT n.id FROM notices n JOIN cases c USING(case_key) LEFT JOIN tasks t ON t.id=n.task_id
                        WHERE {condition} AND n.seen_at IS NULL""",
                    args,
                ).fetchall()
            ]
            if ids:
                now = timestamp()
                db.execute(
                    f"UPDATE notices SET seen_at=COALESCE(seen_at,?) WHERE id IN ({placeholders(ids)})",
                    (now, *ids),
                )
        return {"acknowledged": len(ids)}

    def reminders(self):
        if not self.workflow_enabled() or not self.config.allows("REMINDERS"):
            forbidden()
        with self.store.transaction(write=True) as db:
            return self.reminders_for(db)

    def reminders_for(self, db):
        created = 0
        today = utc_now().astimezone(TEHRAN).date()
        for scope in self.scopes:
            if not self.grant.permits("work", scope):
                continue
            policy = self._effective_policy(db, scope, "reminders", today)
            if not policy and self.config.mode != "fixture":
                continue
            hours = policy.reminder_hours if policy else 0
            rows = db.execute(
                f"""SELECT t.* FROM tasks t JOIN cases c USING(case_key)
                   WHERE t.scope=? AND t.assignee=?
                   AND ((t.state='snoozed' AND t.snoozed_until<=?)
                        OR (t.state IN ('open','awaiting_evidence') AND t.due_at<=?))
                   AND c.kind IN ({placeholders(self.enabled_kinds())})
                   AND (t.state='snoozed' OR NOT EXISTS (
                     SELECT 1 FROM notices n WHERE n.recipient=t.assignee
                     AND n.occurrence=t.id||':reminder:'||t.due_at))
                   ORDER BY t.due_at,t.id LIMIT 50""",
                (scope, self.grant.user_id, timestamp(), at_offset(hours * 3600), *self.enabled_kinds()),
            ).fetchall()
            for row in rows:
                if row["state"] == "snoozed":
                    self._write_task(
                        db, row, {"state": row["previous_state"] or "open", "snoozed_until": None, "previous_state": None},
                        row["version"], "snooze_elapsed",
                    )
                due = row["due_at"]
                if due is None or due > at_offset(hours * 3600):
                    if not row["snoozed_until"]:
                        continue
                    occurrence = f"{row['id']}:resume:{row['snoozed_until']}"
                else:
                    occurrence = f"{row['id']}:reminder:{due}"
                before = db.total_changes
                self.store.notice(db, self.grant.user_id, scope, row["case_key"], occurrence, "reminder", row["id"])
                created += db.total_changes - before
        return {"created": created}

    def _effective_policy(self, db, scope, key, when):
        from .contracts import PolicyInput
        rows = db.execute(
            "SELECT body FROM policies WHERE scope=? AND policy_key=? ORDER BY version DESC LIMIT 100",
            (scope, key),
        ).fetchall()
        for row in rows:
            policy = PolicyInput.model_validate_json(row["body"])
            if policy.effective_from <= when <= policy.effective_to:
                return policy
        return None

    def policies(self, scope, body=None):
        self.grant.require("policy", scope)
        if body and not self.workflow_enabled():
            forbidden()
        with self.store.transaction(write=body is not None) as db:
            if body:
                latest = db.execute(
                    "SELECT COALESCE(MAX(version),0) FROM policies WHERE scope=? AND policy_key=?",
                    (scope, body.key),
                ).fetchone()[0]
                if body.version != latest:
                    conflict()
                body = body.model_copy(update={"version": latest + 1})
                db.execute(
                    "INSERT INTO policies VALUES(?,?,?,?,?,?)",
                    (scope, body.key, body.version, body.model_dump_json(), self.grant.user_id, timestamp()),
                )
                self.store.audit(db, scope, body.key, self.grant.user_id, "policy_published")
            rows = db.execute(
                "SELECT body FROM policies WHERE scope=? ORDER BY created_at DESC LIMIT 100", (scope,),
            ).fetchall()
            from .contracts import PolicyInput
            return [PolicyInput.model_validate_json(row["body"]) for row in rows]

    def health(self):
        extra = (
            "AND (kind<>'approval' OR partition_key="
            "json_array(scope,'approval','open','open',NULL))"
            if self._open_scan_enabled() else ""
        )
        with self.store.transaction() as db:
            rows = db.execute(
                f"""SELECT scope,kind,attempt_at,success_at,status,
                    COALESCE(lease_until>?,0) AS refresh_in_progress FROM feeds
                WHERE scope IN ({placeholders(self.scopes)}) AND kind IN ({placeholders(self.enabled_kinds())})
                {extra} ORDER BY attempt_at DESC LIMIT 100""", (timestamp(), *self.scopes, *self.enabled_kinds()),
            ).fetchall()
        return [dict(x) for x in rows]

    def evaluate(self, key, scenario):
        if self.config.mode != "fixture":
            missing()
        with self.store.transaction(write=True) as db:
            row = self._case(db, key, "evaluate")
            view = self._view(db, row)
            case = view["case"]
            if scenario in {"fail", "partial", "recover"}:
                fixtures.set_fixture_freshness(db, case, scenario)
                return {"scenario": scenario}
            if scenario in {"partial_order", "adjusted", "unknown", "partial_source"}:
                if key != "order:1001" or not self.config.allows("EXACT_LINES") or "quantities" not in self.grant.fields:
                    forbidden()
                result = reconcile_quantity(fixtures.sample_quantity(scenario))
                if (
                    result["closure"] == "complete" and view["freshness"] == "fresh" and self.workflow_enabled()
                    and self.grant.permits("work", case.scope)
                    and db.execute(
                        "INSERT OR IGNORE INTO source_events VALUES(?,?,?,?,?)",
                        (f"fixture:order_complete:{key}", key, "order_complete", None, timestamp()),
                    ).rowcount
                ):
                    result["reconciled_tasks"] = db.execute(
                        """UPDATE tasks SET state='resolved_erp',updated_at=?,version=version+1
                           WHERE case_key=? AND purpose='invoice' AND state='awaiting_evidence'""",
                        (timestamp(), key),
                    ).rowcount
                    self.store.audit(db, case.scope, case.key, self.grant.user_id, "fixture_order_complete")
                return result
            if scenario == "promotion":
                if case.kind != "order" or not self.config.allows("PROMOTION"):
                    forbidden()
                policy = self._effective_policy(db, case.scope, "promotion", case.business_date)
                decision = {
                    "invoice_deadline": policy.invoice_deadline if policy else None,
                    "deadline_passed": bool(policy.invoice_deadline < utc_now().astimezone(TEHRAN).date()) if policy else None,
                    "action": "manual_review" if policy else "verify_terms",
                }
                if (
                    policy and (not policy.registration_deadline or case.business_date <= policy.registration_deadline)
                    and any(e.kind == "invoice" and e.date and e.date > policy.invoice_deadline for e in case.evidence)
                    and self.workflow_enabled() and self.grant.permits("work", case.scope) and view["freshness"] == "fresh"
                ):
                    event_key = f"fixture:promotion:{key}:{policy.version}"
                    if db.execute(
                        "INSERT OR IGNORE INTO source_events VALUES(?,?,?,?,?)",
                        (event_key, key, "promotion_review", None, timestamp()),
                    ).rowcount:
                        task = self._create_task(
                            db, row, TaskCreate(case=key, purpose="promotion", priority="high",
                                               next_action="مهلت طرح و فاکتور ثبت‌شده را بررسی کنید."),
                            None,
                        )
                        decision["task_id"] = task["task"]["id"]
                return decision
            if scenario in {"logistics", "logistics_verified", "cross_scope"}:
                if case.kind != "supply" or not self.config.allows("PHYSICAL_LOGISTICS"):
                    forbidden()
                outcome = SupplyOutcome(
                    dispatch_ref="fixture-dispatch", receipt_ref="fixture-receipt", replacement_ref="fixture-replacement",
                ) if scenario == "logistics_verified" and view["freshness"] == "fresh" else SupplyOutcome()
                if scenario == "cross_scope" and self.config.allows("CROSS_ERP") and self.grant.permits("read", "k:101"):
                    outcome.cross_erp_case = "order:1001"
                return {"recorded_outbound": True, "physical_dispatch": outcome.dispatch_ref, "receipt": outcome.receipt_ref,
                        "replacement": outcome.replacement_ref, "cross_erp": outcome.cross_erp_case,
                        "action": "verify_branch_receipt" if not outcome.receipt_ref else "review_erp_reference"}
            if case.kind != "approval" or not self.config.allows("APPROVAL_ROUTING") or view["freshness"] != "fresh":
                forbidden()
            role = {"pending": "hybrid", "handoff": "finance", "reopened": "hybrid"}.get(scenario)
            # One synthetic event per scenario. Repeating the same button is a replay.
            event = ApprovalEvent(key=f"fixture:{key}:{scenario}", action=scenario, role=role)
            receiver = next(
                (g.user_id for g in sorted(self._eligible(case.scope).values(), key=lambda x: x.user_id)
                 if g.role == role), None,
            )
            try:
                changed = apply_verified_approval(
                    db, case, event, receiver, self.config.allows("APPROVAL_NOTICES"),
                    self.grant.user_id,
                )
            except ValueError:
                conflict()
            return {"changed": changed}

