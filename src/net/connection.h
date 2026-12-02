#pragma once

#include <atomic>
#include <chrono>
#include <deque>
#include <functional>
#include <memory>
#include <mutex>
#include <netinet/in.h>
#include <string>

#include "core/thread_pool.h"
#include "core/timer.h"
#include "http/parser.h"
#include "http/router.h"
#include "net/event_loop.h"

namespace td {

// 流式接管判定结果（由业务侧在头部解析完成时返回）
struct SpoolDecision {
    int reject_status = 0;       // 非 0：立即拒绝并回复该状态码（如 401/413）
    std::string reject_msg;
    std::string spool_path;      // 非空：body 流式写入该临时文件
};

// 头部解析完成时的回调：决定是否流式接管 body / 提前拒绝
using SpoolHook = std::function<SpoolDecision(const HttpRequest&)>;

// 单连接状态机。线程模型：
//   - IO 线程：handle_events/do_read/do_write/定时器回调/上传 sink 写盘
//   - 工作线程：run_task（业务处理），只通过 queue_response 回写结果
// EPOLLONESHOT 保证同一时刻至多一个线程操作本连接的 fd；
// 工作线程处理完后通过 epoll_ctl(MOD) 重新武装，重新交还 IO 线程。
class Connection : public std::enable_shared_from_this<Connection> {
public:
    Connection(int fd, sockaddr_in peer, EventLoop& loop, ThreadPool& pool,
               const Router& router, std::chrono::milliseconds idle_timeout,
               SpoolHook spool_hook = nullptr);

    // IO 线程调用：注册事件与超时定时器。
    void start();

private:
    void handle_events(std::uint32_t events);  // IO 线程
    void do_read();                            // IO 线程，ET 循环到 EAGAIN
    void do_write();                           // IO 线程
    void process_next();                       // IO 线程：投递线程池
    void run_task(HttpRequest req);            // 工作线程
    void queue_response(HttpResponse resp, bool keep_alive);  // 工作线程
    void close();                              // 仅 IO 线程
    bool on_headers(const HttpRequest& req);   // IO 线程：流式接管判定
    void abort_spool();                        // 关闭临时 fd 并删除半成品文件

    int fd_;
    sockaddr_in peer_;
    EventLoop& loop_;
    ThreadPool& pool_;
    const Router& router_;
    SpoolHook spool_hook_;

    HttpParser parser_;
    std::chrono::milliseconds idle_timeout_;
    TimerManager::TimerId timer_ = 0;

    // 流式上传状态（全部仅在 IO 线程访问）
    int spool_fd_ = -1;
    std::string spool_path_;
    bool spool_in_progress_ = false;  // true=半成品，关闭时必须清理
    int parse_error_status_ = 400;    // 头部阶段拒绝时携带的状态码
    std::string parse_error_msg_;

    // 发送队列项：响应头 + 可选文件体（sendfile 流式发送）。
    // 流水线保序：严格按入队顺序发送。
    struct OutItem {
        std::string head;
        std::size_t head_sent = 0;
        std::string file_path;      // 空 = 无文件体
        long long file_offset = 0;
        std::size_t file_len = 0;
        std::size_t file_sent = 0;
        int file_fd = -1;
    };

    // mu_ 保护以下全部字段（都是短临界区，fd 非阻塞不会卡住锁）
    std::mutex mu_;
    std::deque<HttpRequest> pending_;   // 已解析、待处理的请求（保序）
    bool processing_ = false;           // 有任务正在线程池执行
    std::deque<OutItem> out_queue_;     // 待发送队列（保序）
    bool close_after_write_ = false;    // 排空发送队列后关闭
    bool peer_closed_ = false;          // 对端已半关闭
    std::atomic<bool> closed_{false};
};

}  // namespace td
