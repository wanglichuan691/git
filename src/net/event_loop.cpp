#include "event_loop.h"

#include <cerrno>
#include <cstring>
#include <unistd.h>

#include "core/log.h"

namespace td {

EventLoop::EventLoop(bool use_et) : use_et_(use_et) {
    epoll_fd_ = ::epoll_create1(EPOLL_CLOEXEC);
    if (epoll_fd_ < 0) {
        LOG_ERROR("epoll_create1 失败: %s", std::strerror(errno));
    }
}

EventLoop::~EventLoop() {
    if (epoll_fd_ >= 0) {
        ::close(epoll_fd_);
    }
}

bool EventLoop::add_fd(int fd, std::uint32_t events, bool oneshot, EventCallback cb) {
    if (epoll_fd_ < 0) return false;
    epoll_event ev{};
    ev.data.fd = fd;
    ev.events = events | EPOLLRDHUP;  // 统一关注对端半关闭
    if (use_et_) ev.events |= EPOLLET;
    if (oneshot) ev.events |= EPOLLONESHOT;
    if (::epoll_ctl(epoll_fd_, EPOLL_CTL_ADD, fd, &ev) != 0) {
        LOG_ERROR("epoll_ctl ADD fd=%d 失败: %s", fd, std::strerror(errno));
        return false;
    }
    handlers_[fd] = std::move(cb);
    return true;
}

bool EventLoop::mod_events(int fd, std::uint32_t events, bool oneshot) {
    epoll_event ev{};
    ev.data.fd = fd;
    ev.events = events | EPOLLRDHUP;
    if (use_et_) ev.events |= EPOLLET;
    if (oneshot) ev.events |= EPOLLONESHOT;
    // 工作线程调用时 fd 可能已因超时/错误被移除，失败属正常竞态
    return ::epoll_ctl(epoll_fd_, EPOLL_CTL_MOD, fd, &ev) == 0;
}

void EventLoop::del_fd(int fd) {
    ::epoll_ctl(epoll_fd_, EPOLL_CTL_DEL, fd, nullptr);
    handlers_.erase(fd);
}

void EventLoop::run() {
    std::vector<epoll_event> events(kMaxEvents);
    while (!stopping_) {
        // 超时取最近定时器的剩余时间，不再依赖 SIGALRM
        int timeout_ms = timers_.ms_until_next().value_or(1000);
        int n = ::epoll_wait(epoll_fd_, events.data(), kMaxEvents, timeout_ms);
        if (n < 0) {
            if (errno == EINTR) continue;  // 被信号打断，重试
            LOG_ERROR("epoll_wait 失败: %s", std::strerror(errno));
            break;
        }
        for (int i = 0; i < n; ++i) {
            auto it = handlers_.find(events[i].data.fd);
            if (it != handlers_.end()) {
                // 先拷贝回调再执行：回调内部可能 close() 并把自己从
                // handlers_ 中 erase，若直接引用执行，erase 会析构
                // 正在运行的 lambda（及其持有的 Connection），造成
                // use-after-free。
                EventCallback cb = it->second;
                cb(events[i].events);
            }
        }
        timers_.tick();  // 触发到期定时器（连接超时在这里关闭）
    }
}

}  // namespace td
