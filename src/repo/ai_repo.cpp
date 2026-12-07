#include "ai_repo.h"

#include <cstdlib>

#include "db.h"

namespace td {

std::optional<long long> AiRepo::create_task(long long owner_id, const std::string& task_type,
                                             const std::string& file_ids_json) {
    return DbPool::instance().exec_insert(
        "INSERT INTO ai_tasks (owner_id, task_type, file_ids) VALUES (?, ?, ?)",
        {std::to_string(owner_id), task_type, file_ids_json});
}

namespace {
AiTask row_to_task(const DbRow& r) {
    return AiTask{std::atoll(r[0].c_str()), std::atoll(r[1].c_str()), r[2], r[3], r[4],
                  r[5], r[6], r[7], r[8], std::atoi(r[9].c_str())};
}
}  // namespace

std::optional<AiTask> AiRepo::find_task(long long id) {
    auto rows = DbPool::instance().exec(
        "SELECT id, owner_id, task_type, status, file_ids, "
        "COALESCE(result_json, ''), error_message, created_at, updated_at, progress "
        "FROM ai_tasks WHERE id = ?",
        {std::to_string(id)});
    if (!rows || rows->empty()) return std::nullopt;
    return row_to_task((*rows)[0]);
}

bool AiRepo::set_running(long long id, int progress) {
    return DbPool::instance()
        .exec("UPDATE ai_tasks SET status = 'running', progress = ? "
              "WHERE id = ? AND status IN ('queued', 'running')",
              {std::to_string(progress), std::to_string(id)})
        .has_value();
}

bool AiRepo::set_succeeded(long long id, const std::string& result_json) {
    return DbPool::instance()
        .exec("UPDATE ai_tasks SET status = 'succeeded', result_json = ?, progress = 100 "
              "WHERE id = ? AND status IN ('queued', 'running')",
              {result_json, std::to_string(id)})
        .has_value();
}

bool AiRepo::set_failed(long long id, const std::string& error) {
    return DbPool::instance()
        .exec("UPDATE ai_tasks SET status = 'failed', error_message = ? "
              "WHERE id = ? AND status IN ('queued', 'running')",
              {error, std::to_string(id)})
        .has_value();
}

bool AiRepo::cancel(long long id, long long owner_id) {
    // 条件更新：只取消排队/进行中的任务；终态任务取消返回 false（受影响 0 行）
    auto affected = DbPool::instance().exec_update(
        "UPDATE ai_tasks SET status = 'canceled' "
        "WHERE id = ? AND owner_id = ? AND status IN ('queued', 'running')",
        {std::to_string(id), std::to_string(owner_id)});
    return affected && *affected > 0;
}

std::optional<AiResult> AiRepo::find_cached(const std::string& sha256,
                                            const std::string& task_type,
                                            const std::string& model_name) {
    auto rows = DbPool::instance().exec(
        "SELECT file_id, COALESCE(summary,''), COALESCE(keywords,''), "
        "COALESCE(category,''), COALESCE(confidence,0), model_name "
        "FROM file_ai_results WHERE sha256 = ? AND task_type = ? AND model_name = ?",
        {sha256, task_type, model_name});
    if (!rows || rows->empty()) return std::nullopt;
    const DbRow& r = (*rows)[0];
    AiResult out;
    out.file_id = std::atoll(r[0].c_str());
    out.summary = r[1];
    out.keywords = r[2];
    out.category = r[3];
    out.confidence = std::atof(r[4].c_str());
    out.model_name = r[5];
    out.from_cache = true;
    return out;
}

bool AiRepo::save_result(long long file_id, const std::string& sha256,
                         const std::string& task_type, const std::string& model_name,
                         const std::string& summary, const std::string& keywords_json,
                         const std::string& category, double confidence) {
    // 缓存键唯一：重复分析同内容同任务则更新（模型输出可能随版本变化）
    return DbPool::instance()
        .exec("INSERT INTO file_ai_results "
              "(file_id, sha256, task_type, model_name, summary, keywords, category, confidence) "
              "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
              "ON DUPLICATE KEY UPDATE file_id = VALUES(file_id), summary = VALUES(summary), "
              "keywords = VALUES(keywords), category = VALUES(category), "
              "confidence = VALUES(confidence)",
              {std::to_string(file_id), sha256, task_type, model_name, summary, keywords_json,
               category, std::to_string(confidence)})
        .has_value();
}

std::vector<AiResult> AiRepo::results_for_file(long long file_id) {
    auto rows = DbPool::instance().exec(
        "SELECT f.id, COALESCE(r.summary,''), COALESCE(r.keywords,''), "
        "COALESCE(r.category,''), COALESCE(r.confidence,0), r.model_name "
        "FROM files f JOIN blobs b ON b.id=f.blob_id JOIN file_ai_results r ON r.sha256=b.sha256 "
        "WHERE f.id=? AND f.deleted_at IS NULL ORDER BY r.id DESC",
        {std::to_string(file_id)});
    std::vector<AiResult> out;
    if (rows) {
        for (const auto& r : *rows) {
            AiResult a;
            a.file_id = std::atoll(r[0].c_str());
            a.summary = r[1];
            a.keywords = r[2];
            a.category = r[3];
            a.confidence = std::atof(r[4].c_str());
            a.model_name = r[5];
            out.push_back(std::move(a));
        }
    }
    return out;
}

bool AiRepo::suggest_tags(long long file_id,
                          const std::vector<std::pair<std::string, double>>& tags) {
    // 已确认的用户标签不被 AI 建议覆盖（UNIQUE + IGNORE）
    for (const auto& [tag, conf] : tags) {
        if (!DbPool::instance()
                 .exec("INSERT IGNORE INTO file_tags (file_id, tag, source, confidence, confirmed) "
                       "VALUES (?, ?, 'ai', ?, 0)",
                       {std::to_string(file_id), tag, std::to_string(conf)})
                 .has_value()) {
            return false;
        }
    }
    return true;
}

bool AiRepo::confirm_tags(long long file_id, const std::vector<std::string>& tags) {
    std::vector<std::pair<std::string, std::vector<std::string>>> stmts;
    for (const auto& tag : tags) {
        // 已存在的建议标记为确认；不存在的作为用户自定义标签插入
        stmts.emplace_back(
            "INSERT INTO file_tags (file_id, tag, source, confidence, confirmed) "
            "VALUES (?, ?, 'user', 1.0, 1) "
            "ON DUPLICATE KEY UPDATE confirmed = 1",
            std::vector<std::string>{std::to_string(file_id), tag});
    }
    return DbPool::instance().exec_tx(stmts);
}

std::vector<FileTag> AiRepo::tags_for_file(long long file_id) {
    auto rows = DbPool::instance().exec(
        "SELECT tag, source, confidence, confirmed FROM file_tags WHERE file_id = ? "
        "ORDER BY confirmed DESC, confidence DESC",
        {std::to_string(file_id)});
    std::vector<FileTag> out;
    if (rows) {
        for (const auto& r : *rows) {
            out.push_back(FileTag{r[0], r[1], std::atof(r[2].c_str()), r[3] != "0"});
        }
    }
    return out;
}

}  // namespace td
