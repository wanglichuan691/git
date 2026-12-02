#pragma once

#include <functional>
#include <string>
#include <unordered_map>
#include <vector>

#include "request.h"
#include "response.h"

namespace td {

// 请求上下文：路径参数 + 中间件向下游传递的属性（如认证后的用户 ID）
struct Context {
    std::unordered_map<std::string, std::string> path_params;
    std::unordered_map<std::string, std::string> attrs;

    std::string param(const std::string& name) const {
        auto it = path_params.find(name);
        return it == path_params.end() ? std::string() : it->second;
    }
    std::string attr(const std::string& name) const {
        auto it = attrs.find(name);
        return it == attrs.end() ? std::string() : it->second;
    }
};

using Handler = std::function<HttpResponse(const HttpRequest&, Context&)>;

// 中间件：返回 true 继续向后执行；返回 false 中断并直接使用 out 作为响应
// （例如认证失败时写入 401）。
using Middleware = std::function<bool(const HttpRequest&, Context&, HttpResponse& out)>;

// REST 路由器：按 方法 + 路径模板 分发。
// 路径模板支持 {name} 参数段，如 "/api/files/{id}"。
// 路径匹配但方法不匹配时自动返回 405（并带 Allow 头）。
class Router {
public:
    void add(HttpMethod method, const std::string& pattern, Handler handler);

    // 注册全局中间件，按注册顺序执行。
    void use(Middleware mw) { middlewares_.push_back(std::move(mw)); }

    // 所有路由都不命中时的兜底处理（如静态文件）；未设置则回 404。
    void set_fallback(Handler fallback) { fallback_ = std::move(fallback); }

    HttpResponse dispatch(const HttpRequest& req) const;

private:
    struct Route {
        HttpMethod method;
        std::vector<std::string> segments;  // "{id}" 形式的是参数段
        Handler handler;
    };

    static std::vector<std::string> split(const std::string& path);
    // 匹配成功时填充 ctx.path_params。
    static bool match(const Route& route, const std::string& path, Context& ctx);

    std::vector<Route> routes_;
    std::vector<Middleware> middlewares_;
    Handler fallback_;
};

}  // namespace td
