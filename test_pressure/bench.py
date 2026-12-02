#!/usr/bin/env python3
# TinyDrive 压测脚本：QPS、P50/P95/P99 延迟、失败率。
# 每个并发 worker 持一条 keep-alive 连接，循环请求到截止时间。
#
# 用法：
#   python3 bench.py --port 9000 --path /api/ping --concurrency 200 --duration 15
#   python3 bench.py --port 9000 --path /s/<token> --concurrency 100 --duration 15

import argparse
import http.client
import threading
import time


def worker(host, port, path, deadline, results, idx):
    lat = []          # 单次请求延迟（毫秒）
    fails = 0         # 连接异常或非 2xx/3xx
    conn = http.client.HTTPConnection(host, port, timeout=10)
    while time.monotonic() < deadline:
        t0 = time.monotonic()
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            resp.read()
            if resp.status >= 400:
                fails += 1
            else:
                lat.append((time.monotonic() - t0) * 1000)
        except Exception:
            fails += 1
            try:
                conn.close()
            except Exception:
                pass
            conn = http.client.HTTPConnection(host, port, timeout=10)
    conn.close()
    results[idx] = (lat, fails)


def percentile(sorted_data, p):
    if not sorted_data:
        return 0.0
    k = (len(sorted_data) - 1) * p / 100
    lo = int(k)
    hi = min(lo + 1, len(sorted_data) - 1)
    return sorted_data[lo] + (sorted_data[hi] - sorted_data[lo]) * (k - lo)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--path", required=True)
    ap.add_argument("--concurrency", type=int, default=100)
    ap.add_argument("--duration", type=float, default=15)
    args = ap.parse_args()

    deadline = time.monotonic() + args.duration
    results = [None] * args.concurrency
    threads = [
        threading.Thread(target=worker,
                         args=(args.host, args.port, args.path, deadline, results, i))
        for i in range(args.concurrency)
    ]
    t0 = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wall = time.monotonic() - t0

    all_lat = []
    total_fails = 0
    for lat, fails in results:
        all_lat.extend(lat)
        total_fails += fails
    all_lat.sort()
    n = len(all_lat)
    total = n + total_fails

    # QPS 按测量窗口（duration）计：墙钟含连接关闭的收尾尾巴，会低估
    print(f"并发:        {args.concurrency}")
    print(f"测量窗口:    {args.duration:.2f} s")
    print(f"成功请求:    {n}")
    print(f"失败请求:    {total_fails} ({total_fails * 100 / max(total, 1):.2f}%)")
    print(f"QPS:         {n / args.duration:.0f}")
    if n:
        print(f"P50 延迟:    {percentile(all_lat, 50):.2f} ms")
        print(f"P95 延迟:    {percentile(all_lat, 95):.2f} ms")
        print(f"P99 延迟:    {percentile(all_lat, 99):.2f} ms")
        print(f"最大延迟:    {all_lat[-1]:.2f} ms")


if __name__ == "__main__":
    main()
