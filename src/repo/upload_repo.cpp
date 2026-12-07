#include "upload_repo.h"

#include <cstdlib>

#include "db.h"

namespace td {

std::optional<long long> UploadRepo::create(long long owner_id, const std::string& filename,
                                            long long total_size, int total_chunks) {
    return DbPool::instance().exec_insert(
        "INSERT INTO uploads (owner_id, filename, total_size, total_chunks) "
        "VALUES (?, ?, ?, ?)",
        {std::to_string(owner_id), filename, std::to_string(total_size),
         std::to_string(total_chunks)});
}

std::optional<UploadRecord> UploadRepo::find_by_id(long long id) {
    auto rows = DbPool::instance().exec(
        "SELECT id, owner_id, filename, total_size, total_chunks, status "
        "FROM uploads WHERE id = ?",
        {std::to_string(id)});
    if (!rows || rows->empty()) return std::nullopt;
    const DbRow& r = (*rows)[0];
    return UploadRecord{std::atoll(r[0].c_str()), std::atoll(r[1].c_str()), r[2],
                        std::atoll(r[3].c_str()),  std::atoi(r[4].c_str()),  r[5]};
}

bool UploadRepo::upsert_chunk(long long upload_id, int chunk_index, long long size_bytes) {
    return DbPool::instance()
        .exec("INSERT INTO upload_chunks (upload_id, chunk_index, size_bytes) "
              "VALUES (?, ?, ?) ON DUPLICATE KEY UPDATE size_bytes = VALUES(size_bytes)",
              {std::to_string(upload_id), std::to_string(chunk_index),
               std::to_string(size_bytes)})
        .has_value();
}

std::vector<int> UploadRepo::list_chunk_indexes(long long upload_id) {
    auto rows = DbPool::instance().exec(
        "SELECT chunk_index FROM upload_chunks WHERE upload_id = ? ORDER BY chunk_index",
        {std::to_string(upload_id)});
    std::vector<int> out;
    if (rows) {
        for (const auto& r : *rows) out.push_back(std::atoi(r[0].c_str()));
    }
    return out;
}

long long UploadRepo::chunk_count(long long upload_id) {
    auto rows = DbPool::instance().exec(
        "SELECT COUNT(*) FROM upload_chunks WHERE upload_id = ?",
        {std::to_string(upload_id)});
    if (!rows || rows->empty()) return 0;
    return std::atoll((*rows)[0][0].c_str());
}

bool UploadRepo::mark_completed(long long id) {
    return DbPool::instance()
        .exec("UPDATE uploads SET status = 'completed' WHERE id = ?", {std::to_string(id)})
        .has_value();
}

bool UploadRepo::remove(long long id) {
    return DbPool::instance().exec_tx(
        {{"DELETE FROM upload_chunks WHERE upload_id = ?", {std::to_string(id)}},
         {"DELETE FROM upload_targets WHERE upload_id = ?", {std::to_string(id)}},
         {"DELETE FROM uploads WHERE id = ?", {std::to_string(id)}}});
}

}  // namespace td
