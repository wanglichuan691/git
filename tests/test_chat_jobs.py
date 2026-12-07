import json
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_service import extractor
from ai_service.model import agent, conversations, state

with patch.dict(sys.modules, {"extractor": extractor}):
    from ai_service.model import chat


class ChatJobTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(state, "DB", Path(root) / "chat.sqlite3"))
        self.enterContext(patch.object(chat, "_jobs", {}))
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=4))
        self.enterContext(patch.object(chat, "_workers", self.pool))
        self.token = chat._SERVICE_TOKEN.decode()

    def queue(self, owner, conversation, work):
        return chat._queue(owner, "chat", work, conversation_id=conversation)

    def test_other_conversations_run_while_duplicate_turns_are_rejected(self):
        release = threading.Event()
        self.addCleanup(release.set)
        first = self.queue(1, 10, lambda: release.wait(3) or {})
        other = self.queue(1, 20, lambda: {"answer": "other conversation"})
        self.assertEqual(first.status_code, 202)
        self.assertEqual(other.status_code, 202)
        self.assertEqual(self.queue(1, 10, lambda: {}).status_code, 429)
        task = json.loads(first.body)["task_id"]
        self.assertEqual(chat.cancel_chat({"owner_id": 2, "task_id": task}, self.token).status_code, 404)
        self.assertEqual(chat.chat_status({"owner_id": 2, "task_id": task}, self.token).status_code, 404)
        self.assertEqual(chat.cancel_chat({"owner_id": 1, "task_id": task}, self.token)["status"], "canceled")
        self.assertEqual(self.queue(1, 10, lambda: {}).status_code, 202)
        release.set()

    def test_unexpected_exception_ends_the_job_instead_of_leaving_it_pending(self):
        job = chat._Job(1, time.monotonic(), "chat")
        def broken():
            raise RuntimeError("unexpected worker error")
        with self.assertLogs(chat._LOG, level="ERROR"):
            chat._run(job, broken)
        self.assertEqual(job.state, "failed")
        self.assertIn("error", job.result)

    def test_streamed_answer_is_owner_scoped_and_cannot_update_a_canceled_job(self):
        task="a"*32
        job=chat._jobs[task]=chat._Job(1,time.monotonic(),"chat",timeout=250)
        context=chat._CURRENT_JOB.set(job)
        try:
            chat._partial("print(")
            result=chat.chat_status({"owner_id":1,"task_id":task},self.token)
            self.assertEqual(result["draft"],"print(")
            self.assertEqual(result["timeout_seconds"],250)
            self.assertEqual(chat.chat_status({"owner_id":2,"task_id":task},self.token).status_code,404)
            chat._partial("1)")
            self.assertEqual(job.draft,"print(1)")
            chat.cancel_chat({"owner_id":1,"task_id":task},self.token)
            with self.assertRaises(agent.AgentError):
                chat._partial("late data")
            self.assertEqual(job.draft,"print(1)")
        finally:
            chat._CURRENT_JOB.reset(context)

    def test_status_expires_stuck_jobs_and_late_results_cannot_overwrite_timeout(self):
        task = "a" * 32
        job = chat._jobs[task] = chat._Job(1, time.monotonic() - 100, "chat", timeout=90)
        result = chat.chat_status({"owner_id": 1, "task_id": task}, self.token)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(job.canceled.is_set())
        chat._run(job, lambda: {"answer": "late"})
        self.assertEqual(job.state, "failed")
        self.assertNotIn("answer", job.result)

    def test_network_wait_status_is_owner_scoped_and_only_updates_on_real_data(self):
        task = "b"*32
        job = chat._jobs[task] = chat._Job(1, time.monotonic(), "chat")
        context = chat._CURRENT_JOB.set(job)
        try:
            self.assertNotIn("model_idle_seconds", chat.chat_status({"owner_id": 1, "task_id": task}, self.token))
            chat._model_data(12)
            job.last_model_data_at -= 40
            result = chat.chat_status({"owner_id": 1, "task_id": task}, self.token)
            self.assertGreaterEqual(result["model_idle_seconds"], 40)
            self.assertEqual(result["status"], "pending")
            self.assertNotIn("draft", result)
            self.assertEqual(chat.chat_status({"owner_id": 2, "task_id": task}, self.token).status_code, 404)
        finally:
            chat._CURRENT_JOB.reset(context)

    def test_stopping_a_reply_prevents_late_writes_to_the_conversation(self):
        saved = conversations.create_conversation(1)
        config = SimpleNamespace(api_url="https://example.test/v1", api_key="fixture")
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def slow_answer(*args, **kwargs):
            started.set()
            release.wait(3)
            return {"answer": "late answer", "web_sources": [], "web_evidence": []}
        with (patch.object(chat, "_chat_config", return_value=config),
              patch.object(chat, "_catalogs", {chat._catalog_key(config): {"fixture"}}),
              patch.object(chat.agent, "answer", side_effect=slow_answer)):
            response = chat.create_chat({"owner_id": 1, "username": "fixture", "chat": {
                "conversation_id": saved["id"], "model": "fixture", "message": "继续聊聊",
            }}, self.token)
            self.assertEqual(response.status_code, 202)
            self.assertTrue(started.wait(1))
            task = json.loads(response.body)["task_id"]
            chat.cancel_chat({"owner_id": 1, "task_id": task}, self.token)
            release.set()
            self.pool.shutdown(wait=True)
        self.assertEqual(conversations.get_conversation(1, saved["id"])["turns"], [])
        self.assertEqual(chat._jobs[task].state, "canceled")

    def test_agent_failure_is_reported_without_an_exception_in_the_error_handler(self):
        saved = conversations.create_conversation(1)
        config = SimpleNamespace(api_url="https://example.test/v1", api_key="fixture")
        with (patch.object(chat, "_chat_config", return_value=config),
              patch.object(chat, "_catalogs", {chat._catalog_key(config): {"fixture"}}),
              patch.object(chat.agent, "answer", side_effect=agent.AgentError("本次核对失败"))):
            response = chat.create_chat({"owner_id": 1, "username": "fixture", "chat": {
                "conversation_id": saved["id"], "model": "fixture", "message": "重新核对", "web_search":True,
            }}, self.token)
            self.pool.shutdown(wait=True)
        task = json.loads(response.body)["task_id"]
        self.assertEqual(chat._jobs[task].state, "failed")
        self.assertEqual(chat._jobs[task].result["error"], "本次核对失败")

    def test_complete_code_is_saved_without_the_ordinary_reply_truncation(self):
        saved=conversations.create_conversation(1)
        config=SimpleNamespace(api_url='https://example.test/v1',api_key='fixture')
        code='```python\n'+('# explanatory comment\n'*500)+'print(1)\n```'
        with (patch.object(chat,'_chat_config',return_value=config),
              patch.object(chat,'_catalogs',{chat._catalog_key(config):{'glm-5.3-flash'}}),
              patch.object(chat.agent,'answer',return_value={'answer':code,'web_sources':[],'web_evidence':[]})):
            response=chat.create_chat({'owner_id':1,'username':'fixture','chat':{
                'conversation_id':saved['id'],'model':'glm-5.3-flash','message':'帮我写 Python 代码'}},self.token)
            self.pool.shutdown(wait=True)
        task=json.loads(response.body)['task_id']
        self.assertEqual(chat._jobs[task].state,'succeeded')
        self.assertEqual(conversations.get_conversation(1,saved['id'])['turns'][0]['assistant'],code)

    def test_web_reply_returns_without_a_second_model_review_and_persists_real_sources(self):
        saved=conversations.create_conversation(1)
        config=SimpleNamespace(api_url="https://example.test/v1",api_key="fixture")
        def answer(*args,**kwargs):
            self.assertFalse(kwargs["review"])
            self.assertEqual(kwargs["timeout_seconds"],180)
            kwargs["activity"]({"kind":"tool","tool":"search_web","title":"搜索网页","status":"succeeded",
                                "sources":[{"title":"官方资料","url":"https://example.org"}]})
            return {"answer":"官方资料中的事实。[1]","web_sources":[{"id":1,"title":"官方资料","url":"https://example.org"}],"web_evidence":[]}
        with (patch.object(chat,"_chat_config",return_value=config),
              patch.object(chat,"_catalogs",{chat._catalog_key(config):{"glm-5.3-flash"}}),
              patch.object(chat.agent,"answer",side_effect=answer)):
            response=chat.create_chat({"owner_id":1,"username":"fixture","chat":{
                "conversation_id":saved["id"],"model":"glm-5.3-flash","message":"查一下游戏出品方","web_search":True}},self.token)
            self.pool.shutdown(wait=True)
        task=json.loads(response.body)["task_id"]
        self.assertEqual(chat._jobs[task].state,"succeeded")
        restored=conversations.get_conversation(1,saved["id"])
        self.assertTrue(restored["turns"][0]["web_sources"])
        self.assertTrue(restored["turns"][0]["activity"]["events"][-1]["sources"])

    def test_code_followup_shares_the_restored_task_and_budget_with_the_agent(self):
        saved = conversations.create_conversation(1)
        conversations.append_turn(1, saved["id"], "帮我写一个圣诞树的 Python 代码", "draft", "model")
        config = SimpleNamespace(api_url="https://example.test/v1", api_key="fixture")

        def answer(*args, **kwargs):
            self.assertTrue(kwargs["turn"].code)
            self.assertIn("圣诞树", kwargs["turn"].query)
            self.assertEqual(kwargs["timeout_seconds"], 240)
            return {"answer": "```python\nprint(1)\n```", "web_sources": [], "web_evidence": []}

        with (patch.object(chat, "_chat_config", return_value=config),
              patch.object(chat, "_catalogs", {chat._catalog_key(config): {"glm-5.3-flash"}}),
              patch.object(chat.agent, "answer", side_effect=answer)):
            response = chat.create_chat({"owner_id": 1, "username": "fixture", "chat": {
                "conversation_id": saved["id"], "model": "glm-5.3-flash", "message": "继续"}}, self.token)
            self.pool.shutdown(wait=True)
        task = json.loads(response.body)["task_id"]
        self.assertEqual(chat._jobs[task].state, "succeeded")
        self.assertEqual(chat._jobs[task].timeout, 250)

    def test_plain_reply_has_generation_time_and_does_not_claim_tools_have_finished(self):
        config = SimpleNamespace(api_format="responses", web_search_provider="auto", web_search_api_key="")
        calls = []
        def relay(config, path, body, **kwargs):
            calls.append(kwargs["timeout"])
            self.assertNotIn("工具查询已结束", body["instructions"])
            text = "聊聊今天的事吧。" if len(calls) == 1 else '{"pass":true,"issues":[],"repair":"rewrite"}'
            return {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}
        result = agent.answer(config, "fixture", [{"role":"user", "content":"你好"}], "test", relay,
                              allow_web=False, timeout_seconds=85)
        self.assertEqual(result["answer"], "聊聊今天的事吧。")
        self.assertGreater(calls[0], 30)

    def test_stopping_the_agent_releases_the_wait_without_waiting_for_relay_timeout(self):
        config = SimpleNamespace(api_format="responses", web_search_provider="auto", web_search_api_key="")
        started, release, canceled = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def relay(*args, **kwargs):
            started.set()
            release.wait(3)
            return {"output": []}
        future = self.pool.submit(agent.answer, config, "fixture", [{"role":"user","content":"你好"}],
                                  "test", relay, allow_web=False, review=False, canceled=canceled)
        self.assertTrue(started.wait(1))
        canceled.set()
        try:
            with self.assertRaises(agent.AgentError):
                future.result(timeout=1)
        finally:
            release.set()

    def test_search_phase_leaves_a_full_minute_for_final_answer_generation(self):
        now, calls, remaining = [0.0], [0], []
        config = SimpleNamespace(api_format="responses")
        specs = [{"name":"search_web", "parameters":{"properties":{"query":{}}}}]
        async def ask(config, model, messages, instructions, specs, use_json, relay, deadline):
            calls[0] += 1
            if not specs:
                remaining.append(deadline-now[0])
                return {"output":[{"type":"message","content":[{"type":"output_text","text":"已核实"}]}]}
            now[0] = 10 if calls[0] == 1 else 33
            return {"output":[{"type":"function_call","call_id":str(calls[0]),"name":"search_web",
                               "arguments":json.dumps({"query":str(calls[0])})}]}
        async def call(*args):
            now[0] += 5
            return {"sources":[{"id":1,"url":"https://example.org","title":"真实来源"}]}
        async def run():
            return await agent._loop(None,config,"fixture",[{"role":"user","content":"查一下资料"}],"test",
                                     specs,None,[],92,[],[],{"obligations":[]})
        with (patch.object(agent,"time",SimpleNamespace(monotonic=lambda:now[0],time=lambda:0)),
              patch.object(agent,"_ask",side_effect=ask), patch.object(agent,"_call",side_effect=call)):
            self.assertEqual(agent.anyio.run(run),"已核实")
        self.assertGreaterEqual(remaining[0],58)

    def test_slow_first_tool_selection_still_has_time_to_fetch_evidence(self):
        now, calls, tool_time = [0.0], [0], []
        config = SimpleNamespace(api_format="responses")
        async def ask(config, model, messages, instructions, specs, use_json, relay, deadline):
            calls[0] += 1
            if calls[0] == 1:
                now[0] = 36
                return {"output":[{"type":"function_call","call_id":"1","name":"search_web","arguments":'{"query":"游戏出品方"}'}]}
            return {"output":[{"type":"message","content":[{"type":"output_text","text":"已核实"}]}]}
        async def call(session, name, arguments, sources, deadline):
            tool_time.append(deadline-now[0])
            now[0] += 3
            return {"sources":[{"id":1,"url":"https://example.org","title":"资料"}]}
        async def run():
            return await agent._loop(None, config, "fixture", [{"role":"user","content":"查一下游戏出品方"}], "test",
                [{"name":"search_web","parameters":{"properties":{"query":{}}}}], None, [], 92, [], [], {"obligations":[]})
        with (patch.object(agent,"time",SimpleNamespace(monotonic=lambda:now[0],time=lambda:0)),
              patch.object(agent,"_ask",side_effect=ask), patch.object(agent,"_call",side_effect=call)):
            self.assertEqual(agent.anyio.run(run), "已核实")
        self.assertGreaterEqual(tool_time[0], 12)

    def test_progress_is_available_on_failure_and_final_activity_survives_reload(self):
        saved = conversations.create_conversation(1)
        job = chat._jobs["a"*32] = chat._Job(1,time.monotonic(),"chat",conversation_id=saved["id"])
        context = chat._CURRENT_JOB.set(job)
        try:
            chat._progress("searching")
            chat._activity({"kind":"tool","tool":"search_web","title":"搜索网页","status":"running","arguments":{"query":"论文名称"}})
            chat._activity({"kind":"tool","tool":"search_web","title":"搜索网页","status":"succeeded","arguments":{"query":"论文名称"},
                            "duration_ms":1200,"sources":[{"title":"论文来源","url":"https://example.org/paper"}]})
        finally:
            chat._CURRENT_JOB.reset(context)
        self.assertEqual(len([event for event in job.events if event["kind"]=="tool"]),1)
        job.state="failed"
        job.finished_at=time.monotonic()
        status=chat.chat_status({"owner_id":1,"task_id":"a"*32},self.token)
        self.assertEqual(status["activity"]["events"][-1]["status"],"succeeded")
        self.assertEqual(status["activity"]["events"][-1]["sources"][0]["title"],"论文来源")
        conversations.append_turn(1,saved["id"],"查论文","已核实", "web",activity=status["activity"])
        restored=conversations.get_conversation(1,saved["id"])
        self.assertEqual(restored["turns"][0]["activity"],status["activity"])
        history=conversations.model_context(restored,"继续")
        self.assertNotIn("duration_ms",json.dumps(history))

    def test_completed_status_keeps_the_activity_snapshot_saved_with_the_answer(self):
        activity={"elapsed_seconds":9.5,"events":[{"kind":"stage","title":"正在核对来源与答复"}]}
        job=chat._Job(1,time.monotonic()-10,"chat",state="succeeded",finished_at=time.monotonic(),
                      result={"answer":"已核实","activity":activity})
        chat._jobs["b"*32]=job
        status=chat.chat_status({"owner_id":1,"task_id":"b"*32},self.token)
        self.assertEqual(status["activity"],activity)

    def test_review_uses_current_draft_and_deduplicated_evidence_without_companion_persona(self):
        config=SimpleNamespace(api_format="responses")
        history=[{"role":"user","content":"星布谷地是谁出的"},
                 {"role":"assistant","content":"不可靠的旧答复"},
                 {"role":"user","content":"请重新核实星布谷地是谁出的"}]
        evidence=[{"evidence":[{"source_id":"s1","excerpt":"短摘要","fetched_at":"2026-12-07","url":"https://example.org"}]},
                  {"evidence":[{"source_id":"s1","excerpt":"更完整的官方页面正文","fetched_at":"2026-12-07","url":"https://example.org"}]},
                  {"name":"get_weather", "arguments":{"city":"上海"}, "result":{"city":"上海","max_temperature_c":18}}]
        requests=[]
        def relay(config,path,body,**kwargs):
            requests.append((body,kwargs))
            return {"output":[{"type":"message","content":[{"type":"output_text","text":'{"pass":true,"issues":[],"repair":"rewrite"}'}]}]}
        async def run():
            return await agent._review(config,"fixture",history,"很长的陪聊人设",{"obligations":[]},"新答复。[1]",evidence,relay,time.monotonic()+100)
        self.assertTrue(agent.anyio.run(run)["pass"])
        body,kwargs=requests[0]
        data=json.loads(body["input"][-1]["content"])
        self.assertEqual(len(data["evidence"]),1)
        self.assertEqual(data["evidence"][0]["excerpt"],"更完整的官方页面正文")
        self.assertEqual(data["evidence"][0]["fetched_at"],"2026-12-07")
        self.assertEqual(data["tool_data"][0]["data"]["max_temperature_c"],18)
        self.assertIn("星布谷地是谁出的",data["question"])
        self.assertNotIn("不可靠的旧答复",json.dumps(body,ensure_ascii=False))
        self.assertNotIn("很长的陪聊人设",body["instructions"])
        self.assertGreater(kwargs["timeout"],45)

    def test_glm_review_uses_resolved_protocol_and_bounded_reasoning(self):
        for api_format in ("responses", "chat_completions"):
            with self.subTest(api_format=api_format):
                requests=[]
                def relay(config,path,body,**kwargs):
                    requests.append(body)
                    verdict='{"pass":true,"issues":[],"repair":"rewrite"}'
                    return ({"output":[{"type":"message","content":[{"type":"output_text","text":verdict}]}]}
                            if api_format=="responses" else {"choices":[{"message":{"content":verdict}}]})
                async def run():
                    return await agent._review(SimpleNamespace(api_format=api_format,model_options={"glm-5.3-flash":{"api_format":api_format}}),"glm-5.3-flash",
                        [{"role":"user","content":"核对来源"}],"test",{"obligations":[]},"答复",[],relay,time.monotonic()+80)
                self.assertTrue(agent.anyio.run(run)["pass"])
                body=requests[0]
                if api_format=="responses":
                    self.assertEqual(body["reasoning"],{"effort":"low"})
                else:
                    self.assertEqual(body["reasoning_effort"],"low")
                if api_format=="chat_completions":
                    self.assertEqual(body["thinking"],{"type":"enabled","clear_thinking":False})

    def test_invalid_citation_is_still_repaired_when_extra_model_review_is_disabled(self):
        config=SimpleNamespace(api_format="responses",web_search_provider="auto",web_search_api_key="",
                               model_options={"glm-5.3-flash":{"api_format":"responses"}})
        calls=[]
        def relay(config,path,body,**kwargs):
            calls.append(body)
            text="错误引用。[9]" if len(calls)==1 else "目前没有可用来源，无法确认。"
            return {"output":[{"type":"message","content":[{"type":"output_text","text":text}]}]}
        result=agent.answer(config,"glm-5.3-flash",[{"role":"user","content":"回答一个问题"}],"test",relay,allow_web=False,review=False)
        self.assertEqual(result["answer"],"目前没有可用来源，无法确认。")
        self.assertEqual(len(calls),2)
        self.assertIn("不存在的来源编号",calls[1]["instructions"])

    def test_recheck_supplies_original_question_to_model_and_records_real_tool_activity(self):
        from ai_service.model import web_search
        config=SimpleNamespace(api_format="responses",web_search_provider="auto",web_search_api_key="")
        history=[{"role":"user","content":"查一下论文 Controlling path stretch 的贡献"},
                 {"role":"assistant","content":"旧回答"},{"role":"user","content":"你查的不对"}]
        events=[]
        calls=[]
        def relay(config,path,body,**kwargs):
            calls.append(body)
            question=next(item["content"] for item in reversed(body["input"]) if item.get("role")=="user")
            self.assertIn("Controlling path stretch",question)
            if len(calls)==1:
                return {"output":[{"type":"function_call","name":"search_web","call_id":"1","arguments":'{"query":"Controlling path stretch"}'}]}
            return {"output":[{"type":"message","content":[{"type":"output_text","text":"实际查到的论文。[1]"}]}]}
        with patch.object(web_search,"search",return_value=[{"title":"论文","url":"https://example.org/paper","snippet":"内容"}]):
            result=agent.answer(config,"fixture",history,"test",relay,allow_web=True,review=False,activity=events.append)
        self.assertEqual(result["answer"],"实际查到的论文。[1]")
        self.assertTrue(any(event.get("status")=="succeeded" and event.get("sources") for event in events))
        self.assertTrue(any(event["kind"]=="recheck" for event in events))


if __name__ == "__main__":
    unittest.main()
