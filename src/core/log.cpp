#include "log.h"

#include <cstdarg>
#include <ctime>
#include <sys/stat.h>

namespace td {

namespace {
const char* level_tag(LogLevel level) {
    switch (level) {
        case LogLevel::kDebug: return "[debug]";
        case LogLevel::kInfo:  return "[info]";
        case LogLevel::kWarn:  return "[warn]";
        case LogLevel::kError: return "[error]";
    }
    return "[?]";
}
}  // namespace

Logger& Logger::instance() {
    static Logger logger;
    return logger;
}

Logger::~Logger() { shutdown(); }

bool Logger::init(const std::string& dir, bool async, std::size_t max_queue_size) {
    if (enabled_) {
        return true;
    }
    ::mkdir(dir.c_str(), 0755);

    std::string path = dir;
    if (!path.empty() && path.back() != '/') {
        path += '/';
    }
    char date[16];
    std::time_t now = std::time(nullptr);
    std::tm tm_now;
    localtime_r(&now, &tm_now);
    std::strftime(date, sizeof(date), "%Y_%m_%d", &tm_now);
    path += date;
    path += ".log";

    fp_ = std::fopen(path.c_str(), "a");
    if (!fp_) {
        return false;
    }
    async_ = async;
    max_queue_size_ = max_queue_size;
    enabled_ = true;
    if (async_) {
        writer_ = std::thread([this] { writer_loop(); });
    }
    return true;
}

void Logger::shutdown() {
    if (!enabled_) {
        return;
    }
    if (async_) {
        {
            std::lock_guard<std::mutex> lock(queue_mutex_);
            stopping_ = true;
        }
        not_empty_.notify_all();
        if (writer_.joinable()) {
            writer_.join();
        }
    }
    flush();
    std::fclose(fp_);
    fp_ = nullptr;
    enabled_ = false;
}

void Logger::write(LogLevel level, const char* format, ...) {
    if (!enabled_) {
        return;
    }
    char timestamp[32];
    std::time_t now = std::time(nullptr);
    std::tm tm_now;
    localtime_r(&now, &tm_now);
    std::strftime(timestamp, sizeof(timestamp), "%Y-%m-%d %H:%M:%S", &tm_now);

    char body[4096];
    va_list args;
    va_start(args, format);
    std::vsnprintf(body, sizeof(body), format, args);
    va_end(args);

    std::string line = timestamp;
    line += ' ';
    line += level_tag(level);
    line += ' ';
    line += body;
    line += '\n';

    if (async_) {
        {
            std::lock_guard<std::mutex> lock(queue_mutex_);
            if (queue_.size() >= max_queue_size_) {
                return;  // 过载时丢弃日志，而不是阻塞工作线程
            }
            queue_.push(std::move(line));
        }
        not_empty_.notify_one();
    } else {
        write_line(std::move(line));
    }
}

void Logger::write_line(std::string line) {
    std::lock_guard<std::mutex> lock(file_mutex_);
    std::fwrite(line.data(), 1, line.size(), fp_);
}

void Logger::writer_loop() {
    while (true) {
        std::string line;
        {
            std::unique_lock<std::mutex> lock(queue_mutex_);
            not_empty_.wait(lock, [this] { return stopping_ || !queue_.empty(); });
            if (queue_.empty()) {  // stopping_ 为真且队列已排空
                return;
            }
            line = std::move(queue_.front());
            queue_.pop();
        }
        write_line(std::move(line));
    }
}

void Logger::flush() {
    std::lock_guard<std::mutex> lock(file_mutex_);
    if (fp_) {
        std::fflush(fp_);
    }
}

}  // namespace td
