cmake_minimum_required(VERSION 3.16)
project(TinyDrive LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Debug)
endif()

add_compile_options(-Wall -Wextra)

find_package(Threads REQUIRED)

find_path(MYSQL_INCLUDE_DIR mysql/mysql.h)
find_library(MYSQL_CLIENT_LIB mysqlclient)
if(NOT MYSQL_INCLUDE_DIR OR NOT MYSQL_CLIENT_LIB)
    message(FATAL_ERROR "MySQL client dev files not found (install default-libmysqlclient-dev)")
endif()

add_library(tinydrive_core STATIC
    src/core/log.cpp
    src/core/json.cpp
    src/http/request.cpp
    src/http/response.cpp
    src/http/parser.cpp
    src/http/router.cpp
    src/http/mime.cpp
    src/http/range.cpp
    src/http/static_files.cpp
    src/net/event_loop.cpp
    src/net/acceptor.cpp
    src/net/connection.cpp
    src/net/server.cpp
    src/net/http_client.cpp
    src/repo/db.cpp
    src/repo/user_repo.cpp
    src/repo/file_repo.cpp
    src/repo/node_repo.cpp
    src/repo/share_repo.cpp
    src/repo/upload_repo.cpp
    src/repo/ai_repo.cpp
    src/service/password.cpp
    src/service/session.cpp
    src/service/auth_service.cpp
    src/service/file_service.cpp
    src/service/upload_service.cpp
)
target_include_directories(tinydrive_core PUBLIC src ${MYSQL_INCLUDE_DIR})

option(TINYDRIVE_STATIC "静态链接（用于 FROM scratch 镜像，离线可构建）" OFF)
if(TINYDRIVE_STATIC)
    # 静态模式下 mysqlclient/crypto 等在最终可执行上按序链接（.a 依赖顺序敏感）
    target_link_libraries(tinydrive_core PUBLIC Threads::Threads)
else()
    target_link_libraries(tinydrive_core PUBLIC Threads::Threads ${MYSQL_CLIENT_LIB} crypto)
endif()

add_executable(tinydrive src/main.cpp)
if(TINYDRIVE_STATIC)
    target_link_libraries(tinydrive PRIVATE tinydrive_core mysqlclient ssl crypto z zstd resolv dl)
    target_link_options(tinydrive PRIVATE -static)
else()
    target_link_libraries(tinydrive PRIVATE tinydrive_core)
endif()

# ---- 单元/回归测试（ctest）----
enable_testing()
foreach(t core_smoke router_smoke http_smoke http_regress file_repo_smoke node_repo_smoke)
    add_executable(${t} tests/${t}.cpp)
    if(TINYDRIVE_STATIC)
        target_link_libraries(${t} PRIVATE tinydrive_core mysqlclient ssl crypto z zstd resolv dl)
        target_link_options(${t} PRIVATE -static)
    else()
        target_link_libraries(${t} PRIVATE tinydrive_core)
    endif()
    # 部分测试通过 assert 执行被测调用，Release 也必须保留这些断言。
    target_compile_options(${t} PRIVATE -UNDEBUG)
    add_test(NAME ${t} COMMAND ${t})
endforeach()
set_tests_properties(core_smoke PROPERTIES TIMEOUT 15)
