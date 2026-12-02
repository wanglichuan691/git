#include "acceptor.h"

#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <unistd.h>

#include "core/log.h"

namespace td {

namespace {
int set_nonblocking(int fd) {
    int flags = ::fcntl(fd, F_GETFL, 0);
    return ::fcntl(fd, F_SETFL, flags | O_NONBLOCK);
}
}  // namespace

Acceptor::Acceptor(EventLoop& loop, std::uint16_t port, NewConnCallback on_new)
    : loop_(loop), port_(port), on_new_(std::move(on_new)) {}

Acceptor::~Acceptor() { stop(); }

bool Acceptor::listen() {
    listen_fd_ = ::socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (listen_fd_ < 0) {
        LOG_ERROR("socket 创建失败: %s", std::strerror(errno));
        return false;
    }
    int opt = 1;
    ::setsockopt(listen_fd_, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));
    set_nonblocking(listen_fd_);

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = INADDR_ANY;
    addr.sin_port = htons(port_);
    if (::bind(listen_fd_, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0) {
        LOG_ERROR("bind 端口 %u 失败: %s", port_, std::strerror(errno));
        return false;
    }
    if (::listen(listen_fd_, SOMAXCONN) != 0) {
        LOG_ERROR("listen 失败: %s", std::strerror(errno));
        return false;
    }
    // 监听 fd 不用 EPOLLONESHOT：它只被 IO 线程处理
    return loop_.add_fd(listen_fd_, EPOLLIN, false,
                        [this](std::uint32_t ev) { handle_events(ev); });
}

void Acceptor::stop() {
    if (listen_fd_ >= 0) {
        loop_.del_fd(listen_fd_);
        ::close(listen_fd_);
        listen_fd_ = -1;
    }
}

void Acceptor::handle_events(std::uint32_t events) {
    if (events & (EPOLLERR | EPOLLHUP)) {
        LOG_ERROR("监听 fd 异常 events=%u", events);
        return;
    }
    // ET 模式下必须循环 accept 到 EAGAIN，
    // 否则一次性涌入的多个连接只处理一个，其余饿死。
    while (true) {
        sockaddr_in peer{};
        socklen_t len = sizeof(peer);
        int fd = ::accept4(listen_fd_, reinterpret_cast<sockaddr*>(&peer), &len,
                           SOCK_NONBLOCK | SOCK_CLOEXEC);
        if (fd < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK) return;  // 全部取完
            if (errno == EINTR) continue;
            if (errno == EMFILE || errno == ENFILE) {
                LOG_ERROR("文件描述符耗尽，暂停 accept: %s", std::strerror(errno));
                return;  // 等下一轮事件再试
            }
            LOG_ERROR("accept 失败: %s", std::strerror(errno));
            return;
        }
        on_new_(fd, peer);
    }
}

}  // namespace td
