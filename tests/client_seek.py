#!/usr/bin/env python3
"""用 ffmpeg（真实播放器栈）验证服务端 Range 续传：从视频 60% 位置开始取 2 秒。

用法: python tests/client_seek.py <raw_url> <server_stderr_log> <expected_file_size>
断言: seek 请求带 Range 且起始偏移 > 30% 文件大小、返回 206、耗时记录。
"""
import os
import re as _re
import re
import subprocess
import sys
import time

URL, LOG, SIZE = sys.argv[1], sys.argv[2], int(sys.argv[3])
failures = []


def check(name, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + name + ("   | " + detail if detail else ""))
    if not cond:
        failures.append(name)


off = os.path.getsize(LOG) if os.path.exists(LOG) else 0
t0 = time.perf_counter()
# -ss 放在 -i 前：让 ffmpeg 通过 HTTP Range 直接从目标时间点开始读
p = subprocess.run(
    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", "54", "-i", URL, "-t", "2",
     "-c", "copy", "-f", "null", "NUL"],
    capture_output=True, text=True, timeout=120,
)
elapsed_ms = (time.perf_counter() - t0) * 1000
with open(LOG, "r", encoding="utf-8", errors="ignore") as f:
    f.seek(off)
    raw_text = f.read()

ANSI = re.compile("\x1b" + r"\[[0-9;]*m")
lines = [ANSI.sub("", l) for l in raw_text.splitlines()]
ranges = []
for line in lines:
    m = re.search(r"range=bytes=(\d+)-", line)
    if m:
        ranges.append(int(m.group(1)))

print(f"ffmpeg exit={p.returncode} elapsed={elapsed_ms:.0f}ms")
for line in lines:
    print("  log: " + line)
check("ffmpeg 无错误退出", p.returncode == 0, p.stderr.strip()[:200])
check("seek 请求携带 Range 且偏移 > 30% 文件大小",
      any(r > SIZE * 0.3 for r in ranges), f"range starts={ranges} size={SIZE}")
check("seek 请求返回 206", any("status=206" in l for l in lines),
      f"206 lines={sum('status=206' in l for l in lines)}")
print(f"\n{len(failures)} failed")
sys.exit(1 if failures else 0)
