#pragma once

#include <cstddef>
#include <functional>
#include <string>
#include <string_view>

#include "request.h"

namespace td {

// 增量式 HTTP/1.1 请求解析器。
//
// 调用方把单次 read() 读到的任意字节喂进来；解析器在两次调用之间
// 保留剩余状态，因此请求行、头部块或 body 可能被拆分到任意多次
// 读取中（"半包"），一次读取也可能同时包含上一个请求的尾部和
// 下一个请求的头部（"粘包"/pipelining——kComplete 后调用 reset()
// 再喂入剩余数据）。
//
// 对于大文件上传，set_body_sink() 可安装流式回调：body 字节到达
// 即转发给 sink，而不是缓存在内存中。
class HttpParser {
public:
    enum class Result { kNeedMore, kComplete, kError };
    enum class State { kRequestLine, kHeaders, kBody, kComplete, kError };

    // sink 接收 body 数据块；返回 false 则以 kError 中止。
    using BodySink = std::function<bool(std::string_view chunk)>;

    static constexpr std::size_t kDefaultMaxHeaderSize = 16 * 1024;
    static constexpr std::size_t kDefaultMaxBodySize = 16 * 1024 * 1024;
    static constexpr std::size_t kMaxHeaderCount = 100;

    Result feed(std::string_view data, std::size_t& consumed);

    void set_body_sink(BodySink sink) { body_sink_ = std::move(sink); }
    void set_max_body_size(std::size_t n) { max_body_size_ = n; }

    // 在头部块解析完成后、任何 body 字节投递之前调用一次。
    // 让连接层检查 path/头部，并为流式上传安装 body sink。
    // 返回 false 立即中止解析（连接层据此回 4xx/413）。
    using HeadersCallback = std::function<bool(const HttpRequest&)>;
    void set_on_headers(HeadersCallback cb) { on_headers_ = std::move(cb); }

    const HttpRequest& request() const { return req_; }
    State state() const { return state_; }
    // 在 keep-alive 连接上 kComplete 之后：先 reset，
    // 再喂入同一读缓冲区中的剩余字节。
    void reset();

private:
    // 解析错误时返回 false（state_ 置为 kError）。
    bool parse_request_line();
    bool parse_headers();
    bool start_body();
    void parse_query(const std::string& qs);

    State state_ = State::kRequestLine;
    HttpRequest req_;
    std::string pending_;        // 未解析完的头部区字节
    std::size_t max_header_size_ = kDefaultMaxHeaderSize;
    std::size_t max_body_size_ = kDefaultMaxBodySize;
    std::size_t body_remaining_ = 0;
    std::size_t header_count_ = 0;
    std::size_t header_bytes_ = 0;  // 已消费的头部字节数（上限只算头部，不含 body）
    BodySink body_sink_;
    HeadersCallback on_headers_;
};

}  // namespace td
