#include "static_files.h"

#include <sys/stat.h>
#include <vector>

#include "mime.h"

namespace td {

StaticFiles::StaticFiles(std::string root) : root_(std::move(root)) {
    if (!root_.empty() && root_.back() == '/') root_.pop_back();
}

HttpResponse StaticFiles::serve(const HttpRequest& req) const {
    std::string path = req.path.empty() ? "/" : req.path;
    if (path == "/") path = "/index.html";

    // 路径规范化：逐段处理 "." / ".."，".." 试图越过根目录即拒绝
    std::vector<std::string> segs;
    std::size_t i = 0;
    while (i < path.size()) {
        auto slash = path.find('/', i);
        if (slash == std::string::npos) slash = path.size();
        std::string seg = path.substr(i, slash - i);
        if (seg == "..") {
            if (segs.empty()) return HttpResponse::error(403, "forbidden");
            segs.pop_back();
        } else if (!seg.empty() && seg != ".") {
            segs.push_back(std::move(seg));
        }
        i = slash + 1;
    }
    std::string full = root_;
    for (const auto& s : segs) full += "/" + s;

    struct stat st;
    if (::stat(full.c_str(), &st) != 0 || !S_ISREG(st.st_mode)) {
        return HttpResponse::error(404, "not found");
    }
    // 交给连接层 sendfile 流式发送，不再整文件读入内存
    auto resp = HttpResponse::file(200, full, 0, static_cast<std::size_t>(st.st_size));
    resp.headers["Content-Type"] = mime_type_of(full);
    return resp;
}

}  // namespace td
