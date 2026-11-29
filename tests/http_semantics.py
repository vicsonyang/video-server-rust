#!/usr/bin/env python3
"""HTTP 语义测试：对着一个正在运行的 video-server 逐条核对 Range / 条件请求 / 路由行为。

用法:  python tests/http_semantics.py http://127.0.0.1:8030 <fixtures 绝对路径>
输出:  每条 PASS/FAIL + 原始状态码与关键响应头，最后汇总；有 FAIL 时退出码 1。
"""
import http.client
import os
import sys
import urllib.parse

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8030"
FIX = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures")

u = urllib.parse.urlsplit(BASE)
HOST, PORT = u.hostname, u.port or 80
results = []


def req(method, path, headers=None, port=None):
    conn = http.client.HTTPConnection(HOST, port or PORT, timeout=15)
    conn.request(method, path, headers=headers or {})
    r = conn.getresponse()
    body = r.read()
    hdrs = {k.lower(): v for k, v in r.getheaders()}
    status = r.status
    conn.close()
    return status, hdrs, body


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS  " if cond else "FAIL  ") + name + ("   | " + detail if detail else ""))


def size_of(name):
    return os.path.getsize(os.path.join(FIX, name))


video = "test.mp4"
VSIZE = size_of(video)
raw = "/" + urllib.parse.quote(video) + "?raw=1"
# 播放器页资源按脚本位置定位（<repo>/assets/player.html），不依赖 fixtures 放在哪。
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 1. 目录页
s, h, b = req("GET", "/")
check("GET / -> 200 html", s == 200 and h.get("content-type", "").startswith("text/html"),
      f"status={s} ct={h.get('content-type')} len={len(b)}")
check("目录页 Content-Length 与 body 一致", int(h.get("content-length", -1)) == len(b),
      f"header={h.get('content-length')} body={len(b)}")
check("目录页 Cache-Control=no-cache", h.get("cache-control") == "no-cache", h.get("cache-control", ""))

# 2. HEAD 目录页
s, h, b = req("HEAD", "/")
check("HEAD / -> 200 且无 body", s == 200 and len(b) == 0,
      f"status={s} body={len(b)} cl={h.get('content-length')}")

# 3. 视频默认路由到播放器页
s, h, b = req("GET", "/" + urllib.parse.quote(video))
player = open(os.path.join(REPO, "assets", "player.html"), "rb").read()
check("GET 视频 -> 200 播放器页", s == 200 and h.get("content-type", "").startswith("text/html"),
      f"status={s} ct={h.get('content-type')}")
check("播放器页与 assets/player.html 逐字节一致", b == player,
      f"served={len(b)} asset={len(player)}")

# 4. raw=1 -> 原始字节
s, h, b = req("GET", raw)
check("?raw=1 -> 200 原始字节", s == 200 and h.get("content-type") == "video/mp4",
      f"status={s} ct={h.get('content-type')} len={len(b)}")
check("完整文件 Content-Length = 文件大小", int(h.get("content-length", -1)) == VSIZE,
      f"{h.get('content-length')} vs {VSIZE}")
check("Accept-Ranges: bytes", h.get("accept-ranges") == "bytes", h.get("accept-ranges", ""))
check("有 ETag 与 Last-Modified", bool(h.get("etag")) and bool(h.get("last-modified")),
      f"etag={h.get('etag')} lm={h.get('last-modified')}")
etag = h.get("etag")
lastmod = h.get("last-modified")

# 5. 普通区间
s, h, b = req("GET", raw, {"Range": "bytes=0-1023"})
disk = open(os.path.join(FIX, video), "rb").read(1024)
check("bytes=0-1023 -> 206", s == 206, f"status={s}")
check("Content-Range 正确", h.get("content-range") == f"bytes 0-1023/{VSIZE}", h.get("content-range", ""))
check("区间字节与磁盘一致", b == disk, f"{len(b)} bytes")
check("206 Content-Length=1024", int(h.get("content-length", -1)) == 1024, h.get("content-length"))

# 6. 开放区间
s, h, b = req("GET", raw, {"Range": "bytes=100-"})
check("bytes=100- -> 206 到末尾", s == 206 and h.get("content-range") == f"bytes 100-{VSIZE-1}/{VSIZE}",
      f"{s} {h.get('content-range')}")
check("长度 = size-100", int(h.get("content-length", -1)) == VSIZE - 100, h.get("content-length"))

# 7. 后缀区间
s, h, b = req("GET", raw, {"Range": "bytes=-500"})
tail = open(os.path.join(FIX, video), "rb").read()[-500:]
check("bytes=-500 -> 206 最后 500 字节", s == 206 and len(b) == 500, f"{s} len={len(b)}")
check("后缀区间 Content-Range 正确", h.get("content-range") == f"bytes {VSIZE-500}-{VSIZE-1}/{VSIZE}",
      h.get("content-range", ""))
check("后缀区间字节与磁盘尾部一致", b == tail, "")

# 8. 结束越界 -> 夹到文件末尾
s, h, b = req("GET", raw, {"Range": f"bytes=0-{VSIZE+999}"})
check("bytes=0-(超界) -> 206 夹到末尾", s == 206 and int(h.get("content-length", -1)) == VSIZE,
      f"{s} cl={h.get('content-length')}")

# 9. 起点越界 -> 416
s, h, b = req("GET", raw, {"Range": f"bytes={VSIZE}-"})
check("起点>=size -> 416", s == 416, f"status={s}")
check("416 带 Content-Range: bytes */size", h.get("content-range") == f"bytes */{VSIZE}", h.get("content-range", ""))
check("416 Content-Length=0 且无 body", h.get("content-length") == "0" and len(b) == 0,
      f"cl={h.get('content-length')} body={len(b)}")

# 10. 无法解析 -> 忽略 Range 回 200
for rng, nm in [("bytes=abc", "非数字"), ("bytes=0-10,20-30", "多段"), ("items=0-10", "非 bytes 单位")]:
    s, h, b = req("GET", raw, {"Range": rng})
    check(f"Range 无法解析({nm}) -> 200 整文件", s == 200 and len(b) == VSIZE,
          f"{rng} -> {s} len={len(b)}")

# 11. 结尾 < 起点 -> 416
s, h, b = req("GET", raw, {"Range": "bytes=5-3"})
check("bytes=5-3 -> 416", s == 416, f"status={s}")

# 12. If-None-Match 无 Range -> 304
s, h, b = req("GET", raw, {"If-None-Match": etag})
check("If-None-Match 命中 -> 304 且无 body", s == 304 and len(b) == 0,
      f"status={s} body={len(b)} cl={h.get('content-length')}")
check("304 回 ETag/Last-Modified", h.get("etag") == etag and h.get("last-modified") == lastmod,
      f"{h.get('etag')} {h.get('last-modified')}")

# 13. 带 Range + If-None-Match 绝不 304
s, h, b = req("GET", raw, {"Range": "bytes=0-99", "If-None-Match": etag})
check("Range + If-None-Match -> 206（绝不 304）", s == 206 and len(b) == 100,
      f"status={s} len={len(b)}")

# 14. If-Modified-Since
s, h, b = req("GET", raw, {"If-Modified-Since": lastmod})
check("If-Modified-Since 未变化 -> 304", s == 304, f"status={s}")

# 15. If-Range
s, h, b = req("GET", raw, {"Range": "bytes=0-99", "If-Range": etag})
check("If-Range 匹配 -> 206", s == 206 and len(b) == 100, f"status={s}")
s, h, b = req("GET", raw, {"Range": "bytes=0-99", "If-Range": '"stale-etag"'})
check("If-Range 不匹配 -> 200 整文件", s == 200 and len(b) == VSIZE,
      f"status={s} len={len(b)}")

# 16. HEAD + Range
s, h, b = req("HEAD", raw, {"Range": "bytes=0-99"})
check("HEAD + Range -> 206 头 + 无 body", s == 206 and len(b) == 0 and h.get("content-length") == "100",
      f"status={s} cl={h.get('content-length')} body={len(b)}")

# 17. 404 / 路径穿越 / 其他方法
s, h, b = req("GET", "/no-such-file.mp4")
check("不存在文件 -> 404", s == 404, f"status={s}")
for p in ["/../secret_outside.txt", "/..%2fsecret_outside.txt", "/%2e%2e/%2e%2e/etc/passwd",
          "/" + urllib.parse.quote("子目录 测试") + "/../../secret_outside.txt", "/link_outside.txt"]:
    s, h, b = req("GET", p)
    check(f"路径穿越被拒 {p}", s in (404, 400), f"status={s}")
s, h, b = req("POST", "/")
check("POST -> 501", s == 501, f"status={s}")

# 18. 中文文件名（编码 + 空格 + # & ）
cn = "/" + urllib.parse.quote("中文 文件名 #1 & 特殊.mp4")
s, h, b = req("GET", cn)
check("中文/特殊字符文件名 -> 播放器页", s == 200 and h.get("content-type", "").startswith("text/html"),
      f"status={s} ct={h.get('content-type')}")
s, h, b = req("GET", cn + "?raw=1")
check("中文文件名 raw=1 -> 200 原始字节", s == 200 and int(h.get("content-length", -1)) == VSIZE,
      f"status={s} len={len(b)}")

# 19. 目录无斜杠 -> 301
s, h, b = req("GET", "/" + urllib.parse.quote("子目录 测试"))
check("目录无尾斜杠 -> 301 + Location", s == 301 and h.get("location", "").endswith("/"),
      f"status={s} location={h.get('location')}")

# 20. 子目录列表 + 上一级
s, h, b = req("GET", "/" + urllib.parse.quote("子目录 测试") + "/")
check("子目录列表 200 且含上一层链接", s == 200 and "上一级" in b.decode("utf-8"),
      f"status={s}")

# 21. 列表页参数
s, h, b = req("GET", "/?s=" + urllib.parse.quote("嵌套") + "&o=size&d=asc")
body = b.decode("utf-8")
check("?s= 递归搜索命中子目录视频", s == 200 and "嵌套视频" in body and "test.mp4" not in body,
      "应命中子目录视频且排除未匹配项")
check("?s= 保留排序参数（hidden o/d）", 'name="o" value="size"' in body and 'name="d" value="asc"' in body, "")
s, h, b = req("GET", "/?s=" + urllib.parse.quote("绝对不存在的关键字"))
check("?s= 空结果提示", "没有匹配" in b.decode("utf-8"), "")
s, h, b = req("GET", "/?s=" + urllib.parse.quote("嵌套视频"))
body = b.decode("utf-8")
nested_href = urllib.parse.quote("子目录 测试/嵌套视频.mkv")
check("搜索结果显示相对路径", "子目录 测试/嵌套视频.mkv" in body, body[:300])
check("搜索链接按段编码", nested_href in body, "")
s2, h2, b2 = req("GET", "/" + nested_href + "?raw=1")
check("搜索结果路径可访问", s2 == 200, f"status={s2}")
s, h, b = req("GET", "/?o=size&d=desc")
check("?o=size&d=desc 排序链接高亮", 'class="on"' in b.decode("utf-8"), "")
root_body = req("GET", "/")[2].decode("utf-8")
check("隐藏文件不列出", ".hidden" not in root_body, "")
check("默认不显示非视频文件", "readme.txt" not in root_body, "")
check("默认仍显示视频文件", "test.mp4" in root_body, "")
check("默认仍显示子目录", "子目录 测试/" in root_body, "")

# 21b. 搜索：多关键词与跳字匹配
s, h, b = req("GET", "/?s=" + urllib.parse.quote("中文 特殊"))
body = b.decode("utf-8")
check("?s= 多关键词（空格分隔）命中", s == 200 and "中文 文件名" in body, body[:200])
s, h, b = req("GET", "/?s=" + urllib.parse.quote("中文特殊"))
body = b.decode("utf-8")
check("?s= 单关键词跳字匹配命中", s == 200 and "中文 文件名" in body, body[:200])
s, h, b = req("GET", "/?s=" + urllib.parse.quote("中文 不存在"))
check("?s= 多关键词须全部命中", "中文 文件名" not in b.decode("utf-8"), "")

# 22. index.html 优先
s, h, b = req("GET", "/indexdir/")
check("目录含 index.html 时直接返回该文件", s == 200 and b == b"<html>index</html>",
      f"status={s} body={b[:40]!r}")

# 23. keep-alive：同一连接连发两个请求
conn = http.client.HTTPConnection(HOST, PORT, timeout=15)
conn.request("GET", raw)
r1 = conn.getresponse()
r1.read()
conn.request("GET", raw)
r2 = conn.getresponse()
r2.read()
check("同一连接连续两次请求（keep-alive）", r1.status == 200 and r2.status == 200,
      f"{r1.status}/{r2.status} connection={r1.getheader('connection') or 'keep-alive(默认)'}")
conn.close()

bad = [r for r in results if not r[1]]
print("\n%d checks, %d failed" % (len(results), len(bad)))
sys.exit(1 if bad else 0)
