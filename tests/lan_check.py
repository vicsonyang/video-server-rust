#!/usr/bin/env python3
"""手机访问复测前的服务端自检（只读，不改任何状态）。

用法: python tests\\lan_check.py [端口，默认 8000] [防火墙规则名，默认 video-server-<端口>]

打印三件事:
  1) 端口上是否有进程在监听（以及是哪个进程）
  2) 该端口对应的 Windows 防火墙入站规则是否启用/放行/配置文件覆盖
  3) 绕过本机代理直连 http://<LAN IP>:<端口>/ 的真实 HTTP 状态码
最后给 PASS/FAIL 小结；有 FAIL 时退出码 1。

说明: 只用标准库。第 3 步用空 ProxyHandler，等价于 curl --noproxy '*'，
     避免被本机代理接走造成“假绿”。
"""

import json
import socket
import subprocess
import sys
import urllib.error
import urllib.request

PORT = sys.argv[1] if len(sys.argv) > 1 else "8000"
RULE = sys.argv[2] if len(sys.argv) > 2 else f"video-server-{PORT}"
results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("   | " + detail if detail else ""))


def ps(script):
    """在 Windows PowerShell 里跑一段只读命令，返回 stdout 文本。"""
    p = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=60,
    )
    return (p.stdout or "").strip(), (p.stderr or "").strip()


print("=" * 60)
print(f"服务端自检  端口={PORT}  规则={RULE}")
print("=" * 60)

# ---- 1. 监听进程 ----
print("\n[1] 端口监听")
out, err = ps(
    "$c = Get-NetTCPConnection -State Listen -LocalPort %s -ErrorAction SilentlyContinue; "
    "if ($c) { foreach ($x in $c) { $p = Get-Process -Id $x.OwningProcess -ErrorAction SilentlyContinue; "
    "\"{0}|{1}|{2}|{3}\" -f $x.LocalAddress, $x.OwningProcess, $p.ProcessName, $p.StartTime } } else { 'NONE' }" % PORT
)
if out and out != "NONE":
    for line in out.splitlines():
        parts = line.split("|")
        addr, pid = (parts + ["", ""])[0], (parts + ["", ""])[1]
        name = parts[2] if len(parts) > 2 else "?"
        started = parts[3] if len(parts) > 3 else "?"
        print(f"  监听地址={addr}  PID={pid}  进程={name}  启动时间={started}")
    check(f"{PORT} 端口有进程在监听", True, f"{len(out.splitlines())} 个监听项")
    if "0.0.0.0" not in out and "::" not in out:
        print("  注意: 只绑了 127.0.0.1 之类，局域网到不了；应为 0.0.0.0")
else:
    print("  没有进程在监听这个端口")
    check(f"{PORT} 端口有进程在监听", False, "服务没开，手机必然连不上；先启动 video-server.exe")

# ---- 2. 防火墙规则 ----
print("\n[2] 防火墙规则")
out, err = ps(
    "$r = Get-NetFirewallRule -DisplayName '%s' -ErrorAction SilentlyContinue; "
    "if (-not $r) { 'NORULE'; exit } "
    "$pf = $r | Get-NetFirewallPortFilter; "
    "\"Enabled=$($r.Enabled)\"; \"Direction=$($r.Direction)\"; \"Action=$($r.Action)\"; "
    "\"Profile=$($r.Profile)\"; \"Protocol=$($pf.Protocol)\"; \"LocalPort=$($pf.LocalPort)\"" % RULE
)
if out and out != "NORULE":
    kv = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    for k, v in kv.items():
        print(f"  {k}={v}")
    ok_enabled = str(kv.get("Enabled", "")).lower() == "true"
    ok_dir = str(kv.get("Direction", "")).lower() == "inbound"
    ok_action = str(kv.get("Action", "")).lower() == "allow"
    profile = str(kv.get("Profile", ""))
    ok_profile = all(p in profile for p in ("Domain", "Private", "Public")) or "Any" in profile
    ok_port = PORT in str(kv.get("LocalPort", "")) or str(kv.get("LocalPort", "")) == "Any"
    check(f"规则 {RULE} 存在且启用/入站/放行", ok_enabled and ok_dir and ok_action,
          f"Enabled={kv.get('Enabled')} Direction={kv.get('Direction')} Action={kv.get('Action')}")
    check(f"规则覆盖 域/专用/公用（当前网络是 Public）", ok_profile, f"Profile={profile}")
    check(f"规则端口包含 {PORT}", ok_port, f"LocalPort={kv.get('LocalPort')}")
else:
    print("  没找到这条规则")
    check(f"规则 {RULE} 存在", False, "需要放行该端口（本项目不自动改防火墙）")

# ---- 3. 绕过代理直连 LAN IP ----
print("\n[3] 绕过代理直连局域网地址")
out, err = ps(
    "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
    "Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | "
    "ForEach-Object { \"{0}|{1}\" -f $_.IPAddress, $_.InterfaceAlias }"
)
lan_ips = []
for line in (out or "").splitlines():
    if "|" in line:
        ip, alias = line.split("|", 1)
        lan_ips.append((ip.strip(), alias.strip()))
for ip, alias in lan_ips:
    print(f"  本机地址: {ip}  ({alias})")

target = None
for ip, alias in lan_ips:
    if alias and ("WLAN" in alias or "Wi-Fi" in alias or "WiFi" in alias):
        target = ip
        break
if target is None and lan_ips:
    target = lan_ips[0][0]

if not target:
    check("找到本机局域网 IP", False, "没探测到非回环 IPv4 地址")
else:
    url = f"http://{target}:{PORT}/"
    print(f"  目标: {url}  （空 ProxyHandler，等价 --noproxy '*'）")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        resp = opener.open(urllib.request.Request(url, method="GET"), timeout=8)
        body = resp.read(4096)
        hdrs = dict(resp.headers)
        status = resp.status
        print(f"  HTTP {status}  首包字节={len(body)}  Content-Type={resp.headers.get('Content-Type')}")
        if any(k.lower() == "proxy-connection" for k in hdrs):
            print("  警告: 响应里出现 Proxy-Connection，说明仍被代理接走，这个结果不算数")
            check("直连拿到 200（未经代理）", False, "被代理介入")
        else:
            check("直连 LAN IP 拿到 200", status == 200, f"HTTP {status}")
        check("返回的是目录页或播放器页（HTML）",
              "text/html" in (resp.headers.get("Content-Type") or ""),
              resp.headers.get("Content-Type") or "")
    except urllib.error.HTTPError as e:
        print(f"  HTTP {e.code}")
        check("直连 LAN IP 拿到 200", False, f"HTTP {e.code}")
    except Exception as e:
        print(f"  请求失败: {type(e).__name__}: {e}")
        check("直连 LAN IP 拿到 200", False, type(e).__name__)

# ---- 小结 ----
failed = [n for n, ok in results if not ok]
print("\n" + "=" * 60)
if failed:
    print(f"结论: 服务端有 {len(failed)} 项不满足 -> 手机连不上是电脑侧问题，先修上面 FAIL 的项")
    for n in failed:
        print(f"  - {n}")
else:
    print("结论: 服务端三项全部就绪（端口在听、规则放行、直连 200）。")
    print("      若手机仍打不开，问题在手机/路由器侧：同一 WiFi、关代理/VPN、用对网址。")
print("=" * 60)
sys.exit(1 if failed else 0)
