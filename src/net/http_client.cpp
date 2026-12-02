#include "http_client.h"

#include <cerrno>
#include <cstring>
#include <netdb.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#include "core/log.h"

namespace td {

namespace {

// 解析 http://host[:port]/path
bool parse_url(const std::string& url, std::string& host, std::string& port,
               std::string& path) {
    const std::string prefix = "http://";
    if (url.compare(0, prefix.size(), prefix) != 0) return false;
    std::string rest = url.substr(prefix.size());
    auto slash = rest.find('/');
    std::string authority = slash == std::string::npos ? rest : rest.substr(0, slash);
    path = slash == std::string::npos ? "/" : rest.substr(slash);
    auto colon = authority.rfind(':');
    if (colon != std::string::npos) {
        host = authority.substr(0, colon);
        port = authority.substr(colon + 1);
    } else {
        host = authority;
        port = "80";
    }
    return !host.empty();
}

}  // namespace

std::optional<HttpClientResult> http_post_json(const std::string& url, const std::string& body,
                                               const std::string& service_token,
                                               int timeout_ms) {
    std::string host, port, path;
    if (!parse_url(url, host, port, path)) {
        LOG_WARN("内部 HTTP 客户端：URL 非法 %s", url.c_str());
        return std::nullopt;
    }

    addrinfo hints{};
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    addrinfo* res = nullptr;
    if (getaddrinfo(host.c_str(), port.c_str(), &hints, &res) != 0) {
        LOG_WARN("内部 HTTP 客户端：解析失败 %s", host.c_str());
        return std::nullopt;
    }
    int fd = -1;
    for (auto* p = res; p; p = p->ai_next) {
        fd = ::socket(p->ai_family, p->ai_socktype, p->ai_protocol);
        if (fd < 0) continue;
        timeval tv{timeout_ms / 1000, (timeout_ms % 1000) * 1000};
        ::setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        ::setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
        if (::connect(fd, p->ai_addr, p->ai_addrlen) == 0) break;
        ::close(fd);
        fd = -1;
    }
    freeaddrinfo(res);
    if (fd < 0) {
        LOG_WARN("内部 HTTP 客户端：连接失败 %s:%s", host.c_str(), port.c_str());
        return std::nullopt;
    }

    std::string req = "POST " + path + " HTTP/1.1\r\nHost: " + host + ":" + port +
                      "\r\nContent-Type: application/json\r\nContent-Length: " +
                      std::to_string(body.size()) + "\r\nConnection: close\r\n";
    if (!service_token.empty()) {
        req += "X-Service-Token: " + service_token + "\r\n";
    }
    req += "\r\n" + body;

    // 发送（阻塞 socket + 超时）
    std::size_t off = 0;
    bool ok = true;
    while (off < req.size()) {
        ssize_t n = ::send(fd, req.data() + off, req.size() - off, 0);
        if (n <= 0) {
            ok = false;
            break;
        }
        off += static_cast<std::size_t>(n);
    }

    // 读取整个响应（Connection: close，对端发完即关）
    std::string raw;
    if (ok) {
        char buf[8192];
        while (true) {
            ssize_t n = ::recv(fd, buf, sizeof(buf), 0);
            if (n <= 0) break;  // 0=对端关闭；<0=超时或错误
            raw.append(buf, static_cast<std::size_t>(n));
        }
    }
    ::close(fd);
    if (!ok || raw.empty()) {
        LOG_WARN("内部 HTTP 客户端：请求失败 %s", url.c_str());
        return std::nullopt;
    }

    // 解析状态行与 body（头部/body 以空行分隔）
    auto sp = raw.find(' ');
    auto eoh = raw.find("\r\n\r\n");
    if (sp == std::string::npos || eoh == std::string::npos) {
        return std::nullopt;
    }
    HttpClientResult result;
    result.status = std::atoi(raw.c_str() + sp + 1);
    result.body = raw.substr(eoh + 4);
    return result;
}

}  // namespace td
