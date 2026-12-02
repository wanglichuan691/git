#include "user_repo.h"

#include <cstdlib>

#include "db.h"

namespace td {

namespace {
UserRecord row_to_user(const DbRow& row) {
    return UserRecord{
        std::atoll(row[0].c_str()),
        row[1],
        row[2],
        std::atoll(row[3].c_str()),
    };
}
}  // namespace

std::optional<UserRecord> UserRepo::find_by_name(const std::string& username) {
    auto rows = DbPool::instance().exec(
        "SELECT id, username, password_hash, quota_bytes FROM users WHERE username = ?",
        {username});
    if (!rows || rows->empty()) return std::nullopt;
    return row_to_user((*rows)[0]);
}

std::optional<UserRecord> UserRepo::find_by_id(long long id) {
    auto rows = DbPool::instance().exec(
        "SELECT id, username, password_hash, quota_bytes FROM users WHERE id = ?",
        {std::to_string(id)});
    if (!rows || rows->empty()) return std::nullopt;
    return row_to_user((*rows)[0]);
}

std::optional<long long> UserRepo::create(const std::string& username,
                                          const std::string& password_hash) {
    return DbPool::instance().exec_insert(
        "INSERT INTO users (username, password_hash) VALUES (?, ?)",
        {username, password_hash});
}

}  // namespace td
