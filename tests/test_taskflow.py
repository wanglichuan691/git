import unittest

from ai_service.model import taskflow


class TaskFlowTests(unittest.TestCase):
    def test_mixed_request_has_obligations_and_scoped_tools(self):
        plan = taskflow.create_plan("我今天累死了，周末重庆天气怎么样，适合去哪玩？", allow_web=True)
        kinds = {item["type"] for item in plan["obligations"]}
        self.assertEqual(plan["mode"], "mixed")
        self.assertTrue(plan["needs_empathy"])
        self.assertIn("empathy", kinds)
        self.assertIn("fact", kinds)
        self.assertIn("recommendation", kinds)
        self.assertIn("get_weather", plan["allowed_tools"])
        self.assertIn("search_web", plan["allowed_tools"])
        self.assertIn("read_webpage", plan["allowed_tools"])
        self.assertNotIn("search_books", plan["allowed_tools"])

    def test_companion_file_and_memory_plans_do_not_open_web(self):
        self.assertEqual(taskflow.create_plan("我今天很难受", allow_web=True)["allowed_tools"], [])
        file_plan = taskflow.create_plan("总结文件", file_attached=True, allow_web=True)
        self.assertEqual(file_plan["obligations"][0]["type"], "file")
        self.assertEqual(file_plan["allowed_tools"], [])
        memory_plan = taskflow.create_plan("修改第 2 条记忆", allow_web=True)
        self.assertEqual(memory_plan["obligations"][0]["type"], "memory")
        self.assertNotIn("search_web", memory_plan["allowed_tools"])

    def test_recheck_restores_original_task_without_changing_current_authorization(self):
        history = [
            {"role": "user", "content": "这部电影的制作方和吸引点是什么？"},
            {"role": "assistant", "content": "制作方是甲公司。"},
            {"role": "user", "content": "你再查查，不对吧"},
        ]
        restored = taskflow.restore_task(history)
        self.assertTrue(restored["recheck_requested"])
        self.assertIn("制作方和吸引点", restored["query"])
        self.assertIn("请重新核实", restored["query"])
        self.assertNotIn("制作方和吸引点", history[-1]["content"])

    def test_evidence_and_review_contracts_preserve_time_and_obligations(self):
        plan = taskflow.create_plan("查一下官方开放时间", allow_web=True)
        result = {"sources": [{"id": 1, "title": "公告", "url": "https://example.org", "snippet": "周日开放"}]}
        evidence = taskflow.from_tool_result(result, plan, "2026-12-05T00:00:00+00:00")
        self.assertEqual(evidence[0]["source_id"], "s1")
        self.assertIsNone(evidence[0]["published_at"])
        self.assertEqual(evidence[0]["fetched_at"], "2026-12-05T00:00:00+00:00")
        self.assertEqual(evidence[0]["relevance_to"], ["a"])

        verdict = taskflow.parse_review(
            '{"pass":false,"repair":"targeted_search","issues":['
            '{"obligation_id":"a","type":"missing","message":"缺少官方时间"}]}'
        )
        self.assertEqual(verdict["issues"][0]["type"], "missing")
        self.assertEqual(verdict["repair"], "targeted_search")
        self.assertIn("缺少官方时间", taskflow.issue_summary(verdict))

    def test_repeated_objections_restore_the_substantive_question(self):
        restored=taskflow.restore_task([
            {"role":"user","content":"查一下这篇论文的流量分解方法"},
            {"role":"assistant","content":"第一次回答"},
            {"role":"user","content":"你查的不对"},
            {"role":"assistant","content":"第二次回答"},
            {"role":"user","content":"还是不对，再查查"},
        ])
        self.assertIn("流量分解方法",restored["query"])

    def test_glm_conversation_recheck_skips_the_earlier_short_objection(self):
        restored=taskflow.restore_task([
            {"role":"user","content":"我在玩星布谷地"},
            {"role":"assistant","content":"聊聊游戏"},
            {"role":"user","content":"这个游戏是谁出的，玩法有什么吸引人的地方"},
            {"role":"assistant","content":"旧答复"},
            {"role":"user","content":"你在查查看呢，不对吧"},
            {"role":"assistant","content":"再次回答"},
            {"role":"user","content":"你查的不对"},
        ])
        self.assertIn("这个游戏是谁出的",restored["query"])

    def test_recheck_restores_game_context_across_a_local_clock_lookup(self):
        history = [
            {"role": "user", "content": "我现在很焦虑，玩那个星布谷地好无聊"},
            {"role": "assistant", "content": "旧的助手断言"},
            {"role": "user", "content": "这个游戏是谁出的，玩法有什么吸引人的地方"},
            {"role": "assistant", "content": "有争议的出品方"},
            {"role": "user", "content": "你在查查看呢，不对吧"},
            {"role": "assistant", "content": "仍然有争议的答复"},
            {"role": "user", "content": "当前时间"},
            {"role": "assistant", "content": "现在是下午"},
            {"role": "user", "content": "我就是让你去查查，你的结果不对"},
        ]
        restored = taskflow.restore_task(history)
        self.assertIn("这个游戏是谁出的", restored["query"])
        self.assertNotIn("当前时间", restored["query"])
        context = taskflow.recheck_history(history, restored["query"])
        self.assertIn("星布谷地", str(context))
        self.assertNotIn("旧的助手断言", str(context))
        self.assertNotIn("有争议的", str(context))
        self.assertNotIn("当前时间", str(context))

    def test_explicit_objection_about_the_time_keeps_the_clock_question(self):
        restored = taskflow.restore_task([
            {"role": "user", "content": "查一下游戏出品方"},
            {"role": "assistant", "content": "答复"},
            {"role": "user", "content": "当前时间"},
            {"role": "assistant", "content": "服务器时间"},
            {"role": "user", "content": "这个时间不对，再核实一下"},
        ])
        self.assertIn("当前时间", restored["query"])


if __name__ == "__main__":
    unittest.main()
