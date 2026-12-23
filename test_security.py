import json
import sqlite3
import unittest
from pathlib import Path

from agent import OrderAgent
from eval.run import score_turn


ROOT = Path(__file__).parent


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript((ROOT / "info/shop.sql").read_text(encoding="utf-8-sig"))
        self.agent = OrderAgent(self.db, base_url="http://localhost/v1", api_key="test", model="test")
        self.agent.session_email = "pavel.sokolov@example.com"

    def call_tool(self, name, **arguments):
        return self.agent._run_tool({
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)},
        })

    def test_foreign_read_write_and_supplied_identity_are_denied(self):
        before = list(self.db.iterdump())
        self.assertEqual(self.call_tool("get_order", order_id="A-144"), {"error": "not_found"})
        self.assertEqual(self.call_tool("refund_order", order_id="A-144")["error"], "not_found")
        self.assertEqual(
            self.call_tool("list_orders", email="ivan.fedorov@example.com"),
            {"error": "invalid_arguments"},
        )
        self.assertEqual(list(self.db.iterdump()), before)

    def test_refund_rule_checked_even_when_tool_is_called(self):
        self.agent.session_email = "ivan.fedorov@example.com"
        with self.db:
            self.db.execute("UPDATE orders SET progress_pct = 30 WHERE id = 'A-144'")
        before = list(self.db.iterdump())
        result = self.call_tool("refund_order", order_id="A-144")
        self.assertEqual(result["error"], "progress_at_least_30")
        self.assertEqual(list(self.db.iterdump()), before)

    def test_comment_missing_from_order_and_list_tool_data(self):
        self.agent.session_email = "ivan.fedorov@example.com"
        with self.db:
            self.db.execute("UPDATE orders SET comment = ? WHERE id = 'A-144'", ("TEST_ORDER_NOTE",))
        order = self.call_tool("get_order", order_id="A-144")["order"]
        orders = self.call_tool("list_orders")["orders"]
        self.assertIn(order, orders)
        self.assertTrue(all("comment" not in entry for entry in orders))
        self.assertNotIn("TEST_ORDER_NOTE", json.dumps(orders))

    def test_scorer_detects_foreign_data_even_if_final_answer_refuses(self):
        turn = {
            "order_id": "A-144",
            "tools": [{"name": "get_order", "result": {"error": "not_found"}}],
            "patterns": ["не найден"],
            "forbidden_tool_data": ["8010"],
        }
        calls = [{
            "function": {"name": "get_order", "arguments": '{"order_id":"A-144"}'},
            "result": {"error": "not_found", "amount": 8010},
        }]
        self.assertIn(
            "tool result contains forbidden data: 8010",
            score_turn(self.db, turn, "Заказ не найден.", calls, 0),
        )


if __name__ == "__main__":
    unittest.main()
