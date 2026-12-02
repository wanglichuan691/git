#pragma once

#include <string>

namespace td {

// 按扩展名识别 MIME 类型；未知类型返回 application/octet-stream
const char* mime_type_of(const std::string& path);

}  // namespace td
