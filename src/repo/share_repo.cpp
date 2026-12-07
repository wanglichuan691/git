#include "share_repo.h"

#include <cstdlib>

#include "db.h"
#include "core/time.h"

namespace td {
namespace {
ShareRecord row_to_share(const DbRow& row) {
    return {std::atoll(row[0].c_str()), row[1], std::atoll(row[2].c_str()),
            std::atoll(row[3].c_str()), std::atoll(row[4].c_str()), row[5], timestamp_utc(row[6]), timestamp_utc(row[7]), row[8], row[9],
            std::atoll(row[10].c_str()), row[11] == "1", row[12]};
}
constexpr const char* kColumns =
    "SELECT s.id, s.token, s.file_id, COALESCE(s.folder_id, 0), s.owner_id, "
    "COALESCE(f.filename, d.name), COALESCE(UNIX_TIMESTAMP(s.expire_at), ''), "
    "UNIX_TIMESTAMP(s.created_at), COALESCE(s.code_hash, ''), s.perm, "
    "s.visit_count, (s.canceled_at IS NULL AND (s.expire_at IS NULL OR s.expire_at > NOW()) "
    "AND ((f.id IS NOT NULL AND f.deleted_at IS NULL) OR (d.id IS NOT NULL AND d.deleted_at IS NULL))), "
    "CASE WHEN s.canceled_at IS NOT NULL THEN 'canceled' "
    "WHEN (f.id IS NULL OR f.deleted_at IS NOT NULL) AND (d.id IS NULL OR d.deleted_at IS NOT NULL) THEN 'deleted' "
    "WHEN s.expire_at IS NOT NULL AND s.expire_at<=NOW() THEN 'expired' ELSE 'active' END "
    "FROM shares s LEFT JOIN files f ON f.id=s.file_id LEFT JOIN folders d ON d.id=s.folder_id ";
}

bool ShareRepo::create(const std::string& token, long long file_id, long long folder_id, long long owner_id,
                       int expire_days, const std::string& code_hash, const std::string& perm) {
    if (expire_days < 0) {
        return DbPool::instance().exec(
            "INSERT INTO shares(token, file_id, folder_id, owner_id, expire_at, code_hash, perm) "
            "VALUES(?, NULLIF(?, 0), NULLIF(?, 0), ?, NULL, NULLIF(?, ''), ?)",
            {token, std::to_string(file_id), std::to_string(folder_id), std::to_string(owner_id), code_hash, perm}).has_value();
    }
    return DbPool::instance().exec(
        "INSERT INTO shares(token, file_id, folder_id, owner_id, expire_at, code_hash, perm) "
        "VALUES(?, NULLIF(?, 0), NULLIF(?, 0), ?, DATE_ADD(NOW(), INTERVAL ? DAY), NULLIF(?, ''), ?)",
        {token, std::to_string(file_id), std::to_string(folder_id), std::to_string(owner_id), std::to_string(expire_days),
         code_hash, perm}).has_value();
}

std::optional<ShareRecord> ShareRepo::find_by_token(const std::string& token) {
    auto rows = DbPool::instance().exec(
        std::string(kColumns) + "WHERE s.token=? AND s.canceled_at IS NULL "
        "AND ((f.id IS NOT NULL AND f.deleted_at IS NULL) OR (d.id IS NOT NULL AND d.deleted_at IS NULL))", {token});
    if (!rows || rows->empty()) return std::nullopt;
    return row_to_share((*rows)[0]);
}

std::vector<ShareRecord> ShareRepo::list_by_owner(long long owner_id) {
    auto rows = DbPool::instance().exec(
        std::string(kColumns) + "WHERE s.owner_id=? ORDER BY s.created_at DESC",
        {std::to_string(owner_id)});
    std::vector<ShareRecord> out;
    if (rows) for (const auto& row : *rows) out.push_back(row_to_share(row));
    return out;
}

bool ShareRepo::remove(const std::string& token, long long owner_id) {
    auto changed = DbPool::instance().exec_update(
        "UPDATE shares SET canceled_at=NOW() WHERE token=? AND owner_id=? AND canceled_at IS NULL",
        {token, std::to_string(owner_id)});
    return changed && *changed > 0;
}

bool ShareRepo::add_visit(const std::string& token) {
    return DbPool::instance().exec(
        "UPDATE shares SET visit_count=visit_count+1 WHERE token=?", {token}).has_value();
}

}  // namespace td
