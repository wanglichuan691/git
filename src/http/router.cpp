#include "router.h"

namespace td {

void Router::add(HttpMethod method, const std::string& pattern, Handler handler) {
    routes_.push_back(Route{method, split(pattern), std::move(handler)});
}

std::vector<std::string> Router::split(const std::string& path) {
    std::vector<std::string> segs;
    std::size_t i = 0;
    while (i < path.size()) {
        auto slash = path.find('/', i);
        if (slash == std::string::npos) slash = path.size();
        if (slash > i) {  // 跳过空段（连续的 "/"）
            segs.push_back(path.substr(i, slash - i));
        }
        i = slash + 1;
    }
    return segs;
}

bool Router::match(const Route& route, const std::string& path, Context& ctx) {
    auto segs = split(path);
    if (segs.size() != route.segments.size()) {
        return false;
    }
    Context tmp;
    for (std::size_t i = 0; i < segs.size(); ++i) {
        const std::string& pat = route.segments[i];
        if (pat.size() > 2 && pat.front() == '{' && pat.back() == '}') {
            // 参数段：{id} -> path_params["id"]
            tmp.path_params[pat.substr(1, pat.size() - 2)] = segs[i];
        } else if (pat != segs[i]) {
            return false;
        }
    }
    ctx.path_params = std::move(tmp.path_params);
    return true;
}

HttpResponse Router::dispatch(const HttpRequest& req) const {
    Context ctx;
    const Route* target = nullptr;
    bool path_hit = false;
    std::string allow;

    for (const auto& route : routes_) {
        Context candidate;
        if (!match(route, req.path, candidate)) {
            continue;
        }
        path_hit = true;
        if (route.method == req.method) {
            target = &route;
            ctx = std::move(candidate);
            break;
        }
        // 路径命中但方法不匹配：收集 Allow 头
        if (!allow.empty()) allow += ", ";
        allow += http_method_to_string(route.method);
    }

    if (!path_hit) {
        if (fallback_) {
            Context empty_ctx;
            return fallback_(req, empty_ctx);
        }
        return HttpResponse::error(404, "not found");
    }
    if (!target) {
        auto resp = HttpResponse::error(405, "method not allowed");
        resp.headers["Allow"] = allow;
        return resp;
    }

    for (const auto& mw : middlewares_) {
        HttpResponse early;
        if (!mw(req, ctx, early)) {
            return early;  // 中间件中断（如 401/429）
        }
    }
    return target->handler(req, ctx);
}

}  // namespace td
