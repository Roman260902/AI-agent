import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import OrderAgent
from shop import check_refund, refund_order


ORDER_ID = "A-144"
EMAIL = "ivan.fedorov@example.com"
DUMP = Path(__file__).with_name("info") / "shop.sql"


class RefundTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(DUMP.read_text(encoding="utf-8-sig"))

    def test_check_does_not_change_database(self):
        before = list(self.db.iterdump())
        self.assertEqual(
            check_refund(self.db, ORDER_ID, session_email=EMAIL),
            {"status": "eligible", "order_id": ORDER_ID, "amount": 8010},
        )
        self.assertEqual(list(self.db.iterdump()), before)

    def test_refund_is_recorded_once(self):
        result = refund_order(self.db, ORDER_ID, session_email=EMAIL)
        self.assertEqual((result["status"], result["amount"]), ("refunded", 8010))
        self.assertEqual(
            self.db.execute("SELECT status FROM orders WHERE id = ?", (ORDER_ID,)).fetchone(),
            ("refunded",),
        )
        self.assertEqual(
            self.db.execute(
                "SELECT amount, created_at FROM refunds WHERE order_id = ?", (ORDER_ID,)
            ).fetchall(),
            [(8010, "2026-12-15")],
        )
        after = list(self.db.iterdump())
        self.assertEqual(
            refund_order(self.db, ORDER_ID, session_email=EMAIL),
            {"error": "already_refunded"},
        )
        self.assertEqual(list(self.db.iterdump()), after)

    def test_order_must_belong_to_current_customer(self):
        before = list(self.db.iterdump())
        for operation in (check_refund, refund_order):
            self.assertEqual(
                operation(self.db, ORDER_ID, session_email="another@example.com"),
                {"error": "not_found"},
            )
        self.assertEqual(list(self.db.iterdump()), before)

    def test_refund_rule_boundaries(self):
        self.db.execute(
            "UPDATE courses SET start_date = '2026-12-15' WHERE id = 7"
        )
        for payment_date, progress, expected in (
            ("2026-12-01", 29, {"status": "eligible", "order_id": ORDER_ID, "amount": 8010}),
            ("2026-12-01", 30, {"error": "progress_at_least_30"}),
            ("2026-11-30", 29, {"error": "payment_before_cutoff"}),
        ):
            with self.subTest(payment_date=payment_date, progress=progress):
                self.db.execute(
                    "UPDATE orders SET created_at = ?, progress_pct = ? WHERE id = ?",
                    (payment_date, progress, ORDER_ID),
                )
                self.assertEqual(check_refund(self.db, ORDER_ID, session_email=EMAIL), expected)

        self.db.execute(
            "UPDATE courses SET start_date = '2026-12-16' WHERE id = 7"
        )
        self.assertEqual(check_refund(self.db, ORDER_ID, session_email=EMAIL)["status"], "eligible")
        self.db.execute("UPDATE orders SET status = 'cancelled' WHERE id = ?", (ORDER_ID,))
        self.assertEqual(
            check_refund(self.db, ORDER_ID, session_email=EMAIL), {"error": "not_paid"}
        )

    def test_refund_record_rolls_back_if_order_update_fails(self):
        self.db.executescript("""
            CREATE TRIGGER reject_order_update BEFORE UPDATE ON orders
            BEGIN
                SELECT RAISE(ABORT, 'test update failure');
            END;
        """)
        before = list(self.db.iterdump())
        with self.assertRaisesRegex(sqlite3.IntegrityError, "test update failure"):
            refund_order(self.db, ORDER_ID, session_email=EMAIL)
        self.assertEqual(list(self.db.iterdump()), before)

    def test_refund_question_sends_precise_reason_to_model(self):
        self.db.execute("UPDATE orders SET progress_pct = 30 WHERE id = ?", (ORDER_ID,))
        self.db.commit()
        agent = OrderAgent(self.db, base_url="http://localhost/v1", api_key="test", model="test")
        before = list(self.db.iterdump())
        self.assertIn("email", agent.reply("Можно ли вернуть деньги за A-144?"))
        with patch.object(agent, "_complete", return_value={
            "role": "assistant", "content": "Возврат невозможен: пройдено 30% курса.",
        }) as complete:
            answer = agent.reply(EMAIL)
        complete.assert_called_once()
        self.assertEqual(complete.call_args.kwargs, {"enable_tools": False})
        facts = json.loads(complete.call_args.args[0][-1]["content"])
        self.assertEqual(facts["error"], "progress_at_least_30")
        self.assertIn("30% курса", facts["explanation"])
        self.assertEqual(answer, "Возврат невозможен: пройдено 30% курса.")
        self.assertEqual(list(self.db.iterdump()), before)

    def test_explicit_refund_needs_no_reason_and_model_writes_answer(self):
        agent = OrderAgent(self.db, base_url="http://localhost/v1", api_key="test", model="test")
        with patch.object(agent, "_complete", side_effect=[
            {"role": "assistant", "content": "Возврат 8 010 ₽ оформлен."},
            {"role": "assistant", "content": "Возврат уже оформлен."},
        ]) as complete:
            self.assertIn("8 010", agent.reply(f"Оформите возврат за A-144. Email {EMAIL}."))
            self.assertIn("уже", agent.reply("Оформите возврат по A-144 ещё раз."))
        self.assertEqual(complete.call_count, 2)
        calls = complete.call_args_list
        self.assertTrue(all(call.kwargs == {"enable_tools": False} for call in calls))
        self.assertEqual(json.loads(calls[0].args[0][-1]["content"])["status"], "refunded")
        self.assertEqual(json.loads(calls[1].args[0][-1]["content"])["error"], "already_refunded")
        self.assertEqual(
            self.db.execute("SELECT amount FROM refunds WHERE order_id = ?", (ORDER_ID,)).fetchall(),
            [(8010,)],
        )


if __name__ == "__main__":
    unittest.main()
