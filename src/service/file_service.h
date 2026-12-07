#pragma once

#include <mutex>
#include <optional>
#include <string>

#include "repo/file_repo.h"

namespace td {

// 文件业务：上传落盘、内容寻址去重、元数据管理、归属权检查。
// 存储约定：实体按 SHA-256 存于 <storage_dir>/blobs/<哈希>，files 行经 blob_id 引用；
// 磁盘路径不含用户输入，天然免疫路径穿越。
class FileService {
public:
    FileService(FileRepo& repo, std::string storage_dir);

    // 保存上传内容；失败返回错误信息
    std::optional<std::string> save(long long uid, const std::string& filename,
                                    const std::string& content, FileRecord& out);

    // 保存流式上传（body 已在 spool_path）：先散列再去重落位，失败清理并回滚。
    std::optional<std::string> save_spooled(long long uid, const std::string& filename,
                                            const std::string& spool_path,
                                            FileRecord& out);

    // 秒传：内容已在库（同 SHA-256 的 blob 存在），直接挂一条 files 引用。
    std::optional<std::string> attach_blob(long long uid, const std::string& filename,
                                           const BlobRecord& blob, FileRecord& out);

    // 流式计算文件 SHA-256（1MB 缓冲，常量内存）；失败返回 nullopt
    static std::optional<std::string> sha256_file(const std::string& path);

    // 读取文件内容；越权返回 nullopt（区分见 owns()）
    std::optional<FileRecord> get_owned(long long uid, long long file_id);

    // 读取磁盘内容
    static std::optional<std::string> read_content(const FileRecord& rec);

    bool remove_owned(long long uid, long long file_id);
    bool purge_owned(long long uid, long long file_id);
    std::optional<std::string> replace_spooled(long long uid, long long file_id,
                                               const std::string& spool_path);

    std::vector<FileRecord> list(long long uid);
    std::vector<FileRecord> search(long long uid, const std::string& keyword);

    // 文件名合法性：非空、<=128、不含路径分隔符与控制字符
    static bool valid_filename(const std::string& name);

private:
    FileRepo& repo_;
    std::string storage_dir_;
    // 串行化 blob 实体的创建/删除，防止「删旧实体」与「同内容新建」并发打架
    std::mutex blob_mu_;
};

}  // namespace td
