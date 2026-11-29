//! HTTP 请求处理：目录页 / 内嵌播放器 / 裸文件（Range、条件请求、流式发送）。

use std::io::{ErrorKind, SeekFrom};
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::sync::{Arc, RwLock, RwLockReadGuard};
use std::time::{Instant, UNIX_EPOCH};

use axum::body::Body;
use axum::extract::{ConnectInfo, Request, State};
use axum::http::{header, HeaderMap, HeaderValue, Method, StatusCode, Uri};
use axum::response::Response;
use percent_encoding::percent_decode_str;
use tokio::io::{AsyncReadExt, AsyncSeekExt};
use tokio::sync::Semaphore;
use tokio_util::io::ReaderStream;
use tracing::{debug, info, warn};

use crate::listing::{self, Entry, Params};
use crate::util::{content_type, html_escape, query_get};

const PLAYER_HTML: &str = include_str!("../assets/player.html");
/// 目录页样式表：编译期内嵌为独立资源，可长缓存，不再每个目录页重复内联。
const LISTING_CSS: &str = include_str!("../assets/listing.css");
/// 与 Python 版 copyfile 的 64 KiB 分块一致：内存占用恒定，不把整片读进内存。
const CHUNK: usize = 64 * 1024;

/// 一个已校验的共享目录：root 用于展示与拼路径，root_canon 用于越界判定。
#[derive(Clone, Debug)]
pub struct DirState {
    pub root: Arc<PathBuf>,
    pub root_canon: Arc<PathBuf>,
}

impl DirState {
    pub fn new(root: PathBuf, root_canon: PathBuf) -> Self {
        Self {
            root: Arc::new(root),
            root_canon: Arc::new(root_canon),
        }
    }
}

/// 校验目录：存在、是目录、可列举（读取权限）。返回 (原路径, 规范化路径)。
pub fn validate_dir(path: &Path) -> Result<(PathBuf, PathBuf), String> {
    let canon = std::fs::canonicalize(path)
        .map_err(|e| format!("目录不存在或无法访问: {} ({})", path.display(), e))?;
    let md = std::fs::metadata(&canon)
        .map_err(|e| format!("无法读取目录信息: {} ({})", path.display(), e))?;
    if !md.is_dir() {
        return Err(format!("不是目录: {}", path.display()));
    }
    let mut rd =
        std::fs::read_dir(&canon).map_err(|e| format!("无读取权限: {} ({})", path.display(), e))?;
    if let Some(Err(e)) = rd.next() {
        return Err(format!("无法枚举目录: {} ({})", path.display(), e));
    }
    Ok((path.to_path_buf(), canon))
}

/// 运行中可替换的目录状态。索引 0 是当前根目录，其后是切换前保留的目录，
/// 供已经开始播放的视频继续取 Range；最多保留 4 个，避免无限增长。
pub struct SharedDirs {
    inner: RwLock<Vec<DirState>>,
}

impl SharedDirs {
    pub fn new(initial: DirState) -> Self {
        Self {
            inner: RwLock::new(vec![initial]),
        }
    }

    fn read(&self) -> RwLockReadGuard<'_, Vec<DirState>> {
        self.inner.read().unwrap_or_else(|e| e.into_inner())
    }

    /// 当前根目录（供 status 展示）
    pub fn current(&self) -> DirState {
        self.read()[0].clone()
    }

    /// 切换根目录：新的排到最前，旧目录保留给在途播放。
    pub fn switch(&self, dir: DirState) {
        let mut g = self.inner.write().unwrap_or_else(|e| e.into_inner());
        g.insert(0, dir);
        g.truncate(4);
    }

    /// 快照一份，避免在异步解析路径时持有锁。
    pub fn snapshot(&self) -> Vec<DirState> {
        self.read().clone()
    }

    pub fn len(&self) -> usize {
        self.read().len()
    }
}

#[derive(Clone)]
pub struct AppState {
    /// 共享目录状态（当前根目录 + 为在途播放保留的旧目录）
    pub dirs: Arc<SharedDirs>,
    pub quiet: bool,
    /// 可选访问令牌；设置后请求须带 ?t=<TOKEN> 或 Cookie: vs_token=<TOKEN>
    pub token: Option<Arc<str>>,
    /// 是否启用 Host 头校验（家庭局域网默认关闭）
    pub strict_host: bool,
    /// 额外信任的 Host（仅 strict_host 开启时生效）
    pub allowed_hosts: Arc<Vec<String>>,
    /// 目录页只列出视频文件与子目录
    pub videos_only: bool,
    /// 目录页条目上限，0 表示不限制
    pub max_entries: usize,
    /// 并发闸门：限制在途请求数，防止目录列表放大形成 DoS
    pub inflight: Arc<Semaphore>,
}

#[axum::debug_handler]
pub async fn handle(State(st): State<AppState>, req: Request) -> Response {
    // 并发闸门：超出上限直接 503，避免目录列表放大把服务拖垮。
    let is_head = req.method() == Method::HEAD;
    let _permit = match st.inflight.try_acquire() {
        Ok(p) => p,
        Err(_) => {
            return error_page(
                StatusCode::SERVICE_UNAVAILABLE,
                "Too many requests",
                "Server is busy, try again later",
                is_head,
            )
        }
    };

    // 客户端地址由 into_make_service_with_connect_info 写进 extensions，避免多一个提取器。
    let peer = req
        .extensions()
        .get::<ConnectInfo<SocketAddr>>()
        .map(|c| c.0);
    let started = Instant::now();
    // Request 的 body 不是 Sync，跨 await 保留 &Request 会让 future 不是 Send；
    // 只把需要的三部分（方法 / URI / 头）拆出来，请求体本服务不读。
    let (parts, _body) = req.into_parts();

    // Host 校验：默认关闭（家庭局域网无此风险）；--strict-host 开启后阻断域名重绑定。
    if st.strict_host && !host_allowed(&parts.headers, &st.allowed_hosts) {
        return error_page(
            StatusCode::FORBIDDEN,
            "Forbidden host",
            "Host header is not allowed",
            is_head,
        );
    }

    // 可选 token 校验：查询参数 ?t=<TOKEN> 或 Cookie: vs_token=<TOKEN>。
    let token_from_query = match st.token.as_ref() {
        Some(expected) => {
            query_get(parts.uri.query(), "t").filter(|t| t.as_str() == expected.as_ref())
        }
        None => None,
    };
    if let Some(expected) = st.token.as_ref() {
        let ok = token_from_query.is_some() || cookie_has_token(&parts.headers, expected.as_ref());
        if !ok {
            return error_page(
                StatusCode::UNAUTHORIZED,
                "Unauthorized",
                "请用 ?t=<TOKEN> 访问一次以建立会话",
                is_head,
            );
        }
    }

    let mut resp = dispatch(&st, &parts.method, &parts.uri, &parts.headers).await;

    // 首次用查询参数带 token 访问成功后种 HttpOnly Cookie，<video> 等子请求自动携带。
    if let (Some(expected), Some(_)) = (st.token.as_ref(), token_from_query.as_ref()) {
        let cookie = format!("vs_token={}; Path=/; HttpOnly; SameSite=Strict", expected);
        if let Ok(v) = HeaderValue::from_str(&cookie) {
            resp.headers_mut().insert(header::SET_COOKIE, v);
        }
    }

    if !st.quiet {
        let target = parts.uri.path_and_query().map(|p| p.as_str()).unwrap_or("");
        let range_log = parts
            .headers
            .get(header::RANGE)
            .and_then(|v| v.to_str().ok())
            .unwrap_or("-");
        info!(
            target: "video_server::http",
            peer = ?peer,
            method = %parts.method,
            path = %target,
            range = %range_log,
            status = resp.status().as_u16(),
            ms = started.elapsed().as_millis() as u64,
            "request"
        );
    }
    resp
}

/// Host 头校验：localhost、IP 字面量默认放行；域名仅在 --allow-host 白名单内放行。
/// 浏览器请求一定带 Host；缺 Host 的 HTTP/1.0 请求不构成重绑定，放行以兼容老客户端。
fn host_allowed(headers: &HeaderMap, extra: &[String]) -> bool {
    let Some(v) = headers.get(header::HOST).and_then(|v| v.to_str().ok()) else {
        return true;
    };
    let h = v.trim();
    let host = if h.starts_with('[') {
        // IPv6：形如 [::1]:8000 或 [::1]
        h.split(']').next().unwrap_or("").trim_start_matches('[')
    } else {
        h.rsplit_once(':').map(|(a, _)| a).unwrap_or(h)
    };
    if host.eq_ignore_ascii_case("localhost") || host.parse::<std::net::IpAddr>().is_ok() {
        return true;
    }
    extra.iter().any(|e| e.eq_ignore_ascii_case(host))
}

fn cookie_has_token(headers: &HeaderMap, expected: &str) -> bool {
    headers
        .get(header::COOKIE)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|c| {
            c.split(';')
                .map(|kv| kv.trim())
                .any(|kv| kv.strip_prefix("vs_token=") == Some(expected))
        })
}

async fn dispatch(st: &AppState, method: &Method, uri: &Uri, headers: &HeaderMap) -> Response {
    if method != Method::GET && method != Method::HEAD {
        return error_page(
            StatusCode::NOT_IMPLEMENTED,
            &format!("Unsupported method ('{}')", method),
            "Server does not support this operation",
            false,
        );
    }
    let is_head = method == Method::HEAD;

    // 内部保留路径：样式表。必须在路径越界判定之前处理（它不对应磁盘文件）。
    if uri.path() == "/_static/listing.css" {
        let builder = Response::builder()
            .status(StatusCode::OK)
            .header(header::CONTENT_TYPE, "text/css; charset=utf-8")
            .header(header::CACHE_CONTROL, "public, max-age=86400")
            .header(header::CONTENT_LENGTH, LISTING_CSS.len().to_string());
        let body = if is_head {
            Body::empty()
        } else {
            Body::from(LISTING_CSS)
        };
        return builder.body(body).unwrap();
    }

    // 与 Python translate_path 相同的思路：路径先百分号解码，再逐段丢弃可疑片段。
    let raw_path = uri.path();
    let decoded = match percent_decode_str(raw_path).decode_utf8() {
        Ok(d) => d.into_owned(),
        Err(_) => {
            return error_page(
                StatusCode::BAD_REQUEST,
                "Bad request",
                "Bad request syntax or unsupported method",
                is_head,
            )
        }
    };
    // 按当前目录优先、旧目录其次的顺序解析：切换目录后已开始的播放仍能取到 Range。
    let mut resolved = None;
    for state in st.dirs.snapshot() {
        let candidate = join_under(&state.root, &decoded);
        let canon = match tokio::fs::canonicalize(&candidate).await {
            Ok(c) => c,
            Err(e) => {
                if e.kind() != ErrorKind::NotFound {
                    debug!(path = %candidate.display(), err = %e, "canonicalize failed");
                }
                continue;
            }
        };
        // 比 Python 版更严格：符号链接指向根目录之外也拒绝。
        if canon.starts_with(state.root_canon.as_path()) {
            resolved = Some((state, canon));
            break;
        }
        warn!(path = %canon.display(), root = %state.root_canon.display(), "拒绝越界路径");
    }
    let Some((state, canon)) = resolved else {
        return file_not_found(is_head);
    };
    let md = match tokio::fs::metadata(&canon).await {
        Ok(m) => m,
        Err(_) => return file_not_found(is_head),
    };

    if md.is_dir() {
        if !raw_path.ends_with('/') {
            let mut loc = raw_path.to_string();
            loc.push('/');
            if let Some(q) = uri.query() {
                loc.push('?');
                loc.push_str(q);
            }
            return Response::builder()
                .status(StatusCode::MOVED_PERMANENTLY)
                .header(header::LOCATION, loc)
                .header(header::CONTENT_LENGTH, "0")
                .body(Body::empty())
                .unwrap();
        }
        for index in ["index.html", "index.htm"] {
            let p = canon.join(index);
            // 索引文件本身可能是符号链接：规范化后必须再次校验越界，不能沿用目录的校验结果。
            let p_canon = match tokio::fs::canonicalize(&p).await {
                Ok(c) => c,
                Err(_) => continue,
            };
            if !p_canon.starts_with(state.root_canon.as_path()) {
                warn!(path = %p_canon.display(), root = %state.root_canon.display(), "拒绝越界索引文件");
                return file_not_found(is_head);
            }
            if let Ok(m) = tokio::fs::metadata(&p_canon).await {
                if m.is_file() {
                    return serve_file_or_player(&p_canon, uri, headers, is_head).await;
                }
            }
        }
        return serve_listing(st, &state, &canon, uri, is_head).await;
    }

    serve_file_or_player(&canon, uri, headers, is_head).await
}

/// Python translate_path：丢掉空段 / "." / ".." / 含分隔符或盘符的片段。
fn join_under(root: &Path, decoded: &str) -> PathBuf {
    let mut p = root.to_path_buf();
    for comp in decoded.split('/') {
        if comp.is_empty() || comp == "." || comp == ".." {
            continue;
        }
        if comp.contains('\\') || comp.contains(':') || comp.contains('\0') {
            continue;
        }
        p.push(comp);
    }
    p
}

async fn serve_file_or_player(
    path: &Path,
    uri: &Uri,
    headers: &HeaderMap,
    is_head: bool,
) -> Response {
    let ext = path
        .extension()
        .map(|e| e.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default();
    let raw = query_get(uri.query(), "raw").as_deref() == Some("1");
    if listing::is_video_ext(&ext) && !raw {
        return html_static(PLAYER_HTML, is_head);
    }
    serve_file(path, headers, is_head).await
}

async fn serve_file(path: &Path, headers: &HeaderMap, is_head: bool) -> Response {
    // 打开 + fstat 放阻塞线程池，避免慢盘卡住 reactor。
    let p = path.to_path_buf();
    let opened = tokio::task::spawn_blocking(
        move || -> std::io::Result<(std::fs::File, std::fs::Metadata)> {
            let f = std::fs::File::open(&p)?;
            let md = f.metadata()?;
            Ok((f, md))
        },
    )
    .await;

    let (file, md) = match opened {
        Ok(Ok(v)) => v,
        Ok(Err(e)) => {
            if e.kind() != ErrorKind::NotFound {
                warn!(path = %path.display(), err = %e, "打开文件失败");
            }
            return file_not_found(is_head);
        }
        Err(e) => {
            warn!(path = %path.display(), err = %e, "文件任务失败");
            return error_page(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Internal server error",
                "Server got itself in trouble",
                is_head,
            );
        }
    };

    let size = md.len();
    let mtime = md.modified().unwrap_or(UNIX_EPOCH);
    let (mtime_secs, mtime_ns) = match mtime.duration_since(UNIX_EPOCH) {
        Ok(d) => (d.as_secs() as i64, d.as_nanos()),
        Err(_) => (0, 0),
    };
    // 家庭单用户场景：大小 + 修改时间低 48 位已足够标识版本，省掉每次请求的 FFI 调用。
    let etag = format!("\"{:x}-{:x}\"", size, mtime_ns & 0xFFFF_FFFF_FFFF);
    let last_mod = httpdate::fmt_http_date(mtime);

    let range = headers.get(header::RANGE).and_then(|v| v.to_str().ok());

    // 关键：带 Range 的请求绝不能回 304（VLC/ffmpeg 拖动时会同时带 If-None-Match）。
    if range.is_none() && not_modified(headers, &etag, mtime_secs) {
        return Response::builder()
            .status(StatusCode::NOT_MODIFIED)
            .header(header::ETAG, &etag)
            .header(header::LAST_MODIFIED, &last_mod)
            .header(header::CACHE_CONTROL, "public, max-age=3600")
            .body(Body::empty())
            .unwrap();
    }

    let mut status = StatusCode::OK;
    let mut start = 0u64;
    let mut end = size.saturating_sub(1);

    if let Some(rng) = range {
        let usable = match headers.get(header::IF_RANGE).and_then(|v| v.to_str().ok()) {
            Some(v) if !if_range_matches(v, &etag, mtime_secs) => None,
            _ => Some(rng),
        };
        if let Some(rng) = usable {
            match parse_range(rng, size) {
                RangeOutcome::Ignore => {}
                RangeOutcome::Unsatisfiable => {
                    return Response::builder()
                        .status(StatusCode::RANGE_NOT_SATISFIABLE)
                        .header(header::CONTENT_RANGE, format!("bytes */{}", size))
                        .header(header::CONTENT_LENGTH, "0")
                        .body(Body::empty())
                        .unwrap();
                }
                RangeOutcome::Partial(s, e) => {
                    status = StatusCode::PARTIAL_CONTENT;
                    start = s;
                    end = e;
                }
            }
        }
    }

    let length = if size == 0 { 0 } else { end - start + 1 };

    let mut builder = Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, content_type(&path.to_string_lossy()))
        .header(header::ACCEPT_RANGES, "bytes")
        .header(header::ETAG, &etag)
        .header(header::LAST_MODIFIED, &last_mod)
        .header(header::CACHE_CONTROL, "public, max-age=3600");
    if status == StatusCode::PARTIAL_CONTENT {
        builder = builder.header(
            header::CONTENT_RANGE,
            format!("bytes {}-{}/{}", start, end, size),
        );
    }
    builder = builder.header(header::CONTENT_LENGTH, length.to_string());

    if is_head || length == 0 {
        return builder.body(Body::empty()).unwrap();
    }

    let mut f = tokio::fs::File::from_std(file);
    if start > 0 {
        if let Err(e) = f.seek(SeekFrom::Start(start)).await {
            warn!(path = %path.display(), err = %e, "seek 失败");
            return error_page(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Internal server error",
                "Server got itself in trouble",
                false,
            );
        }
    }
    let stream = ReaderStream::with_capacity(f.take(length), CHUNK);
    builder.body(Body::from_stream(stream)).unwrap()
}

/// 单关键词的跳字匹配：字符按序出现即可，不要求连续（如「中文特殊」匹配「中文 文件名 特殊.mp4」）。
fn subsequence_match(name: &str, needle: &str) -> bool {
    let mut it = name.chars();
    needle.chars().all(|c| it.any(|h| h == c))
}

/// 由目录项元数据构造列表条目；默认模式下过滤掉非视频文件。
fn make_entry(name: String, md: std::fs::Metadata, videos_only: bool) -> Option<Entry> {
    let is_dir = md.is_dir();
    let video = !is_dir && listing::is_video_name(&name);
    if videos_only && !is_dir && !video {
        return None;
    }
    Some(Entry {
        is_dir,
        size: if is_dir { 0 } else { md.len() },
        mtime: md.modified().unwrap_or(UNIX_EPOCH),
        video,
        name,
    })
}

async fn serve_listing(
    st: &AppState,
    state: &DirState,
    dir: &Path,
    uri: &Uri,
    is_head: bool,
) -> Response {
    let params = Params::from_query(uri.query());
    // 多个关键词按空白拆分（含全角空格），全部命中才显示；单关键词额外支持跳字匹配。
    let needles: Vec<String> = params
        .search
        .split_whitespace()
        .map(str::to_lowercase)
        .collect();
    let mut entries: Vec<Entry> = Vec::new();
    if needles.is_empty() {
        // 普通浏览：只列当前目录。
        let mut rd = match tokio::fs::read_dir(dir).await {
            Ok(r) => r,
            Err(e) => {
                warn!(dir = %dir.display(), err = %e, "read_dir 失败");
                return error_page(
                    StatusCode::NOT_FOUND,
                    "目录不存在",
                    "Nothing matches the given URI",
                    is_head,
                );
            }
        };
        loop {
            let next = match rd.next_entry().await {
                Ok(Some(e)) => e,
                Ok(None) => break,
                Err(e) => {
                    warn!(dir = %dir.display(), err = %e, "遍历目录中断");
                    break;
                }
            };
            let name = next.file_name().to_string_lossy().into_owned();
            if name.starts_with('.') && name != ".well-known" {
                continue;
            }
            // 复用目录枚举自带的元数据，避免每个条目额外一次 stat 系统调用。
            let Ok(md) = next.metadata().await else {
                continue;
            };
            if let Some(entry) = make_entry(name, md, st.videos_only) {
                entries.push(entry);
            }
        }
    } else {
        // 搜索：递归当前目录及所有子目录；跳过符号链接，避免跟随到共享目录之外。
        const MAX_DEPTH: usize = 32;
        let mut stack: Vec<(PathBuf, usize)> = vec![(dir.to_path_buf(), 0)];
        while let Some((cur, depth)) = stack.pop() {
            if depth > MAX_DEPTH {
                continue;
            }
            let Ok(mut rd) = tokio::fs::read_dir(&cur).await else {
                continue;
            };
            while let Ok(Some(e)) = rd.next_entry().await {
                let name = e.file_name().to_string_lossy().into_owned();
                if name.starts_with('.') && name != ".well-known" {
                    continue;
                }
                let Ok(ft) = e.file_type().await else {
                    continue;
                };
                if ft.is_symlink() {
                    continue;
                }
                if ft.is_dir() {
                    // 先入栈再判断匹配：目录名不命中时，里面的视频仍要能搜到。
                    stack.push((e.path(), depth + 1));
                }
                let rel = rel_path(&cur, dir);
                let shown = if rel.is_empty() {
                    name
                } else {
                    format!("{}/{}", rel, name)
                };
                let lower = shown.to_lowercase();
                let hit = if needles.len() == 1 {
                    lower.contains(needles[0].as_str()) || subsequence_match(&lower, &needles[0])
                } else {
                    needles.iter().all(|n| lower.contains(n.as_str()))
                };
                if !hit {
                    continue;
                }
                let Ok(md) = e.metadata().await else { continue };
                if let Some(entry) = make_entry(shown, md, st.videos_only) {
                    entries.push(entry);
                }
            }
        }
    }
    listing::sort_entries(&mut entries, &params);
    let total = entries.len();
    if st.max_entries > 0 && entries.len() > st.max_entries {
        entries.truncate(st.max_entries);
    }

    let rel = rel_path(dir, &state.root_canon);
    let mut base = uri.path().to_string();
    if !base.ends_with('/') {
        base.push('/');
    }
    let html = listing::render(
        &state.root.display().to_string(),
        &rel,
        &base,
        &params,
        &entries,
        total,
        st.videos_only,
    );
    debug!(dir = %dir.display(), entries = entries.len(), "目录页已生成");
    html_page(&html, is_head)
}

fn rel_path(canon: &Path, root: &Path) -> String {
    let rel = canon.strip_prefix(root).unwrap_or(Path::new(""));
    rel.components()
        .map(|c| c.as_os_str().to_string_lossy().into_owned())
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join("/")
}

/// 静态 HTML：编译期内嵌、永不变化，用 from_static 零复制，并让浏览器长缓存。
fn html_static(body: &'static str, is_head: bool) -> Response {
    let out = if is_head {
        Body::empty()
    } else {
        Body::from(body)
    };
    Response::builder()
        .status(StatusCode::OK)
        .header(header::CONTENT_TYPE, "text/html; charset=utf-8")
        .header(header::CACHE_CONTROL, "public, max-age=3600")
        .header(header::CONTENT_LENGTH, body.len().to_string())
        .body(out)
        .unwrap()
}

fn html_page(body: &str, is_head: bool) -> Response {
    let out = if is_head {
        Body::empty()
    } else {
        Body::from(body.to_string())
    };
    Response::builder()
        .status(StatusCode::OK)
        .header(header::CONTENT_TYPE, "text/html; charset=utf-8")
        .header(header::CACHE_CONTROL, "no-cache")
        .header(header::CONTENT_LENGTH, body.len().to_string())
        .body(out)
        .unwrap()
}

fn file_not_found(is_head: bool) -> Response {
    error_page(
        StatusCode::NOT_FOUND,
        "File not found",
        "Nothing matches the given URI",
        is_head,
    )
}

fn error_page(code: StatusCode, message: &str, explain: &str, is_head: bool) -> Response {
    // 与 CPython BaseHTTPRequestHandler.error_message_format 逐字节一致，方便新旧对比。
    let body = format!(
        "<!DOCTYPE HTML>\n<html lang=\"en\">\n    <head>\n        <meta charset=\"utf-8\">\n\
         \x20       <title>Error response</title>\n    </head>\n    <body>\n\
         \x20       <h1>Error response</h1>\n        <p>Error code: {}</p>\n\
         \x20       <p>Message: {}.</p>\n\
         \x20       <p>Error code explanation: {} - {}.</p>\n    </body>\n</html>\n",
        code.as_u16(),
        html_escape(message),
        code.as_u16(),
        html_escape(explain)
    );
    let out = if is_head {
        Body::empty()
    } else {
        Body::from(body.clone())
    };
    Response::builder()
        .status(code)
        .header(header::CONTENT_TYPE, "text/html;charset=utf-8")
        .header(header::CONTENT_LENGTH, body.len().to_string())
        .body(out)
        .unwrap()
}

// ---------- 条件请求 ----------

/// RFC 9110：ETag 优先于时间；If-None-Match 支持 `*` 与弱标签。
fn not_modified(headers: &HeaderMap, etag: &str, mtime_secs: i64) -> bool {
    if let Some(v) = headers
        .get(header::IF_NONE_MATCH)
        .and_then(|v| v.to_str().ok())
    {
        let weak = format!("W/{}", etag);
        return v
            .split(',')
            .map(|t| t.trim())
            .any(|t| t == "*" || t == etag || t == weak);
    }
    if let Some(v) = headers
        .get(header::IF_MODIFIED_SINCE)
        .and_then(|v| v.to_str().ok())
    {
        if let Some(since) = http_date_secs(v) {
            return mtime_secs <= since;
        }
    }
    false
}

/// If-Range 既可能是 ETag，也可能是日期。
fn if_range_matches(value: &str, etag: &str, mtime_secs: i64) -> bool {
    let v = value.trim();
    if v.starts_with('"') || v.starts_with("W/") {
        return v == etag;
    }
    match http_date_secs(v) {
        Some(when) => mtime_secs <= when,
        None => false,
    }
}

fn http_date_secs(v: &str) -> Option<i64> {
    let t = httpdate::parse_http_date(v).ok()?;
    match t.duration_since(UNIX_EPOCH) {
        Ok(d) => Some(d.as_secs() as i64),
        Err(_) => Some(0),
    }
}

// ---------- Range ----------

#[derive(Debug, PartialEq, Eq)]
pub enum RangeOutcome {
    /// 按 RFC 允许忽略 Range，回整个文件（多段 / 无法解析）
    Ignore,
    /// 回 416
    Unsatisfiable,
    /// 206
    Partial(u64, u64),
}

/// 与 Python `parse_range` 逐条对齐：
/// - `bytes=a-b` 普通区间，b 超出自动夹到文件末尾
/// - `bytes=a-` 到末尾
/// - `bytes=-N` 最后 N 字节（RFC 9110）
/// - 起点 >= 文件大小 / 结尾 < 起点 -> 416
/// - 多段（逗号）或任何解析不了的写法 -> 忽略 Range，回 200 整个文件
pub fn parse_range(rng: &str, size: u64) -> RangeOutcome {
    let t = rng.trim();
    let Some(rest) = t.strip_prefix("bytes=") else {
        return RangeOutcome::Ignore;
    };
    let mut it = rest.split('-');
    let (Some(first), Some(second), None) = (it.next(), it.next(), it.next()) else {
        return RangeOutcome::Ignore;
    };
    if !first.chars().all(|c| c.is_ascii_digit()) || !second.chars().all(|c| c.is_ascii_digit()) {
        return RangeOutcome::Ignore;
    }
    if first.is_empty() && second.is_empty() {
        return RangeOutcome::Ignore;
    }

    if first.is_empty() {
        // 后缀形式：最后 N 字节
        let n: u128 = second.parse().unwrap_or(u128::MAX);
        if n == 0 || size == 0 {
            return RangeOutcome::Unsatisfiable;
        }
        let n = n.min(u64::MAX as u128) as u64;
        return RangeOutcome::Partial(size.saturating_sub(n), size - 1);
    }

    let start_u128: u128 = first.parse().unwrap_or(u128::MAX);
    if start_u128 >= size as u128 {
        return RangeOutcome::Unsatisfiable;
    }
    let start = start_u128 as u64;

    let end = if second.is_empty() {
        size - 1
    } else {
        let e: u128 = second.parse().unwrap_or(u128::MAX);
        if e < start as u128 {
            return RangeOutcome::Unsatisfiable;
        }
        e.min(size as u128 - 1) as u64
    };
    if end < start {
        return RangeOutcome::Unsatisfiable;
    }
    RangeOutcome::Partial(start, end)
}
