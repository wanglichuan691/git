#include "parser.h"

#include <algorithm>
#include <cctype>
#include <cstdint>

namespace td {

namespace {

bool parse_content_length(const std::string& s, std::size_t& out) {
    if (s.empty()) return false;
    std::size_t v = 0;
    for (char c : s) {
        if (!std::isdigit(static_cast<unsigned char>(c))) return false;
        std::size_t digit = static_cast<std::size_t>(c - '0');
        if (v > (SIZE_MAX - digit) / 10) return false;  // 溢出
        v = v * 10 + digit;
    }
    out = v;
    return true;
}

}  // namespace

void HttpParser::reset() {
    state_ = State::kRequestLine;
    req_.clear();
    pending_.clear();
    body_remaining_ = 0;
    header_count_ = 0;
    header_bytes_ = 0;
    body_sink_ = nullptr;
    // 注意：on_headers_ 是连接级钩子（start 时设置），不能在这里清掉
}

HttpParser::Result HttpParser::feed(std::string_view data, std::size_t& consumed) {
    // 不变式：入口处（除非 kComplete/kError）pending_ 只保存
    // 当前请求未完成头部区的字节。
    pending_.append(data);

    while (true) {
        if (state_ == State::kRequestLine) {
            if (!parse_request_line()) break;  // 需要更多数据，或出错
        } 
        else if (state_ == State::kHeaders) {
            if (!parse_headers()) break;
        } 
        else if (state_ == State::kBody) {
            std::size_t take = pending_.size();
            if (take > body_remaining_) take = body_remaining_;
            if (take > 0) {
                std::string_view chunk(pending_.data(), take);
                bool ok;
                if (body_sink_) {
                    ok = body_sink_(chunk);
                } else if (req_.body.size() + take <= max_body_size_) {
                    req_.body.append(chunk);
                    ok = true;
                } else {
                    ok = false;  // 缓冲的 body 超过上限
                }
                if (!ok) {
                    state_ = State::kError;
                    break;
                }
                pending_.erase(0, take);
                body_remaining_ -= take;
            }
            if (body_remaining_ > 0) break;
            state_ = State::kComplete;
        } 
        else {  // kComplete 或 kError
            break;
        }
    }

    if (state_ == State::kComplete || state_ == State::kError) {
        // 先进先出：旧的剩余数据先被消费，因此完成时 pending_ 中
        // 残留的字节属于*下一个*请求且来自 `data`——将其报告为未消费，
        // 由调用方在 reset() 后重新喂入。
        consumed = data.size() - std::min(pending_.size(), data.size());
    } else {
        // 不完整的头部/body 字节现在保存在 pending_（或 body
        // 缓冲区/sink）中：调用方可丢弃自己的副本。
        consumed = data.size();
    }
    if (state_ == State::kError) return Result::kError;
    if (state_ == State::kComplete) return Result::kComplete;
    return Result::kNeedMore;
}

bool HttpParser::parse_request_line() {
    auto pos = pending_.find("\r\n");
    if (pos == std::string::npos) {
        // 一整行都还没到：此时 pending_ 全是头部字节，超限即拒绝
        if (pending_.size() > max_header_size_) state_ = State::kError;
        return false;
    }
    header_bytes_ += pos + 2;
    if (header_bytes_ > max_header_size_) {
        state_ = State::kError;
        return false;
    }

    std::string line = pending_.substr(0, pos);
    pending_.erase(0, pos + 2);

    auto sp1 = line.find(' ');
    auto sp2 = line.rfind(' ');
    if (sp1 == std::string::npos || sp2 == std::string::npos || sp1 == sp2) {
        state_ = State::kError;
        return false;
    }
    req_.method = http_method_from_string(line.substr(0, sp1));
    if (req_.method == HttpMethod::kUnknown) {
        state_ = State::kError;
        return false;
    }
    req_.version = line.substr(sp2 + 1);
    if (req_.version != "HTTP/1.1" && req_.version != "HTTP/1.0") {
        state_ = State::kError;
        return false;
    }

    std::string target = line.substr(sp1 + 1, sp2 - sp1 - 1);
    auto q = target.find('?');
    std::string raw_path = q == std::string::npos ? target : target.substr(0, q);
    req_.path = url_decode(raw_path);
    if (req_.path.empty() || req_.path[0] != '/') {
        state_ = State::kError;
        return false;
    }
    if (q != std::string::npos) {
        parse_query(target.substr(q + 1));
    }
    state_ = State::kHeaders;
    return true;
}

bool HttpParser::parse_headers() {
    while (true) {
        auto pos = pending_.find("\r\n");
        if (pos == std::string::npos) {
            // kHeaders 状态下 pending_ 只会是头部字节（完整头部会
            // 在本循环内消费完并转 kBody），可以安全地整体计入上限。
            if (header_bytes_ + pending_.size() > max_header_size_) {
                state_ = State::kError;
            }
            return false;  // 需要更多数据，或出错
        }
        header_bytes_ += pos + 2;
        if (header_bytes_ > max_header_size_) {
            state_ = State::kError;
            return false;
        }
        if (pos == 0) {
            // 空行：头部结束。
            pending_.erase(0, 2);
            return start_body();
        }
        std::string line = pending_.substr(0, pos);
        pending_.erase(0, pos + 2);
        auto colon = line.find(':');
        if (colon == std::string::npos) {
            state_ = State::kError;
            return false;
        }
        std::string name = line.substr(0, colon);
        std::string value = line.substr(colon + 1);
        while (!value.empty() && (value.front() == ' ' || value.front() == '\t')) {
            value.erase(value.begin());
        }
        while (!value.empty() && (value.back() == ' ' || value.back() == '\t')) {
            value.pop_back();
        }
        if (name.empty()) {
            state_ = State::kError;
            return false;
        }
        if (++header_count_ > kMaxHeaderCount) {
            state_ = State::kError;  // 头部过多
            return false;
        }
        // 重复的 Content-Length 是请求走私的攻击途径：直接拒绝，
        // 而不是默默选取其中一个。
        CaseInsensitiveEqual eq;
        if (eq(name, "Content-Length") && req_.headers.find("Content-Length") != req_.headers.end()) {
            state_ = State::kError;
            return false;
        }
        req_.headers[name] = value;
    }
}

bool HttpParser::start_body() {
    std::string te = req_.header("Transfer-Encoding");
    if (!te.empty()) {
        // chunked 上传支持是后续里程碑，暂时拒绝。
        state_ = State::kError;
        return false;
    }
    std::string cl = req_.header("Content-Length");
    std::size_t len = 0;
    if (cl.empty()) {
        len = 0;
    } else if (!parse_content_length(cl, len)) {
        state_ = State::kError;
        return false;
    }
    if (on_headers_ && !on_headers_(req_)) {
        // 连接层在头部阶段就拒绝了请求（如配额超限 413）：
        // 不必接收 body，直接中止
        state_ = State::kError;
        return false;
    }
    if (!body_sink_ && len > max_body_size_) {
        state_ = State::kError;
        return false;
    }
    body_remaining_ = len;
    if (len == 0) {
        state_ = State::kComplete;
    } else {
        state_ = State::kBody;
    }
    return true;
}

void HttpParser::parse_query(const std::string& qs) {
    std::size_t i = 0;
    while (i <= qs.size()) {
        auto amp = qs.find('&', i);
        std::string pair = qs.substr(i, amp == std::string::npos ? std::string::npos : amp - i);
        if (!pair.empty()) {
            auto eq = pair.find('=');
            if (eq == std::string::npos) {
                req_.query[url_decode(pair)] = "";
            } else {
                std::string v = pair.substr(eq + 1);
                for (auto& c : v) if (c == '+') c = ' ';
                req_.query[url_decode(pair.substr(0, eq))] = url_decode(v);
            }
        }
        if (amp == std::string::npos) break;
        i = amp + 1;
    }
}

}  // namespace td
