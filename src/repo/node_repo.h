#pragma once

#include <optional>
#include <string>
#include <vector>

#include "repo/file_repo.h"

namespace td {

struct FolderNode {
    long long id = 0;
    long long parent_id = 0;
    std::string name;
    long long count = 0;
};

struct ItemNode {
    std::string id;
    std::string type;
    long long numeric_id = 0;
    long long parent_id = 0;
    std::string name;
    long long size = 0;
    std::string mtime;
    std::string path;
};

struct TrashBatch {
    std::string batch_id;
    std::string root_id;
    std::string root_type;
    std::string root_name;
    long long original_parent = 0;
    long long item_count = 0;
    long long size = 0;
    std::string deleted_at;
    int days_left = 0;
    std::string original_path;
};

class NodeRepo {
public:
    std::vector<FolderNode> tree(long long owner_id);
    std::vector<ItemNode> items(long long owner_id, long long parent_id, const std::string& query,
                                const std::string& type, const std::string& sort, const std::string& order);
    std::optional<long long> create_folder(long long owner_id, long long parent_id,
                                           const std::string& name);
    int rename_move(long long owner_id, const std::string& item_id, const std::string& name,
                    long long parent_id);
    bool folder_exists(long long owner_id, long long folder_id);
    std::optional<ItemNode> item(long long owner_id, const std::string& item_id);
    bool name_available(long long owner_id, long long parent_id, const std::string& name,
                        const std::string& exclude_id = "");
    bool set_file_parent(long long owner_id, long long file_id, long long parent_id);
    bool set_upload_target(long long upload_id, long long parent_id);
    long long upload_target(long long upload_id);
    std::optional<std::string> soft_delete(long long owner_id, const std::string& item_id);
    std::vector<TrashBatch> trash(long long owner_id);
    int restore(long long owner_id, const std::string& batch_id);
    std::vector<std::pair<long long, std::string>> expired_batches();
    std::vector<FileRecord> batch_files(long long owner_id, const std::string& batch_id);
    std::vector<FileRecord> folder_files(long long owner_id, long long folder_id);
    bool delete_batch_records(long long owner_id, const std::string& batch_id);
};

}  // namespace td
