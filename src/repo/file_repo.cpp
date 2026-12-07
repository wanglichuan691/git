#include "file_repo.h"

#include <cstdlib>

#include "db.h"

namespace td {

namespace {

// 统一取有效存储路径：去重文件取 blob 实体路径，历史行取 files.storage_path
constexpr const char* kFileColumns =
    "f.id, f.owner_id, f.filename, f.size_bytes, "
    "COALESCE(b.storage_path, f.storage_path), f.created_at, COALESCE(f.blob_id, 0), "
    "COALESCE(b.sha256, '') ";
constexpr const char* kFileJoin = "FROM files f LEFT JOIN blobs b ON b.id = f.blob_id ";

FileRecord row_to_file(const DbRow& row) {
    return FileRecord{
        std::atoll(row[0].c_str()),
        std::atoll(row[1].c_str()),
        row[2],
        std::atoll(row[3].c_str()),
        row[4],
        row[5],
        std::atoll(row[6].c_str()),
        row[7],
    };
}

BlobRecord row_to_blob(const DbRow& row) {
    return BlobRecord{
        std::atoll(row[0].c_str()),
        row[1],
        std::atoll(row[2].c_str()),
        std::atoll(row[3].c_str()),
        row[4],
    };
}

// 把用户输入转成 LIKE 模式串:% + 转义后的 keyword + %
// 转义 % _ 和转义符本身,避免用户输入的 "100%" 被当成通配
std::string like_pattern(const std::string& keyword) {
    std::string out;
    out.reserve(keyword.size() + 2);
    out.push_back('%');
    for (char c : keyword) {
        if (c == '%' || c == '_' || c == '!') out.push_back('!');
        out.push_back(c);
    }
    out.push_back('%');
    return out;
}

}  // namespace

std::optional<long long> FileRepo::create(long long owner_id, const std::string& filename,
                                          long long size_bytes,
                                          const std::string& storage_path) {
    return DbPool::instance().exec_insert(
        "INSERT INTO files (owner_id, filename, size_bytes, storage_path) VALUES (?, ?, ?, ?)",
        {std::to_string(owner_id), filename, std::to_string(size_bytes), storage_path});
}

std::optional<long long> FileRepo::create_with_blob(long long owner_id,
                                                    const std::string& filename,
                                                    long long size_bytes, long long blob_id) {
    return DbPool::instance().exec_insert(
        "INSERT INTO files (owner_id, filename, size_bytes, storage_path, blob_id) "
        "VALUES (?, ?, ?, '', ?)",
        {std::to_string(owner_id), filename, std::to_string(size_bytes),
         std::to_string(blob_id)});
}

std::optional<FileRecord> FileRepo::find_by_id(long long id) {
    auto rows = DbPool::instance().exec(
        std::string("SELECT ") + kFileColumns + kFileJoin + "WHERE f.id = ? AND f.deleted_at IS NULL",
        {std::to_string(id)});
    if (!rows || rows->empty()) return std::nullopt;
    return row_to_file((*rows)[0]);
}

std::optional<FileRecord> FileRepo::find_by_id_any(long long id) {
    auto rows = DbPool::instance().exec(
        std::string("SELECT ") + kFileColumns + kFileJoin + "WHERE f.id = ?",
        {std::to_string(id)});
    if (!rows || rows->empty()) return std::nullopt;
    return row_to_file((*rows)[0]);
}

std::vector<FileRecord> FileRepo::list_by_owner(long long owner_id) {
    auto rows = DbPool::instance().exec(
        std::string("SELECT ") + kFileColumns + kFileJoin +
            "WHERE f.owner_id = ? AND f.deleted_at IS NULL ORDER BY f.id DESC",
        {std::to_string(owner_id)});
    std::vector<FileRecord> out;
    if (rows) {
        for (const auto& r : *rows) out.push_back(row_to_file(r));
    }
    return out;
}

std::vector<FileRecord> FileRepo::search_by_owner(
    long long owner_id, const std::string& keyword)
{
    auto rows = DbPool::instance().exec(
        std::string("SELECT ") + kFileColumns + kFileJoin +
        "WHERE f.owner_id = ? AND f.deleted_at IS NULL AND f.filename LIKE ? ESCAPE '!' "
        "ORDER BY f.id DESC LIMIT ?",
        {std::to_string(owner_id), like_pattern(keyword),
         std::to_string(100)});

    std::vector<FileRecord> out;
    if (rows) {
        out.reserve(rows->size());
        for (const auto& r : *rows) out.push_back(row_to_file(r));
    }
    return out;
}

bool FileRepo::remove(long long id) {
    return DbPool::instance().exec("DELETE FROM files WHERE id = ?", {std::to_string(id)})
        .has_value();
}

long long FileRepo::used_bytes(long long owner_id) {
    auto rows = DbPool::instance().exec(
        "SELECT COALESCE(SUM(size_bytes), 0) FROM files WHERE owner_id = ?",
        {std::to_string(owner_id)});
    if (!rows || rows->empty()) return 0;
    return std::atoll((*rows)[0][0].c_str());
}

std::optional<BlobRecord> FileRepo::find_blob_by_sha256(const std::string& sha256) {
    auto rows = DbPool::instance().exec(
        "SELECT id, sha256, size_bytes, ref_count, storage_path FROM blobs WHERE sha256 = ?",
        {sha256});
    if (!rows || rows->empty()) return std::nullopt;
    return row_to_blob((*rows)[0]);
}

std::optional<long long> FileRepo::create_blob(const std::string& sha256, long long size_bytes,
                                               const std::string& storage_path) {
    return DbPool::instance().exec_insert(
        "INSERT INTO blobs (sha256, size_bytes, ref_count, storage_path) VALUES (?, ?, 0, ?)",
        {sha256, std::to_string(size_bytes), storage_path});
}

bool FileRepo::remove_blob_if_unused(long long blob_id) {
    auto affected = DbPool::instance().exec_update(
        "DELETE FROM blobs WHERE id = ? AND ref_count = 0", {std::to_string(blob_id)});
    return affected && *affected > 0;
}

bool FileRepo::blob_ref_inc(long long blob_id) {
    auto affected = DbPool::instance().exec_update(
        "UPDATE blobs SET ref_count = ref_count + 1 WHERE id = ?", {std::to_string(blob_id)});
    return affected && *affected > 0;
}

bool FileRepo::blob_ref_dec(long long blob_id) {
    // 条件更新防 UNSIGNED 下溢
    auto affected = DbPool::instance().exec_update(
        "UPDATE blobs SET ref_count = ref_count - 1 WHERE id = ? AND ref_count > 0",
        {std::to_string(blob_id)});
    return affected.has_value();
}

long long FileRepo::count_refs(long long blob_id) {
    auto rows = DbPool::instance().exec(
        "SELECT COUNT(*) FROM files WHERE blob_id = ?", {std::to_string(blob_id)});
    if (!rows || rows->empty()) return 0;
    return std::atoll((*rows)[0][0].c_str());
}

}  // namespace td
