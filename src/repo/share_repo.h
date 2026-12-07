#pragma once

#include <optional>
#include <string>
#include <vector>

namespace td {

struct ShareRecord {
    long long id = 0;
    std::string token;
    long long file_id = 0;
    long long folder_id = 0;
    long long owner_id = 0;
    std::string filename;
    std::string expire_at;
    std::string created_at;
    std::string code_hash;
    std::string perm;
    long long visit_count = 0;
    bool valid = false;
    std::string status;
};

class ShareRepo {
public:
    bool create(const std::string& token, long long file_id, long long folder_id, long long owner_id,
                int expire_days, const std::string& code_hash, const std::string& perm);
    std::optional<ShareRecord> find_by_token(const std::string& token);
    std::vector<ShareRecord> list_by_owner(long long owner_id);
    bool remove(const std::string& token, long long owner_id);
    bool add_visit(const std::string& token);
};

}  // namespace td
