#!/usr/bin/env python3
"""新旧两版逐请求对比：同一组请求分别打到 Python 版和 Rust 版，比较状态码 / 关键响应头 / body 哈希。

用法: python tests/diff_python_rust.py http://127.0.0.1:8031 http://127.0.0.1:8030 fixtures
差异项会打印 "DIFF"；只允许 Server/Date/Connection 这类无关头不同。
"""
import hashlib
import http.client
import os
import sys
import urllib.parse

PY, RS, FIX = sys.argv[1], sys.argv[2], sys.argv[3]
COMPARE_HEADERS = ["content-type", "content-length", "content-range", "accept-ranges",
                   "etag", "last-modified", "cache-control", "location"]


def call(base, method, path, headers=None):
    u = urllib.parse.urlsplit(base)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=20)
    conn.request(method, path, headers=headers or {})
    r = conn.getresponse()
    body = r.read()
    h = {k.lower(): v for k, v in r.getheaders()}
    conn.close()
    return r.status, h, body


cases = [
    ("GET", "/", {}),
    ("HEAD", "/", {}),
    ("GET", "/?o=size&d=desc", {}),
    ("GET", "/?s=" + urllib.parse.quote("嵌套") + "&o=time&d=asc", {}),
    ("GET", "/?s=zzzz", {}),
    ("GET", "/" + urllib.parse.quote("test.mp4"), {}),
    ("GET", "/" + urllib.parse.quote("test.mp4") + "?raw=1", {}),
    ("HEAD", "/" + urllib.parse.quote("test.mp4") + "?raw=1", {}),
    ("GET", "/test.mp4?raw=1", {"Range": "bytes=0-1023"}),
    ("GET", "/test.mp4?raw=1", {"Range": "bytes=500000-"}),
    ("GET", "/test.mp4?raw=1", {"Range": "bytes=-777"}),
    ("GET", "/test.mp4?raw=1", {"Range": "bytes=999999999-"}),
    ("GET", "/test.mp4?raw=1", {"Range": "bytes=0-10,20-30"}),
    ("GET", "/test.mp4?raw=1", {"Range": "bytes=abc"}),
    ("GET", "/test.mp4?raw=1", {"Range": "bytes=9-2"}),
    ("GET", "/test.mp4?raw=1", {"If-None-Match": '"x"'}),
    ("GET", "/test.mp4?raw=1", {"If-None-Match": '"x"', "Range": "bytes=0-99"}),
    ("GET", "/test.mp4?raw=1", {"If-Modified-Since": "Wed, 21 Oct 2015 07:28:00 GMT"}),
    ("GET", "/test.mp4?raw=1", {"If-Range": '"stale"', "Range": "bytes=0-99"}),
    ("GET", "/" + urllib.parse.quote("中文 文件名 #1 & 特殊.mp4"), {}),
    ("GET", "/" + urllib.parse.quote("中文 文件名 #1 & 特殊.mp4") + "?raw=1", {"Range": "bytes=-1000"}),
    ("GET", "/" + urllib.parse.quote("子目录 测试"), {}),
    ("GET", "/" + urllib.parse.quote("子目录 测试") + "/", {}),
    ("GET", "/readme.txt", {}),
    ("GET", "/indexdir/", {}),
    ("GET", "/nope", {}),
    ("POST", "/", {}),
]

fails = 0
for method, path, hdrs in cases:
    try:
        a = call(PY, method, path, hdrs)
        b = call(RS, method, path, hdrs)
    except Exception as e:
        print(f"ERROR {method} {path}: {e}")
        fails += 1
        continue

    diffs = []
    if a[0] != b[0]:
        diffs.append(f"status {a[0]} vs {b[0]}")
    for name in COMPARE_HEADERS:
        va, vb = a[1].get(name), b[1].get(name)
        if va != vb:
            # ETag 允许不同（内容不同源时本就该不同），但这里两者指向同一文件
            diffs.append(f"{name}: py={va!r} rs={vb!r}")
    ha = hashlib.sha256(a[2]).hexdigest()
    hb = hashlib.sha256(b[2]).hexdigest()
    if ha != hb:
        diffs.append(f"body sha256 {ha[:12]}({len(a[2])}B) vs {hb[:12]}({len(b[2])}B)")

    label = f"{method} {path} {hdrs or ''}"
    if diffs:
        fails += 1
        print("DIFF  " + label)
        for d in diffs:
            print("        - " + d)
    else:
        print(f"SAME  {label}  [{a[0]}, {len(a[2])} bytes]")

print(f"\n{len(cases)} cases, {fails} differing")
sys.exit(1 if fails else 0)
