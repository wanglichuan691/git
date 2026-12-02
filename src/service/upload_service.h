#pragma once

#include <optional>
#include <string>
#include <vector>

#include "repo/upload_repo.h"
#include "service/file_service.h"

namespace td {

// 分片上传业务：分片字节存 <storage_dir>/tmp/up_<任务ID>_<序号>，
// 全部到齐后按序合并成临时文件，交给 FileService 走去重落库路径。
class UploadService {
public:
    UploadService(UploadRepo& repo, FileService& files, std::string storage_dir);

    // 创建上传任务；参数非法返回错误信息
    std::optional<std::string> create(long long uid, const std::string& filename,
                                      long long total_size, int total_chunks,
                                      UploadRecord& out);

    // 校验任务归属且处于 uploading；失败返回 nullopt
    std::optional<UploadRecord> get_owned(long long uid, long long upload_id);

    // 保存一个分片（spool_path 为流式落盘的临时文件，本函数接管之）
    std::optional<std::string> save_chunk(const UploadRecord& up, int chunk_index,
                                          const std::string& spool_path);

    std::vector<int> progress(long long upload_id);

    // 合并全部到齐的分片并落库；成功后清理任务与分片文件。
    // 分片不齐返回错误信息。
    std::optional<std::string> complete(long long uid, const UploadRecord& up,
                                        FileRecord& out);

    // 放弃任务：删记录与分片文件
    bool abort(long long uid, long long upload_id);

    std::string chunk_path(long long upload_id, int chunk_index) const;

private:
    UploadRepo& repo_;
    FileService& files_;
    std::string storage_dir_;
};

}  // namespace td
