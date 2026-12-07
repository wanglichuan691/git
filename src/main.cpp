#include <algorithm>
#include <cctype>
#include <chrono>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <sys/stat.h>
#include <unistd.h>

#include "core/json.h"
#include "core/metrics.h"
#include "http/mime.h"
#include "http/range.h"
#include "http/static_files.h"
#include "net/http_client.h"
#include "net/server.h"
#include "repo/ai_repo.h"
#include "repo/db.h"
#include "repo/node_repo.h"
#include "repo/share_repo.h"
#include "repo/upload_repo.h"
#include "repo/user_repo.h"
#include "service/auth_service.h"
#include "service/file_service.h"
#include "service/password.h"
#include "service/rate_limit.h"
#include "service/upload_service.h"

namespace {

void usage(const char* prog) {
    std::fprintf(stderr,
                 "用法: %s [-p 端口] [-t 线程数] [-m 0(LT)/1(ET)] [-q 队列上限]\n"
                 "        [-o 空闲超时秒] [-l 日志目录] [-s 同步日志]\n"
                 "        [-dh 数据库主机] [-du 用户] [-dw 密码] [-dd 库名] [-dn 连接池大小]\n"
                 "        [-w 站点根目录] [-sd 文件存储目录] [-pc Office 预览缓存目录]\n"
                 "        [-ai AI 服务地址] [-ait 内部服务密钥] [-cb AI 回调地址]\n",
                 prog);
}

// 从 JSON 请求体取字符串字段；缺失返回空串
std::string json_field(const td::HttpRequest& req, const std::string& key) {
    auto json = td::json_parse(req.body);
    if (!json) return "";
    return json->get_string(key).value_or("");
}

td::HttpResponse forward_chat(const std::string& url, const std::string& body,
                              const std::string& token) {
    // 模型调用在 Python 服务的后台线程里执行。
    auto reply = td::http_post_json(url, body, token, 2000);
    if (!reply || !td::json_parse(reply->body)) {
        return td::HttpResponse::error(502, "大模型客服暂时不可用");
    }
    auto response = td::HttpResponse::json(reply->status, std::move(reply->body));
    response.headers["Cache-Control"] = "no-store";
    return response;
}

// 构造文件下载响应：支持 Range 断点下载（206/416），sendfile 流式发送
td::HttpResponse make_download_response(const td::HttpRequest& req, const std::string& path,
                                        const std::string& filename,
                                        const std::string& content_type) {
    struct stat st;
    if (::stat(path.c_str(), &st) != 0) {
        return td::HttpResponse::error(404, "file gone");
    }
    long long total = st.st_size;
    long long start = 0, end = total - 1;
    auto rr = td::parse_range_header(req.header("Range"), total, start, end);
    if (rr == td::RangeResult::kInvalid) {
        auto resp = td::HttpResponse::error(416, "range not satisfiable");
        resp.headers["Content-Range"] = "bytes */" + std::to_string(total);
        return resp;
    }
    int status = rr == td::RangeResult::kValid ? 206 : 200;
    std::size_t len = total > 0 ? static_cast<std::size_t>(end - start + 1) : 0;
    auto resp = td::HttpResponse::file(status, path, start, len);
    resp.headers["Content-Type"] = content_type;
    resp.headers["Content-Disposition"] =
        "attachment; filename=\"" + td::json_escape(filename) + "\"";
    resp.headers["Accept-Ranges"] = "bytes";
    if (rr == td::RangeResult::kValid) {
        resp.headers["Content-Range"] =
            "bytes " + std::to_string(start) + "-" + std::to_string(end) + "/" +
            std::to_string(total);
    }
    return resp;
}

// 解析 /api/uploads/{id}/chunks/{n}；成功返回 true
bool parse_chunk_path(const std::string& path, long long& upload_id, int& chunk_index) {
    const std::string prefix = "/api/uploads/";
    const std::string mid = "/chunks/";
    if (path.compare(0, prefix.size(), prefix) != 0) return false;
    auto pos = path.find(mid, prefix.size());
    if (pos == std::string::npos) return false;
    std::string a = path.substr(prefix.size(), pos - prefix.size());
    std::string b = path.substr(pos + mid.size());
    if (a.empty() || b.empty()) return false;
    for (char c : a) {
        if (!std::isdigit(static_cast<unsigned char>(c))) return false;
    }
    for (char c : b) {
        if (!std::isdigit(static_cast<unsigned char>(c))) return false;
    }
    upload_id = std::atoll(a.c_str());
    chunk_index = std::atoi(b.c_str());
    return true;
}

// AI 分析支持的文件类型（按扩展名白名单；docx/xlsx/图片 OCR 留待后续）
bool ai_supported(const std::string& filename) {
    auto dot = filename.rfind('.');
    if (dot == std::string::npos) return false;
    std::string ext = filename.substr(dot + 1);
    for (auto& c : ext) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    static const char* kExts[] = {"txt", "md", "markdown", "html", "htm",
                                  "pdf", "docx", "xlsx", "json", "csv", "log"};
    for (const char* e : kExts) {
        if (ext == e) return true;
    }
    return false;
}

}  // namespace

int main(int argc, char* argv[]) {
    td::ServerOptions opts;
    for (int i = 1; i < argc; ++i) {
        if (!std::strcmp(argv[i], "-p") && i + 1 < argc) {
            opts.port = static_cast<std::uint16_t>(std::atoi(argv[++i]));
        } else if (!std::strcmp(argv[i], "-t") && i + 1 < argc) {
            opts.thread_count = static_cast<std::size_t>(std::atoi(argv[++i]));
        } else if (!std::strcmp(argv[i], "-m") && i + 1 < argc) {
            opts.use_et = std::atoi(argv[++i]) != 0;
        } else if (!std::strcmp(argv[i], "-q") && i + 1 < argc) {
            opts.max_queue = static_cast<std::size_t>(std::atoi(argv[++i]));
        } else if (!std::strcmp(argv[i], "-o") && i + 1 < argc) {
            opts.idle_timeout_sec = std::atoi(argv[++i]);
        } else if (!std::strcmp(argv[i], "-l") && i + 1 < argc) {
            opts.log_dir = argv[++i];
        } else if (!std::strcmp(argv[i], "-s")) {
            opts.async_log = false;
        } else if (!std::strcmp(argv[i], "-dh") && i + 1 < argc) {
            opts.db.host = argv[++i];
        } else if (!std::strcmp(argv[i], "-du") && i + 1 < argc) {
            opts.db.user = argv[++i];
        } else if (!std::strcmp(argv[i], "-dw") && i + 1 < argc) {
            opts.db.password = argv[++i];
        } else if (!std::strcmp(argv[i], "-dd") && i + 1 < argc) {
            opts.db.database = argv[++i];
        } else if (!std::strcmp(argv[i], "-dn") && i + 1 < argc) {
            opts.db.pool_size = std::atoi(argv[++i]);
        } else if (!std::strcmp(argv[i], "-w") && i + 1 < argc) {
            opts.web_root = argv[++i];
        } else if (!std::strcmp(argv[i], "-sd") && i + 1 < argc) {
            opts.storage_dir = argv[++i];
        } else if (!std::strcmp(argv[i], "-pc") && i + 1 < argc) {
            opts.preview_cache_dir = argv[++i];
        } else if (!std::strcmp(argv[i], "-ai") && i + 1 < argc) {
            opts.ai_service_url = argv[++i];
        } else if (!std::strcmp(argv[i], "-ait") && i + 1 < argc) {
            opts.ai_service_token = argv[++i];
        } else if (!std::strcmp(argv[i], "-cb") && i + 1 < argc) {
            opts.ai_callback_url = argv[++i];
        } else {
            usage(argv[0]);
            return 1;
        }
    }

    if (!td::DbPool::instance().init(opts.db)) {
        std::fprintf(stderr, "数据库连接失败\n");
        return 1;
    }

    // 业务服务对象（进程级单例生命周期）
    static td::UserRepo user_repo;
    static td::SessionManager sessions;
    static td::AuthService auth(user_repo, sessions);
    static td::StaticFiles static_files(opts.web_root);
    static td::FileRepo file_repo;
    static td::FileService file_service(file_repo, opts.storage_dir);
    static td::ShareRepo share_repo;
    static td::UploadRepo upload_repo;
    static td::UploadService upload_service(upload_repo, file_service, opts.storage_dir);
    static td::NodeRepo node_repo;
    static std::recursive_mutex workspace_mu;
    // 每用户限流：20 req/s，突发 40（仅 /api 受保护接口）
    static td::RateLimiter api_limiter(20.0, 40.0);
    static td::AiRepo ai_repo;
    // AI 任务派发专用线程池：只发内部 HTTP，不执行模型计算
    static td::ThreadPool ai_pool(2, 100);
    if (opts.ai_callback_url.empty()) {
        opts.ai_callback_url = "http://127.0.0.1:" + std::to_string(opts.port);
    }
    // static：无捕获路由 lambda 可直接引用
    static const std::string ai_url = opts.ai_service_url;
    static const std::string ai_token = opts.ai_service_token;
    static const std::string ai_callback = opts.ai_callback_url;
    static const std::string preview_cache = opts.preview_cache_dir.empty()
        ? opts.storage_dir + "/previews" : opts.preview_cache_dir;

    td::Router router;

    // ---- 公开接口 ----
    // 运行指标（Prometheus 文本格式）；不在 /api 下，中间件自动放行
    router.add(td::HttpMethod::kGet, "/metrics", [](const td::HttpRequest&, td::Context&) {
        auto resp = td::HttpResponse::text(200, td::Metrics::instance().render());
        resp.headers["Content-Type"] = "text/plain; version=0.0.4";
        return resp;
    });

    router.add(td::HttpMethod::kPost, "/api/register",
               [](const td::HttpRequest& req, td::Context&) {
                   long long uid = 0;
                   auto err = auth.register_user(json_field(req, "username"),
                                                 json_field(req, "password"), uid);
                   if (err) {
                       int status = (*err == "用户名已被占用") ? 409 : 400;
                       return td::HttpResponse::error(status, *err);
                   }
                   return td::HttpResponse::json(201, "{\"id\":" + std::to_string(uid) + "}");
               });
    router.add(td::HttpMethod::kPost, "/api/login",
               [](const td::HttpRequest& req, td::Context&) {
                   auto token = auth.login(json_field(req, "username"),
                                           json_field(req, "password"));
                   if (!token) {
                       return td::HttpResponse::error(401, "用户名或密码错误");
                   }
                   return td::HttpResponse::json(200, "{\"token\":\"" + *token + "\"}");
               });

    // ---- 认证中间件：/api 下除公开接口外一律要求 Bearer token ----
    router.use([](const td::HttpRequest& req, td::Context& ctx, td::HttpResponse& out) {
        if (req.path == "/api/register" || req.path == "/api/login" ||
            req.path == "/api/ping") {
            return true;
        }
        if (req.path.compare(0, 5, "/api/") != 0) {
            return true;  // 静态资源放行
        }
        auto uid = auth.authenticate(req.header("Authorization"));
        if (!uid) {
            out = td::HttpResponse::error(401, "unauthorized");
            return false;
        }
        if (!api_limiter.allow(*uid)) {
            out = td::HttpResponse::error(429, "rate limited");
            return false;
        }
        ctx.attrs["uid"] = std::to_string(*uid);
        return true;
    });

    // ---- 受保护接口 ----
    router.add(td::HttpMethod::kGet, "/api/ping", [](const td::HttpRequest&, td::Context&) {
        return td::HttpResponse::json(200, "{\"ok\":true}");
    });

    // 上传：POST /api/files?name=<文件名>，body 为原始字节。
    // 流式接管时 body 已落盘到 req.spool_file（见下方 spool 钩子）。
    router.add(td::HttpMethod::kPost, "/api/files",
               [](const td::HttpRequest& req, td::Context& ctx) {
                   std::lock_guard<std::recursive_mutex> lock(workspace_mu);
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   std::string name = req.query_param("name");
                   long long parent_id = std::atoll(req.query_param("parent_id").c_str());
                   if (!node_repo.folder_exists(uid, parent_id)) {
                       return td::HttpResponse::error(404, "目标文件夹不存在");
                   }
                   if (!node_repo.name_available(uid, parent_id, name)) {
                       return td::HttpResponse::error(409, "同目录已有同名项，请重命名后上传");
                   }
                   td::FileRecord rec;
                   if (!req.spool_file.empty()) {
                       // 最终配额校验：以实际收到的字节数为准
                       struct stat st;
                       if (::stat(req.spool_file.c_str(), &st) != 0) {
                           return td::HttpResponse::error(500, "spool lost");
                       }
                       auto user = user_repo.find_by_id(uid);
                       long long used = file_repo.used_bytes(uid);
                       if (user && used + st.st_size > user->quota_bytes) {
                           ::unlink(req.spool_file.c_str());
                           return td::HttpResponse::error(413, "配额不足");
                       }
                       auto err = file_service.save_spooled(uid, name, req.spool_file, rec);
                       if (err) return td::HttpResponse::error(400, *err);
                   } else {
                       auto err = file_service.save(uid, name, req.body, rec);
                       if (err) return td::HttpResponse::error(400, *err);
                   }
                   if (!node_repo.set_file_parent(uid, rec.id, parent_id)) {
                       return td::HttpResponse::error(500, "保存目标文件夹失败");
                   }
                   return td::HttpResponse::json(
                       201, "{\"id\":" + std::to_string(rec.id) +
                            ",\"filename\":\"" + td::json_escape(rec.filename) +
                            "\",\"size_bytes\":" + std::to_string(rec.size_bytes) + "}");
               });

    // 秒传探测：POST /api/files/check  {"sha256","filename","size_bytes"}
    // 内容已在库则直接挂引用返回 201 {"instant":true}，否则 {"instant":false} 走正常上传。
    router.add(td::HttpMethod::kPost, "/api/files/check",
               [](const td::HttpRequest& req, td::Context& ctx) {
                   std::lock_guard<std::recursive_mutex> lock(workspace_mu);
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   auto json = td::json_parse(req.body);
                   if (!json || !json->is_object()) {
                       return td::HttpResponse::error(400, "bad json");
                   }
                   std::string sha = json->get_string("sha256").value_or("");
                   std::string name = json->get_string("filename").value_or("");
                   long long size = 0;
                   auto& obj = json->as_object();
                   auto it = obj.find("size_bytes");
                   if (it != obj.end() && it->second.is_number()) {
                       size = static_cast<long long>(it->second.as_number());
                   }
                   long long parent_id = 0;
                   it = obj.find("parent_id");
                   if (it != obj.end() && it->second.is_number()) {
                       parent_id = static_cast<long long>(it->second.as_number());
                   }
                   if (sha.size() != 64 || !td::FileService::valid_filename(name) || size < 0) {
                       return td::HttpResponse::error(400, "参数非法");
                   }
                   if (!node_repo.folder_exists(uid, parent_id)) {
                       return td::HttpResponse::error(404, "目标文件夹不存在");
                   }
                   if (size > 200LL * 1024 * 1024) return td::HttpResponse::error(413, "单文件上限 200 MB");
                   if (!node_repo.name_available(uid, parent_id, name)) {
                       return td::HttpResponse::error(409, "同目录已有同名项，请重命名后上传");
                   }
                   auto blob = file_repo.find_blob_by_sha256(sha);
                   if (!blob || blob->size_bytes != size) {
                       return td::HttpResponse::json(200, "{\"instant\":false}");
                   }
                   // 秒传同样占用逻辑配额
                   auto user = user_repo.find_by_id(uid);
                   if (user && file_repo.used_bytes(uid) + size > user->quota_bytes) {
                       return td::HttpResponse::error(413, "配额不足");
                   }
                   td::FileRecord rec;
                   auto err = file_service.attach_blob(uid, name, *blob, rec);
                   if (err) return td::HttpResponse::error(409, *err);
                   if (!node_repo.set_file_parent(uid, rec.id, parent_id)) {
                       return td::HttpResponse::error(500, "保存目标文件夹失败");
                   }
                   return td::HttpResponse::json(
                       201, "{\"instant\":true,\"id\":" + std::to_string(rec.id) +
                            ",\"filename\":\"" + td::json_escape(rec.filename) +
                            "\",\"size_bytes\":" + std::to_string(rec.size_bytes) + "}");
               });

    // ---- 分片上传（断点续传）----
    // 创建任务：POST /api/uploads  {"filename","total_size","total_chunks"}
    router.add(td::HttpMethod::kPost, "/api/uploads",
               [](const td::HttpRequest& req, td::Context& ctx) {
                   std::lock_guard<std::recursive_mutex> lock(workspace_mu);
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   auto json = td::json_parse(req.body);
                   if (!json || !json->is_object()) {
                       return td::HttpResponse::error(400, "bad json");
                   }
                   std::string name = json->get_string("filename").value_or("");
                   long long total_size = 0, total_chunks = 0;
                   auto& obj = json->as_object();
                   auto it = obj.find("total_size");
                   if (it != obj.end() && it->second.is_number()) {
                       total_size = static_cast<long long>(it->second.as_number());
                   }
                   it = obj.find("total_chunks");
                   if (it != obj.end() && it->second.is_number()) {
                       total_chunks = static_cast<long long>(it->second.as_number());
                   }
                   long long parent_id = 0;
                   it = obj.find("parent_id");
                   if (it != obj.end() && it->second.is_number()) {
                       parent_id = static_cast<long long>(it->second.as_number());
                   }
                   if (!node_repo.folder_exists(uid, parent_id)) {
                       return td::HttpResponse::error(404, "目标文件夹不存在");
                   }
                   if (total_size > 200LL * 1024 * 1024) return td::HttpResponse::error(413, "单文件上限 200 MB");
                   if (!node_repo.name_available(uid, parent_id, name)) {
                       return td::HttpResponse::error(409, "同目录已有同名项，请重命名后上传");
                   }
                   // 配额预检（合并落库前还会以实际大小复检）
                   auto user = user_repo.find_by_id(uid);
                   if (user && file_repo.used_bytes(uid) + total_size > user->quota_bytes) {
                       return td::HttpResponse::error(413, "配额不足");
                   }
                   td::UploadRecord up;
                   auto err = upload_service.create(uid, name, total_size,
                                                    static_cast<int>(total_chunks), up);
                   if (err) return td::HttpResponse::error(400, *err);
                   if (!node_repo.set_upload_target(up.id, parent_id)) {
                       return td::HttpResponse::error(500, "保存上传目标失败");
                   }
                   return td::HttpResponse::json(201, "{\"id\":" + std::to_string(up.id) + "}");
               });

    // 传分片：PUT /api/uploads/{id}/chunks/{n}，body 经 spool 钩子流式落盘
    router.add(td::HttpMethod::kPut, "/api/uploads/{id}/chunks/{n}",
               [](const td::HttpRequest& req, td::Context& ctx) {
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   auto up = upload_service.get_owned(
                       uid, std::atoll(ctx.param("id").c_str()));
                   if (!up) return td::HttpResponse::error(404, "upload not found");
                   if (req.spool_file.empty()) {
                       return td::HttpResponse::error(400, "expect spooled body");
                   }
                   int n = std::atoi(ctx.param("n").c_str());
                   auto err = upload_service.save_chunk(*up, n, req.spool_file);
                   if (err) return td::HttpResponse::error(400, *err);
                   return td::HttpResponse::json(201, "{\"received\":" + std::to_string(n) + "}");
               });

    // 查进度：GET /api/uploads/{id}（断点续传：客户端据此补传缺失分片）
    router.add(td::HttpMethod::kGet, "/api/uploads/{id}",
               [](const td::HttpRequest&, td::Context& ctx) {
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   auto up = upload_service.get_owned(
                       uid, std::atoll(ctx.param("id").c_str()));
                   if (!up) return td::HttpResponse::error(404, "upload not found");
                   std::string out = "{\"id\":" + std::to_string(up->id) +
                                     ",\"filename\":\"" + td::json_escape(up->filename) +
                                     "\",\"parent_id\":" + std::to_string(node_repo.upload_target(up->id)) +
                                     ",\"total_size\":" + std::to_string(up->total_size) +
                                     ",\"total_chunks\":" + std::to_string(up->total_chunks) +
                                     ",\"chunks\":[";
                   bool first = true;
                   for (int idx : upload_service.progress(up->id)) {
                       if (!first) out += ',';
                       first = false;
                       out += std::to_string(idx);
                   }
                   out += "]}";
                   return td::HttpResponse::json(200, std::move(out));
               });

    // 合并落库：POST /api/uploads/{id}/complete
    router.add(td::HttpMethod::kPost, "/api/uploads/{id}/complete",
               [](const td::HttpRequest&, td::Context& ctx) {
                   std::lock_guard<std::recursive_mutex> lock(workspace_mu);
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   auto up = upload_service.get_owned(
                       uid, std::atoll(ctx.param("id").c_str()));
                   if (!up) return td::HttpResponse::error(404, "upload not found");
                   const long long parent_id = node_repo.upload_target(up->id);
                   if (!node_repo.folder_exists(uid, parent_id)) return td::HttpResponse::error(404, "目标文件夹不存在");
                   if (!node_repo.name_available(uid, parent_id, up->filename)) {
                       return td::HttpResponse::error(409, "同目录已有同名项，请重命名后上传");
                   }
                   // 配额复检：以任务声明的总大小为准
                   auto user = user_repo.find_by_id(uid);
                   if (user &&
                       file_repo.used_bytes(uid) + up->total_size > user->quota_bytes) {
                       return td::HttpResponse::error(413, "配额不足");
                   }
                   td::FileRecord rec;
                   auto err = upload_service.complete(uid, *up, rec);
                   if (err) return td::HttpResponse::error(400, *err);
                   if (!node_repo.set_file_parent(uid, rec.id, parent_id)) {
                       return td::HttpResponse::error(500, "保存目标文件夹失败");
                   }
                   return td::HttpResponse::json(
                       201, "{\"id\":" + std::to_string(rec.id) +
                            ",\"filename\":\"" + td::json_escape(rec.filename) +
                            "\",\"size_bytes\":" + std::to_string(rec.size_bytes) + "}");
               });

    // 放弃任务：DELETE /api/uploads/{id}
    router.add(td::HttpMethod::kDelete, "/api/uploads/{id}",
               [](const td::HttpRequest&, td::Context& ctx) {
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   if (!upload_service.abort(uid, std::atoll(ctx.param("id").c_str()))) {
                       return td::HttpResponse::error(404, "upload not found");
                   }
                   return td::HttpResponse::json(200, "{\"ok\":true}");
               });

    const auto forward_assistant = [](const td::HttpRequest& req, td::Context& ctx,
                                      const char* internal_path, const std::string& operation = "") {
        const long long uid = std::atoll(ctx.attr("uid").c_str());
        if (uid <= 0) return td::HttpResponse::error(401, "unauthorized");
        if (req.body.size() > 48 * 1024) {
            return td::HttpResponse::error(413, "对话过长");
        }
        auto chat = td::json_parse(req.body.empty() ? "{}" : req.body);
        if (!chat || !chat->is_object()) {
            return td::HttpResponse::error(400, "bad json");
        }
        std::string chat_body = req.body.empty() ? "{}" : req.body;
        std::string file_context;
        const auto& fields = chat->as_object();
        const auto file = fields.find("file_id");
        const bool is_file_question = std::strcmp(internal_path, "/internal/chat") == 0 &&
                                      file != fields.end();
        if (operation == "selection" || is_file_question) {
            if (file == fields.end()) return td::HttpResponse::error(400, "无效的文件");
            if (operation == "selection" && file->second.is_null()) {
                chat_body = "{\"file_id\":null}";
            } else {
                if (!file->second.is_number()) return td::HttpResponse::error(400, "无效的文件");
                const double id = file->second.as_number();
                if (!(id >= 1 && id < 0x1p53) || id != static_cast<long long>(id)) {
                    return td::HttpResponse::error(400, "无效的文件");
                }
                const auto file_id = static_cast<long long>(id);
                auto record = file_service.get_owned(uid, file_id);
                if (!record) {
                    return td::HttpResponse::error(404, "找不到该文件");
                }
                if (is_file_question) {
                    if (record->sha256.empty()) {
                        return td::HttpResponse::error(400, "请重新上传旧格式文件后再提问");
                    }
                    if (record->size_bytes > 50 * 1024 * 1024) {
                        return td::HttpResponse::error(413, "文件问答支持 50 MB 以内的文件");
                    }
                    if (!ai_supported(record->filename)) {
                        return td::HttpResponse::error(400, "该文件格式暂不支持文字问答");
                    }
                    file_context = ",\"file\":{\"id\":" + std::to_string(file_id) +
                                   ",\"filename\":\"" + td::json_escape(record->filename) +
                                   "\",\"sha256\":\"" + td::json_escape(record->sha256) + "\"}";
                } else {
                    chat_body = "{\"file_id\":" + std::to_string(file_id) + "}";
                }
            }
        }
        auto user = user_repo.find_by_id(uid);
        if (!user) return td::HttpResponse::error(401, "unauthorized");
        std::string payload =
            "{\"owner_id\":" + std::to_string(uid) + ",\"username\":\"" +
            td::json_escape(user->username) + "\",\"chat\":" + chat_body + file_context;
        if (!operation.empty()) {
            payload += ",\"operation\":\"" + operation + "\",\"conversation_id\":\"" +
                       td::json_escape(ctx.param("id")) + "\"";
        }
        return forward_chat(ai_url + internal_path, payload + "}", ai_token);
    };
    router.add(td::HttpMethod::kPost, "/api/ai/chat",
               [forward_assistant](const td::HttpRequest& req, td::Context& ctx) {
                   return forward_assistant(req, ctx, "/internal/chat");
               });
    router.add(td::HttpMethod::kPost, "/api/ai/models",
               [forward_assistant](const td::HttpRequest& req, td::Context& ctx) {
                   return forward_assistant(req, ctx, "/internal/chat/models");
               });
    router.add(td::HttpMethod::kGet, "/api/ai/access",
               [forward_assistant](const td::HttpRequest& req, td::Context& ctx) {
                   return forward_assistant(req, ctx, "/internal/chat/access/status");
               });
    router.add(td::HttpMethod::kPost, "/api/ai/access",
               [forward_assistant](const td::HttpRequest& req, td::Context& ctx) {
                   return forward_assistant(req, ctx, "/internal/chat/access/activate");
               });

    const auto conversation_route = [&](td::HttpMethod method, const char* path, const char* operation) {
        router.add(method, path, [forward_assistant, operation](const td::HttpRequest& req, td::Context& ctx) {
            return forward_assistant(req, ctx, "/internal/chat/conversations", operation);
        });
    };
    conversation_route(td::HttpMethod::kGet, "/api/ai/conversations", "list");
    conversation_route(td::HttpMethod::kPost, "/api/ai/conversations", "create");
    conversation_route(td::HttpMethod::kGet, "/api/ai/conversations/{id}", "get");
    conversation_route(td::HttpMethod::kDelete, "/api/ai/conversations/{id}", "delete");
    conversation_route(td::HttpMethod::kPost, "/api/ai/conversations/{id}/turns", "turn");
    conversation_route(td::HttpMethod::kPost, "/api/ai/conversations/{id}/compact", "compact");
    conversation_route(td::HttpMethod::kPost, "/api/ai/conversations/{id}/clear", "clear");
    conversation_route(td::HttpMethod::kPost, "/api/ai/conversations/{id}/selection", "selection");
    conversation_route(td::HttpMethod::kPost, "/api/ai/conversations/{id}/model", "model");

    const auto chat_job_route = [&](td::HttpMethod method, const char* path, const char* operation) {
      router.add(method, path,
               [operation](const td::HttpRequest&, td::Context& ctx) {
                   const long long uid = std::atoll(ctx.attr("uid").c_str());
                   if (uid <= 0) return td::HttpResponse::error(401, "unauthorized");
                   const std::string task_id = ctx.param("id");
                   if (task_id.size() != 32 ||
                       task_id.find_first_not_of("0123456789abcdef") != std::string::npos) {
                       return td::HttpResponse::error(404, "找不到对话任务，请重新提问。");
                   }
                   const std::string payload =
                       "{\"owner_id\":" + std::to_string(uid) + ",\"task_id\":\"" + task_id + "\"}";
                   return forward_chat(ai_url + "/internal/chat/" + operation, payload, ai_token);
               });
    };
    chat_job_route(td::HttpMethod::kGet, "/api/ai/chat/{id}", "status");
    chat_job_route(td::HttpMethod::kPost, "/api/ai/chat/{id}/cancel", "cancel");

    // ---- AI 分析（异步任务；Python 服务做内容理解，C++ 管权限与落库）----
    // 创建任务：POST /api/ai/tasks  {"type":"summarize","file_ids":[1,2,3]}
    router.add(td::HttpMethod::kPost, "/api/ai/tasks",
               [](const td::HttpRequest& req, td::Context& ctx) {
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   auto json = td::json_parse(req.body);
                   if (!json || !json->is_object()) {
                       return td::HttpResponse::error(400, "bad json");
                   }
                   std::string type = json->get_string("type").value_or("summarize");
                   if (type != "summarize" && type != "classify") {
                       return td::HttpResponse::error(400, "type 需为 summarize/classify");
                   }
                   auto& obj = json->as_object();
                   auto it = obj.find("file_ids");
                   if (it == obj.end() || !it->second.is_array() ||
                       it->second.as_array().empty() || it->second.as_array().size() > 10) {
                       return td::HttpResponse::error(400, "file_ids 需为 1~10 个文件 ID");
                   }
                   // 逐个校验：归属（含越权）、去重格式、大小、类型白名单
                   std::vector<td::FileRecord> recs;
                   std::string ids_json = "[";
                   bool first = true;
                   for (auto& v : it->second.as_array()) {
                       if (!v.is_number()) {
                           return td::HttpResponse::error(400, "file_ids 元素需为数字");
                       }
                       long long fid = static_cast<long long>(v.as_number());
                       auto rec = file_service.get_owned(uid, fid);
                       if (!rec) return td::HttpResponse::error(404, "file not found");
                       if (rec->sha256.empty()) {
                           return td::HttpResponse::error(400, "旧格式文件，请重新上传后再分析");
                       }
                       if (rec->size_bytes > 50 * 1024 * 1024) {
                           return td::HttpResponse::error(413, "单文件超过 50MB AI 分析上限");
                       }
                       if (!ai_supported(rec->filename)) {
                           return td::HttpResponse::error(
                               400, "暂不支持的文件类型: " + rec->filename);
                       }
                       recs.push_back(*rec);
                       if (!first) ids_json += ',';
                       first = false;
                       ids_json += std::to_string(fid);
                   }
                   ids_json += "]";
                   auto task_id = ai_repo.create_task(uid, type, ids_json);
                   if (!task_id) return td::HttpResponse::error(500, "创建任务失败");
                   // 缓存捷径：所有文件在 (sha256, 任务类型, 模型) 维度都有结果
                   // 则直接复用，不重复调用 AI 服务（省时间与模型费用）
                   {
                       std::string cached =
                           "{\"status\":\"succeeded\",\"cached\":true,\"results\":[";
                       bool all_cached = true;
                       bool cf = true;
                       for (const auto& r : recs) {
                           auto hit = ai_repo.find_cached(r.sha256, type, "local-v2");
                           if (!hit) {
                               all_cached = false;
                               break;
                           }
                           std::vector<std::pair<std::string, double>> tags;
                           if (!hit->category.empty()) tags.emplace_back(hit->category, hit->confidence);
                           if (auto keywords = td::json_parse(hit->keywords); keywords && keywords->is_array()) {
                               for (const auto& keyword : keywords->as_array()) {
                                   if (keyword.is_string()) tags.emplace_back(keyword.as_string(), hit->confidence);
                               }
                           }
                           ai_repo.suggest_tags(r.id, tags);
                           if (!cf) cached += ',';
                           cf = false;
                           cached += "{\"file_id\":" + std::to_string(r.id) +
                                     ",\"sha256\":\"" + r.sha256 + "\",\"summary\":\"" +
                                     td::json_escape(hit->summary) + "\",\"keywords\":" +
                                     (hit->keywords.empty() ? "[]" : hit->keywords) +
                                     ",\"category\":\"" + td::json_escape(hit->category) +
                                     "\",\"confidence\":" + std::to_string(hit->confidence) +
                                     ",\"model\":\"" + hit->model_name + "\"}";
                       }
                       cached += "]}";
                       if (all_cached) {
                           ai_repo.set_succeeded(*task_id, cached);
                           return td::HttpResponse::json(
                               201, "{\"task_id\":" + std::to_string(*task_id) +
                                    ",\"status\":\"succeeded\",\"cached\":true}");
                       }
                   }
                   // 派发载荷：只传 sha256，Python 自行拼 /data/blobs/<sha256> 路径
                   std::string payload = "{\"task_id\":" + std::to_string(*task_id) +
                                         ",\"callback_url\":\"" + ai_callback +
                                         "/internal/ai/results\",\"service_token\":\"" +
                                         ai_token + "\",\"task_type\":\"" + type +
                                         "\",\"files\":[";
                   first = true;
                   for (const auto& r : recs) {
                       if (!first) payload += ',';
                       first = false;
                       payload += "{\"file_id\":" + std::to_string(r.id) +
                                  ",\"sha256\":\"" + r.sha256 + "\",\"filename\":\"" +
                                  td::json_escape(r.filename) + "\"}";
                   }
                   payload += "]}";
                   long long tid = *task_id;
                   // 异步派发：Python 立即回 202，处理完再回调内部接口
                   if (!ai_pool.submit([payload, tid] {
                           auto resp = td::http_post_json(ai_url + "/internal/tasks",
                                                          payload, ai_token, 10000);
                           if (!resp || (resp->status != 200 && resp->status != 202)) {
                               ai_repo.set_failed(tid, "AI 服务不可用");
                           }
                       })) {
                       ai_repo.set_failed(tid, "AI 派发队列已满");
                       return td::HttpResponse::error(503, "server busy");
                   }
                   return td::HttpResponse::json(
                       201, "{\"task_id\":" + std::to_string(*task_id) +
                            ",\"status\":\"queued\"}");
               });

    // 查任务：GET /api/ai/tasks/{id}（前端轮询）
    router.add(td::HttpMethod::kGet, "/api/ai/tasks/{id}",
               [](const td::HttpRequest&, td::Context& ctx) {
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   auto task = ai_repo.find_task(std::atoll(ctx.param("id").c_str()));
                   if (!task || task->owner_id != uid) {
                       return td::HttpResponse::error(404, "task not found");
                   }
                   std::string out = "{\"id\":" + std::to_string(task->id) +
                                     ",\"type\":\"" + task->task_type +
                                     "\",\"status\":\"" + task->status +
                                     "\",\"progress\":" + std::to_string(task->progress);
                   if (task->status == "succeeded" && !task->result_json.empty()) {
                       out += ",\"result\":" + task->result_json;  // 原文嵌入
                   } else if (task->status == "failed") {
                       out += ",\"error\":\"" + td::json_escape(task->error_message) + "\"";
                   }
                   out += "}";
                   return td::HttpResponse::json(200, std::move(out));
               });

    // 取消任务：POST /api/ai/tasks/{id}/cancel（仅 queued/running 可取消；
    // 已取消任务的迟到回调会被 C++ 丢弃，不覆盖终态）
    router.add(td::HttpMethod::kPost, "/api/ai/tasks/{id}/cancel",
               [](const td::HttpRequest&, td::Context& ctx) {
                   std::lock_guard<std::recursive_mutex> lock(workspace_mu);
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   long long tid = std::atoll(ctx.param("id").c_str());
                   auto task = ai_repo.find_task(tid);
                   if (!task || task->owner_id != uid) {
                       return td::HttpResponse::error(404, "task not found");
                   }
                   if (!ai_repo.cancel(tid, uid)) {
                       return td::HttpResponse::error(409, "任务已结束，无法取消");
                   }
                   return td::HttpResponse::json(200, "{\"ok\":true}");
               });

    // 文件的 AI 结果与标签：GET /api/files/{id}/ai
    router.add(td::HttpMethod::kGet, "/api/files/{id}/ai",
               [](const td::HttpRequest&, td::Context& ctx) {
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   long long fid = std::atoll(ctx.param("id").c_str());
                   if (!file_service.get_owned(uid, fid)) {
                       return td::HttpResponse::error(404, "file not found");
                   }
                   std::string out = "{\"results\":[";
                   bool first = true;
                   for (const auto& r : ai_repo.results_for_file(fid)) {
                       if (!first) out += ',';
                       first = false;
                       out += "{\"summary\":\"" + td::json_escape(r.summary) +
                              "\",\"keywords\":" + (r.keywords.empty() ? "[]" : r.keywords) +
                              ",\"category\":\"" + td::json_escape(r.category) +
                              "\",\"confidence\":" + std::to_string(r.confidence) +
                              ",\"model\":\"" + r.model_name + "\"}";
                   }
                   out += "],\"tags\":[";
                   first = true;
                   for (const auto& t : ai_repo.tags_for_file(fid)) {
                       if (!first) out += ',';
                       first = false;
                       out += "{\"tag\":\"" + td::json_escape(t.tag) + "\",\"source\":\"" +
                              t.source + "\",\"confidence\":" + std::to_string(t.confidence) +
                              ",\"confirmed\":" + (t.confirmed ? "true" : "false") + "}";
                   }
                   out += "]}";
                   return td::HttpResponse::json(200, std::move(out));
               });

    // 确认标签：POST /api/files/{id}/tags/confirm  {"tags":["a","b"]}
    // AI 只给建议，用户确认后才真正生效（confirmed=1）
    router.add(td::HttpMethod::kPost, "/api/files/{id}/tags/confirm",
               [](const td::HttpRequest& req, td::Context& ctx) {
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   long long fid = std::atoll(ctx.param("id").c_str());
                   if (!file_service.get_owned(uid, fid)) {
                       return td::HttpResponse::error(404, "file not found");
                   }
                   auto json = td::json_parse(req.body);
                   if (!json || !json->is_object()) {
                       return td::HttpResponse::error(400, "bad json");
                   }
                   auto& obj = json->as_object();
                   auto it = obj.find("tags");
                   if (it == obj.end() || !it->second.is_array()) {
                       return td::HttpResponse::error(400, "tags 需为数组");
                   }
                   std::vector<std::string> tags;
                   for (auto& v : it->second.as_array()) {
                       if (!v.is_string() || v.as_string().empty() ||
                           v.as_string().size() > 64 || tags.size() >= 20) {
                           return td::HttpResponse::error(400, "标签需为 1~64 字符，最多 20 个");
                       }
                       tags.push_back(v.as_string());
                   }
                   if (!ai_repo.confirm_tags(fid, tags)) {
                       return td::HttpResponse::error(500, "写入标签失败");
                   }
                   return td::HttpResponse::json(200, "{\"ok\":true}");
               });

    // ---- 内部接口（Python 回调；校验服务密钥，不对公网暴露）----
    router.add(td::HttpMethod::kPost, "/internal/ai/results",
               [](const td::HttpRequest& req, td::Context&) {
                   std::lock_guard<std::recursive_mutex> lock(workspace_mu);
                   if (req.header("x-service-token") != ai_token) {
                       return td::HttpResponse::error(403, "forbidden");
                   }
                   auto json = td::json_parse(req.body);
                   if (!json || !json->is_object()) {
                       return td::HttpResponse::error(400, "bad json");
                   }
                   auto& obj = json->as_object();
                   auto tid_it = obj.find("task_id");
                   if (tid_it == obj.end() || !tid_it->second.is_number()) {
                       return td::HttpResponse::error(400, "missing task_id");
                   }
                   long long tid = static_cast<long long>(tid_it->second.as_number());
                   auto task = ai_repo.find_task(tid);
                   if (!task) return td::HttpResponse::error(404, "task not found");
                   if (task->status != "queued" && task->status != "running") {
                       return td::HttpResponse::json(200, "{\"ok\":true,\"ignored\":true}");
                   }
                   std::string status = json->get_string("status").value_or("");
                   if (status == "running") {
                       int progress = 0;
                       auto pit = obj.find("progress");
                       if (pit != obj.end() && pit->second.is_number()) {
                           progress = static_cast<int>(pit->second.as_number());
                       }
                       ai_repo.set_running(tid, progress);
                       return td::HttpResponse::json(200, "{\"ok\":true}");
                   }
                   if (status == "failed") {
                       ai_repo.set_failed(
                           tid, json->get_string("error").value_or("AI 处理失败"));
                       return td::HttpResponse::json(200, "{\"ok\":true}");
                   }
                   if (status != "succeeded") {
                       return td::HttpResponse::error(400, "unknown status");
                   }
                   // 逐文件落库：结果缓存 + AI 建议标签（待用户确认）
                   auto rit = obj.find("results");
                   if (rit != obj.end() && rit->second.is_array()) {
                       for (auto& rv : rit->second.as_array()) {
                           if (!rv.is_object()) continue;
                           auto& ro = rv.as_object();
                           auto fid_it = ro.find("file_id");
                           if (fid_it == ro.end() || !fid_it->second.is_number()) continue;
                           long long fid = static_cast<long long>(fid_it->second.as_number());
                           std::string sha = rv.get_string("sha256").value_or("");
                           auto current = file_service.get_owned(task->owner_id, fid);
                           if (!current || current->sha256 != sha) continue;
                           std::string summary = rv.get_string("summary").value_or("");
                           std::string category = rv.get_string("category").value_or("");
                           std::string model = rv.get_string("model").value_or("local-v2");
                           double conf = 0.0;
                           auto cit = ro.find("confidence");
                           if (cit != ro.end() && cit->second.is_number()) {
                               conf = cit->second.as_number();
                           }
                           // keywords：数组重组为 JSON 文本，同时作为建议标签
                           std::string kw_json = "[";
                           std::vector<std::pair<std::string, double>> tags;
                           bool first = true;
                           auto kit = ro.find("keywords");
                           if (kit != ro.end() && kit->second.is_array()) {
                               for (auto& kv : kit->second.as_array()) {
                                   if (!kv.is_string()) continue;
                                   if (!first) kw_json += ',';
                                   first = false;
                                   kw_json += "\"" + td::json_escape(kv.as_string()) + "\"";
                                   tags.emplace_back(kv.as_string(), conf);
                               }
                           }
                           kw_json += "]";
                           if (!category.empty()) tags.emplace_back(category, conf);
                           ai_repo.save_result(fid, sha, task->task_type, model, summary,
                                               kw_json, category, conf);
                           if (!tags.empty()) ai_repo.suggest_tags(fid, tags);
                       }
                   }
                   ai_repo.set_succeeded(tid, req.body);
                   return td::HttpResponse::json(200, "{\"ok\":true}");
               });

    router.add(td::HttpMethod::kGet, "/api/tree", [](const td::HttpRequest&, td::Context& ctx) {
        long long uid = std::atoll(ctx.attr("uid").c_str());
        auto nodes = node_repo.tree(uid);
        std::string out = "{\"folders\":[";
        bool first = true;
        for (const auto& node : nodes) {
            if (!first) out += ',';
            first = false;
            out += "{\"id\":\"d" + std::to_string(node.id) + "\",\"parent_id\":" +
                   (node.parent_id ? "\"d" + std::to_string(node.parent_id) + "\"" : "null") +
                   ",\"name\":\"" + td::json_escape(node.name) + "\",\"count\":" +
                   std::to_string(node.count) + "}";
        }
        return td::HttpResponse::json(200, out + "]}");
    });

    router.add(td::HttpMethod::kGet, "/api/items", [](const td::HttpRequest& req, td::Context& ctx) {
        long long uid = std::atoll(ctx.attr("uid").c_str());
        const long long parent_id = std::atoll(req.query_param("parent").c_str());
        if (req.query_param("q").empty() && !node_repo.folder_exists(uid, parent_id)) {
            return td::HttpResponse::error(404, "文件夹不存在");
        }
        auto items = node_repo.items(uid, parent_id,
                                     req.query_param("q"), req.query_param("type"),
                                     req.query_param("sort"), req.query_param("order"));
        std::string out = "{\"items\":[";
        bool first = true;
        for (const auto& item : items) {
            if (!first) out += ',';
            first = false;
            out += "{\"id\":\"" + item.id + "\",\"type\":\"" + item.type +
                   "\",\"parent_id\":" + (item.parent_id ? "\"d" + std::to_string(item.parent_id) + "\"" : "null") +
                   ",\"name\":\"" + td::json_escape(item.name) + "\",\"size\":" +
                   std::to_string(item.size) + ",\"mtime\":\"" + item.mtime +
                   "\",\"path\":\"" + td::json_escape(item.path) + "\"}";
        }
        return td::HttpResponse::json(200, out + "]}");
    });

    router.add(td::HttpMethod::kPost, "/api/folders", [](const td::HttpRequest& req, td::Context& ctx) {
        std::lock_guard<std::recursive_mutex> lock(workspace_mu);
        long long uid = std::atoll(ctx.attr("uid").c_str());
        long long parent_id = 0;
        if (auto json = td::json_parse(req.body); json && json->is_object()) {
            auto it = json->as_object().find("parent_id");
            if (it != json->as_object().end() && it->second.is_number()) {
                parent_id = static_cast<long long>(it->second.as_number());
            }
        }
        if (!node_repo.folder_exists(uid, parent_id)) return td::HttpResponse::error(404, "父目录不存在");
        auto id = node_repo.create_folder(uid, parent_id, json_field(req, "name"));
        if (!id) return td::HttpResponse::error(409, "名称为空、重复或父目录无效");
        return td::HttpResponse::json(201, "{\"id\":\"d" + std::to_string(*id) + "\"}");
    });

    router.add(td::HttpMethod::kPatch, "/api/items/{id}", [](const td::HttpRequest& req, td::Context& ctx) {
        std::lock_guard<std::recursive_mutex> lock(workspace_mu);
        long long uid = std::atoll(ctx.attr("uid").c_str());
        auto existing = node_repo.item(uid, ctx.param("id"));
        if (!existing) return td::HttpResponse::error(404, "文件或文件夹不存在");
        auto json = td::json_parse(req.body);
        if (!json || !json->is_object()) return td::HttpResponse::error(400, "bad json");
        long long parent_id = existing->parent_id;
        auto it = json->as_object().find("parent_id");
        if (it != json->as_object().end()) {
            if (!it->second.is_null() && !it->second.is_number()) return td::HttpResponse::error(400, "目标目录无效");
            parent_id = it->second.is_number() ? static_cast<long long>(it->second.as_number()) : 0;
        }
        int result = node_repo.rename_move(uid, ctx.param("id"), json->get_string("name").value_or(existing->name), parent_id);
        if (result == 409) return td::HttpResponse::error(409, "同目录已有同名项");
        if (result == 404) return td::HttpResponse::error(404, "文件或文件夹不存在");
        if (result != 0) return td::HttpResponse::error(400, "名称或目标目录无效");
        return td::HttpResponse::json(200, "{\"ok\":true}");
    });

    router.add(td::HttpMethod::kDelete, "/api/items/{id}", [](const td::HttpRequest&, td::Context& ctx) {
        std::lock_guard<std::recursive_mutex> lock(workspace_mu);
        long long uid = std::atoll(ctx.attr("uid").c_str());
        auto batch = node_repo.soft_delete(uid, ctx.param("id"));
        if (!batch) return td::HttpResponse::error(404, "文件或文件夹不存在");
        return td::HttpResponse::json(200, "{\"batch_id\":\"" + *batch + "\"}");
    });

    router.add(td::HttpMethod::kGet, "/api/trash", [](const td::HttpRequest&, td::Context& ctx) {
        long long uid = std::atoll(ctx.attr("uid").c_str());
        auto batches = node_repo.trash(uid);
        std::string out = "{\"batches\":[";
        bool first = true;
        for (const auto& batch : batches) {
            if (!first) out += ',';
            first = false;
            out += "{\"batch_id\":\"" + batch.batch_id + "\",\"root_name\":\"" +
                   td::json_escape(batch.root_name) + "\",\"item_count\":" +
                   std::to_string(batch.item_count) + ",\"size\":" + std::to_string(batch.size) +
                   ",\"deleted_at\":\"" + batch.deleted_at + "\",\"days_left\":" +
                   std::to_string(batch.days_left) + ",\"original_path\":\"" + td::json_escape(batch.original_path) + "\"}";
        }
        return td::HttpResponse::json(200, out + "]}");
    });

    router.add(td::HttpMethod::kPost, "/api/trash/{batch}/restore", [](const td::HttpRequest&, td::Context& ctx) {
        std::lock_guard<std::recursive_mutex> lock(workspace_mu);
        long long uid = std::atoll(ctx.attr("uid").c_str());
        int result = node_repo.restore(uid, ctx.param("batch"));
        if (result == 409) return td::HttpResponse::error(409, "原位置已有同名项，请先将该项重命名或移走再恢复");
        if (result != 0) return td::HttpResponse::error(result, "回收站批次不存在或恢复失败");
        return td::HttpResponse::json(200, "{\"ok\":true}");
    });

    auto purge_batch = [&](long long uid, const std::string& batch) {
        std::lock_guard<std::recursive_mutex> lock(workspace_mu);
        auto batches = node_repo.trash(uid);
        if (std::none_of(batches.begin(), batches.end(), [&](const td::TrashBatch& item) {
            return item.batch_id == batch;
        })) return false;
        for (const auto& file : node_repo.batch_files(uid, batch)) {
            if (!file_service.purge_owned(uid, file.id)) return false;
        }
        return node_repo.delete_batch_records(uid, batch);
    };
    router.add(td::HttpMethod::kDelete, "/api/trash/{batch}", [purge_batch](const td::HttpRequest&, td::Context& ctx) {
        long long uid = std::atoll(ctx.attr("uid").c_str());
        if (!purge_batch(uid, ctx.param("batch"))) {
            return td::HttpResponse::error(404, "回收站批次不存在或清理失败");
        }
        return td::HttpResponse::json(200, "{\"ok\":true}");
    });
    router.add(td::HttpMethod::kDelete, "/api/trash", [purge_batch](const td::HttpRequest&, td::Context& ctx) {
        long long uid = std::atoll(ctx.attr("uid").c_str());
        for (const auto& batch : node_repo.trash(uid)) {
            if (!purge_batch(uid, batch.batch_id)) return td::HttpResponse::error(500, "清理失败");
        }
        return td::HttpResponse::json(200, "{\"ok\":true}");
    });

    router.add(td::HttpMethod::kGet, "/api/quota", [](const td::HttpRequest&, td::Context& ctx) {
        long long uid = std::atoll(ctx.attr("uid").c_str());
        auto user = user_repo.find_by_id(uid);
        if (!user) return td::HttpResponse::error(404, "user gone");
        return td::HttpResponse::json(200, "{\"used\":" + std::to_string(file_repo.used_bytes(uid)) +
                                       ",\"total\":" + std::to_string(user->quota_bytes) + "}");
    });

    router.add(td::HttpMethod::kGet, "/api/items/{id}/content", [](const td::HttpRequest& req, td::Context& ctx) {
        long long uid = std::atoll(ctx.attr("uid").c_str());
        if (ctx.param("id").empty() || ctx.param("id")[0] != 'f') {
            return td::HttpResponse::error(400, "仅支持文件预览");
        }
        auto node = node_repo.item(uid, ctx.param("id"));
        if (!node) return td::HttpResponse::error(404, "file not found");
        auto rec = file_service.get_owned(uid, node->numeric_id);
        if (!rec) return td::HttpResponse::error(404, "file not found");
        std::string ext = rec->filename.substr(rec->filename.rfind('.') == std::string::npos ?
                                               rec->filename.size() : rec->filename.rfind('.') + 1);
        std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);
        static const std::vector<std::string> office_ext = {
            "doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf"
        };
        if (std::find(office_ext.begin(), office_ext.end(), ext) != office_ext.end()) {
            if (rec->size_bytes > 50LL * 1024 * 1024) {
                return td::HttpResponse::error(413, "Office 在线预览支持 50 MiB 以内的文件");
            }
            if (rec->sha256.size() != 64 || rec->sha256.find_first_not_of("0123456789abcdef") != std::string::npos) {
                return td::HttpResponse::error(422, "请重新上传此文件后再预览");
            }
            const std::string path = preview_cache + "/office-v1/" + rec->sha256 + "." + ext + ".pdf";
            const std::string payload = "{\"sha256\":\"" + rec->sha256 + "\",\"filename\":\"" +
                td::json_escape(rec->filename) + "\",\"retry\":" + (req.query_param("retry") == "1" ? "true" : "false") + "}";
            auto converted = td::http_post_json(ai_url + "/internal/previews", payload, ai_token, 2000);
            if (!converted || !td::json_parse(converted->body)) {
                return td::HttpResponse::error(503, "Office 预览服务暂不可用，请重试或下载查看");
            }
            if (converted->status != 200) {
                auto response = td::HttpResponse::json(converted->status, converted->body);
                response.headers["Cache-Control"] = "no-store";
                if (converted->status == 202) response.headers["Retry-After"] = "1";
                return response;
            }
            auto response = make_download_response(req, path, rec->filename + ".pdf", "application/pdf");
            if (response.status == 404) return td::HttpResponse::error(503, "预览缓存暂不可用，请重试");
            response.headers["Content-Disposition"] = "inline";
            response.headers["Cache-Control"] = "private, no-store";
            return response;
        }
        if (ext == "pdf" || ext == "svg" || ext == "bmp" || ext == "png" || ext == "jpg" || ext == "jpeg" || ext == "gif" || ext == "webp") {
            auto response = make_download_response(req, rec->storage_path, rec->filename,
                                                   td::mime_type_of(rec->filename));
            response.headers["Content-Disposition"] = "inline; filename=\"" + td::json_escape(rec->filename) + "\"";
            return response;
        }
        static const std::vector<std::string> text_ext = {
            "txt", "md", "markdown", "json", "csv", "log", "js", "ts", "py", "java", "go",
            "sh", "css", "html", "sql", "yml", "yaml", "xml", "cpp", "h", "hpp", "c"
        };
        if (std::find(text_ext.begin(), text_ext.end(), ext) == text_ext.end()) {
            return td::HttpResponse::error(415, "该格式暂不支持在线预览");
        }
        if (rec->size_bytes > 512 * 1024) return td::HttpResponse::error(413, "文本过大，请下载查看");
        auto content = file_service.read_content(*rec);
        if (!content) return td::HttpResponse::error(404, "file gone");
        if (content->size() > 512 * 1024) return td::HttpResponse::error(413, "文本过大，请下载查看");
        auto response = td::HttpResponse::text(200, std::move(*content));
        response.headers["Content-Type"] = "text/plain; charset=utf-8";
        response.headers["X-Content-Type-Options"] = "nosniff";
        return response;
    });

    // 列表：GET /api/files
    router.add(td::HttpMethod::kGet, "/api/files",
               [](const td::HttpRequest& req, td::Context& ctx) {
                long long uid = std::atoll(ctx.attr("uid").c_str());
                std::string keyword = req.query_param("q");
                auto files = keyword.empty()
                    ? file_service.list(uid)
                    : file_service.search(uid, keyword);

                   std::string out = "{\"files\":[";
                   bool first = true;
                   for (const auto& f : files) {
                       if (!first) out += ',';
                       first = false;
                       out += "{\"id\":" + std::to_string(f.id) +
                              ",\"filename\":\"" + td::json_escape(f.filename) +
                              "\",\"size_bytes\":" + std::to_string(f.size_bytes) +
                              ",\"created_at\":\"" + f.created_at + "\"}";
                   }
                   out += "]}";
                   return td::HttpResponse::json(200, std::move(out));
               });

    // 下载：GET /api/files/{id}（支持 Range 断点下载）
    router.add(td::HttpMethod::kGet, "/api/files/{id}",
               [](const td::HttpRequest& req, td::Context& ctx) {
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   auto rec = file_service.get_owned(uid, std::atoll(ctx.param("id").c_str()));
                   if (!rec) return td::HttpResponse::error(404, "file not found");
                   return make_download_response(req, rec->storage_path, rec->filename,
                                                 "application/octet-stream");
               });

    // 删除：DELETE /api/files/{id}
    router.add(td::HttpMethod::kDelete, "/api/files/{id}",
               [](const td::HttpRequest&, td::Context& ctx) {
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   std::lock_guard<std::recursive_mutex> lock(workspace_mu);
                   if (!node_repo.soft_delete(uid, "f" + ctx.param("id"))) {
                       return td::HttpResponse::error(404, "file not found");
                   }
                   return td::HttpResponse::json(200, "{\"ok\":true}");
               });

    router.add(td::HttpMethod::kPost, "/api/shares", [](const td::HttpRequest& req, td::Context& ctx) {
        std::lock_guard<std::recursive_mutex> lock(workspace_mu);
        long long uid = std::atoll(ctx.attr("uid").c_str());
        auto json = td::json_parse(req.body);
        if (!json || !json->is_object()) return td::HttpResponse::error(400, "bad json");
        std::string node_id = json->get_string("node_id").value_or("");
        long long file_id = 0, folder_id = 0;
        if (node_id.size() > 1 && node_id[0] == 'f') {
            file_id = std::atoll(node_id.substr(1).c_str());
            if (!file_service.get_owned(uid, file_id)) return td::HttpResponse::error(404, "file not found");
        } else if (node_id.size() > 1 && node_id[0] == 'd') {
            folder_id = std::atoll(node_id.substr(1).c_str());
            if (!node_repo.item(uid, node_id)) return td::HttpResponse::error(404, "folder not found");
        } else {
            return td::HttpResponse::error(404, "file or folder not found");
        }
        int days = 7;
        std::string perm = "read";
        auto& obj = json->as_object();
        auto it = obj.find("expire_days");
        if (it != obj.end() && it->second.is_null()) days = -1;
        else if (it != obj.end() && it->second.is_number()) days = static_cast<int>(it->second.as_number());
        it = obj.find("perm");
        if (it != obj.end() && it->second.is_string()) perm = it->second.as_string();
        std::string code = json->get_string("code").value_or("");
        if ((days != -1 && (days < 1 || days > 365)) || (perm != "read" && perm != "write") ||
            (!code.empty() && (code.size() < 4 || code.size() > 6 || code.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789") != std::string::npos))) {
            return td::HttpResponse::error(400, "有效期、权限或提取码无效");
        }
        std::string token = td::random_token();
        if (!share_repo.create(token, file_id, folder_id, uid, days,
                               code.empty() ? "" : td::password_hash(code), perm)) {
            return td::HttpResponse::error(500, "create share failed");
        }
        return td::HttpResponse::json(201, "{\"token\":\"" + token + "\",\"url\":\"/s/" + token +
                                       "\",\"code\":\"" + td::json_escape(code) + "\"}");
    });

    router.add(td::HttpMethod::kGet, "/api/shares", [](const td::HttpRequest&, td::Context& ctx) {
        long long uid = std::atoll(ctx.attr("uid").c_str());
        auto shares = share_repo.list_by_owner(uid);
        std::string out = "{\"shares\":[";
        bool first = true;
        for (const auto& share : shares) {
            if (!first) out += ',';
            first = false;
            out += "{\"token\":\"" + share.token + "\",\"name\":\"" + td::json_escape(share.filename) +
                   "\",\"url\":\"/s/" + share.token + "\",\"perm\":\"" + share.perm +
                   "\",\"expire_at\":\"" + share.expire_at + "\",\"created_at\":\"" + share.created_at +
                   "\",\"visit_count\":" + std::to_string(share.visit_count) +
                   ",\"has_code\":" + (share.code_hash.empty() ? "false" : "true") +
                   ",\"valid\":" + (share.valid ? "true" : "false") + ",\"status\":\"" + share.status + "\"}";
        }
        return td::HttpResponse::json(200, out + "]}");
    });

    // 创建分享：POST /api/files/{id}/share  {"expires_in": 秒，可选，默认一天}
    router.add(td::HttpMethod::kPost, "/api/files/{id}/share",
               [](const td::HttpRequest& req, td::Context& ctx) {
                   std::lock_guard<std::recursive_mutex> lock(workspace_mu);
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   long long fid = std::atoll(ctx.param("id").c_str());
                   if (!file_service.get_owned(uid, fid)) {
                       return td::HttpResponse::error(404, "file not found");
                   }
                   long long expire = 86400;
                   if (auto json = td::json_parse(req.body); json && json->is_object()) {
                       auto& obj = json->as_object();
                       auto it = obj.find("expires_in");
                       if (it != obj.end() && it->second.is_number()) {
                           expire = static_cast<long long>(it->second.as_number());
                       }
                   }
                   if (expire < 60 || expire > 7 * 86400) {
                       return td::HttpResponse::error(400, "有效期需在 60 秒 ~ 7 天之间");
                   }
                   std::string token = td::random_token();
                   if (!share_repo.create(token, fid, 0, uid, static_cast<int>((expire + 86399) / 86400), "", "read")) {
                       return td::HttpResponse::error(500, "create share failed");
                   }
                   return td::HttpResponse::json(
                       201, "{\"token\":\"" + token + "\",\"url\":\"/s/" + token + "\"}");
               });

    // 撤销分享：DELETE /api/shares/{token}
    router.add(td::HttpMethod::kDelete, "/api/shares/{token}",
               [](const td::HttpRequest&, td::Context& ctx) {
                   std::lock_guard<std::recursive_mutex> lock(workspace_mu);
                   long long uid = std::atoll(ctx.attr("uid").c_str());
                   if (!share_repo.remove(ctx.param("token"), uid)) {
                       return td::HttpResponse::error(404, "share not found");
                   }
                   return td::HttpResponse::json(200, "{\"ok\":true}");
               });

    router.add(td::HttpMethod::kGet, "/s/{token}", [](const td::HttpRequest& req, td::Context& ctx) {
        auto share = share_repo.find_by_token(ctx.param("token"));
        if (!share) return td::HttpResponse::error(404, "分享不存在或已取消");
        if (!share->valid) return td::HttpResponse::error(410, "分享已过期");
        if (req.query_param("download") != "1") {
            auto page = req;
            page.path = "/share.html";
            auto response = static_files.serve(page);
            response.headers["Cache-Control"] = "no-store";
            response.headers["Referrer-Policy"] = "no-referrer";
            return response;
        }
        if (!share->code_hash.empty() && !td::password_verify(req.query_param("code"), share->code_hash)) {
            return td::HttpResponse::error(403, "提取码错误");
        }
        if (share->folder_id) return td::HttpResponse::error(400, "请选择文件下载");
        auto rec = file_service.get_owned(share->owner_id, share->file_id);
        if (!rec) return td::HttpResponse::error(404, "文件不存在");
        share_repo.add_visit(share->token);
        return make_download_response(req, rec->storage_path, rec->filename, "application/octet-stream");
    });
    const auto shared_file = [](const td::ShareRecord& share, const std::string& id) -> std::optional<td::FileRecord> {
        auto node = node_repo.item(share.owner_id, id);
        if (!node || node->type != "file") return std::nullopt;
        if (!share.folder_id) {
            if (node->numeric_id != share.file_id) return std::nullopt;
            return file_service.get_owned(share.owner_id, share.file_id);
        }
        auto files = node_repo.folder_files(share.owner_id, share.folder_id);
        for (const auto& file : files) if (file.id == node->numeric_id) return file;
        return std::nullopt;
    };
    const auto check_share = [](const td::HttpRequest& req, const td::ShareRecord& share) {
        if (!share.valid) return 410;
        if (!share.code_hash.empty() && !td::password_verify(req.query_param("code"), share.code_hash)) return 403;
        return 0;
    };
    router.add(td::HttpMethod::kGet, "/s/{token}/info", [check_share](const td::HttpRequest& req, td::Context& ctx) {
        auto share = share_repo.find_by_token(ctx.param("token"));
        if (!share) return td::HttpResponse::error(404, "分享不存在或已取消");
        if (int err = check_share(req, *share)) return td::HttpResponse::error(err, err == 403 ? "请输入正确的提取码" : "分享已过期");
        std::vector<td::FileRecord> files;
        if (share->folder_id) files = node_repo.folder_files(share->owner_id, share->folder_id);
        else if (auto file = file_service.get_owned(share->owner_id, share->file_id)) files.push_back(*file);
        std::string out = "{\"name\":\"" + td::json_escape(share->filename) + "\",\"perm\":\"" + share->perm +
            "\",\"folder\":" + (share->folder_id ? "true" : "false") + ",\"expire_at\":\"" + share->expire_at + "\",\"files\":[";
        bool first = true;
        for (const auto& file : files) {
            if (!first) out += ',';
            first = false;
            out += "{\"id\":\"f" + std::to_string(file.id) + "\",\"name\":\"" + td::json_escape(file.filename) +
                "\",\"size\":" + std::to_string(file.size_bytes) + "}";
        }
        share_repo.add_visit(share->token);
        auto response = td::HttpResponse::json(200, out + "]}");
        response.headers["Cache-Control"] = "no-store";
        return response;
    });
    router.add(td::HttpMethod::kGet, "/s/{token}/{id}", [shared_file, check_share](const td::HttpRequest& req, td::Context& ctx) {
        auto share = share_repo.find_by_token(ctx.param("token"));
        if (!share) return td::HttpResponse::error(404, "分享不存在或已取消");
        if (int err = check_share(req, *share)) return td::HttpResponse::error(err, "提取码错误或分享已过期");
        auto file = shared_file(*share, ctx.param("id"));
        if (!file) return td::HttpResponse::error(404, "文件不存在");
        return make_download_response(req, file->storage_path, file->filename, "application/octet-stream");
    });
    router.add(td::HttpMethod::kPut, "/s/{token}/{id}", [shared_file, check_share](const td::HttpRequest& req, td::Context& ctx) {
        std::lock_guard<std::recursive_mutex> lock(workspace_mu);
        auto share = share_repo.find_by_token(ctx.param("token"));
        if (!share) return td::HttpResponse::error(404, "分享不存在或已取消");
        if (int err = check_share(req, *share)) return td::HttpResponse::error(err, "提取码错误或分享已过期");
        if (share->perm != "write") return td::HttpResponse::error(403, "此分享为只读");
        auto file = shared_file(*share, ctx.param("id"));
        if (!file) return td::HttpResponse::error(404, "文件不存在");
        if (req.spool_file.empty()) return td::HttpResponse::error(400, "缺少文件内容");
        struct stat st;
        if (::stat(req.spool_file.c_str(), &st)) return td::HttpResponse::error(500, "临时文件丢失");
        auto user = user_repo.find_by_id(share->owner_id);
        if (!user || file_repo.used_bytes(share->owner_id) - file->size_bytes + st.st_size > user->quota_bytes) {
            return td::HttpResponse::error(413, "分享者配额不足");
        }
        if (auto error = file_service.replace_spooled(share->owner_id, file->id, req.spool_file)) {
            return td::HttpResponse::error(500, *error);
        }
        return td::HttpResponse::json(200, "{\"ok\":true}");
    });
    router.add(td::HttpMethod::kPost, "/s/{token}/files", [check_share](const td::HttpRequest& req, td::Context& ctx) {
        std::lock_guard<std::recursive_mutex> lock(workspace_mu);
        auto share = share_repo.find_by_token(ctx.param("token"));
        if (!share) return td::HttpResponse::error(404, "分享不存在或已取消");
        if (int err = check_share(req, *share)) return td::HttpResponse::error(err, "提取码错误或分享已过期");
        if (share->perm != "write" || !share->folder_id) return td::HttpResponse::error(403, "此分享不允许新增文件");
        const auto name = req.query_param("name");
        if (!td::FileService::valid_filename(name)) return td::HttpResponse::error(400, "文件名无效");
        if (!node_repo.name_available(share->owner_id, share->folder_id, name)) return td::HttpResponse::error(409, "已有同名项");
        struct stat st;
        if (req.spool_file.empty() || ::stat(req.spool_file.c_str(), &st)) return td::HttpResponse::error(400, "缺少文件内容");
        auto user = user_repo.find_by_id(share->owner_id);
        if (!user || file_repo.used_bytes(share->owner_id) + st.st_size > user->quota_bytes) return td::HttpResponse::error(413, "分享者配额不足");
        td::FileRecord file;
        if (auto error = file_service.save_spooled(share->owner_id, name, req.spool_file, file)) return td::HttpResponse::error(500, *error);
        if (!node_repo.set_file_parent(share->owner_id, file.id, share->folder_id)) {
            file_service.purge_owned(share->owner_id, file.id);
            return td::HttpResponse::error(500, "保存目录失败");
        }
        return td::HttpResponse::json(201, "{\"id\":\"f" + std::to_string(file.id) + "\"}");
    });
    router.add(td::HttpMethod::kPost, "/api/logout",
               [](const td::HttpRequest& req, td::Context&) {
                   std::string token = req.header("Authorization").substr(7);
                   auth.logout(token);
                   return td::HttpResponse::json(200, "{\"ok\":true}");
               });
    router.add(td::HttpMethod::kGet, "/api/me",
               [](const td::HttpRequest&, td::Context& ctx) {
                   auto user = user_repo.find_by_id(std::atoll(ctx.attr("uid").c_str()));
                   if (!user) return td::HttpResponse::error(404, "user gone");
                   return td::HttpResponse::json(
                       200, "{\"id\":" + std::to_string(user->id) +
                            ",\"username\":\"" + user->username +
                            "\",\"quota_bytes\":" + std::to_string(user->quota_bytes) + "}");
               });

    router.set_fallback([](const td::HttpRequest& req, td::Context&) {
        return static_files.serve(req);
    });

    // 流式上传钩子：头部一解析完就决定是否把 body 直接写盘，
    // 并在接收任何 body 字节前完成认证、限流和配额/上限预检。
    std::string storage_dir = opts.storage_dir;  // opts 即将 move，提前留底
    td::Server server(std::move(opts));
    server.set_spool_hook([storage_dir, shared_file, check_share](const td::HttpRequest& req) -> td::SpoolDecision {
        bool is_file_upload =
            (req.method == td::HttpMethod::kPost && req.path == "/api/files");
        long long up_id = 0;
        int chunk_idx = 0;
        bool is_chunk = (req.method == td::HttpMethod::kPut &&
                         parse_chunk_path(req.path, up_id, chunk_idx));
        if (req.path.compare(0, 3, "/s/") == 0 &&
            (req.method == td::HttpMethod::kPut || req.method == td::HttpMethod::kPost)) {
            auto slash = req.path.find('/', 3);
            if (slash == std::string::npos) return {404, "分享不存在", ""};
            auto share = share_repo.find_by_token(req.path.substr(3, slash - 3));
            if (!share) return {404, "分享不存在或已取消", ""};
            if (int err = check_share(req, *share)) return {err, "提取码错误或分享已过期", ""};
            if (share->perm != "write") return {403, "此分享为只读", ""};
            const auto target = req.path.substr(slash + 1);
            long long credit = 0;
            if (req.method == td::HttpMethod::kPut) {
                auto file = shared_file(*share, target);
                if (!file) return {404, "文件不存在", ""};
                credit = file->size_bytes;
            } else if (target != "files" || !share->folder_id) return {403, "此分享不允许新增文件", ""};
            if (!api_limiter.allow(share->owner_id)) return {429, "操作太频繁，请稍后重试", ""};
            if (req.header("Content-Length").empty()) return {400, "missing Content-Length", ""};
            const long long declared = std::atoll(req.header("Content-Length").c_str());
            if (declared < 0 || declared > 200LL * 1024 * 1024) return {413, "单文件上限 200 MB", ""};
            auto user = user_repo.find_by_id(share->owner_id);
            if (!user || file_repo.used_bytes(share->owner_id) - credit + declared > user->quota_bytes) return {413, "分享者配额不足", ""};
            return {0, "", storage_dir + "/tmp/share_" + td::random_token()};
        }
        if (!is_file_upload && !is_chunk) {
            return {};  // 不接管
        }
        auto uid = auth.authenticate(req.header("Authorization"));
        if (!uid) return {401, "unauthorized", ""};
        if (!api_limiter.allow(*uid)) return {429, "rate limited", ""};
        std::string cl = req.header("Content-Length");
        if (cl.empty()) return {400, "missing Content-Length", ""};
        long long declared = std::atoll(cl.c_str());
        if (!is_chunk && (declared < 0 || declared > 200LL * 1024 * 1024)) {
            return {413, "单文件上限 200 MB", ""};
        }
        if (is_chunk) {
            // 分片上限 16MB；任务归属与序号越界在收 body 前就拒绝
            auto up = upload_repo.find_by_id(up_id);
            if (!up || up->owner_id != *uid || up->status != "uploading") {
                return {404, "upload not found", ""};
            }
            if (chunk_idx < 0 || chunk_idx >= up->total_chunks) {
                return {400, "分片序号越界", ""};
            }
            if (declared <= 0 || declared > 16 * 1024 * 1024) {
                return {413, "分片大小需在 1B~16MB 之间", ""};
            }
            return {0, "", storage_dir + "/tmp/chunk_" + td::random_token()};
        }
        auto user = user_repo.find_by_id(*uid);
        if (user && file_repo.used_bytes(*uid) + declared > user->quota_bytes) {
            return {413, "配额不足", ""};  // 预检：超限就拒绝，body 不收
        }
        return {0, "", storage_dir + "/tmp/" + td::random_token()};
    });
    server.set_router(std::move(router));
    if (!server.init()) {
        std::fprintf(stderr, "服务器初始化失败\n");
        return 1;
    }
    std::mutex gc_mu;
    std::condition_variable gc_cv;
    bool gc_stop = false;
    std::thread garbage_collector([&] {
        std::unique_lock<std::mutex> wait_lock(gc_mu);
        do {
            wait_lock.unlock();
            for (const auto& batch : node_repo.expired_batches()) purge_batch(batch.first, batch.second);
            wait_lock.lock();
        } while (!gc_cv.wait_for(wait_lock, std::chrono::minutes(1), [&] { return gc_stop; }));
    });
    server.run();
    { std::lock_guard<std::mutex> lock(gc_mu); gc_stop = true; }
    gc_cv.notify_one();
    garbage_collector.join();
    td::DbPool::instance().shutdown();
    return 0;
}
