#!/usr/bin/env python3
"""优雅关闭验证：启动服务（独立进程组），发 CTRL_BREAK，检查进程正常退出并打印停止信息。

用法: python tests/graceful_shutdown.py <exe> <dir> <port> <stdout_log>
说明: 由调用方用独立的隐藏控制台启动本脚本，避免影响交互式 shell。
"""
import ctypes
import subprocess
import sys
import time

EXE, DIR, PORT, LOG = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
CREATE_NEW_PROCESS_GROUP = 0x00000200
CTRL_BREAK_EVENT = 1

logf = open(LOG, "w", encoding="utf-8")
proc = subprocess.Popen([EXE, DIR, PORT], stdout=logf, stderr=subprocess.STDOUT,
                        creationflags=CREATE_NEW_PROCESS_GROUP)
time.sleep(2.5)
if proc.poll() is not None:
    print(f"FAIL 服务提前退出 code={proc.returncode}")
    sys.exit(1)

k32.SetConsoleCtrlHandler(None, True)  # 本脚本忽略控制台事件
sent = k32.GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, proc.pid)
print(f"CTRL_BREAK sent={bool(sent)} pid={proc.pid}")

try:
    code = proc.wait(timeout=8)
    ok_exit = True
except subprocess.TimeoutExpired:
    code = None
    ok_exit = False
    proc.kill()
logf.close()
time.sleep(0.3)
text = open(LOG, "r", encoding="utf-8", errors="ignore").read()

print("exit_code=", code)
print("--- stdout tail ---")
print("\n".join(text.strip().splitlines()[-4:]))
failed = 0
def check(name, cond, detail=""):
    global failed
    print(("PASS  " if cond else "FAIL  ") + name + ("   | " + detail if detail else ""))
    if not cond:
        failed += 1

check("收到控制台关闭信号后 8 秒内退出", ok_exit, f"exit_code={code}")
check("退出码为 0（正常关闭而非崩溃）", code == 0, f"exit_code={code}")
check("输出了「已停止服务」", "已停止服务" in text, "")
sys.exit(1 if failed else 0)
