# video-server-rust

**一个 exe，把电脑上的视频目录变成手机浏览器能看的网站。**

在 Windows 上跑一个单文件程序，选一个放视频的文件夹，手机连同一个 WiFi 打开网址就能看片——不用装客户端、不用配账号、不用转码，拖动进度条是真的跳转而不是重新加载。

<p align="center">
  <img src="docs/listing.png" width="290" alt="目录页">
  <img src="docs/player.png" width="290" alt="播放器页">
</p>

---

## 一、它解决什么问题

在手机上看电脑里的视频，常见的几条路都不太顺：

| 做法 | 卡在哪 |
|---|---|
| 数据线拷进手机 | 一部电影几个 G，拷一次等半天，看一半没意思了还得再拷 |
| Windows 文件共享（SMB） | 手机端要输账号密码，还要装文件管理器，浏览器打不开 |
| Plex / Jellyfin 这类媒体服务器 | 得装服务端 + 手机 App + 注册账号，转码还吃 CPU |
| 网盘同步 | 上传一遍、下载一遍，家里局域网白瞎了 |

这个项目只做一件事：**把「哪个文件夹」变成「一个网址」**，然后用手机自带浏览器打开。视频边传边播，不落盘、不转码、不占内存。

## 二、能做什么

- **手机浏览器直接播**：点文件名就进播放器，进度条拖动、倍速、全屏、±5 秒跳转都有
- **长按画面 = 快进**：按住画面按设定倍速快进，松手恢复正常。倍速在右上角 `⏩` 里 1.5×–5× 可调，会记住选择
- **记住看到哪儿**：同一个文件名下次打开自动跳回上次位置，提示「上次看到 01:20:24」，可一键从头开始
- **中文目录页**：搜索（多关键词、跨子目录递归）、按名称/大小/修改时间点击排序、人类可读的大小、面包屑、深色模式
- **放不出来时给诊断**：不是甩一句「无法播放」，而是列错误码、服务器响应头、浏览器编码自查，并给出转码命令，可一键复制
- **运行中换目录**：服务开着时在同一个窗口敲 `dir D:\Movies` 就切过去，不用重启；已在播的视频仍能拖进度（服务保留最近 3 个旧目录）
- **单文件、零安装**：播放器页与样式表编译期内嵌在 exe 里，不需要 Python / Node / .NET。唯一的外部依赖是系统自带的 VC++ 运行库（`VCRUNTIME140.dll`，Win10/11 默认就有）

## 三、编译

需要 **Rust stable** 与 **Visual Studio Build Tools**（提供 `link.exe`；只要 C++ 生成工具，不用装完整 IDE）。

```bat
git clone https://github.com/vicsonyang/video-server-rust.git
cd video-server-rust
build.cmd build --release
```

`build.cmd` 会自动找 VS 的 `vcvars64.bat` 注入 MSVC 环境、把 `~/.cargo/bin` 加进 PATH，然后原样转发给 `cargo`。所以 `build.cmd clippy`、`build.cmd test` 也能用。

不想用包装脚本，就自己开「x64 Native Tools Command Prompt for VS」然后 `cargo build --release`。

产物：`target\release\video-server.exe`（约 3.2 MB）。**没有其他文件要一起拷**——exe 单独放到哪都能跑。

## 四、运行

```bat
video-server.exe
video-server.exe D:\Movies 8000
video-server.exe --dir D:\Movies --port 8000 --bind 0.0.0.0
```

启动后窗口里会打印：

```
====================================================
视频服务已启动 (Rust 版, 无需账号密码)
共享目录: D:\Movies
监听地址: 0.0.0.0:8000

手机浏览器访问:  http://192.168.1.10:8000
电脑本机访问:    http://127.0.0.1:8000
====================================================
```

手机照那行网址打开即可。`Ctrl+C` 或窗口里输入 `exit` 优雅关闭（等在途请求发完再退）。

### 参数

| 参数 | 说明 | 默认 |
|---|---|---|
| `[DIR]` | 共享根目录（位置参数） | `%USERPROFILE%\Downloads` |
| `[PORT]` | 监听端口（位置参数） | `8000` |
| `--dir <PATH>` | 同上，优先级高于位置参数 | — |
| `--port <PORT>` | 同上 | `8000` |
| `--bind <ADDR>` | 绑定地址。默认全网卡，手机可直接访问；只给本机用时传 `127.0.0.1` | `0.0.0.0` |
| `--token <TOKEN>` | 可选访问令牌，仅字母数字和 `-_`。设置后须带 `?t=<TOKEN>` 访问一次，之后靠自动种下的 HttpOnly Cookie 免带 | 无 |
| `--strict-host` | 启用 Host 头校验（防 DNS 重绑定）。家庭局域网没必要开 | 关闭 |
| `--allow-host <HOST>` | 额外信任的 Host，仅在 `--strict-host` 时生效，可重复 | localhost 与 IP 字面量 |
| `--max-entries <N>` | 目录页条目上限，`0` 不限制 | `0` |
| `--max-concurrency <N>` | 最大并发在途请求数，`0` 不限制，超出回 503 | `0` |
| `--all-files` | 目录页连非视频文件一起列出（默认只显示文件夹和视频） | 关闭 |
| `--debug-log` | 排障时把逐条请求写进 exe 同目录的 `video-server.log` | 关闭 |

`video-server.exe --help` 有完整说明。

默认只记录告警与错误，**不产生日志文件**，窗口只留命令交互。只有排查问题时才加 `--debug-log`。

### 运行期命令

服务启动后，同一个窗口可以继续输入：

| 命令 | 作用 |
|---|---|
| `dir [路径]` | 切换视频根目录，支持 `dir D:\Movies` 同行写法；省略路径时再提示输入（回车取消） |
| `status` | 显示当前目录、监听地址、已运行时长、访问控制、保留的旧目录数 |
| `help` | 显示命令 |
| `exit` | 优雅关闭服务 |

新目录必须存在、是目录、有读取权限；校验失败会报错并保留旧目录。

## 五、URL 约定（重要）

**视频文件不带 `?raw=1` 时返回的是网页播放器，不是视频字节。**

```
http://192.168.1.10:8000/movie.mp4          → HTML 播放器页
http://192.168.1.10:8000/movie.mp4?raw=1    → 原始字节（支持 Range / 206）
```

这是有意的设计：浏览器点文件名要看到播放器，而 curl / ffmpeg / VLC / PotPlayer 这类客户端要的是字节流，加 `?raw=1` 就明确要字节。

```bash
# 取前 1 MB 给外部播放器
curl -r 0-1048575 "http://192.168.1.10:8000/movie.mp4?raw=1" -o head.bin

# ffmpeg 从第 54 秒开始读
ffmpeg -ss 54 -i "http://192.168.1.10:8000/movie.mp4?raw=1" -t 2 -c copy -f null NUL
```

目录页参数：`?s=关键字` 搜索、`?o=name|size|time` 排序、`?d=asc|desc` 方向。搜索忽略大小写，递归当前目录及所有子目录，空格分隔多个词时须全部命中（`中文 特殊`），单个词还支持跳字匹配（`中文特殊`）。

## 六、播放器交互

| 操作 | 效果 |
|---|---|
| 点画面 / 空格 / `k` | 播放 / 暂停 |
| **按住画面** | 按设定倍速快进，松手恢复。右上角 `⏩` 调倍速（1.5×–5×，默认 2×） |
| 播放键两侧 `-5s` `+5s`，或 ← → | 前后 5 秒 |
| 点/拖进度条 | 任意跳转（服务端 Range 续传） |
| `1x` 按钮 | 倍速循环 1× → 1.25× → 1.5× → 2× → 0.75× |
| 全屏按钮 / `f` | 全屏 |
| ↑ ↓ | 音量 |

控制条 2.8 秒后自动隐藏，动一下鼠标/手指就出来。播放失败时弹诊断面板：错误码、服务器 HEAD 探测结果、浏览器 `canPlayType` 编码自查、可复制的转码命令。

## 七、手机 / 局域网访问

默认已监听全网卡，直接开横幅里的 `http://<局域网IP>:8000/`。前提是**这个端口在 Windows 防火墙里放行**。本项目不自动改防火墙，需要时用管理员 PowerShell 执行一次：

```powershell
New-NetFirewallRule -DisplayName "video-server-8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
```

> ⚠️ 注意 `-Profile`：Windows 把没识别过的网络默认标为「公用」，而这条规则只对「专用」网络生效。如果手机连不上而服务端一切正常，先看当前网络的配置文件类型——把 `Private` 改成 `Any`（或 `Domain,Private,Public`）往往就是答案。

### 连不上时按这个顺序查

1. **手机和电脑在同一个 WiFi**，不是流量，也不是被路由器隔离的另一个频段
2. **手机关掉代理 / VPN**，或在客户端里设「局域网直连」——开着代理，手机不会直接去访问你的电脑
3. **网址是启动横幅打印的那个**，不要用以前测试用过的端口
4. **电脑上服务还开着**（端口有进程在听；窗口被关了、机器重启过就都没了）

`tests\lan_check.py` 会一次性检查电脑侧的三项：

```bat
python tests\lan_check.py 8000 video-server-8000
```

它打印端口监听进程、防火墙规则状态、绕过本机代理直连局域网 IP 的真实 HTTP 状态码，最后给 PASS/FAIL。

## 八、安全说明

**默认没有任何认证。** 同一个网络里的任何设备都能列目录、下文件、看视频。这是给「自己家 WiFi」设计的，别直接暴露到公网。

需要一层门槛时：

```bat
video-server.exe D:\Movies 8000 --token mySecret123
```

之后访问 `http://192.168.1.10:8000/?t=mySecret123` 一次，服务会种一个 HttpOnly Cookie，页面里的 `<video>` 子请求自动带上，不用每次敲。

另有 `--strict-host`（Host 头校验，防 DNS 重绑定）与 `--max-concurrency`（并发闸门），默认都关——家庭单人场景开着只会添麻烦。路径穿越（`../`、`..%2f`、编码变体、盘符、绝对路径）一律拒绝；符号链接规范化后若指向共享根目录之外同样拒绝。

## 九、实测数据

同一台机器、同一个文件夹、同一份素材、回环网络下与一份 Python 实现的对照（[完整测试记录](TEST_RESULTS.md)）：

| 指标 | Python 版 | 本版 |
|---|---|---|
| 空闲内存（RSS） | 28.8 MB | **10.5 MB** |
| 传输 64 MB 区间时峰值内存 | 28.8 MB | **10.7 MB** |
| 64 MB 区间吞吐 | 392 MB/s | **456 MB/s** |
| 10.8 GB 单文件取 200 MB 区间吞吐 | 415 MB/s | **508 MB/s** |
| 首字节延迟（1 KiB Range，中位） | 3.69 ms | 3.69 ms |
| 8 并发 × 16 MB 墙钟 | **0.13 s** | 0.16 s |

怎么读这组数，说实话：

- **内存是唯一大幅领先的项**（10.5 MB vs 28.8 MB）。10 MB 意味着在一台只剩 1.5 GB 可用内存的老机器上跑它，代价可以忽略。
- **吞吐高 16%~23%**，是同一块 SSD 上单线程顺序读的差异，不是「快了好几倍」，别当卖点。
- **首字节延迟持平**，小请求上没有任何优势。
- **8 并发反而略慢**，差异在回环小文件的调度噪声级别，如实记录。
- 大文件传输时本版 CPU 时间**更高**（0.64 s vs 0.44 s），与「Rust 更省 CPU」的直觉相反，也如实记录。

内存为什么恒定：文件按 64 KiB 分块边读边发，不把整片读进内存——10.8 GB 的文件和 10 MB 的文件，进程占用是同一个数。

## 十、跑测试

测试脚本都是纯标准库 Python 3，无第三方依赖。先造素材：

```bat
python tests\make_fixtures.py fixtures
```

它会用 ffmpeg 生成约 74 MB 的样本（含中文名、特殊字符、隐藏文件、子目录、`index.html`），并在共享根目录**之外**放一个 `secret_outside.txt` 供路径穿越测试用。

然后启动一个测试服务（别用 8000，那是你自己在用的），对着它跑断言：

```bat
target\release\video-server.exe --dir %CD%\fixtures --port 8030 --bind 127.0.0.1

python tests\http_semantics.py http://127.0.0.1:8030 %CD%\fixtures
python tests\console_switch.py target\release\video-server.exe 8031 switch.log
python tests\graceful_shutdown.py target\release\video-server.exe %CD%\fixtures 8032 shut.log
```

| 脚本 | 测什么 | 当前结果 |
|---|---|---|
| `http_semantics.py` | 61 项 HTTP 语义断言：Range 六种形态、416、304、Range+If-None-Match 必回 206、If-Range、路径穿越、中文名、目录页搜索排序、keep-alive | **61 / 61** |
| `console_switch.py` | 控制台 `dir/status/help/exit`、失败保留旧目录、地址端口不变、切换后在途 Range 续播 | **15 / 15** |
| `graceful_shutdown.py` | 发 `CTRL_BREAK` 后 8 秒内以退出码 0 结束并打印「已停止服务」 | **3 / 3** |
| `browser_playback.py` | Chrome headless + CDP：真实解码、自动播放推进、拖动到 60% 后继续出帧 | **7 PASS** |
| `client_seek.py` | ffmpeg 真实播放器栈从 54 秒处起读，断言请求带 `Range` 且偏移 > 30% 文件大小、返回 206 | **3 / 3** |
| `soak.py` | 持续混合请求 + 内存采样 | 120 s / 8,502 请求 / 0 错误 |
| `lan_check.py` | 手机连不上时的服务端自检（监听、防火墙、绕过代理直连） | — |
| `diff_python_rust.py` | 与 Python 原版逐请求对比（需要你手上有那份 Python 实现） | 27 例 |
| `bench.py` | 上表的性能测量（需要两个版本同时跑） | — |

`browser_playback.py` 与 `client_seek.py` 需要 Chrome 与 ffmpeg 在 PATH 里。

## 十一、已知限制

- **只支持 Windows**。控制台 UTF-8、本机 IP 探测这些走的是 Windows API；其他平台理论上能编译，但没有验证过。
- **浏览器能播什么由浏览器决定，不由本服务决定**。MKV 容器新浏览器已经能原生播，但里面若是 HEVC 10bit 视频或 DTS / TrueHD / AC-3 音轨，会出现「有画面没声音」或直接解码失败——`<video>` 标签也无法切换内嵌字幕与音轨。这种文件要么用 VLC / PotPlayer 本地看，要么先转封装：

  ```bash
  ffmpeg -i 输入.mkv -c:v copy -c:a aac -b:a 256k 输出.mp4
  ```

  播放器页的 8 秒音频看门狗会在「播了 8 秒音频解码仍是 0 字节」时提示这件事。
- **没有播放列表、没有缩略图、没有账号体系、没有转码**。这些是有意不做的：每加一项都会让「打开网址就能看」变慢一点。
- 未验证：手机真机跨设备访问（只在单机回环 + 本机网卡自测过）、小时级长时间稳定性（只做了 120 秒浸泡）、符号链接越界防护（创建符号链接需管理员权限）。

## 十二、项目结构

```
video-server-rust\
  Cargo.toml              依赖与 release profile
  rust-toolchain.toml     固定 stable
  build.cmd               MSVC 环境 + cargo 包装
  src\
    main.rs               CLI、目录校验、绑定、横幅、优雅关闭
    console.rs            CMD 命令循环
    serve.rs              路由、条件请求、Range、流式发送
    listing.rs            目录页排序 / 时间格式 / 整页渲染
    util.rs               转义、URL 编码、MIME、大小格式化、Windows FFI
  assets\
    player.html           播放器页（编译期内嵌）
    listing.css           目录页样式（编译期内嵌）
  tests\                  验证脚本 + 素材生成器
  docs\                   截图
  FEATURES.md             功能清单
  TEST_RESULTS.md         逐项测试结果与实测数字
```

## 十三、许可

[MIT](LICENSE)。拿去改、拿去用、拿去商用都行，保留版权声明即可。
