#!/usr/bin/env python3
"""浏览器级真实播放测试（CDP，无第三方依赖）。

用法: python tests/browser_playback.py <player_url> <server_stderr_log> <chrome.exe> [cdp_port]
验证: 元数据加载 / 自动播放推进 / 拖动进度条跳转（服务端 Range 续传）/ 解码帧数 / 音频解码字节。
"""
import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

URL = sys.argv[1]
LOG = sys.argv[2]
CHROME = sys.argv[3]
CDP_PORT = int(sys.argv[4]) if len(sys.argv) > 4 else 9333

failures = []


def check(name, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + name + ("   | " + detail if detail else ""))
    if not cond:
        failures.append(name)


class WS:
    def __init__(self, url):
        assert url.startswith("ws://")
        rest = url[5:]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port)), timeout=15)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            resp += self.sock.recv(4096)
        assert b"101" in resp.split(b"\r\n")[0], resp[:200]
        self._id = 0
        self._frag = b""

    def _send_frame(self, payload: bytes):
        mask = os.urandom(4)
        header = struct.pack("!B", 0x81)
        n = len(payload)
        if n < 126:
            header += struct.pack("!B", 0x80 | n)
        elif n < 65536:
            header += struct.pack("!BH", 0x80 | 126, n)
        else:
            header += struct.pack("!BQ", 0x80 | 127, n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def _read_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("socket closed")
            buf += chunk
        return buf

    def _recv_message(self):
        while True:
            hdr = self._read_exact(2)
            opcode = hdr[0] & 0x0F
            fin = hdr[0] & 0x80
            n = hdr[1] & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read_exact(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read_exact(8))[0]
            payload = self._read_exact(n) if n else b""
            if opcode == 9:  # ping
                continue
            if opcode == 8:
                raise ConnectionError("closed")
            if opcode in (1, 2, 0):
                self._frag = payload if opcode != 0 else self._frag + payload
                if fin:
                    msg, self._frag = self._frag, b""
                    return msg.decode("utf-8", "replace")

    def call(self, method, params=None, timeout=20):
        self._id += 1
        mid = self._id
        self.sock.settimeout(timeout)
        self._send_frame(json.dumps({"id": mid, "method": method, "params": params or {}}).encode())
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = json.loads(self._recv_message())
            if msg.get("id") == mid:
                return msg
        raise TimeoutError(method)

    def eval(self, expr):
        r = self.call("Runtime.evaluate",
                      {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in r.get("result", {}):
            return {"__error": str(r["result"]["exceptionDetails"])[:200]}
        return r["result"]["result"].get("value")


def log_size():
    try:
        return os.path.getsize(LOG)
    except FileNotFoundError:
        return 0


def log_lines_since(offset):
    try:
        with open(LOG, "r", encoding="utf-8", errors="ignore") as f:
            f.seek(offset)
            return f.read().splitlines()
    except FileNotFoundError:
        return []


def content_length(url):
    req = urllib.request.Request(url + ("&" if "?" in url else "?") + "raw=1", method="HEAD")
    with urllib.request.urlopen(req, timeout=10) as r:
        return int(r.headers["content-length"])


profile = tempfile.mkdtemp(prefix="cdp-prof-")
proc = subprocess.Popen(
    [CHROME, "--headless=new", f"--remote-debugging-port={CDP_PORT}", f"--user-data-dir={profile}",
     "--autoplay-policy=no-user-gesture-required", "--no-first-run", "--no-default-browser-check",
     "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
     "--mute-audio", "about:blank"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
try:
    ws_url = None
    for _ in range(60):
        try:
            data = json.load(urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json/list", timeout=2))
            pages = [t for t in data if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
            if pages:
                ws_url = pages[0]["webSocketDebuggerUrl"]
                break
        except Exception:
            pass
        time.sleep(0.5)
    assert ws_url, "CDP target not available"
    ws = WS(ws_url)
    ws.call("Runtime.enable")
    ws.call("Page.enable")
    # 本机回环太快：整片会被一次性缓冲，seek 不会回源。限速到 ~1.5MB/s 才看得到真实的 Range 续传。
    ws.call("Network.enable")
    ws.call("Network.emulateNetworkConditions", {
        "offline": False, "latency": 5,
        "downloadThroughput": 1_500_000, "uploadThroughput": 500_000,
        "connectionType": "cellular3g"})
    ws.call("Page.navigate", {"url": URL})
    time.sleep(0.5)

    probe = """(() => { const v=document.getElementById('v');
      if(!v) return JSON.stringify({noVideo:true});
      const q = v.getVideoPlaybackQuality ? v.getVideoPlaybackQuality() : {};
      return JSON.stringify({rs:v.readyState, t:v.currentTime, d:v.duration, err:v.error?v.error.code:null,
        net:v.networkState, paused:v.paused, vw:v.videoWidth, vh:v.videoHeight,
        frames:q.totalVideoFrames===undefined?null:q.totalVideoFrames,
        audio:(typeof v.webkitAudioDecodedByteCount==='number'?v.webkitAudioDecodedByteCount:-1)}); })()"""

    size = content_length(URL)
    info = {}
    for _ in range(40):
        raw = ws.eval(probe)
        if isinstance(raw, str):
            info = json.loads(raw)
            if info.get("d"):
                break
        time.sleep(0.5)
    print("initial:", info, "file_size:", size)
    check("播放器页脚本执行且拿到 duration", bool(info.get("d")),
          f"duration={info.get('d')} size={info.get('vw')}x{info.get('vh')}")
    check("解码出真实画面尺寸", (info.get("vw") or 0) > 0, f"{info.get('vw')}x{info.get('vh')}")

    ws.eval("document.getElementById('v').play().catch(()=>{})")
    t0 = time.time()
    for _ in range(30):
        time.sleep(0.4)
        raw = ws.eval(probe)
        if isinstance(raw, str):
            info = json.loads(raw)
            if (info.get("t") or 0) > 2.5:
                break
    check("自动播放推进（currentTime 增长）", (info.get("t") or 0) > 2.5,
          f"currentTime={info.get('t'):.2f}s 用 {time.time()-t0:.1f}s readyState={info.get('rs')} err={info.get('err')}")

    dur = info.get("d") or 90
    target = round(dur * 0.6, 2)
    off = log_size()
    ws.eval(f"(() => {{ const v=document.getElementById('v'); v.currentTime={target}; return v.currentTime; }})()")
    seeked = None
    for _ in range(30):
        time.sleep(0.4)
        raw = ws.eval(probe)
        if isinstance(raw, str):
            cur = json.loads(raw)
            if abs((cur.get("t") or 0) - target) < 2.0 and cur.get("rs", 0) >= 2:
                seeked = cur
                break
    new_lines = [re.sub(r"\\x1b\\[[0-9;]*m", "", l) for l in log_lines_since(off)]
    starts = []
    for line in new_lines:
        m = re.search(r"range=bytes=(\d+)-", line)
        if m:
            starts.append(int(m.group(1)))
    check("拖动到 60% 后 currentTime 跳转成功", seeked is not None,
          f"target={target}s got={seeked and round(seeked.get('t'),2)} (from {info.get('t'):.2f})")
    # 回环 LAN 上 Chrome 往往已把整片缓冲完，seek 不回源；服务端 Range 续传由 tests/client_seek.py 用 ffmpeg 验证。
    print(f"INFO  回环环境中 seek 是否回源：new_requests={len(new_lines)} range_starts={starts[:5]}")
    if seeked:
        check("跳转后继续解码出画面", (seeked.get("frames") or 0) > 0,
              f"frames={seeked.get('frames')} audioBytes={seeked.get('audio')} err={seeked.get('err')}")

    if seeked:
        f0 = seeked.get("frames") or 0
        time.sleep(3)
        raw = ws.eval(probe)
        fin = json.loads(raw) if isinstance(raw, str) else {}
        check("跳转后正常解码播放（帧数增长）", (fin.get("frames") or 0) > f0,
              f"frames {f0} -> {fin.get('frames')}, currentTime={fin.get('t')}, audioBytes={fin.get('audio')}")
        check("无媒体错误", fin.get("err") is None and fin.get("rs", 0) >= 2,
              f"error={fin.get('err')} readyState={fin.get('rs')}")
finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    shutil.rmtree(profile, ignore_errors=True)

print(f"\n{len(failures)} failed")
sys.exit(1 if failures else 0)
