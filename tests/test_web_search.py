import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request

from ai_service.model import conversations, state, web_search


class WebSearchTests(unittest.TestCase):
    def test_lite_extracts_direct_links_and_rejects_unsafe_results(self):
        page = """
            <a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.example.org%2Frelease%23top&amp;rut=x">
                Python 最新版 &amp; notes</a>
            <td class="result-snippet">Release <strong>facts</strong>.</td>
            <a class="result-link" href="https://docs.example.org/release">Duplicate</a>
            <td class="result-snippet">Another search result for the same page.</td>
            <a class="result-link" href="javascript:alert(1)">Unsafe</a>
            <td class="result-snippet">This should never become a citation.</td>
            <a class="result-link" href="http://127.0.0.1:9000">Local</a>
            <td class="result-snippet">This should never become a citation either.</td>
        """.encode()
        with patch.object(web_search, "_read", return_value=page) as read:
            results = web_search.search("Python 最新版")
        self.assertEqual(results, [{"id": 1, "title": "Python 最新版 & notes", "url": "https://docs.example.org/release",
                                   "snippet": "Release facts."}])
        self.assertIn("q=Python+", read.call_args.args[0])

    def test_brave_caps_results_and_requires_a_key(self):
        rows = [{"title": f"<b>Release notes</b> {i}", "url": f"https://docs.example.org/{i}", "description": "x" * 700}
                for i in range(7)]
        body = json.dumps({"web": {"results": rows}}).encode()
        with patch.object(web_search, "_read", return_value=body) as read:
            with self.assertRaises(web_search.SearchError):
                web_search.search("release notes", "brave")
            read.assert_not_called()
            results = web_search.search("release notes", "brave", "sample-key")
        self.assertEqual(len(results), 4)
        self.assertEqual(results[0]["title"], "Release notes 0")
        self.assertEqual(len(results[0]["snippet"]), 500)
        self.assertEqual(read.call_args.args[1]["X-Subscription-Token"], "sample-key")
        self.assertNotIn("sample-key", read.call_args.args[0])

    def test_missing_results_do_not_create_an_answer(self):
        with patch.object(web_search, "_read", return_value=b"<html>No results</html>"):
            with self.assertRaisesRegex(web_search.SearchError, "暂未找到"):
                web_search.search("unavailable")

    def test_auto_falls_back_to_bing_rss(self):
        rss = b"""<rss><channel><item><title>Release notes</title>
            <link>https://docs.example.org/release</link>
            <description>Published &lt;b&gt;today&lt;/b&gt;.</description></item></channel></rss>"""
        with patch.object(web_search, "_read", side_effect=[OSError("unreachable"), rss]) as read:
            results = web_search.search("release notes")
        self.assertEqual(read.call_count, 2)
        self.assertTrue(read.call_args.args[0].startswith("https://www.bing.com/search?"))
        self.assertEqual(results[0]["snippet"], "Published today.")

    def test_conversational_search_discards_unrelated_title_matches(self):
        rss = """<rss><channel>
            <item><title>如果，电影百科</title><link>https://example.org/movie</link>
                <description>电影评论与介绍。</description></item>
            <item><title>重庆市文化馆展览公告</title><link>https://example.org/events</link>
                <description>本周重庆展览信息。</description></item>
            </channel></rss>""".encode()
        with patch.object(web_search, "_read", return_value=rss) as read:
            sources = web_search.search("如果我在重庆，今天有哪些展览可以看吗？", "bing")
        self.assertNotIn("如果", read.call_args.args[0])
        self.assertEqual([source["url"] for source in sources], ["https://example.org/events"])

    def test_bing_can_redirect_only_to_its_regional_search_endpoint(self):
        handler = web_search._SearchRedirects()
        source = Request("https://www.bing.com/search?q=notes&format=rss")
        region = "https://cn.bing.com/search?q=notes&format=rss"
        self.assertEqual(handler.redirect_request(source, None, 302, "", {}, region).full_url, region)
        self.assertIsNone(handler.redirect_request(source, None, 302, "", {}, "https://other.example.org/search"))
        brave = Request("https://api.search.brave.com/res/v1/web/search")
        self.assertIsNone(handler.redirect_request(brave, None, 302, "", {}, region))

    def test_citations_are_persisted_and_search_history_excludes_file_answers(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(state, "DB", Path(folder) / "chat.db"):
            cid = conversations.create_conversation(1)["id"]
            links = [{"id": 1, "title": "Release", "url": "https://docs.example.org/release"}]
            document = {"file_id": 12, "filename": "private.txt", "sources": []}
            conversations.append_turn(1, cid, "private question", "private answer", "file_qa", document=document)
            conversations.append_turn(1, cid, "latest release", "public answer [1]", "web", web_sources=links)
            saved = conversations.get_conversation(1, cid)
            self.assertEqual(saved["turns"][1]["web_sources"], links)
            history = conversations.model_context(saved, "now?", web_sources=links)
            self.assertIn("public answer [1]", str(history))
            self.assertNotIn("private answer", str(history))


if __name__ == "__main__":
    unittest.main()
