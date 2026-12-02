#include "http/parser.h"
#include "http/response.h"
#include <cassert>
#include <cstring>
#include <iostream>
using namespace td;

static void feed_all(HttpParser& p, std::string_view data, HttpParser::Result expect) {
    std::size_t consumed = 0;
    auto r = p.feed(data, consumed);
    assert(r == expect);
    assert(consumed == data.size());
}

int main() {
    // 1) request split byte-by-byte (半包)
    {
        HttpParser p;
        std::string raw = "GET /files/a%20b.txt?x=1&y=hello+world HTTP/1.1\r\nHost: ex.com\r\n\r\n";
        HttpParser::Result r = HttpParser::Result::kNeedMore;
        for (char c : raw) {
            std::size_t n;
            r = p.feed(std::string_view(&c, 1), n);
        }
        assert(r == HttpParser::Result::kComplete);
        assert(p.request().method == HttpMethod::kGet);
        assert(p.request().path == "/files/a b.txt");
        assert(p.request().query_param("y") == "hello world");
        assert(p.request().header("host") == "ex.com");  // case-insensitive
        assert(p.request().keep_alive());
    }
    // 2) pipelined: two requests in one buffer (粘包)
    {
        HttpParser p;
        std::string raw = "GET /a HTTP/1.1\r\n\r\nGET /b HTTP/1.1\r\n\r\n";
        std::size_t consumed = 0;
        assert(p.feed(raw, consumed) == HttpParser::Result::kComplete);
        assert(p.request().path == "/a");
        assert(consumed == 19);  // only first request consumed
        p.reset();
        assert(p.feed(raw.substr(consumed), consumed) == HttpParser::Result::kComplete);
        assert(p.request().path == "/b");
    }
    // 3) POST body split across feeds
    {
        HttpParser p;
        std::string head = "POST /api/login HTTP/1.1\r\nContent-Length: 11\r\n\r\n";
        feed_all(p, head, HttpParser::Result::kNeedMore);
        feed_all(p, "hello", HttpParser::Result::kNeedMore);
        feed_all(p, " world", HttpParser::Result::kComplete);
        assert(p.request().body == "hello world");
    }
    // 4) streaming sink installed via on_headers; body never buffered
    {
        HttpParser p;
        std::string collected;
        p.set_on_headers([&](const HttpRequest& req) {
            if (req.path == "/upload") {
                p.set_body_sink([&](std::string_view chunk) {
                    collected += chunk;
                    return true;
                });
            }
            return true;  // 新接口：false 表示头部阶段拒绝
        });
        std::string raw = "POST /upload HTTP/1.1\r\nContent-Length: 10\r\n\r\n0123456789";
        feed_all(p, raw, HttpParser::Result::kComplete);
        assert(collected == "0123456789");
        assert(p.request().body.empty());
    }
    // 5) keep-alive rules
    {
        HttpParser p;
        feed_all(p, "GET / HTTP/1.1\r\nConnection: close\r\n\r\n", HttpParser::Result::kComplete);
        assert(!p.request().keep_alive());
        p.reset();
        feed_all(p, "GET / HTTP/1.0\r\n\r\n", HttpParser::Result::kComplete);
        assert(!p.request().keep_alive());
        p.reset();
        feed_all(p, "GET / HTTP/1.0\r\nConnection: keep-alive\r\n\r\n", HttpParser::Result::kComplete);
        assert(p.request().keep_alive());
    }
    // 6) malformed: bad Content-Length, unknown method, oversized headers
    {
        HttpParser p;
        std::size_t n;
        assert(p.feed("POST / HTTP/1.1\r\nContent-Length: 12x\r\n\r\n", n) == HttpParser::Result::kError);
        p.reset();
        assert(p.feed("FOO / HTTP/1.1\r\n\r\n", n) == HttpParser::Result::kError);
        p.reset();
        std::string big = "GET / HTTP/1.1\r\nX: " + std::string(20000, 'a') + "\r\n\r\n";
        assert(p.feed(big, n) == HttpParser::Result::kError);  // consumed undefined on error
        p.reset();
        // body over default cap (16MB) without sink -> error
        assert(p.feed("POST /u HTTP/1.1\r\nContent-Length: 20000000\r\n\r\n", n) == HttpParser::Result::kError);
    }
    // 7) response serialize
    {
        auto r = HttpResponse::error(404, "not found");
        r.keep_alive = false;
        std::string s = r.serialize();
        assert(s.find("HTTP/1.1 404 Not Found\r\n") == 0);
        assert(s.find("Connection: close\r\n") != std::string::npos);
        assert(s.find("Content-Length: 21\r\n") != std::string::npos);
        assert(s.find("{\"error\":\"not found\"}") != std::string::npos);
    }
    std::cout << "ALL HTTP SMOKE TESTS PASSED" << std::endl;
}
