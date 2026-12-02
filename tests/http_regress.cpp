#include "http/parser.h"
#include <cassert>
#include <iostream>
using namespace td;

int main() {
    // R1) consumed with leftover pending from a previous feed:
    // feed a partial request line, then (rest of req1 + all of req2).
    {
        HttpParser p;
        std::size_t n;
        std::string part1 = "GET /a HTT";
        assert(p.feed(part1, n) == HttpParser::Result::kNeedMore);
        assert(n == part1.size());
        std::string part2 = "P/1.1\r\n\r\nGET /b HTTP/1.1\r\n\r\n";
        assert(p.feed(part2, n) == HttpParser::Result::kComplete);
        assert(p.request().path == "/a");
        // "P/1.1\r\n\r\n" is 9 bytes; req2's 19 bytes must remain unconsumed.
        assert(n == 9);
        p.reset();
        assert(p.feed(part2.substr(9), n) == HttpParser::Result::kComplete);
        assert(p.request().path == "/b");
    }
    // R2) header count cap: 101 headers -> error
    {
        HttpParser p;
        std::string raw = "GET / HTTP/1.1\r\n";
        for (int i = 0; i < 101; ++i) raw += "X-H" + std::to_string(i) + ": v\r\n";
        raw += "\r\n";
        std::size_t n;
        assert(p.feed(raw, n) == HttpParser::Result::kError);
    }
    // R3) duplicate Content-Length (even identical values) -> error
    {
        HttpParser p;
        std::size_t n;
        assert(p.feed("POST / HTTP/1.1\r\nContent-Length: 5\r\nContent-Length: 5\r\n\r\n", n)
               == HttpParser::Result::kError);
    }
    // R4) Connection value is case-insensitive, token-based
    {
        HttpParser p;
        std::size_t n;
        assert(p.feed("GET / HTTP/1.0\r\nConnection: Keep-Alive\r\n\r\n", n) == HttpParser::Result::kComplete);
        assert(p.request().keep_alive());
        p.reset();
        assert(p.feed("GET / HTTP/1.1\r\nConnection: keep-alive, Close\r\n\r\n", n) == HttpParser::Result::kComplete);
        assert(!p.request().keep_alive());
    }
    std::cout << "ALL REGRESSION TESTS PASSED" << std::endl;
}
