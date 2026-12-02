#include "server.h"

#include <csignal>

#include "core/log.h"

namespace td {

namespace {
// 信号处理函数里只允许写原子变量；EventLoop 每秒至少醒一次来检查它
std::atomic<bool> g_stop_requested{false};
void on_signal(int) { g_stop_requested = true; }
}  // namespace

Server::Server(ServerOptions opts)
    : opts_(std::move(opts)),
      loop_(opts_.use_et),
      pool_(opts_.thread_count, opts_.max_queue) {}

bool Server::init() {
    if (!Logger::instance().init(opts_.log_dir, opts_.async_log)) {
        return false;
    }
    acceptor_ = std::make_unique<Acceptor>(
        loop_, opts_.port,
        [this](int fd, const sockaddr_in& peer) {
            auto conn = std::make_shared<Connection>(
                fd, peer, loop_, pool_, router_,
                std::chrono::seconds(opts_.idle_timeout_sec), spool_hook_);
            conn->start();
        });
    if (!acceptor_->listen()) {
        return false;
    }
    LOG_INFO("TinyDrive 监听端口 %u，线程池 %zu，ET=%d",
             opts_.port, opts_.thread_count, opts_.use_et);
    return true;
}

void Server::run() {
    std::signal(SIGTERM, on_signal);
    std::signal(SIGINT, on_signal);
    std::signal(SIGPIPE, SIG_IGN);  // 写已关闭的 socket 由 write 返回错误处理

    // 信号处理函数只置原子标志；用一个周期定时器检查它并停下事件循环，
    // 避免在信号里直接操作 epoll（信号安全函数限制）。
    auto check = std::make_shared<std::function<void()>>();
    *check = [this, check] {
        if (g_stop_requested) {
            loop_.stop();
            return;
        }
        loop_.timers().add(std::chrono::milliseconds(200), [check] { (*check)(); });
    };
    (*check)();

    loop_.run();
    stop();
}

void Server::stop() {
    LOG_INFO("收到停止信号，开始优雅关闭");
    acceptor_->stop();        // 不再接受新连接
    pool_.shutdown();         // 排空并处理完队列中的任务
    loop_.stop();
    LOG_INFO("关闭完成");
    Logger::instance().shutdown();
}

}  // namespace td
