#!/usr/bin/env python3
"""CMD 控制台动态切换目录验证。

用法: python tests/console_switch.py <exe> <port> <log>
自建两个临时目录作为根，验证 status/dir/help/exit、失败保留旧目录、
HTTP 地址端口不变与在途文件仍可取。
"""
import http.client
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

EXE, PORT, LOG = sys.argv[1], sys.argv[2], sys.argv[3]
BASE = f"http://127.0.0.1:{PORT}/"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

d1 = tempfile.mkdtemp(prefix="vs-console-a-")
d2 = tempfile.mkdtemp(prefix="vs-console-b-")
with open(os.path.join(d1, "marker_a.txt"), "w", encoding="utf-8") as f:
    f.write("A")
with open(os.path.join(d2, "marker_b.txt"), "w", encoding="utf-8") as f:
    f.write("B")
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "fixtures", "test.mp4")
if os.path.exists(SRC):
    shutil.copyfile(SRC, os.path.join(d1, "keep.mp4"))

logf = open(LOG, "w", encoding="utf-8")
proc = subprocess.Popen([EXE, d1, PORT, "--all-files"], stdin=subprocess.PIPE,
                        stdout=logf, stderr=subprocess.STDOUT)
failed = 0


def check(name, cond, detail=""):
    global failed
    print(("PASS  " if cond else "FAIL  ") + name + ("   | " + detail if detail else ""))
    if not cond:
        failed += 1


def text():
    logf.flush()
    with open(LOG, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()


def send(cmd, delay=0.7):
    proc.stdin.write((cmd + "\n").encode("utf-8"))
    proc.stdin.flush()
    time.sleep(delay)


def http_body():
    return opener.open(BASE, timeout=5).read().decode("utf-8", "ignore")


def range_get(start, end):
    conn = http.client.HTTPConnection("127.0.0.1", int(PORT), timeout=5)
    try:
        conn.request("GET", "/keep.mp4?raw=1",
                     headers={"Range": f"bytes={start}-{end}"})
        r = conn.getresponse()
        return r.status, len(r.read())
    finally:
        conn.close()


try:
    for _ in range(60):
        try:
            opener.open(BASE, timeout=1).read()
            break
        except Exception:
            time.sleep(0.2)
    else:
        check("服务启动", False, "端口未就绪")
        sys.exit(1)
    check("服务启动", proc.poll() is None)

    send("status")
    check("status 显示初始目录", d1 in text())
    check("status 显示监听地址", BASE.rstrip("/") in text())

    send("help")
    check("help 列出四个命令", all(c in text() for c in ("dir", "status", "help", "exit")))

    st, n = range_get(0, 99)
    check("切换前 Range 可取", st == 206 and n == 100, f"status={st} len={n}")

    send("dir " + d2, 1.0)  # 同行写法
    check("dir <路径> 同行切换", "已切换视频目录" in text())
    send("status")
    check("status 显示新目录", d2 in text())
    check("HTTP 仍在原地址端口服务", "marker_b.txt" in http_body())
    check("旧目录条目不再列出", "marker_a.txt" not in http_body())
    st, n = range_get(100, 199)
    check("切换后在途播放仍可取 Range", st == 206 and n == 100, f"status={st} len={n}")

    bad = os.path.join(tempfile.gettempdir(), "vs-no-such-dir-xyz")
    send("dir")
    send(bad, 1.0)
    check("无效路径报错", "切换失败，保留原目录" in text())
    send("status")
    check("失败后仍是旧目录", d2 in text())
    check("失败后 HTTP 仍正常", "marker_b.txt" in http_body())

    send("exit", 1.5)
    try:
        code = proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        code = None
        proc.kill()
    check("exit 正常退出", code == 0, f"exit_code={code}")
    check("exit 打印停止信息", "已停止服务" in text() and "正在停止服务" in text())
finally:
    if proc.poll() is None:
        proc.kill()
    logf.close()
    shutil.rmtree(d1, ignore_errors=True)
    shutil.rmtree(d2, ignore_errors=True)

sys.exit(1 if failed else 0)
