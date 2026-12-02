#pragma once

#include <optional>
#include <string>

namespace td {

struct UserRecord {
    long long id = 0;
    std::string username;
    std::string password_hash;  // "盐$sha256十六进制"
    long long quota_bytes = 0;
};

class UserRepo {
public:
    std::optional<UserRecord> find_by_name(const std::string& username);
    std::optional<UserRecord> find_by_id(long long id);
    // 创建用户；用户名冲突或 SQL 失败返回 nullopt
    std::optional<long long> create(const std::string& username,
                                    const std::string& password_hash);
};

}  // namespace td
