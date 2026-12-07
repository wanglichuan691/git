#include "node_repo.h"

#include <algorithm>
#include <cstdlib>
#include <charconv>
#include <unordered_map>

#include "db.h"
#include "core/time.h"
#include "service/password.h"

namespace td {
namespace {

constexpr const char* kFileColumns =
    "f.id, f.owner_id, f.filename, f.size_bytes, COALESCE(b.storage_path, f.storage_path), "
    "f.created_at, COALESCE(f.blob_id, 0), COALESCE(b.sha256, '') ";

FileRecord file_row(const DbRow& row) {
    return {std::atoll(row[0].c_str()), std::atoll(row[1].c_str()), row[2],
            std::atoll(row[3].c_str()), row[4], row[5], std::atoll(row[6].c_str()), row[7]};
}

bool valid_name(const std::string& name) {
    if (name.empty() || name.size() > 128 || name == "." || name == "..") return false;
    for (unsigned char c : name) {
        if (c == '/' || c == '\\' || c < 0x20) return false;
    }
    return true;
}

std::string like_pattern(const std::string& value) {
    std::string out = "%";
    for (char c : value) {
        if (c == '%' || c == '_' || c == '!') out.push_back('!');
        out.push_back(c);
    }
    return out + "%";
}

std::pair<std::string, long long> parse_item(const std::string& id) {
    if (id.size() < 2 || (id[0] != 'f' && id[0] != 'd')) return {"", 0};
    long long number = 0;
    auto parsed = std::from_chars(id.data() + 1, id.data() + id.size(), number);
    if (parsed.ec != std::errc() || parsed.ptr != id.data() + id.size() || number <= 0) return {"", 0};
    return {id.substr(0, 1), number};
}

std::string category(const std::string& name) {
    auto dot = name.rfind('.');
    std::string ext = dot == std::string::npos ? "" : name.substr(dot + 1);
    std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);
    if (ext == "png" || ext == "jpg" || ext == "jpeg" || ext == "gif" || ext == "webp" ||
        ext == "svg" || ext == "bmp") return "image";
    if (ext == "js" || ext == "mjs" || ext == "ts" || ext == "tsx" || ext == "json" ||
        ext == "py" || ext == "java" || ext == "go" || ext == "sh" || ext == "css" ||
        ext == "html" || ext == "sql" || ext == "yml" || ext == "yaml") return "code";
    if (ext == "zip" || ext == "rar" || ext == "7z" || ext == "tar" || ext == "gz" ||
        ext == "deb" || ext == "exe" || ext == "dmg" || ext == "apk") return "zip";
    if (ext == "md" || ext == "markdown" || ext == "pdf" || ext == "doc" || ext == "docx" ||
        ext == "rtf" || ext == "txt" || ext == "xls" || ext == "xlsx" || ext == "ppt" ||
        ext == "pptx" || ext == "odt" || ext == "ods" || ext == "odp" || ext == "csv") return "doc";
    return "other";
}

}  // namespace

std::vector<FolderNode> NodeRepo::tree(long long owner_id) {
    auto rows = DbPool::instance().exec(
        "SELECT f.id, COALESCE(f.parent_id, 0), f.name, "
        "(SELECT COUNT(*) FROM folders c WHERE c.parent_id=f.id AND c.deleted_at IS NULL) + "
        "(SELECT COUNT(*) FROM files x WHERE x.parent_id=f.id AND x.deleted_at IS NULL) "
        "FROM folders f WHERE f.owner_id=? AND f.deleted_at IS NULL ORDER BY f.name",
        {std::to_string(owner_id)});
    std::vector<FolderNode> out;
    if (rows) {
        for (const auto& r : *rows) {
            out.push_back({std::atoll(r[0].c_str()), std::atoll(r[1].c_str()), r[2],
                           std::atoll(r[3].c_str())});
        }
    }
    return out;
}

std::vector<ItemNode> NodeRepo::items(long long owner_id, long long parent_id,
                                      const std::string& query, const std::string& type,
                                      const std::string& sort, const std::string& order) {
    std::vector<ItemNode> out;
    auto folders = DbPool::instance().exec(
        std::string("SELECT id, COALESCE(parent_id, 0), name, UNIX_TIMESTAMP(updated_at) FROM folders WHERE owner_id=? "
        "AND deleted_at IS NULL") + (query.empty() ? " AND COALESCE(parent_id, 0)=?" : " AND name LIKE ? ESCAPE '!'"),
        {std::to_string(owner_id), query.empty() ? std::to_string(parent_id) : like_pattern(query)});
    std::unordered_map<long long, FolderNode> paths;
    for (const auto& node : tree(owner_id)) paths[node.id] = node;
    auto path_of = [&](long long id) {
        std::string path;
        for (int depth = 0; id && depth < 32; ++depth) {
            auto it = paths.find(id);
            if (it == paths.end()) break;
            path = it->second.name + (path.empty() ? "" : " / " + path);
            id = it->second.parent_id;
        }
        return path;
    };
    if (folders) {
        for (const auto& r : *folders) {
            long long id = std::atoll(r[0].c_str());
            long long parent = std::atoll(r[1].c_str());
            auto size_rows = DbPool::instance().exec(
                "WITH RECURSIVE sub AS (SELECT id FROM folders WHERE id=? UNION ALL "
                "SELECT f.id FROM folders f JOIN sub s ON f.parent_id=s.id) "
                "SELECT COALESCE(SUM(size_bytes), 0) FROM files WHERE parent_id IN (SELECT id FROM sub) "
                "AND deleted_at IS NULL", {std::to_string(id)});
            long long size = size_rows && !size_rows->empty() ? std::atoll((*size_rows)[0][0].c_str()) : 0;
            out.push_back({"d" + std::to_string(id), "folder", id, parent, r[2], size, timestamp_utc(r[3]),
                           path_of(parent)});
        }
    }
    auto files = DbPool::instance().exec(
        std::string("SELECT id, COALESCE(parent_id, 0), filename, size_bytes, UNIX_TIMESTAMP(updated_at) FROM files "
        "WHERE owner_id=? AND deleted_at IS NULL") +
            (query.empty() ? " AND COALESCE(parent_id, 0)=?" : " AND filename LIKE ? ESCAPE '!'"),
        {std::to_string(owner_id), query.empty() ? std::to_string(parent_id) : like_pattern(query)});
    if (files) {
        for (const auto& r : *files) {
            long long parent = std::atoll(r[1].c_str());
            out.push_back({"f" + std::to_string(std::atoll(r[0].c_str())), "file",
                           std::atoll(r[0].c_str()), parent, r[2], std::atoll(r[3].c_str()), timestamp_utc(r[4]),
                           path_of(parent)});
        }
    }
    if (!type.empty() && type != "all") {
        out.erase(std::remove_if(out.begin(), out.end(), [&](const ItemNode& item) {
            return item.type == "file" && category(item.name) != type;
        }), out.end());
    }
    bool asc = order == "asc";
    std::sort(out.begin(), out.end(), [&](const ItemNode& a, const ItemNode& b) {
        if (a.type != b.type) return a.type == "folder";
        if (sort == "name") return asc ? a.name < b.name : a.name > b.name;
        if (sort == "size") return asc ? a.size < b.size : a.size > b.size;
        return asc ? a.mtime < b.mtime : a.mtime > b.mtime;
    });
    return out;
}

bool NodeRepo::folder_exists(long long owner_id, long long folder_id) {
    if (folder_id == 0) return true;
    auto rows = DbPool::instance().exec(
        "SELECT id FROM folders WHERE id=? AND owner_id=? AND deleted_at IS NULL",
        {std::to_string(folder_id), std::to_string(owner_id)});
    return rows && !rows->empty();
}

std::optional<ItemNode> NodeRepo::item(long long owner_id, const std::string& item_id) {
    auto [kind, id] = parse_item(item_id);
    if (kind.empty()) return std::nullopt;
    const std::string table = kind == "d" ? "folders" : "files";
    auto rows = DbPool::instance().exec(
        "SELECT COALESCE(parent_id, 0), " + std::string(kind == "d" ? "name" : "filename") +
        " FROM " + table + " WHERE id=? AND owner_id=? AND deleted_at IS NULL",
        {std::to_string(id), std::to_string(owner_id)});
    if (!rows || rows->empty()) return std::nullopt;
    return ItemNode{item_id, kind == "d" ? "folder" : "file", id,
                    std::atoll((*rows)[0][0].c_str()), (*rows)[0][1], 0, "", ""};
}

bool NodeRepo::name_available(long long owner_id, long long parent_id, const std::string& name,
                              const std::string& exclude_id) {
    auto rows = DbPool::instance().exec(
        "SELECT CONCAT('d', id) FROM folders WHERE owner_id=? AND COALESCE(parent_id, 0)=? "
        "AND name=? AND deleted_at IS NULL AND CONCAT('d', id)<>? UNION ALL "
        "SELECT CONCAT('f', id) FROM files WHERE owner_id=? AND COALESCE(parent_id, 0)=? "
        "AND filename=? AND deleted_at IS NULL AND CONCAT('f', id)<>?",
        {std::to_string(owner_id), std::to_string(parent_id), name, exclude_id,
         std::to_string(owner_id), std::to_string(parent_id), name, exclude_id});
    return rows && rows->empty();
}

std::optional<long long> NodeRepo::create_folder(long long owner_id, long long parent_id,
                                                 const std::string& name) {
    if (!valid_name(name) || !folder_exists(owner_id, parent_id)) return std::nullopt;
    if (!name_available(owner_id, parent_id, name)) return std::nullopt;
    return DbPool::instance().exec_insert(
        "INSERT INTO folders(owner_id, parent_id, name) VALUES(?, NULLIF(?, 0), ?)",
        {std::to_string(owner_id), std::to_string(parent_id), name});
}

int NodeRepo::rename_move(long long owner_id, const std::string& item_id,
                          const std::string& name, long long parent_id) {
    auto [kind, id] = parse_item(item_id);
    auto existing = item(owner_id, item_id);
    if (!existing || !folder_exists(owner_id, parent_id)) return 404;
    if (!valid_name(name)) return 400;
    if (kind == "d" && id == parent_id) return 400;
    if (kind == "d") {
        auto cycle = DbPool::instance().exec(
            "WITH RECURSIVE sub AS (SELECT id FROM folders WHERE id=? UNION ALL "
            "SELECT f.id FROM folders f JOIN sub s ON f.parent_id=s.id) "
            "SELECT COUNT(*) FROM sub WHERE id=?", {std::to_string(id), std::to_string(parent_id)});
        if (!cycle || std::atoll((*cycle)[0][0].c_str()) != 0) return 400;
    }
    std::string table = kind == "d" ? "folders" : "files";
    std::string name_column = kind == "d" ? "name" : "filename";
    if (!name_available(owner_id, parent_id, name, item_id)) return 409;
    if (existing->name == name && existing->parent_id == parent_id) return 0;
    auto result = DbPool::instance().exec_update(
        "UPDATE " + table + " SET " + name_column + "=?, parent_id=NULLIF(?, 0) "
        "WHERE id=? AND owner_id=? AND deleted_at IS NULL",
        {name, std::to_string(parent_id), std::to_string(id), std::to_string(owner_id)});
    if (!result) return 500;
    return *result > 0 ? 0 : 404;
}

bool NodeRepo::set_file_parent(long long owner_id, long long file_id, long long parent_id) {
    if (!folder_exists(owner_id, parent_id)) return false;
    auto changed = DbPool::instance().exec_update(
        "UPDATE files SET parent_id=NULLIF(?, 0) WHERE id=? AND owner_id=? AND deleted_at IS NULL",
        {std::to_string(parent_id), std::to_string(file_id), std::to_string(owner_id)});
    return changed.has_value();
}

bool NodeRepo::set_upload_target(long long upload_id, long long parent_id) {
    return DbPool::instance().exec(
        "INSERT INTO upload_targets(upload_id, parent_id) VALUES(?, NULLIF(?, 0)) "
        "ON DUPLICATE KEY UPDATE parent_id=VALUES(parent_id)",
        {std::to_string(upload_id), std::to_string(parent_id)}).has_value();
}

long long NodeRepo::upload_target(long long upload_id) {
    auto rows = DbPool::instance().exec(
        "SELECT COALESCE(parent_id, 0) FROM upload_targets WHERE upload_id=?", {std::to_string(upload_id)});
    return rows && !rows->empty() ? std::atoll((*rows)[0][0].c_str()) : 0;
}

std::optional<std::string> NodeRepo::soft_delete(long long owner_id, const std::string& item_id) {
    auto [kind, id] = parse_item(item_id);
    if (kind.empty() || id <= 0) return std::nullopt;
    std::string batch = random_token();
    std::vector<std::pair<std::string, std::vector<std::string>>> statements;
    if (kind == "d") {
        auto descendants = DbPool::instance().exec(
            "WITH RECURSIVE sub AS (SELECT id FROM folders WHERE id=? UNION ALL "
            "SELECT f.id FROM folders f JOIN sub s ON f.parent_id=s.id) SELECT id FROM sub",
            {std::to_string(id)});
        if (!descendants) return std::nullopt;
        std::vector<std::string> ids;
        for (const auto& row : *descendants) ids.push_back(row[0]);
        std::string placeholders = ids.empty() ? "0" : "";
        for (std::size_t index = 0; index < ids.size(); ++index) {
            if (index) placeholders += ',';
            placeholders += ids[index];
        }
        statements.push_back({"UPDATE folders SET deleted_at=NOW(), delete_batch=? "
              "WHERE owner_id=? AND deleted_at IS NULL AND id IN (" + placeholders + ")",
              {batch, std::to_string(owner_id)}});
        statements.push_back({"UPDATE files SET deleted_at=NOW(), delete_batch=? "
              "WHERE owner_id=? AND deleted_at IS NULL AND parent_id IN (" + placeholders + ")",
              {batch, std::to_string(owner_id)}});
    } else {
        statements.push_back({"UPDATE files SET deleted_at=NOW(), delete_batch=? "
              "WHERE id=? AND owner_id=? AND deleted_at IS NULL",
              {batch, std::to_string(id), std::to_string(owner_id)}});
    }
    auto root = DbPool::instance().exec(
        "SELECT COALESCE(parent_id, 0) FROM " + std::string(kind == "d" ? "folders" : "files") +
        " WHERE id=? AND owner_id=? AND deleted_at IS NULL",
        {std::to_string(id), std::to_string(owner_id)});
    if (!root || root->empty()) return std::nullopt;
    statements.push_back({"INSERT INTO delete_roots(batch_id, owner_id, item_id, item_type, original_parent) "
                          "VALUES(?, ?, ?, ?, NULLIF(?, 0))",
                          {batch, std::to_string(owner_id), std::to_string(id), kind, (*root)[0][0]}});
    if (!DbPool::instance().exec_tx(statements)) return std::nullopt;
    return batch;
}

std::vector<TrashBatch> NodeRepo::trash(long long owner_id) {
    auto roots = DbPool::instance().exec(
        "SELECT batch_id, item_id, item_type, COALESCE(original_parent, 0), "
        "UNIX_TIMESTAMP(created_at) FROM delete_roots WHERE owner_id=? "
        "ORDER BY created_at DESC", {std::to_string(owner_id)});
    std::vector<TrashBatch> out;
    if (!roots) return out;
    for (const auto& r : *roots) {
        TrashBatch batch{r[0], r[1], r[2], "", std::atoll(r[3].c_str()), 0, 0, timestamp_utc(r[4]), 0, "全部文件"};
        for (long long parent = batch.original_parent, depth = 0; parent && depth < 1000; ++depth) {
            auto location = DbPool::instance().exec("SELECT name, COALESCE(parent_id, 0) FROM folders "
                "WHERE id=? AND owner_id=?", {std::to_string(parent), std::to_string(owner_id)});
            if (!location || location->empty()) break;
            batch.original_path.insert(std::string("全部文件").size(), " / " + (*location)[0][0]);
            parent = std::atoll((*location)[0][1].c_str());
        }
        auto files = DbPool::instance().exec(
            "SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM files WHERE owner_id=? AND delete_batch=?",
            {std::to_string(owner_id), batch.batch_id});
        auto folders = DbPool::instance().exec(
            "SELECT COUNT(*) FROM folders WHERE owner_id=? AND delete_batch=?",
            {std::to_string(owner_id), batch.batch_id});
        if (files && !files->empty()) {
            batch.item_count += std::atoll((*files)[0][0].c_str());
            batch.size = std::atoll((*files)[0][1].c_str());
        }
        if (folders && !folders->empty()) batch.item_count += std::atoll((*folders)[0][0].c_str());
        std::string table = batch.root_type == "d" ? "folders" : "files";
        std::string name_column = batch.root_type == "d" ? "name" : "filename";
        auto name = DbPool::instance().exec(
            "SELECT " + name_column + ", GREATEST(0, CEIL(TIMESTAMPDIFF(SECOND, NOW(), "
            "DATE_ADD(deleted_at, INTERVAL 30 DAY))/86400)) FROM " + table +
            " WHERE id=? AND owner_id=? AND delete_batch=?",
            {batch.root_id, std::to_string(owner_id), batch.batch_id});
        if (name && !name->empty()) {
            batch.root_name = (*name)[0][0];
            batch.days_left = std::atoi((*name)[0][1].c_str());
        }
        out.push_back(std::move(batch));
    }
    return out;
}

int NodeRepo::restore(long long owner_id, const std::string& batch_id) {
    auto roots = DbPool::instance().exec(
        "SELECT item_id, item_type, COALESCE(original_parent, 0) FROM delete_roots "
        "WHERE batch_id=? AND owner_id=?", {batch_id, std::to_string(owner_id)});
    if (!roots || roots->empty()) return 404;
    const auto& r = (*roots)[0];
    long long id = std::atoll(r[0].c_str());
    long long parent = std::atoll(r[2].c_str());
    if (!folder_exists(owner_id, parent)) parent = 0;
    std::string table = r[1] == "d" ? "folders" : "files";
    auto root = DbPool::instance().exec("SELECT " + std::string(r[1] == "d" ? "name" : "filename") +
        " FROM " + table + " WHERE id=? AND owner_id=? AND delete_batch=?",
        {std::to_string(id), std::to_string(owner_id), batch_id});
    if (!root || root->empty()) return 404;
    if (!name_available(owner_id, parent, (*root)[0][0])) return 409;
    std::vector<std::pair<std::string, std::vector<std::string>>> statements{
        {"UPDATE folders SET deleted_at=NULL, delete_batch=NULL, "
         "parent_id=IF(?='d' AND id=?, NULLIF(?, 0), parent_id) WHERE owner_id=? AND delete_batch=?",
         {r[1], std::to_string(id), std::to_string(parent), std::to_string(owner_id), batch_id}},
        {"UPDATE files SET deleted_at=NULL, delete_batch=NULL, "
         "parent_id=IF(?='f' AND id=?, NULLIF(?, 0), parent_id) WHERE owner_id=? AND delete_batch=?",
         {r[1], std::to_string(id), std::to_string(parent), std::to_string(owner_id), batch_id}},
        {"DELETE FROM delete_roots WHERE batch_id=? AND owner_id=?", {batch_id, std::to_string(owner_id)}},
    };
    return DbPool::instance().exec_tx(statements) ? 0 : 500;
}

std::vector<std::pair<long long, std::string>> NodeRepo::expired_batches() {
    auto rows = DbPool::instance().exec("SELECT owner_id, batch_id FROM delete_roots "
        "WHERE created_at <= DATE_SUB(NOW(), INTERVAL 30 DAY)", {});
    std::vector<std::pair<long long, std::string>> out;
    if (rows) for (const auto& row : *rows) out.emplace_back(std::atoll(row[0].c_str()), row[1]);
    return out;
}

std::vector<FileRecord> NodeRepo::batch_files(long long owner_id, const std::string& batch_id) {
    auto rows = DbPool::instance().exec(
        std::string("SELECT ") + kFileColumns + "FROM files f LEFT JOIN blobs b ON b.id=f.blob_id "
        "WHERE f.owner_id=? AND f.delete_batch=?", {std::to_string(owner_id), batch_id});
    std::vector<FileRecord> out;
    if (rows) for (const auto& r : *rows) out.push_back(file_row(r));
    return out;
}

std::vector<FileRecord> NodeRepo::folder_files(long long owner_id, long long folder_id) {
    auto rows = DbPool::instance().exec(
        std::string("WITH RECURSIVE sub AS (SELECT id FROM folders WHERE id=? UNION ALL "
        "SELECT f.id FROM folders f JOIN sub s ON f.parent_id=s.id) SELECT ") + kFileColumns +
        "FROM files f LEFT JOIN blobs b ON b.id=f.blob_id WHERE f.owner_id=? AND f.deleted_at IS NULL "
        "AND f.parent_id IN (SELECT id FROM sub) ORDER BY f.filename",
        {std::to_string(folder_id), std::to_string(owner_id)});
    std::vector<FileRecord> out;
    if (rows) for (const auto& row : *rows) out.push_back(file_row(row));
    return out;
}

bool NodeRepo::delete_batch_records(long long owner_id, const std::string& batch_id) {
    return DbPool::instance().exec_tx({
        {"DELETE FROM folders WHERE owner_id=? AND delete_batch=?", {std::to_string(owner_id), batch_id}},
        {"DELETE FROM delete_roots WHERE batch_id=? AND owner_id=?", {batch_id, std::to_string(owner_id)}},
    });
}

}  // namespace td
