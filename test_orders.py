import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import OrderAgent
from shop import list_orders


EMAIL = "ivan.fedorov@example.com"
EXPECTED_ORDERS = {"A-121", "A-144", "A-185"}
DUMP = Path(__file__).with_name("info") / "shop.sql"


class OrderListTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(DUMP.read_text(encoding="utf-8-sig"))

    def test_list_orders_is_scoped_to_email(self):
        before = list(self.db.iterdump())
        orders = list_orders(self.db, session_email=EMAIL)
        self.assertEqual({order["order_id"] for order in orders}, EXPECTED_ORDERS)
        self.assertEqual(len(orders), len(EXPECTED_ORDERS))
        self.assertEqual(list_orders(self.db, session_email="unknown@example.com"), [])
        self.assertEqual(list(self.db.iterdump()), before)

    def test_missing_email_stops_lookup_and_prompts_in_chat(self):
        agent = OrderAgent(self.db, base_url="http://localhost/v1", api_key="test", model="test")
        statements = []
        self.db.set_trace_callback(statements.append)
        self.addCleanup(self.db.set_trace_callback, None)
        with self.assertRaises(ValueError):
            list_orders(self.db, session_email=None)
        with patch.object(agent, "_complete") as complete:
            answer = agent.reply("Покажи мои заказы")
            complete.assert_not_called()
        self.assertIn("email", answer)
        self.assertEqual(statements, [])

    def test_agent_lists_session_orders_and_rejects_email_argument(self):
        agent = OrderAgent(self.db, base_url="http://localhost/v1", api_key="test", model="test")
        call = {
            "id": "test-orders",
            "type": "function",
            "function": {"name": "list_orders", "arguments": "{}"},
        }
        agent.reply("Покажи мои заказы")
        responses = [
            {"role": "assistant", "content": None, "tool_calls": [call]},
            {"role": "assistant", "content": "Вот ваши заказы."},
        ]
        with patch.object(agent, "_complete", side_effect=responses):
            self.assertEqual(agent.reply(EMAIL), "Вот ваши заказы.")
        tool = next(message for message in agent.history if message["role"] == "tool")
        self.assertEqual(tool["tool_call_id"], call["id"])
        self.assertEqual(
            {order["order_id"] for order in json.loads(tool["content"])["orders"]},
            EXPECTED_ORDERS,
        )
        call["function"]["arguments"] = '{"email": "other@example.com"}'
        self.assertEqual(agent._run_tool(call), {"error": "invalid_arguments"})


if __name__ == "__main__":
    unittest.main()
