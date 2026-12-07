#include "file_service.h"

#include <cstdio>
#include <fstream>
#include <sstream>
#include <sys/stat.h>
#include <unistd.h>

#include <openssl/evp.h>

#include "core/log.h"
#include "password.h"
#include "repo/db.h"

namespace td {

FileService::FileService(FileRepo& repo, std::string storage_dir)
    : repo_(repo), storage_dir_(std::move(storage_dir)) {
    ::mkdir(storage_dir_.c_str(), 0755);
    ::mkdir((storage_dir_ + "/tmp").c_str(), 0755);    // 流式上传临时区
    ::mkdir((storage_dir_ + "/blobs").c_str(), 0755);  // 去重实体区
}

bool FileService::valid_filename(const std::string& name) {
    if (name.empty() || name.size() > 128 || name == "." || name == "..") return false;
    for (unsigned char c : name) {
        if (c == '/' || c == '\\' || c < 0x20) return false;
    }
    return true;
}

// 流式 SHA-256：分块读入，内存占用与文件大小无关。
// 用 EVP 接口（OpenSSL 3 已弃用低层 SHA256_* 系列）。
std::optional<std::string> FileService::sha256_file(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    if (!f) return std::nullopt;
    EVP_MD_CTX* ctx = EVP_MD_CTX_new();
    if (!ctx) return std::nullopt;
    if (EVP_DigestInit_ex(ctx, EVP_sha256(), nullptr) != 1) {
        EVP_MD_CTX_free(ctx);
        return std::nullopt;
    }
    char buf[1 << 20];  // 1MB 读缓冲
    while (f) {
        f.read(buf, sizeof(buf));
        std::streamsize n = f.gcount();
        if (n > 0) EVP_DigestUpdate(ctx, buf, static_cast<std::size_t>(n));
    }
    unsigned char md[EVP_MAX_MD_SIZE];
    unsigned int md_len = 0;
    bool ok = EVP_DigestFinal_ex(ctx, md, &md_len) == 1;
    EVP_MD_CTX_free(ctx);
    if (!ok) return std::nullopt;
    static const char* hex = "0123456789abcdef";
    std::string out;
    out.reserve(md_len * 2);
    for (unsigned int i = 0; i < md_len; ++i) {
        out += hex[md[i] >> 4];
        out += hex[md[i] & 0x0f];
    }
    return out;
}

// 挂引用：files 行指向已有 blob，引用计数 +1。
// 先加计数再建行：若 blob 恰被并发删除，ref_inc 命中 0 行直接失败，
// 不会产生悬空引用；建行失败则减计数补偿。
std::optional<std::string> FileService::attach_blob(long long uid,
                                                    const std::string& filename,
                                                    const BlobRecord& blob, FileRecord& out) {
    {
        std::lock_guard<std::mutex> lk(blob_mu_);
        if (!repo_.blob_ref_inc(blob.id)) {
            return "实体已被并发清理，请重新上传";
        }
    }
    auto id = repo_.create_with_blob(uid, filename, blob.size_bytes, blob.id);
    if (!id) {
        repo_.blob_ref_dec(blob.id);  // 补偿回滚
        return "写入元数据失败";
    }
    out = FileRecord{*id, uid, filename, blob.size_bytes, blob.storage_path, "", blob.id,
                     blob.sha256};
    return std::nullopt;
}

std::optional<std::string> FileService::save(long long uid, const std::string& filename,
                                             const std::string& content, FileRecord& out) {
    if (!valid_filename(filename)) {
        return "文件名非法（1-128 字符，不含路径分隔符）";
    }
    // 小文件走内存：先写 spool 再走统一的去重落盘路径
    std::string spool = storage_dir_ + "/tmp/small_" + random_token();
    {
        std::ofstream f(spool, std::ios::binary | std::ios::trunc);
        if (!f || !(f << content)) {
            ::unlink(spool.c_str());
            return "文件写入磁盘失败";
        }
    }
    return save_spooled(uid, filename, spool, out);
}

std::optional<std::string> FileService::save_spooled(long long uid,
                                                     const std::string& filename,
                                                     const std::string& spool_path,
                                                     FileRecord& out) {
    if (!valid_filename(filename)) {
        ::unlink(spool_path.c_str());
        return "文件名非法（1-128 字符，不含路径分隔符）";
    }
    struct stat st;
    if (::stat(spool_path.c_str(), &st) != 0) {
        return "临时文件丢失";
    }
    auto sha = sha256_file(spool_path);
    if (!sha) {
        ::unlink(spool_path.c_str());
        return "计算文件哈希失败";
    }

    // 内容已在库：秒传/去重，直接挂引用，临时文件丢弃
    if (auto blob = repo_.find_blob_by_sha256(*sha)) {
        if (blob->size_bytes != st.st_size) {
            // 64 位十六进制哈希相同但大小不同：视为新内容处理（理论上的碰撞防御）
            LOG_WARN("SHA-256 大小不一致: %s", sha->c_str());
        } else {
            auto err = attach_blob(uid, filename, *blob, out);
            ::unlink(spool_path.c_str());
            return err;
        }
    }

    // 新内容：占 blob 行（UNIQUE 约束防并发重复建实体），再 rename 原子落位。
    // 锁只护住「建行 + rename」；attach_blob 内部自取锁，不能在本锁内调用。
    std::string blob_path = storage_dir_ + "/blobs/" + *sha;
    std::optional<long long> blob_id;
    bool rename_failed = false;
    {
        std::lock_guard<std::mutex> lk(blob_mu_);
        blob_id = repo_.create_blob(*sha, st.st_size, blob_path);
        if (blob_id && ::rename(spool_path.c_str(), blob_path.c_str()) != 0) {
            repo_.remove_blob_if_unused(*blob_id);
            blob_id.reset();
            rename_failed = true;
        }
    }
    if (!blob_id) {
        ::unlink(spool_path.c_str());
        if (rename_failed) {
            LOG_ERROR("rename 失败 %s -> %s", spool_path.c_str(), blob_path.c_str());
            return "文件落盘失败";
        }
        // UNIQUE 冲突：并发下另一线程刚建好同一 blob，转为挂引用
        if (auto blob = repo_.find_blob_by_sha256(*sha)) {
            return attach_blob(uid, filename, *blob, out);
        }
        return "写入实体元数据失败";
    }
    BlobRecord blob{*blob_id, *sha, st.st_size, 0, blob_path};
    if (auto err = attach_blob(uid, filename, blob, out)) {
        std::lock_guard<std::mutex> lk(blob_mu_);
        repo_.remove_blob_if_unused(*blob_id);
        ::unlink(blob_path.c_str());
        return err;
    }
    return std::nullopt;
}

std::optional<FileRecord> FileService::get_owned(long long uid, long long file_id) {    auto rec = repo_.find_by_id(file_id);
    if (!rec || rec->owner_id != uid) {
        return std::nullopt;  // 不存在与越权同样表现，不泄露文件是否存在
    }
    return rec;
}

std::optional<std::string> FileService::read_content(const FileRecord& rec) {
    std::ifstream f(rec.storage_path, std::ios::binary);
    if (!f) return std::nullopt;
    std::ostringstream ss;
    ss << f.rdbuf();
    return ss.str();
}

bool FileService::remove_owned(long long uid, long long file_id) {
    auto rec = repo_.find_by_id_any(file_id);
    if (!rec || rec->owner_id != uid) return false;
    if (rec->blob_id != 0) {
        // 事务内删 files 行 + 减引用计数，避免崩溃后计数漂移
        bool ok = DbPool::instance().exec_tx(
            {{"DELETE FROM files WHERE id = ?", {std::to_string(file_id)}},
             {"UPDATE blobs SET ref_count = ref_count - 1 WHERE id = ? AND ref_count > 0",
              {std::to_string(rec->blob_id)}}});
        if (!ok) return false;
        // 条件删除（ref_count=0 才命中）：与秒传的 ref_inc 在同一把锁下互斥，
        // 谁先谁赢——attach 先则删除不命中，删除先则 attach 失败重试。
        std::lock_guard<std::mutex> lk(blob_mu_);
        if (repo_.remove_blob_if_unused(rec->blob_id)) {
            if (::unlink(rec->storage_path.c_str()) != 0) {
                LOG_WARN("blob 实体清理失败（可能已被并发删除）: %s",
                         rec->storage_path.c_str());
            }
        }
        return true;
    }
    // 历史行：实体归 files 独占，直接删
    if (!repo_.remove(file_id)) return false;
    if (::remove(rec->storage_path.c_str()) != 0) {
        LOG_WARN("文件已从库中删除但磁盘清理失败: %s", rec->storage_path.c_str());
    }
    return true;
}

bool FileService::purge_owned(long long uid, long long file_id) {
    return remove_owned(uid, file_id);
}

std::optional<std::string> FileService::replace_spooled(long long uid, long long file_id,
                                                       const std::string& spool_path) {
    auto old = get_owned(uid, file_id);
    if (!old) { ::unlink(spool_path.c_str()); return "文件不存在"; }
    FileRecord fresh;
    if (auto err = save_spooled(uid, old->filename, spool_path, fresh)) return err;
    std::vector<std::pair<std::string, std::vector<std::string>>> changes{
        {"UPDATE files SET blob_id=?, storage_path='', size_bytes=?, updated_at=NOW() "
         "WHERE id=? AND owner_id=? AND deleted_at IS NULL",
         {std::to_string(fresh.blob_id), std::to_string(fresh.size_bytes),
          std::to_string(file_id), std::to_string(uid)}},
        {"DELETE FROM files WHERE id=?", {std::to_string(fresh.id)}},
        {"DELETE FROM file_tags WHERE file_id=?", {std::to_string(file_id)}},
        {"DELETE FROM file_ai_results WHERE file_id=?", {std::to_string(file_id)}},
    };
    if (old->blob_id) changes.push_back({
        "UPDATE blobs SET ref_count=ref_count-1 WHERE id=? AND ref_count>0", {std::to_string(old->blob_id)}});
    if (!DbPool::instance().exec_tx(changes)) {
        purge_owned(uid, fresh.id);
        return "保存修改失败";
    }
    if (old->blob_id) {
        std::lock_guard<std::mutex> lock(blob_mu_);
        if (repo_.remove_blob_if_unused(old->blob_id)) ::unlink(old->storage_path.c_str());
    } else {
        ::unlink(old->storage_path.c_str());
    }
    return std::nullopt;
}

std::vector<FileRecord> FileService::list(long long uid) {
    return repo_.list_by_owner(uid);
}

std::vector<FileRecord> FileService::search(
    long long uid, const std::string& keyword) {
    return repo_.search_by_owner(uid, keyword);
}

}  // namespace td
