#include "range.h"

#include <cctype>
#include <climits>

namespace td {

namespace {

// 解析非负十进制数；失败返回 false
bool parse_uint(const std::string& s, long long& out) {
    if (s.empty()) return false;
    long long v = 0;
    for (char c : s) {
        if (!std::isdigit(static_cast<unsigned char>(c))) return false;
        int d = c - '0';
        if (v > (LLONG_MAX - d) / 10) return false;  // 溢出
        v = v * 10 + d;
    }
    out = v;
    return true;
}

}  // namespace

RangeResult parse_range_header(const std::string& hv, long long total,
                               long long& start, long long& end) {
    if (hv.empty()) return RangeResult::kNone;
    if (hv.compare(0, 6, "bytes=") != 0) return RangeResult::kInvalid;
    std::string spec = hv.substr(6);
    if (spec.find(',') != std::string::npos) return RangeResult::kNone;  // 多区间不支持
    auto dash = spec.find('-');
    if (dash == std::string::npos) return RangeResult::kInvalid;

    std::string first = spec.substr(0, dash);
    std::string last = spec.substr(dash + 1);
    if (total <= 0) return RangeResult::kInvalid;

    if (first.empty()) {
        // bytes=-N：尾部 N 字节
        long long n;
        if (!parse_uint(last, n) || n <= 0) return RangeResult::kInvalid;
        if (n > total) n = total;
        start = total - n;
        end = total - 1;
        return RangeResult::kValid;
    }
    long long s;
    if (!parse_uint(first, s)) return RangeResult::kInvalid;
    if (s >= total) return RangeResult::kInvalid;
    if (last.empty()) {
        start = s;
        end = total - 1;  // bytes=start-
        return RangeResult::kValid;
    }
    long long e;
    if (!parse_uint(last, e)) return RangeResult::kInvalid;
    if (e < s) return RangeResult::kInvalid;
    if (e >= total) e = total - 1;  // 末端越界截断（RFC 允许）
    start = s;
    end = e;
    return RangeResult::kValid;
}

}  // namespace td
