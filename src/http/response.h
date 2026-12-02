#pragma once

#include <cstddef>
#include <optional>
#include <string>
#include <unordered_map>

namespace td {

// 文件体响应：设置后由连接层用 sendfile 流式发送，body 字段忽略。
// offset/length 支持 Range 断点下载。
struct FileBody {
    std::string path;
    long long offset = 0;
    std::size_t length = 0;
};

struct HttpResponse {
    int status = 200;
    std::unordered_map<std::string, std::string> headers;
    std::string body;
    bool keep_alive = true;
    std::optional<FileBody> file_body;  // 优先于 body

    static HttpResponse json(int status, std::string body);
    static HttpResponse text(int status, std::string body);
    // {"error": "message"}
    static HttpResponse error(int status, const std::string& message);

    // 文件响应：path 的 [offset, offset+length) 区间
    static HttpResponse file(int status, std::string path, long long offset,
                             std::size_t length);

    // 只序列化状态行和头部；文件体由连接层发送
    std::string serialize() const;
};

const char* http_reason(int status);

}  // namespace td
