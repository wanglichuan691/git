#pragma once

#include <string>

namespace td {

// Range 头解析结果
enum class RangeResult {
    kNone,     // 无 Range 头
    kValid,    // 有效，start/end 已填（闭区间）
    kInvalid,  // 无效，应回 416
};

// 解析 "Range: bytes=start-end" / "bytes=start-" / "bytes=-N"。
// 多区间（multipart）不支持，按 kNone 处理（回 200 全量）。
// start > end、start >= total、语法错误 → kInvalid。
RangeResult parse_range_header(const std::string& header_value, long long total,
                               long long& start, long long& end);

}  // namespace td
