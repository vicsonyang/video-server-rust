#!/usr/bin/env python3
"""新旧两版实测对比：首字节延迟、吞吐、并发、RSS、CPU。所有数字均为本机实测。

用法: python tests/bench.py <rust_port> <rust_pid> <python_port> <python_pid> <fixtures_dir> <big_mkv_path>
"""
import ctypes
import ctypes.wintypes as wt
import http.client
import os
import statistics
import sys
import threading
import time
import urllib.parse

RP, RPID, PP, PPID = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
FIX, BIG = sys.argv[5], sys.argv[6]
HOST = "127.0.0.1"

psapi = ctypes.WinDLL("psapi")
k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class PMC(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


class Proc:
    def __init__(self, pid):
        self.pid = pid
        self.h = k32.OpenProcess(0x0400 | 0x0010, False, pid)
        assert self.h, f"OpenProcess failed for {pid}"

    def rss(self):
        c = PMC()
        c.cb = ctypes.sizeof(PMC)
        psapi.GetProcessMemoryInfo(self.h, ctypes.byref(c), c.cb)
        return c.WorkingSetSize

    def cpu(self):
        k, u, c, e = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
        k32.GetProcessTimes(self.h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u))
        def q(ft):
            return (ft.dwHighDateTime << 32) | ft.dwLowDateTime
        return (q(k) + q(u)) / 1e7  # seconds


def url_path(name, raw=True):
    p = "/" + urllib.parse.quote(name)
    return p + "?raw=1" if raw else p


def fetch(port, path, rng=None, read_all=True, count_bytes=False):
    c = http.client.HTTPConnection(HOST, port, timeout=60)
    hdrs = {"Range": rng} if rng else {}
    t0 = time.perf_counter()
    c.request("GET", path, headers=hdrs)
    r = c.getresponse()
    ttfb = time.perf_counter() - t0
    n = 0
    while True:
        chunk = r.read(256 * 1024)
        if not chunk:
            break
        n += len(chunk)
        if not read_all:
            break
    total = time.perf_counter() - t0
    c.close()
    return r.status, n, ttfb, total


class Sampler(threading.Thread):
    def __init__(self, proc):
        super().__init__(daemon=True)
        self.proc = proc
        self.stop_ev = threading.Event()
        self.peak = proc.rss()

    def run(self):
        while not self.stop_ev.is_set():
            self.peak = max(self.peak, self.proc.rss())
            time.sleep(0.05)

    def stop(self):
        self.stop_ev.set()
        self.join()


def measure(port, pid, label):
    proc = Proc(pid)
    out = {"label": label}
    out["rss_idle_mb"] = proc.rss() / 1e6

    # 首字节延迟：20 次 bytes=0-1023
    tt = []
    for _ in range(20):
        st, n, ttfb, total = fetch(port, url_path("long-720p.mp4"), "bytes=0-1023")
        assert st == 206, st
        tt.append((ttfb, total))
    out["ttfb_ms_median"] = statistics.median(x[0] for x in tt) * 1000
    out["ttfb_ms_min"] = min(x[0] for x in tt) * 1000
    out["range_total_ms_median"] = statistics.median(x[1] for x in tt) * 1000

    # 全量 200 请求的首字节延迟（浏览器打开播放器后第一个媒体请求）
    t = []
    for _ in range(5):
        st, n, ttfb, total = fetch(port, url_path("long-720p.mp4"), None, read_all=False)
        t.append(ttfb)
    out["full_ttfb_ms_median"] = statistics.median(t) * 1000

    # 吞吐：64MB 区间
    s = Sampler(proc)
    cpu0 = proc.cpu()
    s.start()
    st, n, ttfb, total = fetch(port, url_path("long-720p.mp4"), "bytes=0-67108863")
    s.stop()
    cpu1 = proc.cpu()
    out["xfer64mb_s"] = total
    out["xfer64mb_mbps"] = (n / 1e6) / total
    out["cpu_during_64mb"] = cpu1 - cpu0
    out["rss_peak_64mb_mb"] = s.peak / 1e6

    # 并发：8 线程各取 16MB
    errs = []
    def worker(i):
        try:
            st, n, ttfb, total = fetch(port, url_path("long-720p.mp4"), "bytes=0-16777215")
            if st != 206:
                errs.append(f"status={st}")
        except Exception as e:
            errs.append(repr(e))

    s2 = Sampler(proc)
    s2.start()
    t0 = time.perf_counter()
    ths = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    [th.start() for th in ths]
    [th.join() for th in ths]
    conc_wall = time.perf_counter() - t0
    s2.stop()
    out["concurrent8_wall_s"] = conc_wall
    out["concurrent8_errors"] = len(errs)
    out["rss_peak_concurrent_mb"] = s2.peak / 1e6

    return out



def show(rows):
    keys = [k for k in rows[0] if k != "label"]
    w = max(len(k) for k in keys) + 2
    print("metric".ljust(w) + "".join(r["label"].rjust(22) for r in rows))
    for k in keys:
        vals = []
        for r in rows:
            v = r.get(k)
            vals.append(("%.2f" % v).rjust(22) if isinstance(v, float) else str(v).rjust(22))
        print(k.ljust(w) + "".join(vals))


def big_measure(port, pid, label):
    """真实 10.8GB 文件：只取 200MB 区间 + 中途断开，验证内存不随文件大小增长。"""
    proc = Proc(pid)
    out = {"label": label}
    name = os.path.basename(BIG)
    out["file_gb"] = os.path.getsize(BIG) / 1e9
    out["rss_idle_mb"] = proc.rss() / 1e6
    s = Sampler(proc)
    cpu0 = proc.cpu()
    s.start()
    st, n, ttfb, total = fetch(port, url_path(name), "bytes=0-209715199")
    s.stop()
    out["status"] = st
    out["took_s"] = total
    out["mbps"] = (n / 1e6) / total
    out["ttfb_ms"] = ttfb * 1000
    out["cpu_s"] = proc.cpu() - cpu0
    out["rss_peak_mb"] = s.peak / 1e6
    out["rss_delta_mb"] = s.peak / 1e6 - out["rss_idle_mb"]

    # 客户端中途断开：读 4MB 就关连接，服务端不能崩
    c = http.client.HTTPConnection(HOST, port, timeout=30)
    c.request("GET", url_path(name), headers={"Range": "bytes=0-209715199"})
    r = c.getresponse()
    got = r.read(4 * 1024 * 1024)
    c.sock.close()
    c.close()
    out["abort_read_mb"] = len(got) / 1e6
    alive = req_status(port, "/")
    out["alive_after_abort"] = alive
    return out


def req_status(port, path):
    c = http.client.HTTPConnection(HOST, port, timeout=10)
    c.request("GET", path)
    r = c.getresponse()
    r.read()
    st = r.status
    c.close()
    return st


rust = measure(RP, RPID, "rust")
py = measure(PP, PPID, "python")
show([py, rust])

if len(sys.argv) >= 11:
    brp, brpid, bpp, bppid = int(sys.argv[7]), int(sys.argv[8]), int(sys.argv[9]), int(sys.argv[10])
    print("\n[10.8GB 真实文件]")
    show([big_measure(bpp, bppid, "python_big"), big_measure(brp, brpid, "rust_big")])
