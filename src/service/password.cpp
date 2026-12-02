#include "password.h"

#include <fcntl.h>
#include <openssl/sha.h>
#include <unistd.h>

#include <stdexcept>

namespace td {

namespace {

std::string to_hex(const unsigned char* data, std::size_t len) {
    static const char* kHex = "0123456789abcdef";
    std::string out(len * 2, '\0');
    for (std::size_t i = 0; i < len; ++i) {
        out[i * 2] = kHex[data[i] >> 4];
        out[i * 2 + 1] = kHex[data[i] & 0xF];
    }
    return out;
}

std::string random_bytes_hex(std::size_t n) {
    std::string buf(n, '\0');
    int fd = ::open("/dev/urandom", O_RDONLY | O_CLOEXEC);
    if (fd < 0 || ::read(fd, buf.data(), n) != static_cast<ssize_t>(n)) {
        if (fd >= 0) ::close(fd);
        throw std::runtime_error("无法读取 /dev/urandom");
    }
    ::close(fd);
    return to_hex(reinterpret_cast<const unsigned char*>(buf.data()), n);
}

std::string sha256_hex(const std::string& input) {
    unsigned char digest[SHA256_DIGEST_LENGTH];
    SHA256(reinterpret_cast<const unsigned char*>(input.data()), input.size(), digest);
    return to_hex(digest, sizeof(digest));
}

}  // namespace

std::string password_hash(const std::string& password) {
    std::string salt = random_bytes_hex(16);
    return salt + "$" + sha256_hex(salt + ":" + password);
}

bool password_verify(const std::string& password, const std::string& stored) {
    auto pos = stored.find('$');
    if (pos == std::string::npos) return false;
    std::string salt = stored.substr(0, pos);
    std::string expect = stored.substr(pos + 1);
    std::string actual = sha256_hex(salt + ":" + password);
    if (actual.size() != expect.size()) return false;
    // 常时间比较：不匹配时立即返回会让响应时间泄露前缀长度
    unsigned char diff = 0;
    for (std::size_t i = 0; i < actual.size(); ++i) {
        diff |= actual[i] ^ expect[i];
    }
    return diff == 0;
}

std::string random_token() {
    return random_bytes_hex(32);
}

}  // namespace td
