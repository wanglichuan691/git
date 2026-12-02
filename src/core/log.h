#pragma once

#include <condition_variable>
#include <cstdio>
#include <mutex>
#include <queue>
#include <string>
#include <thread>

namespace td {

enum class LogLevel { kDebug, kInfo, kWarn, kError };

// 进程级日志器。同步模式直接写文件；异步模式把格式化好的行
// 放入有上限的阻塞队列，由写线程消费。队列满时丢弃该行，
// 而不是阻塞调用方。
class Logger {
public:
    static Logger& instance();

    bool init(const std::string& dir, bool async,
              std::size_t max_queue_size = 8192);
    void shutdown();

    bool enabled() const { return enabled_; }
    void write(LogLevel level, const char* format, ...);
    void flush();

private:
    Logger() = default;
    ~Logger();

    void write_line(std::string line);
    void writer_loop();

    bool enabled_ = false;
    bool async_ = false;
    bool stopping_ = false;
    std::FILE* fp_ = nullptr;
    std::size_t max_queue_size_ = 0;

    std::mutex file_mutex_;
    std::mutex queue_mutex_;
    std::condition_variable not_empty_;
    std::queue<std::string> queue_;
    std::thread writer_;
};

}  // namespace td

#define LOG_DEBUG(fmt, ...) \
    ::td::Logger::instance().write(::td::LogLevel::kDebug, fmt, ##__VA_ARGS__)
#define LOG_INFO(fmt, ...) \
    ::td::Logger::instance().write(::td::LogLevel::kInfo, fmt, ##__VA_ARGS__)
#define LOG_WARN(fmt, ...) \
    ::td::Logger::instance().write(::td::LogLevel::kWarn, fmt, ##__VA_ARGS__)
#define LOG_ERROR(fmt, ...) \
    ::td::Logger::instance().write(::td::LogLevel::kError, fmt, ##__VA_ARGS__)
