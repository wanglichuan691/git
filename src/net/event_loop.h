#pragma once

#include <functional>
#include <sys/epoll.h>
#include <unordered_map>
#include <vector>

#include "core/timer.h"

namespace td {

// epoll 封装。事件循环的唯一线程（IO 线程）调用 run()。
// 回调注册表 handlers_ 只允许 IO 线程访问；工作线程若需重新武装
// fd（EPOLLONESHOT 场景），只能走 mod_events() —— epoll_ctl 本身是
// 线程安全的，不会触碰 handlers_。
class EventLoop {
public:
    using EventCallback = std::function<void(std::uint32_t events)>;

    explicit EventLoop(bool use_et = true);
    ~EventLoop();

    EventLoop(const EventLoop&) = delete;
    EventLoop& operator=(const EventLoop&) = delete;

    // 注册 fd 及其事件回调。oneshot 对应 EPOLLONESHOT：
    // 保证同一时刻只有一个线程在处理该 fd 的事件。
    bool add_fd(int fd, std::uint32_t events, bool oneshot, EventCallback cb);
    // 修改关注的事件（重新武装）。可在任意线程调用。
    bool mod_events(int fd, std::uint32_t events, bool oneshot);
    void del_fd(int fd);

    void run();
    void stop() { stopping_ = true; }

    TimerManager& timers() { return timers_; }

private:
    static constexpr int kMaxEvents = 1024;

    int epoll_fd_;
    bool use_et_;
    bool stopping_ = false;
    std::unordered_map<int, EventCallback> handlers_;
    TimerManager timers_;
};

}  // namespace td
