#pragma once

#include <condition_variable>
#include <memory>
#include <mutex>
#include <optional>
#include <queue>
#include <string>
#include <vector>

#include <mysql/mysql.h>

namespace td {

// 一行查询结果：列名 -> 文本值（数值列由 MySQL 转成字符串）
using DbRow = std::vector<std::string>;

struct DbConfig {
    std::string host = "127.0.0.1";
    unsigned int port = 3306;
    std::string user;
    std::string password;
    std::string database;
    int pool_size = 8;
};

// MySQL 连接池：预创建 N 条连接，acquire/release 配对使用。
// 所有 SQL 一律走 mysql_stmt 预处理（参数化），杜绝拼接注入。
class DbPool {
public:
    static DbPool& instance();

    bool init(const DbConfig& cfg);
    void shutdown();

    // 参数化查询：SELECT 返回行集；INSERT/UPDATE/DELETE 返回空vector。
    // 失败（SQL 错误、连接断开且重连失败）返回 nullopt。
    std::optional<std::vector<DbRow>> exec(const std::string& sql,
                                           const std::vector<std::string>& params);
    // INSERT 专用：返回自增主键
    std::optional<long long> exec_insert(const std::string& sql,
                                         const std::vector<std::string>& params);
    // UPDATE/DELETE 专用：返回受影响行数（用于条件更新的并发判定）
    std::optional<long long> exec_update(const std::string& sql,
                                         const std::vector<std::string>& params);

    // 事务：同一连接上顺序执行多条语句，任一失败整体回滚。
    // statements = (SQL, 参数) 列表。成功返回 true。
    bool exec_tx(const std::vector<std::pair<std::string, std::vector<std::string>>>& statements);

private:
    MYSQL* acquire();
    void release(MYSQL* conn, bool broken);
    MYSQL* create_conn();

    DbConfig cfg_;
    std::mutex mu_;
    std::condition_variable not_empty_;
    std::queue<MYSQL*> idle_;
    bool inited_ = false;
};

// RAII 连接句柄（备查；当前 exec 内部自管理）
class DbConn {
public:
    ~DbConn();
    DbConn(const DbConn&) = delete;
    DbConn& operator=(const DbConn&) = delete;
private:
    friend class DbPool;
    explicit DbConn(MYSQL* conn) : conn_(conn) {}
    MYSQL* conn_;
};

}  // namespace td
