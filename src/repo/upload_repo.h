#pragma once

#include <optional>
#include <string>
#include <vector>

namespace td {

struct UploadRecord {
    long long id = 0;
    long long owner_id = 0;
    std::string filename;
    long long total_size = 0;
    int total_chunks = 0;
    std::string status;  // uploading / completed
};

// 分片上传任务的元数据。分片字节本身落盘（storage_dir/tmp/），库里只记索引。
class UploadRepo {
public:
    std::optional<long long> create(long long owner_id, const std::string& filename,
                                    long long total_size, int total_chunks);
    std::optional<UploadRecord> find_by_id(long long id);
    // 幂等：重传同一分片只更新大小（主键 upload_id+chunk_index）
    bool upsert_chunk(long long upload_id, int chunk_index, long long size_bytes);
    // 已收到的分片序号（断点续传时客户端据此补齐缺失分片）
    std::vector<int> list_chunk_indexes(long long upload_id);
    long long chunk_count(long long upload_id);
    bool mark_completed(long long id);
    // 清理任务及其全部分片记录（完成或放弃后调用）
    bool remove(long long id);
};

}  // namespace td
