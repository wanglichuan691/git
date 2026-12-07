import json
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.request import Request

from ai_service.model import books, conversations, state, web_search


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

    def test_fetch_reads_public_page_text_without_scripts(self):
        response = MagicMock()
        response.status = 200
        response.geturl.return_value = "https://example.org/article"
        response.headers.get_content_type.return_value = "text/html"
        response.headers.get_content_charset.return_value = "utf-8"
        response.read.return_value = (
            "<html><head><title>周末活动</title><script>ignore this</script></head>"
            "<body><p>周日九点开放。</p><style>also ignore</style></body></html>"
        ).encode()
        connection = MagicMock()
        with patch.object(web_search, "_open_public", return_value=(connection, response)) as open_url:
            result = web_search.fetch("https://example.org/article")
        self.assertEqual(result["title"], "周末活动")
        self.assertIn("周日九点开放", result["text"])
        self.assertNotIn("ignore", result["text"])
        self.assertEqual(result["sources"][0]["url"], "https://example.org/article")
        with self.assertRaises(web_search.SearchError):
            web_search.fetch("http://127.0.0.1:8000/healthz")
        self.assertEqual(open_url.call_count, 1)
        connection.close.assert_called_once()

    def test_fetch_rejects_private_dns_and_checks_redirect_targets(self):
        with patch.object(web_search.socket, "getaddrinfo", return_value=[
            (2, 1, 6, "", ("127.0.0.1", 443)),
        ]):
            with self.assertRaisesRegex(web_search.SearchError, "非公网地址"):
                web_search._global_address(web_search.urlsplit("https://example.org"))

        redirected = MagicMock()
        redirected.status = 302
        redirected.headers.get.return_value = "http://127.0.0.1/private"
        with patch.object(web_search, "_open_public", return_value=(MagicMock(), redirected)) as open_url:
            with self.assertRaises(web_search.SearchError):
                web_search.fetch("https://example.org/start")
        open_url.assert_called_once_with("https://example.org/start")

    def test_dynamic_page_metadata_is_labeled_and_never_claimed_as_full_body(self):
        response=MagicMock()
        response.status=200
        response.headers.get_content_type.return_value="text/html"
        response.headers.get_content_charset.return_value="utf-8"
        response.read.return_value=(
            '<html><head><title>游戏官网</title><meta name="description" content="官方招募进行中">'
            '<meta property="og:description" content="官方招募进行中"></head>'
            '<body><div id="app"></div><script>private_script_text()</script></body></html>'
        ).encode()
        with patch.object(web_search,"_open_public",return_value=(MagicMock(),response)):
            result=web_search.fetch("https://example.org/game")
        self.assertEqual(result["content_kind"],"metadata")
        self.assertIn("未取得完整正文",result["text"])
        self.assertIn("官方招募进行中",result["text"])
        self.assertEqual(result["text"].count("官方招募进行中"),1)
        self.assertNotIn("private_script_text",result["text"])
        self.assertIn("未取得完整正文",result["sources"][0]["snippet"])

    def test_script_only_page_reports_why_no_body_was_read(self):
        response=MagicMock()
        response.status=200
        response.headers.get_content_type.return_value="text/html"
        response.headers.get_content_charset.return_value="utf-8"
        response.read.return_value=b'<html><title>Game</title><div id="app"></div><script>load()</script></html>'
        with patch.object(web_search,"_open_public",return_value=(MagicMock(),response)):
            with self.assertRaisesRegex(web_search.SearchError,"JavaScript"):
                web_search.fetch("https://example.org/game")

    def test_redirect_is_followed_with_a_new_validated_connection(self):
        first = MagicMock()
        first.status = 302
        first.headers.get.return_value = "/article"
        second = MagicMock()
        second.status = 200
        second.headers.get_content_type.return_value = "text/plain"
        second.headers.get_content_charset.return_value = "utf-8"
        second.read.return_value = "正文".encode()
        calls = []

        def open_public(url):
            calls.append(url)
            return MagicMock(), first if len(calls) == 1 else second

        with patch.object(web_search, "_open_public", side_effect=open_public):
            result = web_search.fetch("https://example.org/start")
        self.assertEqual(calls, ["https://example.org/start", "https://example.org/article"])
        self.assertEqual(result["url"], "https://example.org/article")

    def test_open_public_pins_the_validated_address(self):
        connection = MagicMock()
        with (patch.object(web_search, "_global_address", return_value=("93.184.216.34", 443)),
              patch.object(web_search, "_PinnedHTTPSConnection", return_value=connection) as connection_type):
            web_search._open_public("https://example.org/path?q=1")
        connection_type.assert_called_once_with("example.org", "93.184.216.34", 443, 10)
        connection.request.assert_called_once()
        self.assertEqual(connection.request.call_args.args[1], "/path?q=1")

    def test_https_pins_the_address_and_uses_a_verified_tls_context_with_hostname(self):
        context=ssl.create_default_context()
        raw_socket, tls_socket=MagicMock(), MagicMock()
        with (patch.object(web_search.ssl,"create_default_context",return_value=context),
              patch.object(web_search.socket,"create_connection",return_value=raw_socket) as connect,
              patch.object(context,"wrap_socket",return_value=tls_socket) as wrap):
            connection=web_search._PinnedHTTPSConnection("example.org","93.184.216.34",443,10)
            connection.connect()
            self.assertEqual(context.verify_mode,ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)
            connect.assert_called_once_with(("93.184.216.34",443),10,None)
            wrap.assert_called_once_with(raw_socket,server_hostname="example.org")
            self.assertIs(connection.sock,tls_socket)
            connection.close()

    def test_https_handshake_failure_closes_the_socket(self):
        context=ssl.create_default_context()
        raw_socket=MagicMock()
        with (patch.object(web_search.ssl,"create_default_context",return_value=context),
              patch.object(web_search.socket,"create_connection",return_value=raw_socket),
              patch.object(context,"wrap_socket",side_effect=ssl.SSLError("handshake failed"))):
            connection=web_search._PinnedHTTPSConnection("example.org","93.184.216.34",443,10)
            with self.assertRaises(ssl.SSLError):
                connection.connect()
            raw_socket.close.assert_called_once()
            self.assertIsNone(connection.sock)

    def test_response_failure_closes_the_connection(self):
        connection=MagicMock()
        connection.getresponse.side_effect=OSError("connection closed")
        with (patch.object(web_search,"_global_address",return_value=("93.184.216.34",443)),
              patch.object(web_search,"_PinnedHTTPSConnection",return_value=connection)):
            with self.assertRaises(OSError):
                web_search._open_public("https://example.org/article")
        connection.close.assert_called_once()

    def test_book_search_returns_catalog_sources(self):
        payload = {"docs": [{
            "key": "/works/OL1W", "title": "示例科幻小说", "author_name": ["作者甲"],
            "first_publish_year": 2020, "edition_count": 4,
        }]}
        with patch.object(web_search, "get_json", return_value=payload) as get_json:
            result = books.search("科幻")
        self.assertEqual(result["books"][0]["author"], "作者甲")
        self.assertEqual(result["sources"][0]["url"], "https://openlibrary.org/works/OL1W")
        self.assertEqual(get_json.call_args.args[1]["q"], "科幻")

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
