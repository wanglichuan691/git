#pragma once

#include <optional>
#include <string>

namespace td {

struct ShareRecord {
    long long id = 0;
    std::string token;
    long long file_id = 0;
    long long owner_id = 0;
    std::string expire_at;
    bool valid = false;  // expire_at > NOW()，SQL 侧计算
};

class ShareRepo {
public:
    // 创建分享：expire_seconds 秒后过期（在 SQL 侧计算时间，避免时钟不一致）
    bool create(const std::string& token, long long file_id, long long owner_id,
                long long expire_seconds);
    // 按 token 查找（含已过期，valid 字段标记有效性，用于区分 404/410）
    std::optional<ShareRecord> find_by_token(const std::string& token);
    // 撤销（仅创建者可删）
    bool remove(const std::string& token, long long owner_id);
};

}  // namespace td
