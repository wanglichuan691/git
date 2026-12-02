#pragma once

#include <optional>
#include <string>
#include <unordered_map>
#include <variant>
#include <vector>

namespace td {

// 极简 JSON 值与解析器：支持 null/bool/number/string/array/object。
// 用于解析请求体；响应体目前手工拼接。
struct JsonValue {
    using Array = std::vector<JsonValue>;
    using Object = std::unordered_map<std::string, JsonValue>;

    std::variant<std::nullptr_t, bool, double, std::string, Array, Object> v;

    bool is_null() const { return std::holds_alternative<std::nullptr_t>(v); }
    bool is_string() const { return std::holds_alternative<std::string>(v); }
    bool is_number() const { return std::holds_alternative<double>(v); }
    bool is_array() const { return std::holds_alternative<Array>(v); }
    bool is_object() const { return std::holds_alternative<Object>(v); }

    const std::string& as_string() const { return std::get<std::string>(v); }
    double as_number() const { return std::get<double>(v); }
    const Array& as_array() const { return std::get<Array>(v); }
    const Object& as_object() const { return std::get<Object>(v); }

    // 对象字段取值：缺失或类型不符返回 nullopt
    std::optional<std::string> get_string(const std::string& key) const {
        if (!is_object()) return std::nullopt;
        auto& obj = std::get<Object>(v);
        auto it = obj.find(key);
        if (it == obj.end() || !it->second.is_string()) return std::nullopt;
        return it->second.as_string();
    }
};

// 解析失败返回 nullopt（调用方据此回 400）
std::optional<JsonValue> json_parse(const std::string& text);

// JSON 字符串转义（拼接响应体用）
std::string json_escape(const std::string& s);

}  // namespace td
