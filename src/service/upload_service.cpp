#include "upload_service.h"

#include <cstdio>
#include <fstream>
#include <sys/stat.h>
#include <unistd.h>

#include "core/log.h"
#include "password.h"

namespace td {

UploadService::UploadService(UploadRepo& repo, FileService& files, std::string storage_dir)
    : repo_(repo), files_(files), storage_dir_(std::move(storage_dir)) {}

std::string UploadService::chunk_path(long long upload_id, int chunk_index) const {
    return storage_dir_ + "/tmp/up_" + std::to_string(upload_id) + "_" +
           std::to_string(chunk_index);
}

std::optional<std::string> UploadService::create(long long uid, const std::string& filename,
                                                 long long total_size, int total_chunks,
                                                 UploadRecord& out) {
    if (!FileService::valid_filename(filename)) {
        return "文件名非法（1-128 字符，不含路径分隔符）";
    }
    if (total_size <= 0 || total_chunks < 1 || total_chunks > 10000) {
        return "总分片数需在 1~10000 之间且总大小为正";
    }
    auto id = repo_.create(uid, filename, total_size, total_chunks);
    if (!id) return "创建上传任务失败";
    out = UploadRecord{*id, uid, filename, total_size, total_chunks, "uploading"};
    return std::nullopt;
}

std::optional<UploadRecord> UploadService::get_owned(long long uid, long long upload_id) {
    auto up = repo_.find_by_id(upload_id);
    if (!up || up->owner_id != uid || up->status != "uploading") {
        return std::nullopt;
    }
    return up;
}

std::optional<std::string> UploadService::save_chunk(const UploadRecord& up, int chunk_index,
                                                     const std::string& spool_path) {
    if (chunk_index < 0 || chunk_index >= up.total_chunks) {
        ::unlink(spool_path.c_str());
        return "分片序号越界";
    }
    struct stat st;
    if (::stat(spool_path.c_str(), &st) != 0) {
        return "分片临时文件丢失";
    }
    // rename 覆盖旧分片：重传幂等
    std::string dst = chunk_path(up.id, chunk_index);
    if (::rename(spool_path.c_str(), dst.c_str()) != 0) {
        ::unlink(spool_path.c_str());
        LOG_ERROR("分片落盘失败 %s -> %s", spool_path.c_str(), dst.c_str());
        return "分片落盘失败";
    }
    if (!repo_.upsert_chunk(up.id, chunk_index, st.st_size)) {
        ::unlink(dst.c_str());
        return "记录分片失败";
    }
    return std::nullopt;
}

std::vector<int> UploadService::progress(long long upload_id) {
    return repo_.list_chunk_indexes(upload_id);
}

std::optional<std::string> UploadService::complete(long long uid, const UploadRecord& up,
                                                   FileRecord& out) {
    if (repo_.chunk_count(up.id) != up.total_chunks) {
        return "分片未传齐，请先 GET 查询缺失分片";
    }
    // 按序合并到临时文件（流式拷贝，常量内存），再走去重落盘统一入口
    std::string merged = storage_dir_ + "/tmp/merge_" + random_token();
    long long merged_size = 0;
    {
        std::ofstream dst(merged, std::ios::binary | std::ios::trunc);
        if (!dst) return "合并文件创建失败";
        char buf[1 << 20];
        for (int i = 0; i < up.total_chunks; ++i) {
            std::ifstream src(chunk_path(up.id, i), std::ios::binary);
            if (!src) {
                ::unlink(merged.c_str());
                return "分片 " + std::to_string(i) + " 文件缺失";
            }
            while (src) {
                src.read(buf, sizeof(buf));
                std::streamsize n = src.gcount();
                if (n > 0) {
                    dst.write(buf, n);
                    merged_size += n;
                }
            }
        }
        if (!dst) {
            ::unlink(merged.c_str());
            return "合并写盘失败";
        }
    }
    if (merged_size != up.total_size) {
        ::unlink(merged.c_str());
        return "合并后大小与声明不符";
    }
    auto err = files_.save_spooled(uid, up.filename, merged, out);
    if (err) return err;  // save_spooled 已清理 merged
    // 落库成功：清理任务与分片
    for (int i = 0; i < up.total_chunks; ++i) {
        ::unlink(chunk_path(up.id, i).c_str());
    }
    repo_.remove(up.id);
    return std::nullopt;
}

bool UploadService::abort(long long uid, long long upload_id) {
    auto up = repo_.find_by_id(upload_id);
    if (!up || up->owner_id != uid) return false;
    for (int idx : repo_.list_chunk_indexes(upload_id)) {
        ::unlink(chunk_path(upload_id, idx).c_str());
    }
    return repo_.remove(upload_id);
}

}  // namespace td
