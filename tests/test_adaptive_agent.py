import json
import ast
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from ai_service.model import agent, model_transport, relay_stream, taskflow, weather, web_search


def calls(*items):
    return {"output":[{"type":"function_call", "call_id":str(i), "name":name,
                       "arguments":json.dumps(arguments,ensure_ascii=False)}
                      for i,(name,arguments) in enumerate(items)]}


def message(text):
    return {"output":[{"type":"message","content":[{"type":"output_text","text":text}]}]}


def outline(summary="先核对公开资料", needed=()):
    return {"goal":"回答当前问题", "summary":summary,
            "steps":[{"title":"核实资料", "status":"active"},{"title":"根据证据回答", "status":"pending"}],
            "needed_tools":list(needed)}


class AdaptiveAgentTests(unittest.TestCase):
    def setUp(self):
        self.config=SimpleNamespace(api_format="responses",web_search_provider="auto",web_search_api_key="",
                                    model_options={"glm-5.3-flash":{"api_format":"responses"}})

    def test_metadata_causes_an_observation_and_the_model_can_change_its_plan_and_query(self):
        requests,events=[],[]
        first={"title":"官网","url":"https://example.org/game","snippet":"游戏介绍"}
        announcement={"title":"官方公告","url":"https://example.org/notice","snippet":"官方说明具体玩法"}
        def relay(config,path,body,**kwargs):
            requests.append(body)
            if len(requests)==1:
                return calls(("update_plan",outline()),("search_web",{"query":"游戏 官方资料"}))
            if len(requests)==2:
                return calls(("read_webpage",{"url":first["url"]}))
            if len(requests)==3:
                self.assertIn("agent_observation",str(body["input"]))
                self.assertIn("未取得完整正文",str(body["input"]))
                return calls(("update_plan",outline("官网只有简介，改查官方玩法公告")),
                             ("search_web",{"query":"游戏 官方 玩法 公告"}))
            return message("根据官方公告，玩法如下。[2]")
        with (patch.object(web_search,"search",side_effect=[[first],[announcement]]) as search,
              patch.object(web_search,"fetch",return_value={"content_kind":"metadata","text":"未取得完整正文，仅有简介", "sources":[first]})):
            result=agent.answer(self.config,"fixture",[{"role":"user","content":"查一下游戏的具体玩法"}],"test",relay,
                                review=False,activity=events.append)
        self.assertEqual(len(requests),4)
        self.assertEqual(search.call_count,2)
        self.assertTrue(any(e["kind"]=="plan" and e["title"]=="调整计划" for e in events))
        self.assertTrue(any(e["kind"]=="observation" and "尚未取得完整正文" in e["summary"] for e in events))
        self.assertEqual(result["web_sources"][0]["url"],announcement["url"])

    def test_model_can_request_a_permitted_tool_missing_from_the_initial_keyword_plan(self):
        requests=[]
        history=[{"role":"user","content":"我在上海"},{"role":"assistant","content":"知道了"},
                 {"role":"user","content":"那出门穿啥"}]
        def relay(config,path,body,**kwargs):
            requests.append(body)
            names={item["name"] for item in body.get("tools",[])}
            if len(requests)==1:
                self.assertEqual(names,{"update_plan"})
                return calls(("update_plan",outline("穿衣建议取决于当地气温，先查天气",("get_weather",))))
            if len(requests)==2:
                self.assertIn("get_weather",names)
                return calls(("get_weather",{"city":"上海"}))
            return message("气温 8 度，穿外套。[1]")
        with patch.object(weather,"forecast",return_value={"city":"上海","min_temperature_c":8,
             "sources":[{"title":"上海预报","url":"https://example.org/weather"}]}) as forecast:
            result=agent.answer(self.config,"fixture",history,"test",relay,review=False)
        forecast.assert_called_once_with("上海",0,"all")
        self.assertIn("外套",result["answer"])

    def test_plan_cannot_open_web_tools_without_user_web_permission(self):
        requests=[]
        def relay(config,path,body,**kwargs):
            requests.append(body)
            if len(requests)==1:
                return calls(("update_plan",outline(needed=("search_web",))))
            self.assertIn("未开放",str(body["input"]))
            self.assertNotIn("search_web",{item["name"] for item in body.get("tools",[])})
            return message("当前没有开启联网，不能确认实时资料。")
        with patch.object(web_search,"search") as search:
            result=agent.answer(self.config,"fixture",[{"role":"user","content":"查实时新闻"}],"test",relay,
                                allow_web=False,review=False)
        search.assert_not_called()
        self.assertIn("没有开启联网",result["answer"])

    def test_plan_updates_do_not_spend_the_four_actual_tool_calls(self):
        requests=[]
        def relay(config,path,body,**kwargs):
            requests.append(body)
            if len(requests)==1:
                return calls(("update_plan",outline()),*(("search_web",{"query":f"不同来源 {i}"}) for i in range(4)))
            self.assertNotIn("tools",body)
            return message("根据资料回答。[1]")
        with patch.object(web_search,"search",return_value=[{"title":"资料","url":"https://example.org/source","snippet":"已取得资料"}]) as search:
            agent.answer(self.config,"fixture",[{"role":"user","content":"查几份资料"}],"test",relay,review=False)
        self.assertEqual(search.call_count,4)
        self.assertEqual(len(requests),2)

    def test_plan_loop_is_bounded_and_cannot_request_memory_permissions(self):
        with self.assertRaises(ValueError):
            taskflow.parse_outline(outline(needed=("forget_memory",)))
        with self.assertRaises(ValueError):
            taskflow.parse_outline({**outline(),"goal":"x"*161})
        with self.assertRaises(ValueError):
            taskflow.parse_outline({**outline(),"steps":[{"title":"无效步骤","status":[]}]})
        requests,events=[],[]
        def relay(config,path,body,**kwargs):
            requests.append(body)
            if len(requests)==1:
                return calls(*(("update_plan",outline()) for _ in range(4)))
            self.assertIn("计划调整次数已用完",str(body["input"]))
            return message("现在直接回答。")
        agent.answer(self.config,"fixture",[{"role":"user","content":"聊聊"}],"test",relay,
                     allow_web=False,review=False,activity=events.append)
        self.assertEqual(len([event for event in events if event["title"] in ("制定计划","调整计划")]),3)

    def test_code_request_can_answer_without_a_separate_plan_in_both_api_formats(self):
        for mode in ("responses","chat_completions"):
            with self.subTest(mode=mode):
                config=SimpleNamespace(api_format=mode,web_search_provider="auto",web_search_api_key="",
                                       model_options={"glm-5.3-flash":{"api_format":mode}})
                requests,events=[],[]
                def relay(config,path,body,**kwargs):
                    requests.append(body)
                    self.assertNotIn("tool_choice",body)
                    self.assertTrue(body["stream"])
                    self.assertEqual(body.get("max_output_tokens",body.get("max_tokens")),4096)
                    if mode=="responses":
                        self.assertEqual(body["reasoning"],{"effort":"low"})
                    else:
                        self.assertEqual(body["reasoning_effort"],"low")
                    return message("完整代码。") if mode=="responses" else {"choices":[{"message":{"content":"完整代码。"}}]}
                result=agent.answer(config,"glm-5.3-flash",[{"role":"user","content":"帮我写一个动态旋转的圣诞树的代码，用python实现"}],"test",relay,
                                    allow_web=False,review=False,activity=events.append)
                self.assertEqual(result["answer"],"完整代码。")
                self.assertEqual(len(requests),1)
                self.assertIn("编写完整代码",str(events))

    def test_non_code_glm_request_preserves_the_smaller_generation_budget(self):
        def relay(config,path,body,**kwargs):
            self.assertTrue(body["stream"])
            self.assertEqual(body["max_output_tokens"],2048)
            return message("两种方案各有取舍。")
        result=agent.answer(self.config,"glm-5.3-flash",[{"role":"user","content":"比较这两个方案"}],"test",relay,
                            allow_web=False,review=False)
        self.assertIn("方案",result["answer"])

    def test_rejected_tool_format_retries_in_compatible_format_then_fetches_and_answers(self):
        now,requests,events=[0.0],[],[]
        source={"title":"官方公告","url":"https://example.org/official","snippet":"核实的内容"}
        def relay(config,path,body,**kwargs):
            requests.append(body)
            self.assertEqual(body["reasoning"],{"effort":"low"})
            if len(requests)==1:
                self.assertLessEqual(kwargs["timeout"],45)
                now[0]=25
                raise HTTPError("https://example.invalid",422,"unsupported tools",{},None)
            if len(requests)==2:
                self.assertNotIn("tools",body)
                self.assertLessEqual(kwargs["timeout"],20)
                now[0]=35
                return message('{"calls":[{"name":"search_web","arguments":{"query":"游戏 官方"}}]}')
            self.assertIn("核实的内容",str(body["input"]))
            now[0]=54
            return message('{"answer":"根据本轮公告重新核实。[1]"}')
        with (patch.object(agent,"time",SimpleNamespace(monotonic=lambda:now[0],time=lambda:0)),
              patch.object(web_search,"search",return_value=[source]) as search):
            result=agent.answer(self.config,"glm-5.3-flash",[{"role":"user","content":"查一下游戏出品方"}],"test",relay,
                                review=False,activity=events.append)
        search.assert_called_once()
        self.assertIn("重新核实",result["answer"])
        self.assertTrue(any(e["title"]=="调整请求方式" for e in events))

    def test_stalled_final_generation_is_never_restarted_from_scratch(self):
        requests=[]
        def relay(config,path,body,**kwargs):
            requests.append(body)
            kwargs["on_reasoning"]()
            raise model_transport.ConnectionIdle("silent connection")
        with self.assertRaises(agent.AgentError):
            agent.answer(self.config,"glm-5.3-flash",[{"role":"user","content":"用 Python 写代码"}],"test",relay,
                         allow_web=False,review=False,timeout_seconds=85)
        self.assertEqual(len(requests),1)

    def test_rejected_final_request_is_not_retried_as_tool_json(self):
        requests=[]
        def relay(config,path,body,**kwargs):
            requests.append(body)
            raise HTTPError("https://example.invalid",422,"fixture",{},None)
        with self.assertRaises(HTTPError):
            agent.answer(self.config,"glm-5.3-flash",[{"role":"user","content":"用 Python 写代码"}],"test",relay,
                         allow_web=False,review=False)
        self.assertEqual(len(requests),1)

    def test_repeated_plan_only_rounds_yield_to_execution_and_final_generation(self):
        requests=[]
        def relay(config,path,body,**kwargs):
            requests.append(body)
            if len(requests)==1:
                return calls(("update_plan",outline()))
            self.assertNotIn("update_plan",{item["name"] for item in body.get("tools",[])})
            return message("直接给出方案。")
        result=agent.answer(self.config,"glm-5.3-flash",[{"role":"user","content":"比较这两个方案"}],"test",relay,
                            allow_web=True,review=False)
        self.assertEqual(result["answer"],"直接给出方案。")
        self.assertEqual(len(requests),2)

    def test_python_indexes_do_not_trigger_a_second_generation_for_invalid_citations(self):
        requests=[]
        answer='数组 `points[2]` 表示一个元素。\n```python\npoints = [[1], [2], [3]]\nprint(points[1])\n```'
        def relay(config,path,body,**kwargs):
            requests.append(body)
            return message(answer)
        result=agent.answer(self.config,"glm-5.3-flash",[{"role":"user","content":"帮我写 Python 代码"}],"test",relay,
                            allow_web=False,review=False)
        self.assertEqual(result["answer"],answer)
        self.assertEqual(len(requests),1)
        self.assertEqual(taskflow.citation_ids(answer+'\n资料来源[4]'),{4})

    def test_interrupted_code_continues_from_the_last_character_and_blocks_late_chunks(self):
        requests,events,visible=[],[],[]
        prefix='完整代码：\n```python\nprint(list(range('
        suffix='6)))\n```\n运行 python tree.py。'
        old_callbacks=[]
        def relay(config,path,body,**kwargs):
            requests.append(body)
            if len(requests)==1:
                self.assertGreater(kwargs['timeout'],239)
                old_callbacks.append(kwargs['on_delta'])
                kwargs['on_delta'](prefix)
                raise TimeoutError
            self.assertEqual(body['input'][-2],{'role':'assistant','content':prefix})
            self.assertIn('最后一个字符',body['input'][-1]['content'])
            with self.assertRaises(model_transport.RequestCanceled):
                old_callbacks[0]('late chunk must be discarded')
            kwargs['on_delta'](suffix)
            return message(suffix)
        result=agent.answer(self.config,'glm-5.3-flash',[{'role':'user','content':'帮我写一个圣诞树的 Python 代码'}],
                            'test',relay,allow_web=False,review=False,timeout_seconds=240,
                            activity=events.append,on_partial=visible.append)
        self.assertEqual(result['answer'],prefix+suffix)
        self.assertEqual(''.join(visible),prefix+suffix)
        ast.parse(result['answer'].split('```python\n')[1].split('```')[0])
        self.assertTrue(any(e['title']=='从断点继续输出' for e in events))
        self.assertEqual(len(requests),2)

    def test_continuation_is_bounded_and_cancellation_never_starts_a_new_request(self):
        for cancel in (False,True):
            with self.subTest(cancel=cancel):
                requests=[]
                canceled=threading.Event()
                def relay(config,path,body,**kwargs):
                    requests.append(body)
                    kwargs['on_delta']('```python\nprint(')
                    if cancel:
                        canceled.set()
                        raise TimeoutError
                    raise relay_stream.IncompleteStream('connection ended')
                with self.assertRaises((agent.AgentError,relay_stream.StreamError)):
                    agent.answer(self.config,'glm-5.3-flash',[{'role':'user','content':'帮我写 Python 代码'}],
                                 'test',relay,allow_web=False,review=False,timeout_seconds=240,canceled=canceled)
                self.assertEqual(len(requests),1 if cancel else 2)

    def test_continuation_keeps_leading_indentation_and_newlines(self):
        requests=[]
        prefix='```python\nif True:\n'
        suffix='    print(1)\n```'
        def relay(config,path,body,**kwargs):
            requests.append(body)
            if len(requests)==1:
                kwargs['on_delta'](prefix)
                raise relay_stream.IncompleteStream('connection ended')
            return message(suffix)
        result=agent.answer(self.config,'glm-5.3-flash',[{'role':'user','content':'帮我写 Python 代码'}],
                            'test',relay,allow_web=False,review=False,timeout_seconds=240)
        self.assertEqual(result['answer'],prefix+suffix)
        ast.parse(result['answer'].split('```python\n')[1].split('```')[0])

    def test_failed_search_uses_reserved_final_budget_and_is_not_cached_as_evidence(self):
        now, requests = [0.0], []

        def relay(config, path, body, **kwargs):
            requests.append(body)
            if len(requests) == 1:
                return calls(("search_web", {"query": "游戏官方"}))
            self.assertNotIn("tools", body)
            self.assertIn("搜索服务暂不可用", str(body["input"]))
            self.assertIn("未能查证", body["instructions"])
            self.assertGreater(kwargs["timeout"], 110)
            return message("这次搜索失败，暂时无法确认出品方。")

        def failed_search(*args):
            now[0] = 68
            raise web_search.SearchError("搜索服务暂不可用")

        with (patch.object(agent, "time", SimpleNamespace(monotonic=lambda: now[0], time=lambda: 0)),
              patch.object(web_search, "search", side_effect=failed_search)):
            result = agent.answer(self.config, "glm-5.3-flash", [{"role": "user", "content": "查一下游戏出品方"}],
                                  "test", relay, review=False)
        self.assertEqual(len(requests), 2)
        self.assertIn("无法确认", result["answer"])
        self.assertEqual(result["web_evidence"], [])
        self.assertEqual(result["web_sources"], [])


if __name__=="__main__":
    unittest.main()
