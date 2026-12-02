#pragma once

#include <chrono>
#include <mutex>
#include <optional>
#include <string>
#include <unordered_map>

namespace td {

// 内存 Session 表：token -> (用户ID, 过期时间)。
// 惰性清理：查询时过期即删。多实例部署时可换成 Redis，接口不变。
class SessionManager {
public:
    using Clock = std::chrono::steady_clock;

    // 创建会话，返回 token；ttl 默认 7 天
    std::string create(long long uid,
                       std::chrono::seconds ttl = std::chrono::hours(24 * 7));

    // 命中且未过期返回用户 ID；过期则删除并返回 nullopt
    std::optional<long long> lookup(const std::string& token);

    void remove(const std::string& token);

private:
    struct Session {
        long long uid;
        Clock::time_point expire;
    };
    std::mutex mu_;
    std::unordered_map<std::string, Session> sessions_;
};

}  // namespace td
