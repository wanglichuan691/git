#pragma once

#include <atomic>
#include <chrono>
#include <memory>
#include <string>
#include <vector>

#include "core/thread_pool.h"
#include "http/router.h"
#include "net/acceptor.h"
#include "net/connection.h"
#include "net/event_loop.h"
#include "repo/db.h"

namespace td {

struct ServerOptions {
    std::uint16_t port = 9000;
    std::size_t thread_count = 8;
    std::size_t max_queue = 10000;      // 线程池任务队列上限（背压阈值）
    bool use_et = true;                 // ET / LT
    int idle_timeout_sec = 15;          // 连接空闲超时
    std::string log_dir = "./logs";
    bool async_log = true;
    DbConfig db;
    std::string web_root = "./web";
    std::string storage_dir = "./data";
    std::string preview_cache_dir;  // Python 转换 PDF 的共享缓存目录
    std::string ai_service_url = "http://127.0.0.1:8000";  // Python AI 服务
    std::string ai_service_token = "tinydrive-internal-dev-token";  // 内部服务密钥
    std::string ai_callback_url;  // Python 回调地址；空则按 port 推导
};

// 组装各层：Acceptor 接收连接 → Connection 读写解析 →
// ThreadPool 执行业务 → Router 分发。
class Server {
public:
    explicit Server(ServerOptions opts);

    void set_router(Router router) { router_ = std::move(router); }
    // 设置流式上传判定钩子（须在 init 之前调用）
    void set_spool_hook(SpoolHook hook) { spool_hook_ = std::move(hook); }

    bool init();
    void run();   // 阻塞直到收到 SIGTERM/SIGINT
    void stop();  // 优雅关闭：停 accept → 排空队列 → 关连接 → flush 日志

private:
    ServerOptions opts_;
    EventLoop loop_;
    ThreadPool pool_;
    Router router_;
    SpoolHook spool_hook_;
    std::unique_ptr<Acceptor> acceptor_;
    std::vector<std::weak_ptr<Connection>> conns_;  // 仅用于关闭时统计
};

}  // namespace td
