#pragma once

#include <cstdlib>
#include <ctime>
#include <string>

namespace td {

// MySQL UNIX_TIMESTAMP resolves the database session timezone; JSON uses explicit UTC.
inline std::string timestamp_utc(const std::string& seconds) {
    if (seconds.empty()) return "";
    const std::time_t value = std::atoll(seconds.c_str());
    std::tm utc{};
    if (!gmtime_r(&value, &utc)) return "";
    char result[32];
    std::strftime(result, sizeof(result), "%Y-%m-%dT%H:%M:%SZ", &utc);
    return result;
}

}  // namespace td
