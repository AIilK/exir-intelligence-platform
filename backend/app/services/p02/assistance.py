"""Deterministic, scoped investigation. The wording protocol has no provider."""

from collections.abc import Sequence
from typing import Literal, Protocol

from .contracts import Model
from .lifecycle import repeated_products

Intent = Literal["explain", "links", "missing", "next", "supply", "draft"]


class Claim(Model):
    text: str
    evidence_ids: list[str]


class Answer(Model):
    summary: str
    claims: list[Claim]
    suggested_action_keys: list[str]
    uncertainties: list[str]
    optional_draft_text: str | None = None


class WordingAssistant(Protocol):
    def rephrase(self, evidence: Sequence[Claim], action_keys: Sequence[str]) -> Answer: ...


class Investigation:
    def __init__(self, view):
        self.view = view

    def get_case(self):
        return self.view["case"]

    def get_linked_invoices(self):
        return [entry for entry in self.get_case().evidence if entry.kind == "invoice"]

    def get_verified_supply(self):
        return [entry for entry in self.get_case().evidence if entry.kind in {"permit", "outbound_voucher"}]

    def get_stock_snapshot(self):
        return None

    def get_permitted_balance(self):
        return None

    def get_available_actions(self):
        actions = ["review_erp_reference"]
        if self.view["freshness"] != "fresh" and self.view["can_refresh"]:
            actions.append("request_scoped_refresh")
        if self.get_case().kind == "approval" and not self.view["pending_role"]:
            actions.append("verify_pending_stage")
        if self.get_case().kind == "supply":
            actions.append("verify_branch_receipt")
        if self.get_case().kind == "order":
            actions.append("verify_effective_quantity")
        if self.view["can_work"]:
            actions.append("create_followup")
        if self.view["can_draft"]:
            actions.append("prepare_reviewable_draft")
        return actions

    def prepare_reviewable_draft(self):
        from .drafts import template
        return template(self.get_case(), "exception") if self.view["can_draft"] else None

    def answer(self, intent: Intent):
        case = self.get_case()
        links = self.get_linked_invoices()
        supply = self.get_verified_supply()
        claims = [Claim(text=f"مرجع ثبت‌شده: {case.number}", evidence_ids=[case.key])]
        if intent != "missing" and links:
            claims.extend(Claim(text=f"فاکتور مرتبط: {entry.number or entry.ref}", evidence_ids=[entry.ref])
                          for entry in links)
        if intent != "missing" and supply:
            titles = {"permit": "مجوز ثبت‌شده", "outbound_voucher": "حواله خروج ثبت‌شده"}
            claims.extend(Claim(text=f"{titles[entry.kind]}: {entry.number or entry.ref}", evidence_ids=[entry.ref])
                          for entry in supply)
        if case.kind == "approval":
            missing = ["نقش جاری و نتیجه رسمی تأیید نیاز به شاهد معتبر دارد."] if not self.view["pending_role"] else [
                "نقش جاری از رویداد ساختگی ارزیابی به دست آمده است.",
            ]
        elif case.kind == "supply":
            missing = ["ارسال فیزیکی و دریافت شعبه تأیید نشده است."]
        else:
            missing = ["تخصیص قطعی اقلام، مقدار باقی‌مانده و مختومه شدن سفارش تأیید نشده است."]
            if repeated_products(case.request_lines):
                missing.append("برای کالای تکراری، تخصیص خط به خط مشخص نیست.")
        if self.view["freshness"] != "fresh":
            missing.append("تازگی یا پوشش داده کافی نیست.")
        summaries = {
            "links": "اسناد مرتبط در دامنه مجاز", "supply": "شواهد ثبت‌شده تأمین",
            "next": "گام‌های پیشنهادی بررسی", "missing": "شواهد مورد نیاز",
            "explain": "خلاصهٔ شواهد پرونده", "draft": "پیشنهاد متن برای بازبینی",
        }
        return Answer(summary=summaries[intent], claims=claims, uncertainties=missing,
                      suggested_action_keys=self.get_available_actions(),
                      optional_draft_text=self.prepare_reviewable_draft() if intent == "draft" else None)

