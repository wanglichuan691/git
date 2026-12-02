#pragma once

#include <optional>
#include <string>
#include <vector>

namespace td {

struct AiTask {
    long long id = 0;
    long long owner_id = 0;
    std::string task_type;
    std::string status;  // queued/running/succeeded/failed/canceled
    std::string file_ids;     // JSON 文本
    std::string result_json;  // JSON 文本，可能为空
    std::string error_message;
    std::string created_at;
    std::string updated_at;
    int progress = 0;         // 0~100，由 Python 逐文件回调推进
};

struct AiResult {
    long long file_id = 0;
    std::string summary;
    std::string keywords;  // JSON 数组文本
    std::string category;
    double confidence = 0.0;
    std::string model_name;
    bool from_cache = false;
};

struct FileTag {
    std::string tag;
    std::string source;
    double confidence = 1.0;
    bool confirmed = false;
};

// AI 任务的元数据与分析结果。任务状态流转：
// queued -> running -> succeeded/failed（由 Python 回调驱动）。
class AiRepo {
public:
    std::optional<long long> create_task(long long owner_id, const std::string& task_type,
                                         const std::string& file_ids_json);
    std::optional<AiTask> find_task(long long id);
    // 状态更新仅限 Python 回调（内部接口）调用。
    // 全部带「非 canceled」条件：用户取消后，迟到回调不得覆盖终态。
    bool set_running(long long id, int progress);
    bool set_succeeded(long long id, const std::string& result_json);
    bool set_failed(long long id, const std::string& error);
    // 取消：仅 queued/running 可取消；返回 true 表示本次真正取消了
    bool cancel(long long id, long long owner_id);

    // 结果缓存：命中 (sha256, task_type, model) 直接复用
    std::optional<AiResult> find_cached(const std::string& sha256,
                                        const std::string& task_type,
                                        const std::string& model_name);
    bool save_result(long long file_id, const std::string& sha256,
                     const std::string& task_type, const std::string& model_name,
                     const std::string& summary, const std::string& keywords_json,
                     const std::string& category, double confidence);
    std::vector<AiResult> results_for_file(long long file_id);

    // 标签：AI 建议（confirmed=0）-> 用户确认（confirmed=1）
    bool suggest_tags(long long file_id, const std::vector<std::pair<std::string, double>>& tags);
    bool confirm_tags(long long file_id, const std::vector<std::string>& tags);
    std::vector<FileTag> tags_for_file(long long file_id);
};

}  // namespace td
