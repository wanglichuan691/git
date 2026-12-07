"""Compatibility checks for the async relay's HTTP boundaries."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import anyio
import httpx

from ai_service.model import relay_http, relay_stream


class RelayHTTPTests(unittest.TestCase):
    def request(self, respond, path="/chat/completions", **options):
        client = httpx.AsyncClient

        def make_client(**kwargs):
            return client(transport=httpx.MockTransport(respond), **kwargs)

        async def run():
            return await relay_http.request(SimpleNamespace(api_key="fixture"), "https://relay.example/v1",
                                            path, {"stream": True}, max_bytes=1024, timeout=3, **options)

        with patch.object(relay_http.httpx, "AsyncClient", side_effect=make_client):
            return anyio.run(run)

    def test_explicit_http_failure_keeps_status_and_bounded_body(self):
        def respond(request):
            return httpx.Response(422, content=b"unsupported tool format" + b"x" * 9000)

        with self.assertRaises(HTTPError) as raised:
            self.request(respond)
        self.assertEqual(raised.exception.code, 422)
        body = raised.exception.read()
        self.assertTrue(body.startswith(b"unsupported tool format"))
        self.assertEqual(len(body), 8192)

    def test_redirect_is_rejected_without_sending_credentials_to_the_target(self):
        calls = []

        def respond(request):
            calls.append(str(request.url))
            return httpx.Response(302, headers={"Location": "https://other.example/collect"})

        with self.assertRaises(HTTPError) as raised:
            self.request(respond)
        self.assertEqual(raised.exception.code, 302)
        self.assertEqual(calls, ["https://relay.example/v1/chat/completions"])

    def test_transport_failure_distinguishes_connection_from_truncated_body(self):
        def disconnected(request):
            raise httpx.ConnectError("fixture connection failure", request=request)

        with self.assertRaises(URLError):
            self.request(disconnected)

        class BrokenBody(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
                raise httpx.ReadError("fixture body disconnected")

        visible = []
        with self.assertRaises(relay_stream.IncompleteStream):
            self.request(lambda request: httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                                        stream=BrokenBody()), on_delta=visible.append)
        self.assertEqual(visible, ["partial"])
