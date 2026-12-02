# TinyDrive 压力测试报告

## 环境

- 机器：12 核 CPU / 16GB RAM，Linux（loopback 本机回环）
- 服务端：Release 静态构建（`build-static/tinydrive`），8 工作线程，异步日志
- 工具：
  - `webbench-1.5`（C 客户端，短连接）——测量 QPS 上限与失败数
  - `bench.py`（Python keep-alive 客户端）——测量 P50/P95/P99 延迟分位数

## 结果

### QPS 上限（webbench，短连接，15 秒窗口）

| 场景 | 并发 | 成功请求 | QPS | 失败 |
| --- | --- | --- | --- | --- |
| `GET /api/ping`（纯框架，无 DB） | 400 | 921,594 | **≈61,400** | 0 |
| `GET /`（静态页，sendfile） | 400 | 668,946 | **≈44,600** | 0 |
| `GET /s/{token}`（1MB 分享下载，DB+sendfile） | 100 | 128,283 | **≈8,600** | 0 |

1MB 分享下载折合 loopback 吞吐 ≈ 8.6 GB/s（page cache + sendfile 零拷贝）。

### 延迟分位数（bench.py，keep-alive）

| 场景 | 并发 | QPS | P50 | P95 | P99 | 失败率 |
| --- | --- | --- | --- | --- | --- | --- |
| `GET /api/ping` | 400 | 12,439 | 20.2 ms | 70.6 ms | 105.7 ms | 0.00% |
| `GET /` | 400 | 9,593 | 41.4 ms | 42.8 ms | 43.5 ms | 0.00% |
| `GET /s/{token}`（1MB） | 100 | 6,266 | 14.5 ms | 30.0 ms | 38.6 ms | 0.00% |

### 资源占用（ping 压测窗口）

- CPU：约 1.2 核（/proc stat 差值采样）
- 内存：RSS ≈ 17 MB，全程稳定（无泄漏迹象）

## 口径说明

- webbench 使用短连接（每请求一次 TCP 建连），其 QPS 包含 accept/close 开销，是服务端能力的下限参考。
- bench.py 的 QPS 受 Python 客户端（GIL、单进程）限制，不代表服务端上限；其延迟分位数反映了 400 并发 keep-alive 下的真实响应分布。
- 所有延迟含 loopback 网络栈开销；报告数字均为本机实测，未沿用任何旧项目数据。

## 复现

```bash
# 启动服务端（Release 静态构建）
cmake -S . -B build-static -DTINYDRIVE_STATIC=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build-static -j
./build-static/tinydrive -p 9000 -t 8 -dh 127.0.0.1 -du <用户> -dw <密码> -dd <库名> \
    -sd /data/files -w ./web -l /data/log

# QPS（webbench）
./webbench-1.5/webbench -c 400 -t 15 http://127.0.0.1:9000/api/ping

# 延迟分位数（Python）
python3 bench.py --port 9000 --path /api/ping --concurrency 400 --duration 15
```
