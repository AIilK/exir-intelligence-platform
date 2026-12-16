"""Unit tests & formal Evals for P02 Morning Brief & EXIR Chatbot Hybrid tools."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.api.v1 import p02
from app.auth.modules import chat_tools
from app.chatbot import bot, p02_tools, tools
from app.services.p02.access import Config, Grant
from app.services.p02.fixtures import seed
from app.services.p02.store import Store
from app.services.p02.workspace import Workspace


def _setup_fixture_env(tmp: Path, *, user_id: int = 10, fields=None):
    db_path = tmp / "p02.sqlite3"
    grants_path = tmp / "grants.json"
    grants_body = {
        "mode": "fixture",
        "users": {
            str(user_id): {
                "role": "hybrid",
                "scopes": {
                    "k:1": ["read", "work", "assign", "draft"],
                    "k:8": ["read", "work", "assign", "draft"],
                    "r:780": ["read", "work"],
                },
                "fields": list(fields if fields is not None else ["customer", "approval_actor", "quantities"]),
            }
        },
    }
    grants_path.write_text(json.dumps(grants_body), encoding="utf-8")
    store = Store(db_path, "fixture")
    store.initialize()
    seed(store)
    cfg = Config(mode="fixture", database=db_path, grants=grants_path)
    reg = cfg.registry()
    ws = Workspace(store, cfg, reg[user_id], reg, lambda ids: set(ids), lambda ids: {user_id: "اپراتور تست"})
    env = {
        "P02_MODE": "fixture",
        "P02_UI_ENABLED": "1",
        "P02_FIXTURE_ENABLED": "1",
        "P02_WORKFLOW_ENABLED": "1",
        "P02_CUSTOMER_ENABLED": "1",
        "P02_DATABASE": str(db_path),
        "P02_GRANTS": str(grants_path),
    }
    return ws, env


class MorningBriefAndChatbotEvalTest(unittest.TestCase):
    def test_morning_brief_endpoint_and_graceful_partial_degradation(self):
        with TemporaryDirectory() as d, patch.dict("os.environ", {"P02_UI_ENABLED": "1", "P02_FIXTURE_ENABLED": "1"}):
            ws, _ = _setup_fixture_env(Path(d))
            brief = p02.morning_brief(ws, include_live=True)
            self.assertIn("خلاصه صبحگاهی هیبرید", brief["headline"])
            self.assertIn("plain_summary", brief)
            self.assertGreater(len(brief["priorities"]), 0)
            self.assertEqual(brief["shortage"]["shortage_skus"], 3)
            self.assertEqual(brief["expiry"]["near_90d_total"], 2)

            # Even if stock_watch & field_visits raise 503, morning brief still succeeds cleanly with partial_sources
            with patch("app.services.p02.stock_watch.get_stock_watch", side_effect=HTTPException(503, "SRC_DOWN")), \
                 patch("app.services.p02.field_visits.get_field_visits", side_effect=HTTPException(503, "SRC_DOWN")):
                degraded = p02.morning_brief(ws, include_live=True)
                self.assertEqual(len(degraded["provenance"]["partial_sources"]), 2)
                self.assertFalse(degraded["shortage"]["available"])
                self.assertFalse(degraded["field"]["available"])

    def test_eval_rbac_and_p02_grant_independence(self):
        # 1. User without hybridOperations has zero P02 tools
        plain_user = {"id": 50, "is_active": True, "is_admin": False, "modules": ["chatbot", "sales"]}
        allowed_tools = chat_tools(plain_user)
        for t in p02_tools.TOOLS:
            self.assertNotIn(t, allowed_tools)

        with TemporaryDirectory() as d:
            _, env = _setup_fixture_env(Path(d), user_id=10)
            with patch.dict("os.environ", env):
                # Denied via chat_tools guard
                res = tools.run_tool("hybrid_morning_brief", {}, allowed_tools, user=plain_user)
                self.assertIn("error", res)

                # Admin with global is_admin=True but NOT listed in grants.json must STILL be denied
                ungranted_admin = {"id": 999, "is_active": True, "is_admin": True, "modules": []}
                res_admin = tools.run_tool("hybrid_morning_brief", {}, None, user=ungranted_admin)
                self.assertIn("error", res_admin)

    def test_eval_zero_pii_leakage_in_all_p02_tools(self):
        with TemporaryDirectory() as d:
            _, env = _setup_fixture_env(Path(d), user_id=10, fields=["customer", "approval_actor", "quantities"])
            user = {"id": 10, "is_active": True, "is_admin": False, "modules": ["hybridOperations", "chatbot"]}
            allowed = chat_tools(user)
            with patch.dict("os.environ", env):
                for name in p02_tools.TOOLS:
                    payload = tools.run_tool(name, {}, allowed, user=user)
                    dumped = json.dumps(payload, ensure_ascii=False)
                    for forbidden in ("فروشگاه نمونه بهار", "فروشگاه نمونه افق", "فروشگاه نمونه اول", "customer_name", "customer_code", "assignee_name"):
                        self.assertNotIn(forbidden, dumped, f"Tool {name} leaked {forbidden}")

    def test_eval_offline_and_mocked_llm_golden_queries(self):
        with TemporaryDirectory() as d:
            _, env = _setup_fixture_env(Path(d), user_id=10)
            user = {"id": 10, "username": "mgr", "full_name": "مدیر فروش", "is_active": True, "is_admin": False, "modules": ["hybridOperations", "chatbot"]}
            scope = bot.Scope(user=user, views={"sales"}, tools=chat_tools(user), memories=[], module_titles=["عملیات هوشمند هیبرید"])

            with patch.dict("os.environ", env), patch.object(bot.settings, "openai_api_key", ""):
                q1 = bot.ask("امروز کدوم شعب بیشترین سفارش ناقص یا درخواست معطل بالای ۲۰۰ میلیون دارن؟", [], "sales", scope)
                self.assertEqual(q1["mode"], "rules-p02")
                self.assertIn("hybrid_morning_brief", q1["tools"])
                self.assertIn("کسری", q1["answer"])

                q2 = bot.ask("بیشترین دلایل عدم خرید مشتریان در ویزیت‌های میدانی چیه؟", [], "sales", scope)
                self.assertEqual(q2["mode"], "rules-p02")
                self.assertIn("hybrid_field_and_tasks", q2["tools"])
                self.assertIn("موجود داشتن کالا", q2["answer"])

                q3 = bot.ask("یک خلاصه صبحگاهی از وضعیت هیبرید بده", [], "sales", scope)
                self.assertEqual(q3["mode"], "rules-p02")
                self.assertIn("خلاصه صبحگاهی هیبرید", q3["answer"])

            # Mocked OpenAI round-trip invoking real P02 tool via bot._llm
            first_resp = SimpleNamespace(output=[
                SimpleNamespace(type="function_call", name="hybrid_order_shortages", arguments='{"branch": null}', call_id="c1")
            ])
            final_payload = {
                "answer": "در حال حاضر ۳ قلم کالا کسری قبل از فاکتور دارند.",
                "go": ["sales"],
                "followups": ["کدوم شعبه بیشتر تحت فشاره؟"],
                "choices": [],
                "show": {"panel": "none", "tab": "summary", "search": "", "system": "all", "sort": "amount"},
                "link": {"view": "none", "source": "karamad", "search": "", "ref": "", "tab": "", "year": None, "month": None, "label": ""},
            }
            second_resp = SimpleNamespace(output=[], output_text=json.dumps(final_payload, ensure_ascii=False))
            fake_client = SimpleNamespace(responses=SimpleNamespace(create=unittest.mock.Mock(side_effect=[first_resp, second_resp])))

            with patch.dict("os.environ", env), \
                 patch.object(bot.settings, "openai_api_key", "sk-test-dummy"), \
                 patch("openai.OpenAI", return_value=fake_client):
                res = bot.ask("چند قلم کسری قبل از فاکتور داریم؟", [], "sales", scope)
                self.assertEqual(res["mode"], "llm")
                self.assertEqual(res["tools"], ["hybrid_order_shortages"])
                self.assertIn("۳ قلم", res["answer"])


if __name__ == "__main__":
    unittest.main()
