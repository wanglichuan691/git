#pragma once

#include <cstdint>
#include <functional>
#include <netinet/in.h>

#include "event_loop.h"

namespace td {

// 监听 socket 封装：socket/bind/listen + 接受新连接。
class Acceptor {
public:
    // on_new 在 IO 线程中被调用，参数为已设为非阻塞的客户端 fd。
    using NewConnCallback = std::function<void(int fd, const sockaddr_in& peer)>;

    Acceptor(EventLoop& loop, std::uint16_t port, NewConnCallback on_new);
    ~Acceptor();

    bool listen();
    void stop();

private:
    void handle_events(std::uint32_t events);

    EventLoop& loop_;
    std::uint16_t port_;
    NewConnCallback on_new_;
    int listen_fd_ = -1;
};

}  // namespace td
