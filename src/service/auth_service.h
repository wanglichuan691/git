#pragma once

#include <optional>
#include <string>

#include "repo/user_repo.h"
#include "service/session.h"

namespace td {

// 认证业务：注册、登录、登出、会话校验。
class AuthService {
public:
    AuthService(UserRepo& users, SessionManager& sessions)
        : users_(users), sessions_(sessions) {}

    // 注册成功返回用户 ID；失败返回错误信息（用户名占用/参数非法）
    // 用 optional<string> 表达：有值即错误原因。
    std::optional<std::string> register_user(const std::string& username,
                                             const std::string& password,
                                             long long& out_uid);

    // 登录成功返回 token
    std::optional<std::string> login(const std::string& username,
                                     const std::string& password);

    void logout(const std::string& token) { sessions_.remove(token); }

    // 从 Authorization: Bearer <token> 解析出用户 ID
    std::optional<long long> authenticate(const std::string& authorization);

private:
    UserRepo& users_;
    SessionManager& sessions_;
};

}  // namespace td
