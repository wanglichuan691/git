#pragma once

#include <atomic>
#include <string>

namespace td {

// 进程级运行指标（全部原子计数，热路径零锁）。
// /metrics 端点以 Prometheus 文本格式导出。
class Metrics {
public:
    std::atomic<long long> connections_total{0};   // 累计接受连接数
    std::atomic<long long> connections_active{0};  // 当前活跃连接数
    std::atomic<long long> requests_total{0};      // 累计完成请求数
    std::atomic<long long> responses_2xx{0};
    std::atomic<long long> responses_4xx{0};
    std::atomic<long long> responses_5xx{0};

    static Metrics& instance() {
        static Metrics m;
        return m;
    }

    void count_response(int status) {
        ++requests_total;
        if (status < 300) {
            ++responses_2xx;
        } else if (status < 500) {
            ++responses_4xx;
        } else {
            ++responses_5xx;
        }
    }

    std::string render() const {
        auto g = [](std::string& s, const char* name, const char* help,
                    long long v) {
            s += "# HELP ";
            s += name;
            s += " ";
            s += help;
            s += "\n# TYPE ";
            s += name;
            s += " gauge\ntinydrive_";
            s += name;
            s += " " + std::to_string(v) + "\n";
        };
        std::string out;
        g(out, "connections_active", "Current active connections",
          connections_active.load());
        out += "# TYPE tinydrive_connections_total counter\ntinydrive_connections_total " +
               std::to_string(connections_total.load()) + "\n";
        out += "# TYPE tinydrive_requests_total counter\ntinydrive_requests_total " +
               std::to_string(requests_total.load()) + "\n";
        out += "# TYPE tinydrive_responses_total counter\ntinydrive_responses_total{class=\"2xx\"} " +
               std::to_string(responses_2xx.load()) +
               "\ntinydrive_responses_total{class=\"4xx\"} " +
               std::to_string(responses_4xx.load()) +
               "\ntinydrive_responses_total{class=\"5xx\"} " +
               std::to_string(responses_5xx.load()) + "\n";
        return out;
    }

private:
    Metrics() = default;
};

}  // namespace td
