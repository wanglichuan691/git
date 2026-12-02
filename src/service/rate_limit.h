#pragma once

#include <chrono>
#include <mutex>
#include <unordered_map>

namespace td {

// 每用户令牌桶限流：按 rate 匀速补充令牌，突发不超过 burst。
// 命中上限返回 false（路由层回 429）。配合线程池队列背压（满则 503），
// 构成「入口限流 + 出口背压」两级过载保护。
class RateLimiter {
public:
    RateLimiter(double rate_per_sec, double burst)
        : rate_(rate_per_sec), burst_(burst) {}

    bool allow(long long key) {
        auto now = std::chrono::steady_clock::now();
        std::lock_guard<std::mutex> lk(mu_);
        auto [it, inserted] = buckets_.try_emplace(key);
        auto& b = it->second;
        if (inserted) {
            b.tokens = burst_;  // 新桶直接注满，否则首个请求必被误拦
            b.last = now;
        } 
        else {
            double elapsed = std::chrono::duration<double>(now - b.last).count();
            b.tokens += elapsed * rate_;
            if (b.tokens > burst_) b.tokens = burst_;
            b.last = now;
        }
        if (b.tokens < 1.0) return false;
        b.tokens -= 1.0;
        return true;
    }

private:
    struct Bucket {
        double tokens = 0.0;
        std::chrono::steady_clock::time_point last{};
    };
    double rate_;
    double burst_;
    std::mutex mu_;
    std::unordered_map<long long, Bucket> buckets_;
};

}  // namespace td
