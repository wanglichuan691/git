#include "connection.h"

#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <sys/sendfile.h>
#include <sys/stat.h>
#include <unistd.h>

#include "core/log.h"
#include "core/metrics.h"

namespace td {

Connection::Connection(int fd, sockaddr_in peer, EventLoop& loop, ThreadPool& pool,
                       const Router& router, std::chrono::milliseconds idle_timeout,
                       SpoolHook spool_hook)
    : fd_(fd),
      peer_(peer),
      loop_(loop),
      pool_(pool),
      router_(router),
      spool_hook_(std::move(spool_hook)),
      idle_timeout_(idle_timeout) {
    ++Metrics::instance().connections_total;
    ++Metrics::instance().connections_active;
}

void Connection::start() {
    parser_.set_on_headers([this](const HttpRequest& req) { return on_headers(req); });
    std::weak_ptr<Connection> weak = shared_from_this();
    timer_ = loop_.timers().add(idle_timeout_, [weak] {
        if (auto self = weak.lock()) {
            self->close();  // 空闲超时（IO 线程，tick 内执行）
        }
    });
    // 事件回调必须持有强引用：它是连接对象的主要持有者。
    // 生命周期闭环：close() -> del_fd() -> 移除回调 -> 释放引用。
    auto self = shared_from_this();
    loop_.add_fd(fd_, EPOLLIN, true,
                 [self](std::uint32_t ev) { self->handle_events(ev); });
}

void Connection::handle_events(std::uint32_t events) {
    if (closed_) return;
    if (events & (EPOLLERR | EPOLLHUP)) {
        close();
        return;
    }
    if (events & EPOLLRDHUP) {
        std::lock_guard<std::mutex> lock(mu_);
        peer_closed_ = true;  // 对端关了写方向：读完剩余数据后不再保活
    }
    if (events & EPOLLIN) {
        do_read();
        if (closed_) return;
    }
    if (events & EPOLLOUT) {
        do_write();
    }
}

void Connection::do_read() {
    // ET 模式：必须循环读到 EAGAIN，否则残留数据不再触发新事件
    char buf[64 * 1024];
    while (true) {
        ssize_t n = ::read(fd_, buf, sizeof(buf));
        if (n < 0) {
            if (errno == EINTR) continue;
            if (errno == EAGAIN || errno == EWOULDBLOCK) break;  // 读完了
            LOG_WARN("read fd=%d 失败: %s", fd_, std::strerror(errno));
            close();
            return;
        }
        if (n == 0) {  // 对端完全关闭
            close();
            return;
        }
        loop_.timers().reset(timer_, idle_timeout_);  // 有活动，刷新超时

        std::string_view sv(buf, static_cast<std::size_t>(n));
        while (!sv.empty()) {
            std::size_t consumed = 0;
            auto r = parser_.feed(sv, consumed);
            sv.remove_prefix(consumed);
            if (r == HttpParser::Result::kComplete) {
                HttpRequest req = parser_.request();
                if (spool_in_progress_) {
                    // 流式上传完成：临时文件的所有权随请求移交给 handler
                    ::close(spool_fd_);
                    spool_fd_ = -1;
                    req.spool_file = spool_path_;
                    spool_in_progress_ = false;
                }
                std::lock_guard<std::mutex> lock(mu_);
                pending_.push_back(std::move(req));
                parser_.reset();
                continue;  // 处理粘包/pipeline 剩余字节
            }
            if (r == HttpParser::Result::kError) {
                LOG_WARN("fd=%d 请求失败 status=%d %s", fd_, parse_error_status_,
                         parse_error_msg_.c_str());
                queue_response(
                    HttpResponse::error(parse_error_status_,
                                        parse_error_msg_.empty() ? "bad request"
                                                                 : parse_error_msg_),
                    false);
                return;  // 已切到 EPOLLOUT，发完错误即关闭（close 时清理半成品）
            }
            break;  // kNeedMore：等待下一批数据
        }
    }

    process_next();
    if (!closed_) {
        // 重新武装（EPOLLONESHOT 触发一次后必须 MOD 才能再收事件）。
        // 若本次读取已产生待发送数据（如解析失败的 400、背压 503），
        // 必须武装 EPOLLOUT，否则会覆盖工作线程刚挂上的写事件。
        bool has_output;
        {
            std::lock_guard<std::mutex> lock(mu_);
            has_output = !out_queue_.empty();
        }
        loop_.mod_events(fd_, has_output ? EPOLLOUT : EPOLLIN, true);
    }
}

void Connection::process_next() {
    HttpRequest req;
    {
        std::lock_guard<std::mutex> lock(mu_);
        if (processing_ || pending_.empty()) return;
        processing_ = true;
        req = std::move(pending_.front());
        pending_.pop_front();
    }
    std::weak_ptr<Connection> weak = shared_from_this();
    // 即使排队被拒或连接先关闭，也释放已经完整接收的临时上传文件。
    auto spool = std::shared_ptr<std::string>(new std::string(req.spool_file), [](std::string* path) {
        if (!path->empty()) ::unlink(path->c_str());
        delete path;
    });
    bool ok = pool_.submit([weak, spool, req = std::move(req)]() mutable {
        if (auto self = weak.lock()) {
            self->run_task(std::move(req));
        }
    });
    if (!ok) {
        // 队列已满（背压）：直接回 503，不让请求无限排队
        {
            std::lock_guard<std::mutex> lock(mu_);
            processing_ = false;
        }
        LOG_WARN("线程池队列已满，fd=%d 返回 503", fd_);
        queue_response(HttpResponse::error(503, "server busy"), false);
    }
}

void Connection::run_task(HttpRequest req) {
    HttpResponse resp;
    try {
        resp = router_.dispatch(req);
    } catch (const std::exception& e) {
        LOG_ERROR("handler 异常: %s", e.what());
        resp = HttpResponse::error(500, "internal error");
    }
    queue_response(std::move(resp), req.keep_alive());
}

void Connection::queue_response(HttpResponse resp, bool keep_alive) {
    Metrics::instance().count_response(resp.status);
    {
        std::lock_guard<std::mutex> lock(mu_);
        if (!keep_alive) close_after_write_ = true;
        resp.keep_alive = keep_alive && !peer_closed_;
        OutItem item;
        item.head = resp.serialize();
        if (resp.file_body) {
            item.file_path = std::move(resp.file_body->path);
            item.file_offset = resp.file_body->offset;
            item.file_len = resp.file_body->length;
        }
        out_queue_.push_back(std::move(item));
        // 本请求处理完毕。先写响应再清标志，保证 pipeline 中
        // 后续请求的任务不会在响应入队之前启动（保序）。
        processing_ = false;
    }
    if (closed_) return;  // 定时器可能已关闭连接，fd 已失效
    loop_.mod_events(fd_, EPOLLOUT, true);  // 工作线程仅触碰 epoll_ctl，线程安全
}

void Connection::do_write() {
    std::unique_lock<std::mutex> lock(mu_);
    while (!out_queue_.empty()) {
        OutItem& item = out_queue_.front();
        // 1) 先发响应头
        while (item.head_sent < item.head.size()) {
            ssize_t n = ::write(fd_, item.head.data() + item.head_sent,
                                item.head.size() - item.head_sent);
            if (n < 0) {
                if (errno == EINTR) continue;
                if (errno == EAGAIN || errno == EWOULDBLOCK) {
                    // 写不完了：保持 EPOLLOUT 关注，慢客户端不会占住任何线程
                    loop_.mod_events(fd_, EPOLLOUT, true);
                    return;
                }
                LOG_WARN("write fd=%d 失败: %s", fd_, std::strerror(errno));
                lock.unlock();
                close();
                return;
            }
            item.head_sent += static_cast<std::size_t>(n);
        }
        // 2) 再 sendfile 文件体（零拷贝：内核直接文件→socket）
        if (!item.file_path.empty()) {
            if (item.file_fd < 0) {
                item.file_fd = ::open(item.file_path.c_str(), O_RDONLY | O_CLOEXEC);
                if (item.file_fd < 0) {
                    // 文件在处理期间被删等极端情况：头部已声称长度，
                    // 无法补救，直接断连让客户端感知失败
                    LOG_ERROR("发送时打开文件失败 %s", item.file_path.c_str());
                    lock.unlock();
                    close();
                    return;
                }
            }
            while (item.file_sent < item.file_len) {
                off_t off = item.file_offset + static_cast<off_t>(item.file_sent);
                ssize_t n = ::sendfile(fd_, item.file_fd, &off, item.file_len - item.file_sent);
                if (n < 0) {
                    if (errno == EINTR) continue;
                    if (errno == EAGAIN || errno == EWOULDBLOCK) {
                        loop_.mod_events(fd_, EPOLLOUT, true);
                        return;
                    }
                    LOG_WARN("sendfile fd=%d 失败: %s", fd_, std::strerror(errno));
                    lock.unlock();
                    close();
                    return;
                }
                item.file_sent += static_cast<std::size_t>(n);
            }
            ::close(item.file_fd);
            item.file_fd = -1;
        }
        out_queue_.pop_front();
    }

    // 响应已全部发出
    if (close_after_write_ || peer_closed_) {
        lock.unlock();
        close();
        return;
    }
    {
        // 处理期间可能又收到了 pipeline 请求
        if (!processing_ && !pending_.empty()) {
            lock.unlock();
            process_next();
            return;
        }
    }
    loop_.mod_events(fd_, EPOLLIN, true);
}

void Connection::close() {
    if (closed_.exchange(true)) return;
    --Metrics::instance().connections_active;
    loop_.timers().cancel(timer_);
    loop_.del_fd(fd_);
    ::close(fd_);
    abort_spool();  // 清理未完成的上传半成品
    std::lock_guard<std::mutex> lock(mu_);
    for (const auto& request : pending_) {
        if (!request.spool_file.empty()) ::unlink(request.spool_file.c_str());
    }
    pending_.clear();
}

// 头部解析完成（IO 线程）：决定是否流式接管 body。
bool Connection::on_headers(const HttpRequest& req) {
    if (!spool_hook_) return true;
    SpoolDecision d = spool_hook_(req);
    if (d.reject_status != 0) {
        parse_error_status_ = d.reject_status;
        parse_error_msg_ = d.reject_msg;
        return false;  // 提前拒绝：body 一个字节都不收
    }
    if (d.spool_path.empty()) return true;  // 不接管，走内存缓冲

    spool_path_ = std::move(d.spool_path);
    spool_fd_ = ::open(spool_path_.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0644);
    if (spool_fd_ < 0) {
        LOG_ERROR("创建上传临时文件失败 %s: %s", spool_path_.c_str(), std::strerror(errno));
        parse_error_status_ = 500;
        parse_error_msg_ = "spool failed";
        return false;
    }
    spool_in_progress_ = true;
    // body 字节到达即写盘（IO 线程，page cache 下为微秒级 memcpy）
    parser_.set_body_sink([this](std::string_view chunk) {
        std::size_t off = 0;
        while (off < chunk.size()) {
            ssize_t w = ::write(spool_fd_, chunk.data() + off, chunk.size() - off);
            if (w < 0) {
                if (errno == EINTR) continue;
                LOG_WARN("上传写盘失败 fd=%d: %s", fd_, std::strerror(errno));
                return false;
            }
            off += static_cast<std::size_t>(w);
        }
        return true;
    });
    return true;
}

void Connection::abort_spool() {
    if (spool_fd_ >= 0) {
        ::close(spool_fd_);
        spool_fd_ = -1;
    }
    if (spool_in_progress_ && !spool_path_.empty()) {
        ::unlink(spool_path_.c_str());  // 上传中断的半成品
        LOG_INFO("清理中断上传的临时文件 %s", spool_path_.c_str());
        spool_in_progress_ = false;
    }
}

}  // namespace td
