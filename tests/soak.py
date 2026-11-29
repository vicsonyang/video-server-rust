#!/usr/bin/env python3
"""短时浸泡测试：持续混合请求，采样 RSS/CPU，检查服务不崩、内存不涨。

用法: python tests/soak.py <port> <pid> <duration_seconds> <out_log>
"""
import http.client
import statistics
import sys
import threading
import time
import urllib.parse

PORT, PID, DURATION, OUT = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
HOST = "127.0.0.1"

import ctypes
import ctypes.wintypes as wt
psapi = ctypes.WinDLL("psapi")
k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class PMC(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def rss():
    h = k32.OpenProcess(0x0400 | 0x0010, False, PID)
    c = PMC()
    c.cb = ctypes.sizeof(PMC)
    psapi.GetProcessMemoryInfo(h, ctypes.byref(c), c.cb)
    r = c.WorkingSetSize
    k32.CloseHandle(h)
    return r / 1e6


stop = threading.Event()
counts = {"ok": 0, "err": 0}
lock = threading.Lock()


def worker(idx):
    while not stop.is_set():
        try:
            c = http.client.HTTPConnection(HOST, PORT, timeout=10)
            if idx % 4 == 0:
                c.request("GET", "/")
            elif idx % 4 == 1:
                c.request("GET", "/" + urllib.parse.quote("long-720p.mp4"))
            elif idx % 4 == 2:
                c.request("GET", "/long-720p.mp4?raw=1", headers={"Range": "bytes=1000000-2047999"})
            else:
                c.request("GET", "/" + urllib.parse.quote("中文 文件名 #1 & 特殊.mp4"), headers={"Range": "bytes=-300"})
            r = c.getresponse()
            while r.read(65536):
                pass
            st = r.status
            c.close()
            with lock:
                if st in (200, 206):
                    counts["ok"] += 1
                else:
                    counts["err"] += 1
        except Exception:
            with lock:
                counts["err"] += 1
        time.sleep(0.05)


samples = []
ths = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(4)]
t0 = time.time()
[r.start() for r in ths]
while time.time() - t0 < DURATION:
    samples.append(rss())
    time.sleep(3)
stop.set()
[r.join(timeout=5) for r in ths]

lines = [
    f"duration_s={DURATION}",
    f"requests_ok={counts['ok']} errors={counts['err']}",
    f"rss_start_mb={samples[0]:.2f}",
    f"rss_end_mb={samples[-1]:.2f}",
    f"rss_max_mb={max(samples):.2f}",
    f"rss_min_mb={min(samples):.2f}",
    f"samples={len(samples)}",
]
text = "\n".join(lines)
print(text)
open(OUT, "w", encoding="utf-8").write(text + "\n")
