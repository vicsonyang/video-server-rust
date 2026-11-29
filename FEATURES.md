# 功能清单

本版最初是把一份 1000 行的 Python 单文件 HTTP 视频服务重写为 Rust，因此下表以「原 Python 版的行为」为基准逐项核对实现位置与验证方式。用例编号对应 `tests/http_semantics.py`（61 项断言）与 `tests/diff_python_rust.py`（27 例逐请求对比），实测结果见 `TEST_RESULTS.md`。

> **定位**：方便、快捷、性能优先。账号体系、HTTPS、默认限流这些安全项是**主动砍掉**的，只适合家里或单人局域网使用。可选的 `--token` / `--strict-host` / `--max-concurrency` 是「有比没有好」，不是「可以放到公网」。

## 一、HTTP 协议层

| # | 行为 | 实现位置 | 验证方式 | 结论 |
|---|---|---|---|---|
| 1 | HTTP/1.1 keep-alive，连接复用 | hyper/Axum 提供（`serve.rs::handle`） | 同一 TCP 连接连发 3 个请求，第 2、3 个仍 200 且连接未关闭 | 一致 |
| 2 | 每个请求一行结构化访问日志（默认只记 warn/error，`--debug-log` 才逐条记录） | `serve.rs::handle` 的 `tracing::info!`，字段 peer/method/path/range/status/ms | 观察 `video-server.log`；重定向到文件时不着色 | 等价（格式更结构化） |
| 3 | `HEAD` 返回头部但不发 body | `serve.rs::serve_file` / `html_page(body, is_head)` | HEAD 文件 → 200 + 完整 `Content-Length`、无 body | 一致 |
| 4 | 未实现方法（`POST` 等）→ 501 + 错误页 | `serve.rs::dispatch` 非 GET/HEAD 分支 + `error_page` | `POST /` → 501、357 字节、与 Python 版逐字节相同 | 一致 |
| 5 | 不存在的文件 → 404 + 错误页 | `serve.rs::file_not_found` / `error_page` | `GET /nope` → 404、335 字节、逐字节相同 | 一致 |
| 6 | 目录 URL 无结尾斜杠 → 301 到带斜杠 | `serve.rs::dispatch` | 请求 `/indexdir` → 301 + `Location: /indexdir/` | 一致 |
| 7 | 错误页 `Content-Type: text/html;charset=utf-8`（无空格） | `serve.rs::error_page` | 逐字节对比 | 一致 |
| 8 | 文本类响应 MIME 与 `mimetypes.guess_type` 一致，不带 charset | `util.rs::content_type` | `.txt`/`.html`/`.json` 响应头一致 | 一致 |
| 9 | 固定头集合 + `Accept-Ranges: bytes` | `serve.rs::serve_file` | 头部比对（`Server` 除外，见「已知差异」） | 一致 |

## 二、Range 语义（核心）

| # | 行为 | 实现位置 | 验证方式 | 结论 |
|---|---|---|---|---|
| 10 | `bytes=a-b` → 206 + `Content-Range` + `Content-Length: b-a+1` | `serve.rs::parse_range` + `serve_file` | 断言 0-1023、100-1023、中部区间；字节数与文件切片一致 | 一致 |
| 11 | `bytes=a-`（开区间）→ 206 到文件末尾 | 同上，`RangeOutcome::From` | 断言 + 逐请求对比 | 一致 |
| 12 | `bytes=-N`（后缀）→ 206 返回最后 N 字节 | 同上，`RangeOutcome::Suffix` | `bytes=-500` 响应与文件末 500 字节一致 | 一致 |
| 13 | 起点 ≥ size → 416 + `Content-Range: bytes */size` | 同上，`RangeOutcome::Unsatisfiable` | `bytes=<size>-` → 416 | 一致 |
| 14 | `end < start`（如 `bytes=100-50`）→ 416 | 同上 | 断言 416 | 一致 |
| 15 | 多段 `bytes=0-99,200-299` → 退化为 200 整文件（不实现 multipart） | 同上，`RangeOutcome::Ignore` | 逐字节对比 | 一致 |
| 16 | 语法不可解析 → 200 整文件 | 同上 | `bytes=abc`、`bytes=`、`items=0-10` → 200 | 一致 |
| 17 | 206 带 `ETag`、`Last-Modified`、`Accept-Ranges` | `serve.rs::serve_file` | 头部断言 | 一致 |
| 18 | 大文件绝不整体读入内存 | `serve.rs::serve_file` 用 `ReaderStream` + 64 KiB chunk 边读边发 | 10.8 GB 文件取 200 MB，进程 RSS 峰值 10.60 MB | 一致（更强） |

## 三、缓存协商

| # | 行为 | 实现位置 | 验证方式 | 结论 |
|---|---|---|---|---|
| 19 | `ETag = "size-mtime纳秒低48位"` | `serve.rs::serve_file` 拼装 | 同一文件 ETag 稳定；文件改动后变化 | 一致（比原版少一位 inode，见「已知差异」） |
| 20 | `Last-Modified` 用 GMT 格式 | `serve.rs::serve_file`（`httpdate`） | 与 Python 版同一文件相同 | 一致 |
| 21 | `If-None-Match` 命中且**无** `Range` → 304（带 ETag/Last-Modified，无 body） | `serve.rs::not_modified`，仅在 `range.is_none()` 时调用 | 304 断言 + 逐请求对比 | 一致 |
| 22 | 带 `Range` 时**绝不**返回 304（否则播放器拖动会拿到空 body） | 同上，调用点前置判断 | `Range` + 命中 ETag → 206（重点用例） | 一致 |
| 23 | `If-Range` 为 ETag：匹配 → 206，不匹配 → 200 整文件 | `serve.rs::if_range_matches` | 匹配 / 伪造 etag 两组断言 | 一致 |
| 24 | `If-Range` 为 HTTP 日期：按秒比较 mtime | 同上，`http_date_secs` | 日期匹配 / 过期两组断言 | 一致 |

## 四、视频路由与播放器页

| # | 行为 | 实现位置 | 验证方式 | 结论 |
|---|---|---|---|---|
| 25 | 视频扩展名且 URL **不带 `?raw=1`** → 返回内嵌播放器页（不看 User-Agent / Accept） | `serve.rs::serve_file_or_player` | 与 Python 版逐字节比对同一 URL（23784 字节、`text/html; charset=utf-8`） | 一致 |
| 26 | 带 `?raw=1` → 原始字节（含 Range/206），供 curl/ffmpeg/VLC 使用 | 同上 | 全部 `?raw=1` 用例逐字节一致 | 一致 |
| 27 | 播放器页内嵌、23784 字节，含长按快进 / ±5 秒 / 进度条拖动 / 续播记忆 | `assets/player.html`，`include_str!` 编译期内嵌 | `include_str!` 引入同一份文件；逐字节对比相同 | 一致（逐字节） |
| 28 | 非视频文件的 `?raw=1` 无副作用（仍按文件返回） | `serve.rs::serve_file_or_player` 仅在 `is_video_ext` 时拦 | 断言 | 一致 |

## 五、目录列表页

| # | 行为 | 实现位置 | 验证方式 | 结论 |
|---|---|---|---|---|
| 29 | `?s=` 关键字搜索（大小写不敏感，子串匹配） | `listing.rs::Params::from_query` + `render` | 中文关键词命中；`?s=MP4` 大小写不敏感 | 一致 |
| 30 | `?o=` / `?d=` 排序：name / size / time，方向 `asc` 或 `desc` | `listing.rs::sort_entries` | `?o=size&d=desc` 首条为最大文件；`?o=time&d=asc` 次序断言 | 一致 |
| 31 | 目录优先于文件（无论升降序，目录恒在前） | 同上（先按 `is_dir` 分组） | 断言 | 一致 |
| 32 | 表头可点击切换排序，`▲▼` 表示当前列与方向 | `listing.rs::sort_link` | 页面 HTML 断言（含 `?o=size&d=asc` 链接） | 一致 |
| 33 | 时间格式：同年 `%m-%d %H:%M`，跨年 `%Y-%m-%d` | `listing.rs::fmt_when` | 断言两种格式均出现（素材构造跨年 mtime） | 一致 |
| 34 | 大小人类可读（B/KB/MB/GB，1 位小数） | `util.rs::human_size` | 断言 `1.0 MB`、`66.0 MB` 等 | 一致 |
| 35 | 面包屑 + 「上一级」链接 | `listing.rs::render` | 子目录页面 HTML 断言 | 一致 |
| 36 | 隐藏文件（`.` 开头）过滤，`.well-known` 例外 | `serve.rs::serve_listing` 过滤逻辑 | `.hidden.mp4` 不出现；`.well-known` 出现 | 一致 |
| 37 | 文件名 `& < > " '` 转义；URL 按段百分号编码 | `util.rs::html_escape` / `quote_component` / `quote_path` | `中文 文件名 #1 & 特殊.mp4` 链接可点、可下载 | 一致 |
| 38 | 目录下有 `index.html`/`index.htm` 时优先返回它 | `serve.rs::dispatch`（index 探测 + 二次越界校验） | `/indexdir/` 返回 index 内容 | 一致（但有超集差异） |
| 39 | 空目录 / 搜索无匹配 → 提示文案 | `listing.rs::render` | 断言文案存在 | 一致 |
| 40 | 页脚显示条目数与当前目录 | 同上 | 断言 | 一致 |
| 41 | 目录列表页 `Cache-Control: no-cache` | `serve.rs::html_page` | 断言 | 一致 |
| 42 | 深色主题样式表 | `assets/listing.css` 内嵌 | 与 Python 版页面 CSS 逐字节相同 | 一致（已独立成 `/_static/listing.css`，见「已知差异」） |

### 搜索增强（本版新增）

| 行为 | 实现位置 | 验证方式 |
|---|---|---|
| 空格（含全角）分隔多个关键词，须全部命中 | `serve.rs::serve_listing` | `?s=中文 特殊` 命中、`?s=中文 不存在` 不命中 |
| 单关键词额外支持跳字匹配 | `serve.rs::subsequence_match` | `?s=中文特殊` 命中 `中文 文件名 #1 & 特殊.mp4` |
| 递归搜索当前目录及所有子目录，结果带相对路径 | 显式栈 DFS，最深 32 层，跳过符号链接 | 根目录搜到 `子目录 测试/嵌套视频.mkv` 且链接可访问 |
| 搜索与排序互不重置 | 表单带隐藏 `o`/`d`，排序链接带当前 `s` | 断言 hidden 输入存在 |

## 六、安全与健壮性

| # | 行为 | 实现位置 | 验证方式 | 结论 |
|---|---|---|---|---|
| 43 | 拒绝 `..` 路径穿越（原样与百分号编码两种写法） | `serve.rs::join_under`：逐段解码后丢弃 `..`/绝对路径/盘符 | 四类写法均 404 | 一致 |
| 44 | 中文文件名 + Range 正常 | 百分号解码链路 | 5.6 GB 中文名 mkv + Range → 206 + `video/x-matroska` | 一致 |
| 45 | 客户端中途断连不刷错误日志 | Axum/hyper 丢弃连接，发送错误被吞掉 | 读 4 MB 后 RST 断开，服务端无错误日志、随后仍 200 | 一致 |
| 46 | 符号链接/规范化后仍须落在根目录内 | `serve.rs::dispatch` 先 `canonicalize` 再 `starts_with(root)` | **未实测**（创建符号链接需管理员权限）；代码路径存在 | 比原版更严格 |
| 47 | 目录不存在 / 不是目录 → 退出并提示 | `main.rs` 启动校验 | 用不存在路径启动 → 退出码 1 + 提示 | 一致 |
| 48 | 目录内 `index.html` 为符号链接时二次校验 | `serve.rs::dispatch` 索引分支 | 未实测（同上） | 比原版更严格 |

## 七、启动参数与运维

| # | 行为 | 实现位置 | 验证方式 | 结论 |
|---|---|---|---|---|
| 49 | 位置参数 `DIR PORT`，默认 `~/Downloads` 与 `8000` | `main.rs::Cli` + `default_root` | 无参启动 → 横幅显示 Downloads、8000 | 一致 |
| 50 | 额外支持 `--dir/--port/--bind/--token/--strict-host/--allow-host/--max-entries/--max-concurrency/--all-files/--debug-log` | 同上（Clap 派生） | `--help` 输出；各参数实测 | 新增（向后兼容） |
| 51 | 启动横幅打印本机 LAN IP + 访问 URL | `util.rs::local_ip` + `main.rs` 横幅 | 实测打印 `http://192.168.x.x:PORT/` | 一致 |
| 52 | Ctrl+C 优雅关闭 | `main.rs::shutdown_signal`（SIGINT/SIGBREAK） | 发 `CTRL_BREAK` → 进程退出、在途请求完成 | 一致（更强，等在途请求结束） |
| 53 | 日志走 stderr，不污染 stdout | tracing writer 设为 stderr | 重定向 stdout 为空、stderr 有日志 | 一致 |
| 54 | Windows 控制台中文乱码处理（`SetConsoleOutputCP(65001)`） | `util.rs::set_console_utf8`（`cfg(windows)`） | 源码对照 + 实际输出 | 一致 |
| 55 | 运行期控制台命令 `dir/status/help/exit` | `console.rs` | `console_switch.py` 15 项断言 | 新增 |
| 56 | 切换目录后在途播放仍可取 Range（保留最近 3 个旧目录） | `serve.rs::SharedDirs` | 切换后对旧目录文件取 Range → 206 | 新增 |
| 57 | 可选 token 访问控制 + 自动种 HttpOnly Cookie | `serve.rs::handle` | 无 token → 401；`?t=` 正确 → 200 + `Set-Cookie`；错误 token → 401 | 新增 |
| 58 | 可选 Host 头校验（防 DNS 重绑定） | `serve.rs::host_allowed` | 默认关；`--strict-host` 下恶意域名 403、白名单域名 200、IP 200 | 新增 |
| 59 | 可选目录条目上限与并发闸门 | `serve.rs::serve_listing` / `AppState.inflight` | 超出并发上限回 503；`--max-entries` 截断并提示 | 新增 |

## 已知差异（真实存在，非「完全一致」）

1. **目录页不再逐字节等于 Python 版**：CSS 独立成 `/_static/listing.css`（带长缓存），页脚多了条目统计与提示文案，搜索框带 `autofocus`。这是有意偏离，为的是让目录页能缓存、能截断、能提示过滤状态。
2. **`index.html` 的响应是超集**：Python 版由 `SimpleHTTPRequestHandler.send_head` 基类路径返回，只有 `Last-Modified`，没有 `ETag` / `Accept-Ranges` / `Cache-Control`；本版把 `index.html` 也送进统一 `serve_file` 分支，因此多了 `ETag`、`Accept-Ranges`，并支持 Range/304。这是 `diff_python_rust.py` 27 例中**唯一**不一致的一例，属有意保留。
3. **`Server` 头**：Python 发 `SimpleHTTP/0.6 Python/3.x`，本版不发自定义 `Server` 头（hyper 默认不发）。逐字节对比时该头已排除。
4. **错误响应后的连接**：Python 的错误页带 `Connection: close`；本版保持 keep-alive。对客户端行为无影响。
5. **ETag 少一位 inode**：Python 版把 inode 低 32 位也拼进 ETag；本版只用 size + mtime 低 48 位，省掉每次请求一次 Windows FFI 调用。家庭单用户场景足够区分版本。
6. **符号链接**：Python 版会跟随符号链接并可能越出根目录；本版 `canonicalize` 后校验前缀，越界即 404（更安全）。
7. **访问日志格式**：Python 是 `127.0.0.1 - - [date] "GET /x HTTP/1.1" 206 -`；本版是结构化 `tracing` 字段，且默认不记录。

## 未覆盖 / 未验证

- 手机真机跨设备访问：服务端侧已用 LAN IP 自测返回 200，但**没有第二台设备的真机验证**。
- 符号链接越界：代码已实现，**未实测**（需管理员权限创建符号链接）。
- 长时间浸泡：只做了 120 秒，非小时级。
- 局域网内多设备并发：只有单机回环 + 单网卡自测。
- VLC / PotPlayer 真机播放：未安装，用 UA 模拟与 ffmpeg 真实栈替代。
- HEVC / DTS 音轨失败路径：素材为 H.264 + AAC，诊断面板的提示逻辑未在真机上验证。
- 非 Windows 平台：`cfg(windows)` 分支之外走降级实现，未编译验证。
