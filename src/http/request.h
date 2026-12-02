#pragma once

#include <string>
#include <unordered_map>

namespace td {

enum class HttpMethod { kGet, kPost, kPut, kDelete, kHead, kPatch, kOptions, kUnknown };

HttpMethod http_method_from_string(const std::string& s);
const char* http_method_to_string(HttpMethod m);

struct CaseInsensitiveHash {
    std::size_t operator()(const std::string& s) const;
};
struct CaseInsensitiveEqual {
    bool operator()(const std::string& a, const std::string& b) const;
};

template <typename V>
using CiMap = std::unordered_map<std::string, V, CaseInsensitiveHash, CaseInsensitiveEqual>;

struct HttpRequest {
    HttpMethod method = HttpMethod::kUnknown;
    std::string path;                 // 已做百分号解码，已去掉查询串
    std::string version;              // "HTTP/1.1"
    CiMap<std::string> headers;
    std::unordered_map<std::string, std::string> query;
    std::string body;                 // 解析器流式写入 sink 时为空
    // 流式上传：body 已落盘到该临时文件（body 字段为空）。
    // handler 负责 rename 到正式位置或删除。
    std::string spool_file;

    std::string header(const std::string& name) const;
    std::string query_param(const std::string& name) const;
    // HTTP/1.1 默认 keep-alive，除非 "Connection: close"；
    // HTTP/1.0 默认 close，除非 "Connection: keep-alive"。
    bool keep_alive() const;
    void clear();
};

// 百分号解码（"a%20b" -> "a b"，'+' -> ' ' 仅在查询串中生效）。
std::string url_decode(const std::string& s);

}  // namespace td
