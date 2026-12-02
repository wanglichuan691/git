#include "http/router.h"
#include <cassert>
#include <iostream>
using namespace td;

static HttpRequest req(const std::string& method, const std::string& path) {
    HttpRequest r;
    r.method = http_method_from_string(method);
    r.path = path;
    r.version = "HTTP/1.1";
    return r;
}

int main() {
    Router router;
    router.add(HttpMethod::kGet, "/api/files", [](const HttpRequest&, Context&) {
        return HttpResponse::json(200, "{\"list\":[]}");
    });
    router.add(HttpMethod::kGet, "/api/files/{id}", [](const HttpRequest&, Context& ctx) {
        return HttpResponse::json(200, "{\"id\":\"" + ctx.param("id") + "\"}");
    });
    router.add(HttpMethod::kDelete, "/api/files/{id}", [](const HttpRequest&, Context&) {
        return HttpResponse::json(200, "{\"deleted\":true}");
    });

    // 1) 静态路由
    assert(router.dispatch(req("GET", "/api/files")).status == 200);
    // 2) 路径参数提取
    {
        auto r = router.dispatch(req("GET", "/api/files/42"));
        assert(r.status == 200);
        assert(r.body == "{\"id\":\"42\"}");
    }
    // 3) 同路径不同方法
    assert(router.dispatch(req("DELETE", "/api/files/42")).status == 200);
    // 4) 404：路径不存在；段数不同也不匹配
    assert(router.dispatch(req("GET", "/nope")).status == 404);
    assert(router.dispatch(req("GET", "/api/files/1/extra")).status == 404);
    // 5) 405：路径命中但方法不允许，且带 Allow 头
    {
        auto r = router.dispatch(req("POST", "/api/files"));
        assert(r.status == 405);
        assert(r.headers["Allow"] == "GET");
    }
    // 6) 中间件：按序执行、可写属性、可中断
    {
        Router r2;
        std::vector<std::string> order;
        r2.use([&](const HttpRequest&, Context& ctx, HttpResponse&) {
            order.push_back("auth");
            ctx.attrs["uid"] = "7";
            return true;
        });
        r2.use([&](const HttpRequest&, Context&, HttpResponse&) {
            order.push_back("log");
            return true;
        });
        r2.add(HttpMethod::kGet, "/me", [](const HttpRequest&, Context& ctx) {
            return HttpResponse::text(200, "uid=" + ctx.attr("uid"));
        });
        auto resp = r2.dispatch(req("GET", "/me"));
        assert(resp.body == "uid=7");
        assert((order == std::vector<std::string>{"auth", "log"}));

        Router r3;
        r3.use([](const HttpRequest&, Context&, HttpResponse& out) {
            out = HttpResponse::error(401, "unauthorized");
            return false;
        });
        bool handler_called = false;
        r3.add(HttpMethod::kGet, "/me", [&](const HttpRequest&, Context&) {
            handler_called = true;
            return HttpResponse::text(200, "x");
        });
        assert(r3.dispatch(req("GET", "/me")).status == 401);
        assert(!handler_called);
    }
    std::cout << "ALL ROUTER SMOKE TESTS PASSED" << std::endl;
}
