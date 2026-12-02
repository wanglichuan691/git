#include "session.h"

#include "password.h"

namespace td {

std::string SessionManager::create(long long uid, std::chrono::seconds ttl) {
    std::string token = random_token();
    std::lock_guard<std::mutex> lock(mu_);
    sessions_[token] = Session{uid, Clock::now() + ttl};
    return token;
}

std::optional<long long> SessionManager::lookup(const std::string& token) {
    std::lock_guard<std::mutex> lock(mu_);
    auto it = sessions_.find(token);
    if (it == sessions_.end()) return std::nullopt;
    if (Clock::now() >= it->second.expire) {
        sessions_.erase(it);  // 惰性清理过期会话
        return std::nullopt;
    }
    return it->second.uid;
}

void SessionManager::remove(const std::string& token) {
    std::lock_guard<std::mutex> lock(mu_);
    sessions_.erase(token);
}

}  // namespace td
