# 测试结果（本机实测）

本文件所有数字都是实测，没有估算或换算。凡测不到的项，单独列在「未测项与原因」，不写「通过」。

复现命令见 README 第十节。下面记录的是完成时的状态。

## 0. 环境

| 项 | 值 |
|---|---|
| 机器 | AMD Ryzen 5 3550H（4 核 8 线程），可用内存 6.9 GB |
| 系统 | Windows 11，10.0.26300，64 位 |
| 编译器 | `cargo 1.100.1`，MSVC `x86_64-pc-windows-msvc` |
| 浏览器 | Google Chrome（headless + CDP） |
| 被测 exe | `target/release/video-server.exe` 3,197,440 B |
| 素材 | `tests/make_fixtures.py` 生成的 `test.mp4`（30 s / 640×360 / H.264+AAC）、`long-720p.mp4`（90 s / 1280×720，约 69 MB） |

## 1. 总览

| 测试 | 脚本 | 结果 |
|---|---|---|
| HTTP 语义断言 | `tests/http_semantics.py` | **61 项，0 失败** |
| 控制台命令 | `tests/console_switch.py` | **15 项，0 失败** |
| 优雅关闭 | `tests/graceful_shutdown.py` | **3 项，0 失败** |
| 浏览器真实播放 + 拖动 | `tests/browser_playback.py` | **7 PASS，1 INFO** |
| ffmpeg 真实客户端 seek | `tests/client_seek.py` | **3 项，0 失败** |
| 浸泡 120 s | `tests/soak.py` | 8,502 请求，0 错误，RSS 12.08→13.02 MB |
| 与原版逐请求对比 | `tests/diff_python_rust.py` | 27 例，26 例逐字节一致，1 例有意差异（`index.html` 超集） |
| 性能对比 | `tests/bench.py` | 见第 6 节 |
| 静态检查 | `cargo clippy --all-targets`、`cargo fmt --check` | 零警告、零格式差异 |

## 2. HTTP 语义（61 项）

```
python tests/http_semantics.py http://127.0.0.1:8030 <项目根>/fixtures
```

输出结尾：`61 checks, 0 failed`。关键断言原文摘录：

```
PASS  后缀区间 Content-Range 正确   | bytes 1018231-1018730/1018731
PASS  后缀区间字节与磁盘尾部一致
PASS  起点>=size -> 416   | status=416
PASS  416 带 Content-Range: bytes */size   | bytes */1018731
PASS  416 Content-Length=0 且无 body   | cl=0 body=0
PASS  bytes=5-3 -> 416   | status=416
PASS  If-None-Match 命中 -> 304 且无 body   | status=304 body=0
PASS  304 回 ETag/Last-Modified
PASS  Range + If-None-Match -> 206（绝不 304）   | status=206 len=100
PASS  If-Modified-Since 未变化 -> 304   | status=304
PASS  If-Range 匹配 -> 206   | status=206
PASS  If-Range 不匹配 -> 200 整文件   | status=200
PASS  路径穿越被拒 /../secret_outside.txt   | status=404
PASS  路径穿越被拒 /..%2fsecret_outside.txt   | status=404
PASS  路径穿越被拒 /%2e%2e/%2e%2e/etc/passwd   | status=404
PASS  中文/特殊字符文件名 -> 播放器页   | status=200 ct=text/html; charset=utf-8
PASS  中文文件名 raw=1 -> 200 原始字节
PASS  同一连接连续两次请求（keep-alive）   | 200/200
PASS  ?s= 递归搜索命中子目录视频
PASS  ?s= 单关键词跳字匹配命中
PASS  ?s= 多关键词须全部命中
PASS  目录含 index.html 时直接返回该文件   | body=b'<html>index</html>'
```

覆盖范围：整文件/区间/开区间/后缀/416（起点越界与 end<start 两种）/多段退化/语法错误退化、ETag 与 Last-Modified、304、Range+If-None-Match 必回 206、If-Range（ETag 与日期两种）、HEAD、目录页参数、搜索排序、中文与特殊字符、四类路径穿越、keep-alive、501/404。

## 3. 控制台命令（15 项）

```
python tests/console_switch.py target/release/video-server.exe 8031 switch.log
```

```
PASS  dir <路径> 同行切换
PASS  status 显示新目录
PASS  HTTP 仍在原地址端口服务
PASS  旧目录条目不再列出
PASS  切换后在途播放仍可取 Range   | status=206 len=100
PASS  无效路径报错
PASS  失败后仍是旧目录
PASS  失败后 HTTP 仍正常
PASS  exit 正常退出   | exit_code=0
PASS  exit 打印停止信息
```

## 4. 优雅关闭（3 项）

```
python tests/graceful_shutdown.py target/release/video-server.exe <项目根>/fixtures 8032 shut.log
```

```
CTRL_BREAK sent=True
exit_code= 0
PASS  收到控制台关闭信号后 8 秒内退出   | exit_code=0
PASS  退出码为 0（正常关闭而非崩溃）   | exit_code=0
PASS  输出了「已停止服务」
```

## 5. 浏览器级真实播放与拖动

`tests/browser_playback.py`（Chrome headless + CDP，无第三方依赖），对象 `long-720p.mp4`（90 s / 1280×720 / H.264+AAC）。

```
PASS  播放器页脚本执行且拿到 duration   | duration=90 size=1280x720
PASS  解码出真实画面尺寸   | 1280x720
PASS  自动播放推进（currentTime 增长）   | currentTime=2.82s 用 2.6s readyState=4 err=None
PASS  拖动到 60% 后 currentTime 跳转成功   | target=54.0s got=54.33 (from 2.82)
INFO  回环环境中 seek 是否回源：new_requests=0 range_starts=[]
PASS  跳转后继续解码出画面   | frames=188 audioBytes=97392 err=None
PASS  跳转后正常解码播放（帧数增长）   | frames 188 -> 263, currentTime=57.35, audioBytes=133718
PASS  无媒体错误   | error=None readyState=4
```

**这条 INFO 不能读成「seek 回源已验证」。** 在 127.0.0.1 回环上 Chrome 很快把整片缓冲进内存，拖动 `currentTime` 不需要再向服务端要数据（`range_starts=[]`）。所以「服务端能否从任意偏移续传」改由第 6 节的 ffmpeg 用例证明，浏览器侧只声明「页面能真实解码、能拖动、拖完继续出帧」。

## 6. ffmpeg 真实播放器栈 seek（证明服务端 Range 续传）

```
python tests/client_seek.py "http://127.0.0.1:8030/long-720p.mp4?raw=1" <server_log> 68598496
```

需要服务端带 `--debug-log` 启动，脚本才能读到 Range 记录。

```
ffmpeg exit=0 elapsed=104ms
  log: INFO request peer=... method=GET path=/long-720p.mp4?raw=1 range=bytes=0- status=206 ms=0
  log: INFO request peer=... method=GET path=/long-720p.mp4?raw=1 range=bytes=38101060- status=206 ms=0
PASS  ffmpeg 无错误退出
PASS  seek 请求携带 Range 且偏移 > 30% 文件大小   | range starts=[0, 38101060] size=68598496
PASS  seek 请求返回 206   | 206 lines=2
```

`-ss 54` 让 ffmpeg 直接向服务端要 `bytes=38101060-`（文件 55.5% 处），服务端回 206 —— 这就是进度条拖动在真实播放器上的等价证明。

## 7. 性能实测（release vs Python 3.13，同机、同目录、同素材、回环）

方法：`tests/bench.py`，每个指标起独立进程、多次取中位数；RSS 用 `psapi.GetProcessMemoryInfo` 直接读进程工作集；吞吐按 `Content-Length ÷ 传输秒数` 算；并发为 8 个线程各取 16 MB。

| 指标 | Python 版 | Rust 版 |
|---|---|---|
| 空闲 RSS | 28.75 MB | **10.53 MB** |
| TTFB 中位（1 KiB Range） | 3.69 ms | 3.69 ms |
| TTFB 最小 | 3.27 ms | 3.18 ms |
| 单次 Range 总耗时中位 | 3.76 ms | 3.74 ms |
| 整文件 TTFB 中位（1 MB） | 4.29 ms | 3.84 ms |
| 64 MB 区间传输 | 0.17 s / 391.64 MB/s | **0.15 s / 456.13 MB/s** |
| 传输 64 MB 时 CPU 秒 | 0.19 s | 0.20 s |
| 64 MB 传输期间峰值 RSS | 28.79 MB | **10.72 MB** |
| 8 并发 ×16 MB 墙钟 | 0.13 s | 0.16 s |
| 8 并发错误数 | 0 | 0 |
| 并发期间峰值 RSS | 29.81 MB | **13.48 MB** |

10.8 GB 真实文件（取 200 MB 区间）：

| 指标 | Python 版 | Rust 版 |
|---|---|---|
| 状态码 | 206 | 206 |
| 耗时 | 0.51 s | **0.41 s** |
| 吞吐 | 414.51 MB/s | **508.41 MB/s** |
| TTFB | 5.38 ms | **4.16 ms** |
| 传输期间 CPU 秒 | 0.44 s | 0.64 s |
| 峰值 RSS | 29.34 MB | **10.60 MB** |
| RSS 增量（相对空闲） | 0.03 MB | 0.34 MB |
| 客户端读 4.19 MB 后断连 | 服务端仍存活，随后 200 | 服务端仍存活，随后 200 |

怎么读这组数：

- **内存是最大差异**：Rust 空闲 10.5 MB vs Python 28.8 MB，传输 64 MB 区间时峰值 10.7 MB vs 28.8 MB。Rust 用 64 KiB 分块流式发送，不随文件大小增长；Python 侧本身也不整文件读入（0.03 MB 增量），但基础占用高得多。
- **吞吐 Rust 高 16%~23%**（64 MB 区间 456 vs 392 MB/s；10.8 GB 真实文件 508 vs 415 MB/s）。这不是「提升 N 倍」，是同一块 SSD 上的单线程顺序读差异。
- **首字节延迟基本持平**（3.69 vs 3.69 ms；大文件 4.16 vs 5.38 ms）。小请求上 Rust 没有优势，别拿它当卖点。
- **8 并发打平偏慢**（0.16 s vs 0.13 s），差异在回环小文件场景的调度噪声级别，但如实记录为 Python 略快。
- **大文件 CPU 时间 Rust 反而更高**（0.64 s vs 0.44 s），与「Rust 更省 CPU」的直觉相反，如实记录。

## 8. 浸泡（120 s）

```
duration_s=120
requests_ok=8502 errors=0
rss_start_mb=12.08
rss_end_mb=13.02
rss_max_mb=13.07
rss_min_mb=12.08
samples=40
```

120 秒内混合请求 8,502 次、0 错误，RSS 从 12.08 MB 涨到 13.02 MB（+0.94 MB，含分配器预热与连接缓冲），无持续爬升趋势。**这是 2 分钟，不是小时级长时间稳定性测试。**

## 9. 与 Python 原版逐请求对比（27 例）

```
python tests/diff_python_rust.py http://127.0.0.1:8031 http://127.0.0.1:8030 <项目根>/fixtures
```

同一请求分别打到 Python 版（8031）与本版（8030），比较状态码、`Content-Type`、`Content-Range`、`Content-Length`、`ETag`、`Last-Modified`、`Cache-Control`，正文逐字节算哈希。`Server` 头不计入。

结果：**26 例完全一致，1 例差异**。

```
DIFF  GET /indexdir/
        - accept-ranges: py=None rs='bytes'
        - etag: py=None rs='"12-3e315c135814"'
        - cache-control: py=None rs='no-cache'
```

**这是真实差异，不是「完全一致」。** 原因：原版 `index.html` 走基类路径，只发 `Last-Modified`；本版把 `index.html` 与其他文件统一走 `serve_file`，于是多出 `ETag` / `Accept-Ranges` / `Cache-Control`，并支持 Range 与 304。有意保留。

> 注：目录页本身因为 CSS 独立、页脚增加统计，也已不再逐字节一致；这项对比的目录页用例需按新行为更新基线。

## 10. 未测项与原因（不算通过）

| 项 | 状态 | 原因 |
|---|---|---|
| 手机真机跨设备访问 | **未验证** | 只在单机回环与本机网卡（LAN IP）上自测返回 200；没有第二台设备的真机验证。断点在手机→路由器这一段时本机测不到 |
| 符号链接越界防护 | **未实测** | 创建符号链接需管理员权限，未提权。代码路径（`canonicalize` + `starts_with(root)`）存在且比原版更严格 |
| 浏览器 seek 是否回源 | **未验证**（仅 INFO） | 回环带宽下 Chrome 整片缓冲，限速也未逼出 Range 请求；改由 ffmpeg 用例证明服务端续传 |
| 长时间稳定性（小时级） | **未测** | 仅做了 120 s 浸泡 |
| VLC / PotPlayer 真机播放 | **未测** | 本机未安装；用 UA 模拟与 ffmpeg 真实栈替代 |
| HEVC / DTS 音轨播放 | **未测** | 现有素材为 H.264+AAC；播放器诊断面板会给编码提示，但没有真机验证 HEVC 失败路径 |
| 局域网内多设备并发 | **未测** | 只有单机回环 + 单网卡 |
| 32 位 / ARM / 非 Windows 平台 | **不支持** | `util.rs` 的 Windows FFI 是 `cfg(windows)` 实现，其他平台走降级分支，但未编译验证 |

## 11. 修复记录（开发过程中实际改了什么）

| 问题 | 表现 | 修法 |
|---|---|---|
| ETag 掩码写错 | 首轮对比中 ETag 与原版不一致 | 改成 `mtime_ns & 0xFFFF_FFFF_FFFF`（48 位），与原版逐字符相同 |
| 文本 MIME 多了 charset | `text/plain; charset=utf-8` vs 原版 `text/plain` | 按 `mimetypes` 结果对齐，文本类型不带 charset |
| 错误页字节不一致 | 404/501 正文与原版不同 | 按 `error_message_base` 逐字节重建；`Content-Type` 用 `text/html;charset=utf-8`（无空格） |
| 日志带 ANSI 转义 | 重定向到文件时日志含 `\x1b[..m`，测试脚本正则解析失败（曾误报 2 项 FAIL） | tracing 改为 `.with_ansi(std::io::stderr().is_terminal())`；测试脚本同时先剥 ANSI 再解析 |
| 控制台 `dir` 只支持两步式 | 用户敲 `dir c:\users\me\` 被判为未知命令 | 补上同行写法，抽出 `switch_dir()` 复用两种入口 |
| stdin EOF 误触发关闭 | 后台启动服务秒退 | `oneshot` 改 `mpsc` 且 main 持有 Sender，stdin 关闭不再等于关闭服务 |
| 控制台命令与日志重叠 | 提示被访问日志插断 | 日志不再写 stderr 到窗口，默认只记 warn/error |
| release exe 被占用无法覆盖 | `cargo build` 报 `os error 5` | 先停掉正在运行的服务再重建 |
