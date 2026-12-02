#include "request.h"

#include <cctype>
#include <cstdio>

namespace td {

HttpMethod http_method_from_string(const std::string& s) {
    if (s == "GET") return HttpMethod::kGet;
    if (s == "POST") return HttpMethod::kPost;
    if (s == "PUT") return HttpMethod::kPut;
    if (s == "DELETE") return HttpMethod::kDelete;
    if (s == "HEAD") return HttpMethod::kHead;
    if (s == "PATCH") return HttpMethod::kPatch;
    if (s == "OPTIONS") return HttpMethod::kOptions;
    return HttpMethod::kUnknown;
}

const char* http_method_to_string(HttpMethod m) {
    switch (m) {
        case HttpMethod::kGet: return "GET";
        case HttpMethod::kPost: return "POST";
        case HttpMethod::kPut: return "PUT";
        case HttpMethod::kDelete: return "DELETE";
        case HttpMethod::kHead: return "HEAD";
        case HttpMethod::kPatch: return "PATCH";
        case HttpMethod::kOptions: return "OPTIONS";
        case HttpMethod::kUnknown: return "UNKNOWN";
    }
    return "UNKNOWN";
}

std::size_t CaseInsensitiveHash::operator()(const std::string& s) const {
    std::size_t h = 5381;
    for (unsigned char c : s) {
        h = h * 33 + static_cast<unsigned char>(std::tolower(c));
    }
    return h;
}

bool CaseInsensitiveEqual::operator()(const std::string& a, const std::string& b) const {
    if (a.size() != b.size()) return false;
    for (std::size_t i = 0; i < a.size(); ++i) {
        if (std::tolower(static_cast<unsigned char>(a[i])) !=
            std::tolower(static_cast<unsigned char>(b[i]))) {
            return false;
        }
    }
    return true;
}

std::string HttpRequest::header(const std::string& name) const {
    auto it = headers.find(name);
    return it == headers.end() ? std::string() : it->second;
}

std::string HttpRequest::query_param(const std::string& name) const {
    auto it = query.find(name);
    return it == query.end() ? std::string() : it->second;
}

bool HttpRequest::keep_alive() const {
    std::string conn = header("Connection");
    for (auto& c : conn) {
        c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    }
    // 在（可能以逗号分隔的）值中做子串查找。
    bool has_close = conn.find("close") != std::string::npos;
    bool has_keep_alive = conn.find("keep-alive") != std::string::npos;
    if (version == "HTTP/1.0") {
        return has_keep_alive && !has_close;
    }
    return !has_close;
}

void HttpRequest::clear() {
    method = HttpMethod::kUnknown;
    path.clear();
    version.clear();
    headers.clear();
    query.clear();
    body.clear();
    spool_file.clear();
}

std::string url_decode(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    for (std::size_t i = 0; i < s.size(); ++i) {
        if (s[i] == '%' && i + 2 < s.size()) {
            auto hex = [](char c) -> int {
                if (c >= '0' && c <= '9') return c - '0';
                if (c >= 'a' && c <= 'f') return c - 'a' + 10;
                if (c >= 'A' && c <= 'F') return c - 'A' + 10;
                return -1;
            };
            int hi = hex(s[i + 1]), lo = hex(s[i + 2]);
            if (hi < 0 || lo < 0) {
                out += s[i];
                continue;
            }
            out += static_cast<char>(hi * 16 + lo);
            i += 2;
        } else {
            out += s[i];
        }
    }
    return out;
}

}  // namespace td
