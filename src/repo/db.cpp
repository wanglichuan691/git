#include "db.h"

#include <cstring>

#include "core/log.h"

namespace td {

namespace {
constexpr std::size_t kColBufSize = 4096;  // 单列结果缓冲（元数据列都很短）
}

DbPool& DbPool::instance() {
    static DbPool pool;
    return pool;
}

MYSQL* DbPool::create_conn() {
    MYSQL* conn = mysql_init(nullptr);
    if (!conn) return nullptr;

    unsigned int timeout = 5;
    mysql_options(conn, MYSQL_OPT_CONNECT_TIMEOUT, &timeout);
    mysql_options(conn, MYSQL_OPT_READ_TIMEOUT,    &timeout);
    mysql_options(conn, MYSQL_OPT_WRITE_TIMEOUT,   &timeout);
    mysql_options(conn, MYSQL_SET_CHARSET_NAME, "utf8mb4");
    // 不设 MYSQL_OPT_RECONNECT:宁可拿到明确的失败,也不要一条状态被悄悄重置的连接

    if (!mysql_real_connect(conn, cfg_.host.c_str(), cfg_.user.c_str(),
                            cfg_.password.c_str(), cfg_.database.c_str(),
                            cfg_.port, nullptr, 0)) {
        LOG_ERROR("connect failed: %s", mysql_error(conn));
        mysql_close(conn);
        return nullptr;
    }
    return conn;
}

bool DbPool::init(const DbConfig& cfg) {
    if (inited_) return true;
    cfg_ = cfg;
    for (int i = 0; i < cfg_.pool_size; ++i) {
        MYSQL* conn = create_conn();
        if (!conn) return false;
        idle_.push(conn);
    }
    inited_ = true;
    return true;
}

void DbPool::shutdown() {
    std::lock_guard<std::mutex> lock(mu_);
    while (!idle_.empty()) {
        mysql_close(idle_.front());
        idle_.pop();
    }
    inited_ = false;
}

MYSQL* DbPool::acquire() {
    std::unique_lock<std::mutex> lock(mu_);
    not_empty_.wait(lock, [this] { return !idle_.empty(); });
    MYSQL* conn = idle_.front();
    idle_.pop();
    return conn;
}

void DbPool::release(MYSQL* conn, bool broken) {
    if (broken) {
        mysql_close(conn);
        conn = create_conn();  // 补一条新连接，保持池大小
    }
    if (conn) {
        std::lock_guard<std::mutex> lock(mu_);
        idle_.push(conn);
    }
    not_empty_.notify_one();
}

// 执行参数化语句。params 全部按字符串绑定，MySQL 负责类型转换。
static bool run_stmt(MYSQL* conn, const std::string& sql,
                     const std::vector<std::string>& params,
                     std::vector<DbRow>* rows, long long* insert_id,
                     long long* affected = nullptr) {
    MYSQL_STMT* stmt = mysql_stmt_init(conn);
    if (!stmt) return false;
    bool ok = false;
    std::vector<MYSQL_BIND> in_binds(params.size());
    std::vector<unsigned long> in_lens(params.size());

    if (mysql_stmt_prepare(stmt, sql.c_str(), sql.size()) != 0) goto done;
    for (std::size_t i = 0; i < params.size(); ++i) {
        in_lens[i] = params[i].size();
        in_binds[i].buffer_type = MYSQL_TYPE_STRING;
        in_binds[i].buffer = const_cast<char*>(params[i].data());
        in_binds[i].buffer_length = params[i].size();
        in_binds[i].length = &in_lens[i];
    }
    if (!params.empty() && mysql_stmt_bind_param(stmt, in_binds.data()) != 0) goto done;
    if (mysql_stmt_execute(stmt) != 0) {
        LOG_WARN("SQL 执行失败: %s | %s", mysql_stmt_error(stmt), sql.c_str());
        goto done;
    }

    if (insert_id) {
        *insert_id = static_cast<long long>(mysql_stmt_insert_id(stmt));
    }
    if (affected) {
        *affected = static_cast<long long>(mysql_stmt_affected_rows(stmt));
    }
    if (rows) {
        MYSQL_RES* meta = mysql_stmt_result_metadata(stmt);
        if (meta) {
            int ncols = mysql_num_fields(meta);
            std::vector<MYSQL_BIND> out_binds(ncols);
            std::vector<std::vector<char>> bufs(ncols, std::vector<char>(kColBufSize));
            std::vector<unsigned long> lens(ncols);
            // 注意不能用 vector<bool>（位压缩代理，取不到 bool*）
            std::unique_ptr<bool[]> nulls(new bool[ncols]());
            std::unique_ptr<bool[]> errs(new bool[ncols]());
            for (int i = 0; i < ncols; ++i) {
                out_binds[i].buffer_type = MYSQL_TYPE_STRING;
                out_binds[i].buffer = bufs[i].data();
                out_binds[i].buffer_length = kColBufSize;
                out_binds[i].length = &lens[i];
                out_binds[i].is_null = &nulls[i];
                out_binds[i].error = &errs[i];
            }
            if (mysql_stmt_bind_result(stmt, out_binds.data()) != 0) {
                mysql_free_result(meta);
                goto done;
            }
            mysql_stmt_store_result(stmt);
            while (mysql_stmt_fetch(stmt) == 0) {
                DbRow row;
                row.reserve(ncols);
                for (int i = 0; i < ncols; ++i) {
                    row.push_back(nulls[i] ? "" : std::string(bufs[i].data(), lens[i]));
                }
                rows->push_back(std::move(row));
            }
            mysql_free_result(meta);
        }
    }
    ok = true;
done:
    mysql_stmt_close(stmt);
    return ok;
}

std::optional<std::vector<DbRow>> DbPool::exec(const std::string& sql,
                                               const std::vector<std::string>& params) {
    MYSQL* conn = acquire();
    std::vector<DbRow> rows;
    bool ok = run_stmt(conn, sql, params, &rows, nullptr);
    bool broken = !ok && mysql_ping(conn) != 0;  // 连接已断则丢弃重建
    release(conn, broken);
    if (!ok) return std::nullopt;
    return rows;
}

std::optional<long long> DbPool::exec_insert(const std::string& sql,
                                             const std::vector<std::string>& params) {
    MYSQL* conn = acquire();
    long long id = 0;
    bool ok = run_stmt(conn, sql, params, nullptr, &id);
    bool broken = !ok && mysql_ping(conn) != 0;
    release(conn, broken);
    if (!ok) return std::nullopt;
    return id;
}

std::optional<long long> DbPool::exec_update(const std::string& sql,
                                             const std::vector<std::string>& params) {
    MYSQL* conn = acquire();
    long long affected = 0;
    bool ok = run_stmt(conn, sql, params, nullptr, nullptr, &affected);
    bool broken = !ok && mysql_ping(conn) != 0;
    release(conn, broken);
    if (!ok) return std::nullopt;
    return affected;
}

bool DbPool::exec_tx(
    const std::vector<std::pair<std::string, std::vector<std::string>>>& statements) {
    MYSQL* conn = acquire();
    // 事务边界语句不支持预处理协议（ERROR 1295），须走普通查询；
    // 业务语句仍然全部参数化。
    auto raw = [conn](const char* sql) { return mysql_query(conn, sql) == 0; };
    bool ok = raw("START TRANSACTION");
    for (const auto& [sql, params] : statements) {
        if (!ok) break;
        ok = run_stmt(conn, sql, params, nullptr, nullptr);
    }
    bool committed = ok && raw("COMMIT");
    if (!committed) {
        raw("ROLLBACK");
    }
    bool broken = !committed && mysql_ping(conn) != 0;
    release(conn, broken);
    return committed;
}

DbConn::~DbConn() = default;

}  // namespace td
