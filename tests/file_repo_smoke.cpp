#include "repo/file_repo.h"
#include "repo/db.h"

#include <iostream>
#include <cstdlib>
#include <string>

namespace {

int g_pass = 0;
int g_fail = 0;

// 不用 assert:release 构建定义了 NDEBUG 时 assert 会整个消失,
// 测试会静默全过。自己记数,失败也继续跑完,一次看到所有问题。
void check(bool ok, const std::string& what) {
    if (ok) { ++g_pass; std::cout << "  [ok]   " << what << '\n'; }
    else    { ++g_fail; std::cout << "  [FAIL] " << what << '\n'; }
}

void check_eq(std::size_t got, std::size_t want, const std::string& what) {
    check(got == want, what + " (got=" + std::to_string(got) +
                       ", want=" + std::to_string(want) + ")");
}

}  // namespace

int main() {
    td::DbConfig cfg;
    cfg.host = "127.0.0.1";
    cfg.user = "td_test";
    cfg.password = "test_password";
    cfg.database = "tinydrive_test";
    if (const char* value = std::getenv("TD_TEST_DB_HOST")) cfg.host = value;
    if (const char* value = std::getenv("TD_TEST_DB_USER")) cfg.user = value;
    if (const char* value = std::getenv("TD_TEST_DB_PASSWORD")) cfg.password = value;
    if (const char* value = std::getenv("TD_TEST_DB_NAME")) cfg.database = value;
    cfg.pool_size = 1;

    auto& db = td::DbPool::instance();
    if (!db.init(cfg)) {
        std::cerr << "连接测试库失败\n";
        return 2;
    }

    db.exec("DELETE FROM files", {});
    if (!db.exec(
            "INSERT INTO files (id, owner_id, filename, size_bytes, storage_path) VALUES "
            "(1, 1, 'report.pdf',         100, '/data/f/1'),"
            "(2, 1, 'photo.png',          200, '/data/f/2'),"
            "(3, 1, 'annual-report.docx', 300, '/data/f/3'),"
            "(4, 2, 'report-private.pdf', 400, '/data/f/4'),"
            "(5, 1, '100%done.txt',       500, '/data/f/5'),"
            "(6, 1, 'my_file.txt',        600, '/data/f/6')",
            {})) {
        std::cerr << "seed 失败:检查测试库连接和表结构\n";
        return 2;
    }

    td::FileRepo repo;

    std::cout << "[0] fixture 就绪\n";
    check_eq(repo.list_by_owner(1).size(), 5, "owner=1 共 5 条(同时验证 list_by_owner)");

    std::cout << "[1] 部分匹配\n";
    auto r1 = repo.search_by_owner(1, "report");
    check_eq(r1.size(), 2, "owner=1 搜 report 命中 2 条");

    std::cout << "[2] 命中内容\n";
    auto r2 = repo.search_by_owner(1, "photo");
    check_eq(r2.size(), 1, "owner=1 搜 photo 命中 1 条");
    if (r2.size() == 1)
        check(r2[0].filename == "photo.png", "命中的是 photo.png");

    std::cout << "[3] 无结果\n";
    check(repo.search_by_owner(1, "not-exist").empty(), "搜不到时返回空数组");

    std::cout << "[4] 空关键词\n";
    auto r4 = repo.search_by_owner(1, "");
    check_eq(r4.size(), 5, "空关键词返回 owner=1 的全部 5 条");

    std::cout << "[5] 用户隔离\n";
    bool all_mine = true;
    for (const auto& f : r1) if (f.owner_id != 1) all_mine = false;
    check(all_mine, "owner=1 的结果里没有 owner=2 的文件");
    check(repo.search_by_owner(1, "private").empty(),
          "owner=1 搜不到 owner=2 的 report-private.pdf");
    check_eq(repo.search_by_owner(2, "report").size(), 1, "owner=2 只搜到自己的 1 条");

    std::cout << "[6] 排序\n";
    check(r4.size() >= 2 && r4[0].id > r4[1].id, "ORDER BY id DESC:首条 id 更大");

    std::cout << "[7] 通配符转义 %\n";
    auto r7 = repo.search_by_owner(1, "%");
    check_eq(r7.size(), 1, "搜 % 只命中真的含 % 的 1 条");
    if (r7.size() == 1)
        check(r7[0].filename == "100%done.txt", "命中的是 100%done.txt");

    std::cout << "[8] 通配符转义 _\n";
    auto r8 = repo.search_by_owner(1, "_");
    check_eq(r8.size(), 1, "搜 _ 只命中真的含 _ 的 1 条");
    if (r8.size() == 1)
        check(r8[0].filename == "my_file.txt", "命中的是 my_file.txt");

    std::cout << "[9] 单引号(注入)\n";
    check(repo.search_by_owner(1, "a'b").empty(), "搜 a'b 不报错、返回空");

    std::cout << "[10] 大小写(信息项,不判失败)\n";
    auto r10 = repo.search_by_owner(1, "REPORT");
    std::cout << "       搜 REPORT 命中 " << r10.size()
              << " 条;期望 2,若为 0 说明这个库的 LIKE 区分大小写\n";

    std::cout << "\n通过 " << g_pass << " 项,失败 " << g_fail << " 项\n";
    return g_fail == 0 ? 0 : 1;
}
