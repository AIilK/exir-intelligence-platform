"""Source observations and locally authorized commands have separate contracts."""

from datetime import date as Date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Scope = str
Kind = Literal["order", "approval", "supply"]
CaseState = Literal["linked_invoices_observed", "no_link_observed", "unknown", "recorded"]
SCOPE = r"^[kr]:[1-9]\d{0,14}$"
CASE_KEY = r"^(order|approval|supply):[1-9]\d{0,18}$"


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(Model):
    kind: str = Field(max_length=40)
    ref: str = Field(max_length=70)
    number: str | None = Field(default=None, max_length=70)
    date: Date | None = None
    timestamp: datetime | None = None
    actor_ref: int | None = None
    actor_name: str | None = Field(default=None, max_length=250)
    total: Decimal | None = None
    raw_status: int | None = None
    flow_priority: int | None = None
    flow_active: bool | None = None


class SourceLine(Model):
    document_id: int = Field(gt=0)
    row: int = Field(ge=0)
    product: int = Field(gt=0)
    product_code: str | None = Field(default=None, max_length=70)
    product_name: str | None = Field(default=None, max_length=250)
    quantity: Decimal | None = None
    unit: str | None = Field(default=None, max_length=30)
    unit_price: Decimal | None = None
    discount: Decimal | None = None
    vat: Decimal | None = None
    line_total: Decimal | None = None
    is_bonus: bool | None = None


class Customer(Model):
    ref: int = Field(gt=0)
    code: str = Field(max_length=70)
    name: str = Field(max_length=250)
    dl_ref: int | None = Field(default=None, gt=0)


class ApprovalFlow(Model):
    id: int = Field(gt=0)
    code: int
    name: str = Field(max_length=250)
    priority: int
    limit_price: Decimal
    active: bool
    all_line: bool


class ApprovalCandidate(Model):
    flow_id: int = Field(gt=0)
    name: str = Field(max_length=250)
    priority: int
    configured_users: int = Field(gt=0)
    user_refs: list[int] = Field(default_factory=list, max_length=100)
    user_names: dict[int, str] = Field(default_factory=dict, max_length=100)

    @model_validator(mode="after")
    def verify_users(self):
        if not set(self.user_names) <= set(self.user_refs):
            raise ValueError("unmapped approval user name")

        if any(not name.strip() or len(name) > 250
               for name in self.user_names.values()):
            raise ValueError("invalid approval user name")
        if self.user_refs and (
            len(set(self.user_refs)) != self.configured_users
            or len(self.user_refs) != self.configured_users
            or any(ref <= 0 for ref in self.user_refs)
        ):
            raise ValueError("invalid configured user references")
        return self


class ApprovalSnapshot(Model):
    branch_name: str | None = Field(default=None, max_length=250)
    line_name: str | None = Field(default=None, max_length=250)
    payment_type: str | None = Field(default=None, max_length=250)
    visitor_code: str | None = Field(default=None, max_length=70)
    visitor_name: str | None = Field(default=None, max_length=250)
    description: str | None = Field(default=None, max_length=1000)
    gross: Decimal
    discount: Decimal
    vat: Decimal
    total: Decimal
    confirmed_in_view: bool
    last_confirmation_at: datetime | None = None
    flows: list[ApprovalFlow] = Field(default_factory=list, max_length=100)
    routing_candidate: ApprovalCandidate | None = None

    @model_validator(mode="after")
    def candidate_matches_flow(self):
        candidate = self.routing_candidate

        if candidate is not None:
            if self.confirmed_in_view or not any(
                flow.active
                and flow.id == candidate.flow_id
                and flow.name == candidate.name
                and flow.priority == candidate.priority
                for flow in self.flows
            ):
                raise ValueError("invalid approval candidate")

        return self


class RequestFinance(Model):
    document_total: Decimal
    paid: Decimal
    remain: Decimal

    @model_validator(mode="after")
    def verify_arithmetic(self):
        if self.document_total - self.paid != self.remain:
            raise ValueError("inconsistent request finance")
        return self


class CustomerFinanceEvidence(Model):
    credit: Decimal | None = Field(default=None, ge=0)
    branch_returned_count: int | None = Field(default=None, ge=0)
    branch_returned_amount: Decimal | None = Field(default=None, ge=0)
    ledger_balance_rial: Decimal | None = None
    in_collection_count: int | None = Field(default=None, ge=0)
    in_collection_amount: Decimal | None = Field(default=None, ge=0)
    total_returned_count: int | None = Field(default=None, ge=0)
    total_returned_amount: Decimal | None = Field(default=None, ge=0)
    open_approved_count: int | None = Field(default=None, ge=0)
    open_approved_amount: Decimal | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def verify_returned(self):
        pairs = (
            (self.branch_returned_count, self.branch_returned_amount),
            (self.in_collection_count, self.in_collection_amount),
            (self.total_returned_count, self.total_returned_amount),
            (self.open_approved_count, self.open_approved_amount),
        )
        for count, amount in pairs:
            if (count is None) != (amount is None):
                raise ValueError("incomplete count/amount evidence")
            if count is not None and (count == 0) != (amount == 0):
                raise ValueError("inconsistent count/amount evidence")

        if (
            self.credit is None
            and self.branch_returned_count is None
            and self.ledger_balance_rial is None
            and self.in_collection_count is None
            and self.total_returned_count is None
            and self.open_approved_count is None
        ):
            raise ValueError("empty customer finance evidence")

        return self


class PriorOrder(Model):
    ref: str = Field(max_length=70)
    number: str = Field(min_length=1, max_length=70)
    business_date: Date
    total: Decimal | None = None


class OrderSnapshot(Model):
    branch_name: str | None = Field(default=None, max_length=250)
    line_name: str | None = Field(default=None, max_length=250)
    payment_type: str | None = Field(default=None, max_length=250)
    visitor_code: str | None = Field(default=None, max_length=70)
    visitor_name: str | None = Field(default=None, max_length=250)
    description: str | None = Field(default=None, max_length=1000)
    confirmed_in_view: bool | None = None
    request_gross: Decimal | None = None
    request_discount: Decimal | None = None
    request_vat: Decimal | None = None
    request_total: Decimal | None = None
    invoiced_total: Decimal | None = None
    remaining_amount: Decimal | None = None
    branch_stock: dict[int, Decimal] = Field(default_factory=dict, max_length=2000)


class SupplySnapshot(Model):
    customer_name: str | None = Field(default=None, max_length=250)
    state_label: str | None = Field(default=None, max_length=100)
    permitted_by_part: dict[int, Decimal] = Field(default_factory=dict, max_length=2000)
    issued_by_part: dict[int, Decimal] = Field(default_factory=dict, max_length=2000)


class Case(Model):
    key: str = Field(pattern=CASE_KEY)
    scope: Scope = Field(pattern=SCOPE)
    kind: Kind
    number: str = Field(min_length=1, max_length=70)
    fiscal_period: int | None = None
    business_date: Date
    created_at: datetime | None = None
    observed_at: datetime
    raw_status: int | None = None
    coverage: Literal["complete", "partial"]
    state: CaseState
    customer: Customer | None = None
    approval_snapshot: ApprovalSnapshot | None = None
    order_snapshot: OrderSnapshot | None = None
    supply_snapshot: SupplySnapshot | None = None
    request_finance: RequestFinance | None = None
    customer_finance: CustomerFinanceEvidence | None = None
    prior_orders: list[PriorOrder] = Field(default_factory=list, max_length=20)
    evidence: list[Evidence] = Field(default_factory=list, max_length=2000)
    request_lines: list[SourceLine] = Field(default_factory=list, max_length=2000)
    invoice_lines: list[SourceLine] = Field(default_factory=list, max_length=2000)

    @model_validator(mode="after")
    def consistent_boundary(self):
        if not self.key.startswith(self.kind + ":") or (self.kind == "supply") != self.scope.startswith("r:"):
            raise ValueError("case kind and scope disagree")
        if self.observed_at.utcoffset() is None:
            raise ValueError("observation time must carry its offset")
        if (
            self.approval_snapshot is not None
            and self.approval_snapshot.routing_candidate is not None
            and (
                self.raw_status != 0
                or self.coverage != "complete"
            )
        ):
            raise ValueError("candidate requires complete open-request evidence")

        if self.customer_finance is not None and (
            self.kind != "approval"
            or self.customer is None
            or self.coverage != "complete"
        ):
            raise ValueError("customer finance scope conflict")

        if self.prior_orders and (
            self.kind not in {"approval", "order"}
            or self.customer is None
        ):
            raise ValueError("prior orders scope conflict")

        if self.request_finance is not None and (
            self.kind != "approval"
            or self.approval_snapshot is None
            or self.request_finance.document_total != self.approval_snapshot.total
        ):
            raise ValueError("request finance scope or amount conflict")

        if self.approval_snapshot is not None and self.kind != "approval":
            raise ValueError("approval snapshot outside approval case")
        if self.order_snapshot is not None and self.kind != "order":
            raise ValueError("order snapshot outside order case")
        if self.supply_snapshot is not None and self.kind != "supply":
            raise ValueError("supply snapshot outside supply case")
        if self.coverage == "partial" and self.state == "no_link_observed":
            raise ValueError("absence requires complete coverage")
        if self.kind == "order":
            links = [item.ref for item in self.evidence if item.kind == "invoice"]
            if len(set(links)) != len(links) or (self.state == "linked_invoices_observed") != bool(links):
                raise ValueError("invalid invoice projection")
        elif self.state not in {"recorded", "unknown"}:
            raise ValueError("invalid approval or supply state")
        return self


class Refresh(Model):
    kind: Kind
    scope: Scope = Field(pattern=SCOPE)
    start: Date
    end: Date
    cursor: str | None = Field(default=None, max_length=1024)
    reference: int | None = Field(default=None, gt=0, le=9_223_372_036_854_775_807)

    @model_validator(mode="after")
    def validate_bounds(self):
        if not 0 <= (self.end - self.start).days <= 31:
            raise ValueError("refresh window must be within 32 calendar days")
        if (self.kind == "supply") != self.scope.startswith("r:") or (self.cursor and self.reference):
            raise ValueError("invalid feed scope or cursor")
        return self


class TaskCreate(Model):
    case: str = Field(pattern=CASE_KEY)
    purpose: Literal["invoice", "approval", "supply", "promotion", "exception"]
    next_action: str = Field(min_length=1, max_length=400)
    priority: Literal["normal", "high"] = "normal"
    due_at: datetime | None = None
    command_id: str | None = Field(default=None, pattern=r"^[a-f0-9-]{36}$")
    reason: str | None = Field(default=None, min_length=1, max_length=1000)
    description: str | None = Field(default=None, min_length=1, max_length=1000)
    evidence_ref: str | None = Field(default=None, min_length=1, max_length=70)


class TaskChange(Model):
    version: int = Field(ge=1)
    action: Literal["edit", "claim", "assign", "snooze", "resume", "report_action", "close_local", "reopen"]
    assignee: int | None = Field(default=None, gt=0)
    next_action: str | None = Field(default=None, min_length=1, max_length=400)
    priority: Literal["normal", "high"] | None = None
    due_at: datetime | None = None
    until: datetime | None = None
    note: str | None = Field(default=None, min_length=1, max_length=1000)


class Note(Model):
    version: int = Field(ge=1)
    category: Literal["coordination", "shortage", "replacement", "reported_outcome", "fulfillment_reason"] = "coordination"
    text: str = Field(min_length=1, max_length=1000)


class CaseLink(Model):
    target: str = Field(pattern=CASE_KEY)
    reason: str = Field(min_length=1, max_length=1000)


class DraftChange(Model):
    version: int = Field(ge=1)
    action: Literal["edit", "review", "reported_sent"]
    text: str | None = Field(default=None, min_length=1, max_length=5000)


class PolicyInput(Model):
    scope: Scope = Field(pattern=SCOPE)
    key: Literal["promotion", "routing", "reminders"]
    version: int = Field(ge=0)
    effective_from: Date
    effective_to: Date
    registration_deadline: Date | None = None
    invoice_deadline: Date | None = None
    reminder_hours: int = Field(default=24, ge=0, le=168)
    routing_threshold: Decimal | None = Field(default=None, gt=0)
    routing_role: Literal["hybrid", "finance"] | None = None

    @model_validator(mode="after")
    def validate_dates(self):
        if self.effective_to < self.effective_from or (
            self.registration_deadline and self.invoice_deadline and self.registration_deadline > self.invoice_deadline
        ):
            raise ValueError("invalid policy dates")
        if self.key == "promotion" and not self.invoice_deadline:
            raise ValueError("invoice deadline required")
        if self.key == "routing" and (not self.routing_threshold or not self.routing_role):
            raise ValueError("routing context requires a role and threshold")
        return self

