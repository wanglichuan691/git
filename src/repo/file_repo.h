#pragma once

#include <optional>
#include <string>
#include <vector>

namespace td {

struct FileRecord {
    long long id = 0;
    long long owner_id = 0;
    std::string filename;
    long long size_bytes = 0;
    // 有效存储路径：指向 blob 实体，历史行为 files.storage_path
    std::string storage_path;
    std::string created_at;
    long long blob_id = 0;  // 0 = 历史行，未接入去重
    std::string sha256;     // blob 内容哈希（历史行为空）
};

// 文件实体（按 SHA-256 内容寻址，引用计数归零后删除）
struct BlobRecord {
    long long id = 0;
    std::string sha256;
    long long size_bytes = 0;
    long long ref_count = 0;
    std::string storage_path;
};

class FileRepo {
public:
    std::optional<long long> create(long long owner_id, const std::string& filename,
                                    long long size_bytes, const std::string& storage_path);
    // 去重引用：files 行指向已有 blob，不再单独存实体
    std::optional<long long> create_with_blob(long long owner_id, const std::string& filename,
                                              long long size_bytes, long long blob_id);
    std::optional<FileRecord> find_by_id(long long id);
    std::optional<FileRecord> find_by_id_any(long long id);
    std::vector<FileRecord> list_by_owner(long long owner_id);
    std::vector<FileRecord> search_by_owner(
    long long owner_id, const std::string& keyword);
    bool remove(long long id);
    // 用户已用存储字节数（按逻辑大小计，去重不影响配额口径）
    long long used_bytes(long long owner_id);

    // ---- blob 实体操作 ----
    std::optional<BlobRecord> find_blob_by_sha256(const std::string& sha256);
    std::optional<long long> create_blob(const std::string& sha256, long long size_bytes,
                                         const std::string& storage_path);
    // 仅当无人引用（ref_count=0）时删除；返回 true 表示本次真正删掉了行
    bool remove_blob_if_unused(long long blob_id);
    // 引用计数增减；返回 false 表示 blob 不存在或计数已到 0（并发兜底判定）
    bool blob_ref_inc(long long blob_id);
    bool blob_ref_dec(long long blob_id);
    // 某 blob 仍被多少 files 行引用（监控/核对用）
    long long count_refs(long long blob_id);
};

}  // namespace td
