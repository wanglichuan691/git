#pragma once

#include <string>

namespace td {

// 生成 "盐$SHA256(盐:密码)" 格式的哈希串，盐为 16 字节随机数的 hex。
std::string password_hash(const std::string& password);

// 校验密码，常时间比较防时序侧信道。
bool password_verify(const std::string& password, const std::string& stored);

// 生成 32 字节随机 token 的 hex（64 字符），用于 Session。
std::string random_token();

}  // namespace td
