#include "response.h"

namespace td {

const char* http_reason(int status) {
    switch (status) {
        case 200: return "OK";
        case 201: return "Created";
        case 202: return "Accepted";
        case 204: return "No Content";
        case 206: return "Partial Content";
        case 301: return "Moved Permanently";
        case 302: return "Found";
        case 304: return "Not Modified";
        case 400: return "Bad Request";
        case 401: return "Unauthorized";
        case 403: return "Forbidden";
        case 404: return "Not Found";
        case 405: return "Method Not Allowed";
        case 408: return "Request Timeout";
        case 409: return "Conflict";
        case 410: return "Gone";
        case 413: return "Payload Too Large";
        case 415: return "Unsupported Media Type";
        case 416: return "Range Not Satisfiable";
        case 422: return "Unprocessable Content";
        case 429: return "Too Many Requests";
        case 431: return "Request Header Fields Too Large";
        case 500: return "Internal Server Error";
        case 501: return "Not Implemented";
        case 502: return "Bad Gateway";
        case 503: return "Service Unavailable";
        case 504: return "Gateway Timeout";
        default: return "Unknown";
    }
}

HttpResponse HttpResponse::json(int status, std::string body) {
    HttpResponse r;
    r.status = status;
    r.headers["Content-Type"] = "application/json; charset=utf-8";
    r.body = std::move(body);
    return r;
}

HttpResponse HttpResponse::text(int status, std::string body) {
    HttpResponse r;
    r.status = status;
    r.headers["Content-Type"] = "text/plain; charset=utf-8";
    r.body = std::move(body);
    return r;
}

HttpResponse HttpResponse::error(int status, const std::string& message) {
    std::string escaped;
    escaped.reserve(message.size());
    for (char c : message) {
        if (c == '"' || c == '\\') escaped += '\\';
        if (c != '\n' && c != '\r') escaped += c;
    }
    return json(status, "{\"error\":\"" + escaped + "\"}");
}

HttpResponse HttpResponse::file(int status, std::string path, long long offset,
                                std::size_t length) {
    HttpResponse r;
    r.status = status;
    r.file_body = FileBody{std::move(path), offset, length};
    return r;
}

std::string HttpResponse::serialize() const {
    std::size_t body_len = file_body ? file_body->length : body.size();
    std::string out;
    out.reserve(256 + (file_body ? 0 : body.size()));
    out += "HTTP/1.1 ";
    out += std::to_string(status);
    out += ' ';
    out += http_reason(status);
    out += "\r\n";

    bool has_length = false;
    bool has_conn = false;
    for (const auto& [k, v] : headers) {
        if (k == "Content-Length") has_length = true;
        if (k == "Connection") has_conn = true;
        out += k;
        out += ": ";
        out += v;
        out += "\r\n";
    }
    if (!has_length) {
        out += "Content-Length: " + std::to_string(body_len) + "\r\n";
    }
    if (!has_conn) {
        out += keep_alive ? "Connection: keep-alive\r\n" : "Connection: close\r\n";
    }
    out += "\r\n";
    if (!file_body) {
        out += body;
    }
    return out;
}

}  // namespace td
