#!/usr/bin/env python3
"""Run TinyDrive interview exercises against a disposable MySQL instance."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import socket
import subprocess
import tempfile
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
PARTS = (b"first chunk\n", b"second chunk\n")
CREDENTIALS = {"username": "interview_lab", "password": "interview-lab-pass"}


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def predict(batch, question):
    print(f"\n先猜一下：{question}", flush=True)
    if not batch:
        input("输入你的预测或直接按回车查看结果 > ")


def wait_for(probe, label, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = probe()
        if result:
            return result
        time.sleep(0.05)
    raise RuntimeError(f"等待超时：{label}")


@contextmanager
def run_process(command, log, env=None):
    with log.open("wb") as output:
        process = subprocess.Popen(command, stdout=output, stderr=output, env=env)
        try:
            yield process
        except Exception:
            details = log.read_text(errors="replace").strip().splitlines()
            if details:
                print("进程日志末尾：\n" + "\n".join(details[-6:]), flush=True)
            raise
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


@contextmanager
def database(tmp, mysqld, mysql):
    sock = tmp / "mysql.sock"
    options = [mysqld, "--no-defaults", f"--datadir={tmp / 'mysql'}", "--skip-log-bin"]
    init = subprocess.run(options + ["--initialize-insecure"], capture_output=True, text=True, timeout=90)
    check(init.returncode == 0, f"初始化临时 MySQL 失败：{init.stderr}")
    client = [mysql, "--no-defaults", "--protocol=SOCKET", f"--socket={sock}",
              "--user=root", "--batch", "--skip-column-names", "--connect-timeout=2"]

    def sql(statement, schema="tinydrive_lab"):
        args = client + ([schema] if schema else [])
        return subprocess.run(args, input=statement, capture_output=True, text=True,
                              check=True, timeout=10).stdout.strip()

    with run_process(options + ["--skip-networking", "--mysqlx=OFF", f"--socket={sock}",
                                f"--pid-file={tmp / 'mysql.pid'}"], tmp / "mysql.log") as process:
        def ready():
            check(process.poll() is None, "临时 MySQL 启动失败")
            return subprocess.run(client + ["-e", "SELECT 1"], capture_output=True, timeout=3).returncode == 0

        wait_for(ready, "MySQL Unix socket", seconds=20)
        password = secrets.token_hex(16)
        sql("CREATE DATABASE tinydrive_lab;"
            f"CREATE USER 'td_lab'@'localhost' IDENTIFIED BY '{password}';"
            "GRANT SELECT, INSERT, UPDATE, DELETE ON tinydrive_lab.* TO 'td_lab'@'localhost';", schema="")
        sql("\n".join(path.read_text() for path in sorted((ROOT / "sql").glob("*.sql"))))
        yield sock, password, sql


def request(port, method, path, token=None, body=None):
    headers = {"Connection": "close"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if isinstance(body, dict):
        body = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        content = response.read()
        if "application/json" in response.getheader("Content-Type", ""):
            content = json.loads(content)
        return response.status, content
    finally:
        connection.close()


def expect(result, status):
    check(result[0] == status, f"预期 HTTP {status}，实测 {result}")
    return result[1]


@contextmanager
def server(binary, strace, tmp, sock, password, port, trace):
    command = [str(binary), "-p", str(port), "-m", "1", "-t", "4", "-o", "45", "-s",
               "-dh", "localhost", "-du", "td_lab", "-dw", password, "-dd", "tinydrive_lab", "-dn", "6",
               "-sd", str(tmp / "data"), "-l", str(tmp / "logs"), "-w", str(ROOT / "web"),
               "-ait", secrets.token_hex(16)]
    command = [strace, "-D", "-f", "-qq", "-s", "0", "-o", str(trace),
               "-e", "trace=epoll_ctl,read,rename,unlink"] + command
    with run_process(command, tmp / "server.log", dict(os.environ, MYSQL_UNIX_PORT=str(sock))) as process:
        def ready():
            check(process.poll() is None, "TinyDrive 启动失败")
            try:
                return request(port, "GET", "/api/ping")[0] == 200
            except OSError:
                return False

        wait_for(ready, "TinyDrive /api/ping")
        yield


def socketpair_demo():
    for name, flags in (("LT", 0), ("ET", select.EPOLLET), ("ONESHOT", select.EPOLLONESHOT)):
        reader, writer = socket.socketpair()
        with reader, writer, select.epoll() as epoll:
            mask = select.EPOLLIN | flags
            epoll.register(reader, mask)
            writer.sendall(b"AB")
            check(epoll.poll(1), "socketpair 应产生一次可读事件")
            reader.recv(1)
            second = bool(epoll.poll(0))
            if flags == select.EPOLLONESHOT:
                epoll.modify(reader, mask)
                rearmed = bool(epoll.poll(1))
                print(f"  {name:<7} 读 1 字节后再次通知：{second}；MOD 后再次通知：{rearmed}")
                check(rearmed, "MOD 后应报告还未读走的字节")
            else:
                print(f"  {name:<7} 读 1 字节后再次通知：{second}")
            check(second == (name == "LT"), f"{name} 的第二次通知与预期不同")


def trace_since(trace, offset):
    with trace.open() as stream:
        stream.seek(offset)
        return stream.read().splitlines()


def network(port, trace, batch):
    print("\n=== 实验 1  EPOLLONESHOT 与连接的读写切换 ===")
    predict(batch, "socket 已可读，收到事件后只读一半。LT、ET、ONESHOT 下再次 poll 会怎样？")
    socketpair_demo()
    predict(batch, "同一 TCP 连接先发半个 HTTP 头，再补齐；哪个线程会挂上 EPOLLOUT？")
    offset = trace.stat().st_size
    full = b"GET /api/ping HTTP/1.1\r\nHost: localhost\r\nConnection: keep-alive\r\n\r\n"
    with socket.create_connection(("127.0.0.1", port), timeout=4) as client:
        client.sendall(full[:30])
        check(not select.select([client], [], [], 0.2)[0], "半个 HTTP 头不应产生响应")
        print("  半个请求头：200 ms 内无响应。")
        for part in (full[30:], full):
            client.sendall(part)
            with http.client.HTTPResponse(client) as reply:
                reply.begin()
                check(reply.status == 200, f"ping 返回 HTTP {reply.status}")
                print(f"  同一 TCP 连接收到 HTTP {reply.status} {reply.read().decode()}")

    lines = trace_since(trace, offset)
    registration = re.search(r"EPOLL_CTL_ADD, (\d+), [^\n]*EPOLLONESHOT", "\n".join(lines))
    check(registration, "没有捕获到连接的 EPOLLONESHOT 注册")
    fd = registration[1]
    for line in lines:
        if (re.search(rf"EPOLL_CTL_(?:ADD|MOD), {fd},", line)
                or re.search(rf"\bread\({fd}, .*EAGAIN", line)):
            print(" ", line)
    print("  trace 左列是线程 ID。IO 线程读到 EAGAIN；业务线程把响应入队并 MOD 到 EPOLLOUT。")
    print("  IO 线程发完响应后将 keep-alive 连接切回 EPOLLIN；processing_ 避免同一连接并发执行业务。")


def new_upload(port, token, filename):
    result = request(port, "POST", "/api/uploads", token, {
        "filename": filename, "total_size": sum(map(len, PARTS)), "total_chunks": len(PARTS),
    })
    return f"/api/uploads/{expect(result, 201)['id']}"


def storage(port, token, sql, tmp, trace, batch):
    print("\n=== 实验 2  磁盘 rename 成功，MySQL 写入失败 ===")
    path = new_upload(port, token, "storage.bin")
    upload_id = int(path.rsplit("/", 1)[1])
    chunk = tmp / "data" / "tmp" / f"up_{upload_id}_0"
    put = f"{path}/chunks/0"
    expect(request(port, "PUT", put, token, PARTS[0]), 201)
    print(f"  第一次 PUT 成功：{chunk.name} 有 {chunk.stat().st_size} 字节，进度为 [0]。")
    predict(batch, "重传第 0 片时 rename 已覆盖旧文件，接着 MySQL 拒绝 INSERT。旧文件和进度各剩什么？")
    offset = trace.stat().st_size
    sql("CREATE TRIGGER lab_reject_chunk BEFORE INSERT ON upload_chunks FOR EACH ROW "
        "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'lab rejects chunk metadata';")
    try:
        failure = request(port, "PUT", put, token, PARTS[0])
    finally:
        sql("DROP TRIGGER lab_reject_chunk;")
    check(failure[0] >= 400, f"分片失败注入没有生效：{failure}")
    row = sql(f"SELECT chunk_index, size_bytes FROM upload_chunks WHERE upload_id = {upload_id};")
    progress = expect(request(port, "GET", path, token), 200)["chunks"]
    print(f"  重传返回 HTTP {failure[0]} {failure[1]}；磁盘文件存在={chunk.exists()}；"
          f"MySQL 行={row.split()}；GET 进度={progress}")
    for line in trace_since(trace, offset):
        if str(chunk) in line:
            print(" ", line)
    expect(request(port, "PUT", f"{path}/chunks/1", token, PARTS[1]), 201)
    completion = request(port, "POST", f"{path}/complete", token, {})
    print(f"  现在提交合并：HTTP {completion[0]} {completion[1]}")
    if completion[0] != 201:
        expect(request(port, "PUT", put, token, PARTS[0]), 201)
        completion = request(port, "POST", f"{path}/complete", token, {})
        print("  补传第 0 片后再次合并。")
    recovered = expect(completion, 201)
    download = expect(request(port, "GET", f"/api/files/{recovered['id']}", token), 200)
    check(download == b"".join(PARTS), "修复后的文件内容错误")
    print(f"  下载 SHA-256 为 {hashlib.sha256(download).hexdigest()}，和原始内容一致。")


def complete(port, token, sql, batch):
    print("\n=== 实验 3  响应未读与并发合并 ===")
    path = new_upload(port, token, "lost-response.bin")
    for index, part in enumerate(PARTS):
        expect(request(port, "PUT", f"{path}/chunks/{index}", token, part), 201)
    predict(batch, "第一次合并已落库，但调用方没读响应。用同一个上传任务 ID 再调 complete 会得到什么？")
    upload_id = int(path.rsplit("/", 1)[1])
    raw = (f"POST {path}/complete HTTP/1.1\r\nHost: localhost\r\n"
           f"Authorization: Bearer {token}\r\nContent-Length: 2\r\n\r\n{{}}")
    with socket.create_connection(("127.0.0.1", port), timeout=4) as client:
        client.sendall(raw.encode())
        check(select.select([client], [], [], 6)[0], "合并后 socket 始终未就绪")
        # Discard the reply by closing the socket without calling recv.
    file_id = sql("SELECT id FROM files WHERE filename = 'lost-response.bin';")
    check(file_id.isdecimal(), "第一次合并没有留下唯一文件")
    task_status = sql(f"SELECT status FROM uploads WHERE id = {upload_id};") or "（已删除）"
    retry = request(port, "POST", f"{path}/complete", token, {})
    print(f"  files 已有 id={file_id}，uploads 状态={task_status}。重试返回 HTTP {retry[0]} {retry[1]}。")

    path = new_upload(port, token, "concurrent.bin")
    for index, part in enumerate(PARTS):
        expect(request(port, "PUT", f"{path}/chunks/{index}", token, part.upper()), 201)
    predict(batch, "两个工作线程同时接到同一个任务的 complete。内容去重能否保证只创建一个文件 ID？")
    sql("CREATE TRIGGER lab_slow_complete BEFORE INSERT ON files FOR EACH ROW DO SLEEP(1.5);")
    barrier = threading.Barrier(2, timeout=4)

    def finish():
        barrier.wait()
        return request(port, "POST", f"{path}/complete", token, {})

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            one, two = pool.submit(finish), pool.submit(finish)
            outcomes = [one.result(), two.result()]
    finally:
        sql("DROP TRIGGER lab_slow_complete;")
    rows = sql("SELECT id, blob_id FROM files WHERE filename = 'concurrent.bin' ORDER BY id;")
    files = [row.split() for row in rows.splitlines()]
    check(files, f"两个并发请求都未生成文件：{outcomes}")
    print(f"  两次响应：{outcomes}")
    print(f"  files 表中的 (id, blob_id)：{files}")
    if len(files) > 1:
        print("  同一个任务生成了多个文件 ID。可以对照 blob ID，看物理内容是否去重。")
    else:
        print("  本轮只生成了一个文件 ID。对照两次 HTTP 响应，看看两个调用方分别拿到了什么。")


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog="需要 Linux、MySQL 8（mysqld/mysql）和 strace。")
    parser.add_argument("experiment", nargs="?", default="all", choices=("all", "network", "storage", "complete"))
    parser.add_argument("--binary", type=Path, default=ROOT / "build" / "tinydrive")
    parser.add_argument("--batch", action="store_true", help="直接输出观测结果，跳过预测暂停")
    args = parser.parse_args()
    binary = args.binary.resolve()
    if not binary.is_file() or not os.access(binary, os.X_OK):
        parser.error(f"找不到可执行文件 {binary}，先运行 cmake --build build --target tinydrive -j")
    tools = [shutil.which(name) for name in ("mysqld", "mysql", "strace")]
    if not all(tools):
        parser.error(parser.epilog)

    mysqld, mysql, strace = tools
    with tempfile.TemporaryDirectory(prefix="td-lab-", dir="/tmp") as work:
        tmp = Path(work)
        trace = tmp / "trace.log"
        with socket.socket() as reservation:
            reservation.bind(("", 0))
            port = reservation.getsockname()[1]
        print("实验使用临时 MySQL 和样本文件，退出后清理。", flush=True)
        with database(tmp, mysqld, mysql) as (sock, password, sql):
            with server(binary, strace, tmp, sock, password, port, trace):
                if args.experiment in ("all", "network"):
                    network(port, trace, args.batch)
                if args.experiment == "network":
                    return
                expect(request(port, "POST", "/api/register", body=CREDENTIALS), 201)
                token = expect(request(port, "POST", "/api/login", body=CREDENTIALS), 200)["token"]
                if args.experiment in ("all", "storage"):
                    storage(port, token, sql, tmp, trace, args.batch)
                if args.experiment in ("all", "complete"):
                    complete(port, token, sql, args.batch)


if __name__ == "__main__":
    main()
