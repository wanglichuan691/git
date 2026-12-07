# TinyDrive 运行镜像：FROM scratch，只含静态链接的二进制与前端资源。
# 前提：先在本机构建静态二进制——
#   cmake -S . -B build-static -DTINYDRIVE_STATIC=ON -DCMAKE_BUILD_TYPE=Release
#   cmake --build build-static -j
# 这样做不依赖任何基础镜像（离线环境可构建），镜像体积 ≈ 二进制大小（~20MB）。
FROM scratch
COPY build-static/tinydrive /app/tinydrive
COPY web /web
EXPOSE 9000
# 与 mysql 容器共享网络命名空间（compose 里 network_mode: service:mysql），
# 故数据库地址用 127.0.0.1；数据与日志落在 /data 卷。
ENTRYPOINT ["/app/tinydrive", "-p", "9000", "-t", "4", \
            "-dh", "127.0.0.1", "-du", "tinydrive", "-dw", "tinydrive_pass", "-dd", "tinydrive", \
            "-w", "/web", "-sd", "/data", "-pc", "/preview-cache", "-l", "/data/log"]
