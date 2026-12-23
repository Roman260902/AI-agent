import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from eval.run import DUMP_FILE, run_case


class StepLimitTests(unittest.TestCase):
    def test_same_lookup_stops_or_finishes_according_to_budget(self):
        cases = json.loads(
            (Path(__file__).with_name("eval") / "step_limits.json").read_text(encoding="utf-8")
        )
        self.assertEqual(cases[0]["turns"][0]["text"], cases[1]["turns"][0]["text"])
        dump = DUMP_FILE.read_text(encoding="utf-8-sig")
        settings = {"base_url": "http://localhost/v1", "api_key": "test", "model": "test"}
        tool_call = {
            "id": "test-lookup",
            "type": "function",
            "function": {"name": "get_order", "arguments": '{"order_id":"A-144"}'},
        }
        messages = [
            {"role": "assistant", "content": None, "tool_calls": [tool_call]},
            {"role": "assistant", "content": "Заказ A-144 оплачен."},
        ]
        for case in cases:
            with self.subTest(case=case["id"]):
                responses = [
                    io.BytesIO(json.dumps({
                        "choices": [{"message": message}], "usage": {"total_tokens": 10},
                    }).encode())
                    for message in messages
                ]
                with patch("agent.urlopen", side_effect=responses) as api:
                    row = run_case(case, 1, dump, settings)
                expected_requests = case["turns"][0]["model_requests"]
                self.assertEqual(api.call_count, expected_requests)
                self.assertEqual(row["known_tokens"], expected_requests * 10)
                self.assertEqual(row["turns"][0]["sqlite_changes"], 0)
                self.assertTrue(row["passed"], row["turns"])


if __name__ == "__main__":
    unittest.main()
