#include "share_repo.h"

#include <cstdlib>

#include "db.h"

namespace td {

bool ShareRepo::create(const std::string& token, long long file_id, long long owner_id,
                       long long expire_seconds) {
    return DbPool::instance()
        .exec("INSERT INTO shares (token, file_id, owner_id, expire_at) "
              "VALUES (?, ?, ?, DATE_ADD(NOW(), INTERVAL ? SECOND))",
              {token, std::to_string(file_id), std::to_string(owner_id),
               std::to_string(expire_seconds)})
        .has_value();
}

std::optional<ShareRecord> ShareRepo::find_by_token(const std::string& token) {
    auto rows = DbPool::instance().exec(
        "SELECT id, token, file_id, owner_id, expire_at, (expire_at > NOW()) FROM shares "
        "WHERE token = ?",
        {token});
    if (!rows || rows->empty()) return std::nullopt;
    const auto& r = (*rows)[0];
    return ShareRecord{std::atoll(r[0].c_str()), r[1], std::atoll(r[2].c_str()),
                       std::atoll(r[3].c_str()), r[4], r[5] == "1"};
}

bool ShareRepo::remove(const std::string& token, long long owner_id) {
    return DbPool::instance()
        .exec("DELETE FROM shares WHERE token = ? AND owner_id = ?",
              {token, std::to_string(owner_id)})
        .has_value();
}

}  // namespace td
