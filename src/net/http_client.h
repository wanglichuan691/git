#pragma once

#include <optional>
#include <string>

namespace td {

struct HttpClientResult {
    int status = 0;
    std::string body;
};

// 极简阻塞式 HTTP 客户端：仅供 worker 线程调用内部服务（Python AI）。
// 支持 http://host:port/path，超时返回 nullopt。
// 刻意不追求通用性：单请求单连接、只支持 Content-Length 响应。
std::optional<HttpClientResult> http_post_json(const std::string& url, const std::string& body,
                                               const std::string& service_token,
                                               int timeout_ms = 5000);

}  // namespace td
