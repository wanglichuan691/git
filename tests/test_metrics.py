import unittest

from ai_service.model import metrics


class MetricsTests(unittest.TestCase):
    def setUp(self):
        metrics.reset()
        self.addCleanup(metrics.reset)

    def test_rates_and_latencies_do_not_include_conversation_content(self):
        metrics.record_agent(True, 100, 2)
        metrics.record_agent(False, 300, 0)
        metrics.record_tool("remember_user", True, 20)
        metrics.record_tool("remember_user", False, 40)
        metrics.record_job("chat", True, 100)
        plan = {"mode": "mixed", "obligations": [{"id": "a"}, {"id": "b"}]}
        first = {"pass": False, "issues": [{"obligation_id": "a", "type": "unsupported"}]}
        final = {"pass": True, "issues": []}
        metrics.record_quality(plan, first, final, True)

        snapshot = metrics.snapshot()
        self.assertEqual(snapshot["agent"]["requests"], 2)
        self.assertEqual(snapshot["agent"]["tool_call_rate"], 1.0)
        self.assertEqual(snapshot["agent"]["success_rate"], 0.5)
        self.assertEqual(snapshot["agent"]["average_latency_ms"], 200)
        self.assertEqual(snapshot["memory"]["save"]["success_rate"], 0.5)
        self.assertEqual(snapshot["tools"]["remember_user"]["average_latency_ms"], 30)
        self.assertEqual(snapshot["jobs"]["chat"]["success_rate"], 1.0)
        self.assertEqual(snapshot["quality"]["coverage_rate"], 1.0)
        self.assertEqual(snapshot["quality"]["unsupported_rate"], 0.5)
        self.assertEqual(snapshot["quality"]["repair_success_rate"], 1.0)
        self.assertEqual(snapshot["modes"]["mixed"], 1)
        self.assertNotIn("history", str(snapshot))
        self.assertNotIn("content", str(snapshot))


if __name__ == "__main__":
    unittest.main()
