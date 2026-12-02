#include "json.h"

#include <cctype>
#include <cstdio>

namespace td {

namespace {

// 递归下降解析器
struct Parser {
    const char* p;
    const char* end;

    void skip_ws() {
        while (p < end && (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r')) ++p;
    }
    bool consume(char c) {
        skip_ws();
        if (p < end && *p == c) { ++p; return true; }
        return false;
    }
    bool expect_literal(const char* lit) {
        skip_ws();
        while (*lit) {
            if (p >= end || *p != *lit) return false;
            ++p; ++lit;
        }
        return true;
    }

    bool parse_value(JsonValue& out) {
        skip_ws();
        if (p >= end) return false;
        switch (*p) {
            case 'n': if (!expect_literal("null")) return false; out.v = nullptr; return true;
            case 't': if (!expect_literal("true")) return false; out.v = true; return true;
            case 'f': if (!expect_literal("false")) return false; out.v = false; return true;
            case '"': { std::string s; if (!parse_string(s)) return false; out.v = std::move(s); return true; }
            case '[': return parse_array(out);
            case '{': return parse_object(out);
            default: return parse_number(out);
        }
    }

    bool parse_string(std::string& out) {
        if (!consume('"')) return false;
        out.clear();
        while (p < end && *p != '"') {
            char c = *p++;
            if (c == '\\') {
                if (p >= end) return false;
                switch (*p++) {
                    case '"': out += '"'; break;
                    case '\\': out += '\\'; break;
                    case '/': out += '/'; break;
                    case 'b': out += '\b'; break;
                    case 'f': out += '\f'; break;
                    case 'n': out += '\n'; break;
                    case 'r': out += '\r'; break;
                    case 't': out += '\t'; break;
                    case 'u':  // \uXXXX：仅保留 ASCII 范围，其余跳过
                        if (end - p < 4) return false;
                        {
                            unsigned code = 0;
                            for (int i = 0; i < 4; ++i) {
                                char h = *p++;
                                code <<= 4;
                                if (h >= '0' && h <= '9') code |= h - '0';
                                else if (h >= 'a' && h <= 'f') code |= h - 'a' + 10;
                                else if (h >= 'A' && h <= 'F') code |= h - 'A' + 10;
                                else return false;
                            }
                            if (code < 0x80) out += static_cast<char>(code);
                            else if (code < 0x800) {
                                out += static_cast<char>(0xC0 | (code >> 6));
                                out += static_cast<char>(0x80 | (code & 0x3F));
                            } else {
                                out += static_cast<char>(0xE0 | (code >> 12));
                                out += static_cast<char>(0x80 | ((code >> 6) & 0x3F));
                                out += static_cast<char>(0x80 | (code & 0x3F));
                            }
                        }
                        break;
                    default: return false;
                }
            } else {
                out += c;
            }
        }
        return p < end && *p++ == '"';
    }

    bool parse_number(JsonValue& out) {
        skip_ws();
        const char* start = p;
        if (p < end && *p == '-') ++p;
        while (p < end && std::isdigit(static_cast<unsigned char>(*p))) ++p;
        if (p < end && *p == '.') {
            ++p;
            while (p < end && std::isdigit(static_cast<unsigned char>(*p))) ++p;
        }
        if (p < end && (*p == 'e' || *p == 'E')) {
            ++p;
            if (p < end && (*p == '+' || *p == '-')) ++p;
            while (p < end && std::isdigit(static_cast<unsigned char>(*p))) ++p;
        }
        if (p == start) return false;
        try {
            out.v = std::stod(std::string(start, p));
        } catch (...) {
            return false;
        }
        return true;
    }

    bool parse_array(JsonValue& out) {
        ++p;  // '['
        JsonValue::Array arr;
        skip_ws();
        if (consume(']')) { out.v = std::move(arr); return true; }
        while (true) {
            JsonValue item;
            if (!parse_value(item)) return false;
            arr.push_back(std::move(item));
            if (consume(']')) break;
            if (!consume(',')) return false;
        }
        out.v = std::move(arr);
        return true;
    }

    bool parse_object(JsonValue& out) {
        ++p;  // '{'
        JsonValue::Object obj;
        skip_ws();
        if (consume('}')) { out.v = std::move(obj); return true; }
        while (true) {
            skip_ws();
            std::string key;
            if (!parse_string(key)) return false;
            if (!consume(':')) return false;
            JsonValue val;
            if (!parse_value(val)) return false;
            obj[std::move(key)] = std::move(val);
            if (consume('}')) break;
            if (!consume(',')) return false;
        }
        out.v = std::move(obj);
        return true;
    }
};

}  // namespace

std::optional<JsonValue> json_parse(const std::string& text) {
    Parser parser{text.data(), text.data() + text.size()};
    JsonValue v;
    if (!parser.parse_value(v)) return std::nullopt;
    parser.skip_ws();
    if (parser.p != parser.end) return std::nullopt;  // 尾部有垃圾
    return v;
}

std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (static_cast<unsigned char>(c) < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out += c;
                }
        }
    }
    return out;
}

}  // namespace td