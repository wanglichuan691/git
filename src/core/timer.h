#pragma once

#include <chrono>
#include <cstdint>
#include <functional>
#include <optional>
#include <set>
#include <unordered_map>

namespace td {

// 小顶堆式定时器管理器：add/cancel/到期处理均为 O(log n)，
// 取代原来的 O(n) 有序链表。
//
// 与具体连接类型解耦：定时器只持有一个 std::function 回调。
// 事件循环调用 ms_until_next() 计算 epoll_wait 的超时时间，
// 调用 tick() 触发到期定时器，因此不需要 SIGALRM / 信号管道。
class TimerManager {
public:
    using Callback = std::function<void()>;
    using TimerId = std::uint64_t;
    using Clock = std::chrono::steady_clock;
    using TimePoint = Clock::time_point;

    TimerId add(std::chrono::milliseconds delay, Callback cb) {
        const TimerId id = next_id_++;
        const TimePoint expire = Clock::now() + delay;
        timers_[id] = Timer{expire, std::move(cb)};
        index_.emplace(expire, id);
        return id;
    }

    bool cancel(TimerId id) {
        auto it = timers_.find(id);
        if (it == timers_.end()) {
            return false;
        }
        index_.erase({it->second.expire, id});
        timers_.erase(it);
        return true;
    }

    // 重置已存在的定时器（如连接有活动时）。
    bool reset(TimerId id, std::chrono::milliseconds delay) {
        auto it = timers_.find(id);
        if (it == timers_.end()) {
            return false;
        }
        index_.erase({it->second.expire, id});
        it->second.expire = Clock::now() + delay;
        index_.emplace(it->second.expire, id);
        return true;
    }

    // 触发所有到期回调，返回触发的数量。
    std::size_t tick() {
        const TimePoint now = Clock::now();
        std::size_t fired = 0;
        while (!index_.empty() && index_.begin()->first <= now) {
            const TimerId id = index_.begin()->second;
            index_.erase(index_.begin());
            auto it = timers_.find(id);
            if (it != timers_.end()) {
                Callback cb = std::move(it->second.cb);
                timers_.erase(it);
                cb();
                ++fired;
            }
        }
        return fired;
    }

    // 距离最近定时器到期的毫秒数；空闲时返回 nullopt。
    // 调用方将其作为 epoll_wait 的 timeout。
    std::optional<int> ms_until_next() const {
        if (index_.empty()) {
            return std::nullopt;
        }
        const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
            index_.begin()->first - Clock::now());
        return static_cast<int>(ms.count() < 0 ? 0 : ms.count());
    }

    std::size_t size() const { return timers_.size(); }

private:
    struct Timer {
        TimePoint expire;
        Callback cb;
    };

    TimerId next_id_ = 1;
    std::unordered_map<TimerId, Timer> timers_;
    std::set<std::pair<TimePoint, TimerId>> index_;  // 按到期时间排序
};

}  // namespace td
