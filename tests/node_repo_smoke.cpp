#include "repo/db.h"
#include "repo/node_repo.h"

#include <iostream>
#include <cstdlib>

namespace {
void check(bool ok, const char* message) {
    if (!ok) {
        std::cerr << "[FAIL] " << message << '\n';
        std::exit(1);
    }
}
}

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
    if (!db.init(cfg)) return 2;
    db.exec("DELETE FROM delete_roots", {});
    db.exec("DELETE FROM upload_targets", {});
    db.exec("DELETE FROM folders", {});
    db.exec("DELETE FROM files", {});

    td::NodeRepo repo;
    auto parent = repo.create_folder(91, 0, "项目资料");
    check(parent.has_value(), "create root folder");
    auto child = repo.create_folder(91, *parent, "设计稿");
    check(child.has_value(), "create child folder");
    check(!repo.create_folder(91, 0, "项目资料"), "duplicate folder rejected");
    check(repo.set_upload_target(77, *child), "save upload target");
    check(repo.upload_target(77) == *child, "read upload target");
    db.exec("INSERT INTO files(id, owner_id, filename, size_bytes, storage_path, parent_id) "
            "VALUES(1, 91, 'meeting.md', 128, '/tmp/meeting.md', ?)", {std::to_string(*child)});
    check(repo.set_file_parent(91, 1, *child), "set file parent");

    auto tree = repo.tree(91);
    check(tree.size() == 2, "folder tree has two folders");
    auto found = repo.items(91, 0, "meeting", "all", "size", "desc");
    check(found.size() == 1 && found[0].path.find("项目资料") != std::string::npos,
          "global search returns parent path");
    check(repo.rename_move(91, "d" + std::to_string(*child), "设计稿", *child) == 400,
          "folder cannot move into itself");
    check(repo.rename_move(91, "d" + std::to_string(*child), "视觉设计", *parent) == 0,
          "rename folder in place");

    auto batch = repo.soft_delete(91, "d" + std::to_string(*parent));
    check(batch.has_value(), "soft delete folder tree");
    auto trash = repo.trash(91);
    std::cerr << "trash batches=" << trash.size() << " count=" << (trash.empty() ? 0 : trash[0].item_count)
              << " size=" << (trash.empty() ? 0 : trash[0].size) << '\n';
    check(trash.size() == 1 && trash[0].item_count == 3 && trash[0].size == 128,
          "trash groups the whole batch");
    check(repo.restore(91, *batch) == 0, "restore batch");
    check(repo.items(91, 0, "meeting", "all", "name", "asc").size() == 1,
          "restored file is visible");
    std::cout << "node_repo_smoke passed\n";
}
