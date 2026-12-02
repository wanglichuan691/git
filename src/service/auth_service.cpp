#include "auth_service.h"

#include "password.h"

namespace td {

namespace {
bool valid_username(const std::string& s) {
    if (s.size() < 2 || s.size() > 32) return false;
    for (char c : s) {
        bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                  (c >= '0' && c <= '9') || c == '_' || c == '-';
        if (!ok) return false;
    }
    return true;
}
}  // namespace

std::optional<std::string> AuthService::register_user(const std::string& username,
                                                      const std::string& password,
                                                      long long& out_uid) {
    if (!valid_username(username)) {
        return "用户名需为 2-32 位字母、数字、下划线或连字符";
    }
    if (password.size() < 6 || password.size() > 64) {
        return "密码长度需为 6-64 位";
    }
    if (users_.find_by_name(username)) {
        return "用户名已被占用";
    }
    auto id = users_.create(username, password_hash(password));
    if (!id) {
        return "注册失败，请稍后再试";
    }
    out_uid = *id;
    return std::nullopt;
}

std::optional<std::string> AuthService::login(const std::string& username,
                                              const std::string& password) {
    auto user = users_.find_by_name(username);
    if (!user || !password_verify(password, user->password_hash)) {
        return std::nullopt;  // 不区分"用户不存在"和"密码错误"，防用户名枚举
    }
    return sessions_.create(user->id);
}

std::optional<long long> AuthService::authenticate(const std::string& authorization) {
    static const std::string kPrefix = "Bearer ";
    if (authorization.compare(0, kPrefix.size(), kPrefix) != 0) {
        return std::nullopt;
    }
    return sessions_.lookup(authorization.substr(kPrefix.size()));
}

}  // namespace td
