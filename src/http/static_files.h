#pragma once

#include <string>

#include "request.h"
#include "response.h"

namespace td {

// 静态文件服务：把请求路径映射到站点根目录下的文件。
// 带路径穿越防护（规范化后必须仍在根目录内）。
class StaticFiles {
public:
    explicit StaticFiles(std::string root);

    HttpResponse serve(const HttpRequest& req) const;

private:
    std::string root_;
};

}  // namespace td
