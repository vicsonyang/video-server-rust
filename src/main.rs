//! 启动入口：命令行参数、目录校验、监听、局域网地址横幅、Ctrl+C 优雅关闭。

mod console;
mod listing;
mod serve;
mod util;

use std::io::IsTerminal;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Instant;

use clap::Parser;
use tokio::sync::mpsc;
use tracing_subscriber::EnvFilter;

use console::{spawn as spawn_console, ConsoleCtx, Output};
use serve::{validate_dir, DirState, SharedDirs};

#[derive(Parser, Debug)]
#[command(
    name = "video-server",
    version,
    about = "局域网视频 HTTP 服务（Rust 版）：Range 拖动、内嵌播放器、中文文件名、目录搜索排序"
)]
struct Cli {
    /// 视频根目录（默认: %USERPROFILE%\Downloads）
    #[arg(value_name = "DIR")]
    dir_pos: Option<PathBuf>,

    /// 监听端口（默认 8000）
    #[arg(value_name = "PORT")]
    port_pos: Option<u16>,

    /// 视频根目录（优先于位置参数）
    #[arg(long, value_name = "DIR")]
    dir: Option<PathBuf>,

    /// 监听端口（优先于位置参数）
    #[arg(long, value_name = "PORT")]
    port: Option<u16>,

    /// 监听地址。默认 0.0.0.0（手机/局域网可直接访问）；只给本机用时传 127.0.0.1
    #[arg(long, default_value = "0.0.0.0", value_name = "ADDR")]
    bind: String,

    /// 访问令牌（可选）。设置后所有请求须带 ?t=<TOKEN> 或 Cookie: vs_token=<TOKEN>
    #[arg(long, value_name = "TOKEN")]
    token: Option<String>,

    /// 启用 Host 头校验（域名重绑定防护）。家庭局域网默认关闭；可重复传 --allow-host 加白名单
    #[arg(long)]
    strict_host: bool,

    /// 额外信任的 Host；仅在 --strict-host 时生效，可重复传
    #[arg(long = "allow-host", value_name = "HOST")]
    allowed_hosts: Vec<String>,

    /// 目录页最多展示的条目数，0 表示不限制（默认 0）
    #[arg(long, default_value_t = 0, value_name = "N")]
    max_entries: usize,

    /// 最大并发在途请求数，0 表示不限制（默认 0）
    #[arg(long, default_value_t = 0, value_name = "N")]
    max_concurrency: usize,

    /// 目录页同时列出非视频文件（默认只显示文件夹和视频文件）
    #[arg(long)]
    all_files: bool,

    /// 排障时把逐条请求的访问日志写入 exe 同目录的 video-server.log（默认不记录）
    #[arg(long)]
    debug_log: bool,
}

#[tokio::main]
async fn main() {
    util::set_console_utf8();

    let cli = Cli::parse();
    let root = cli
        .dir
        .or(cli.dir_pos)
        .or_else(default_root)
        .unwrap_or_else(|| PathBuf::from("."));
    let port = cli.port.or(cli.port_pos).unwrap_or(8000);

    if let Some(t) = cli.token.as_deref() {
        // 限定字符集：token 会写进 Cookie 与查询串，避免注入 / 编码歧义。
        if t.is_empty()
            || !t
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
        {
            eprintln!("--token 只能包含字母、数字、- 和 _，且不能为空");
            std::process::exit(1);
        }
    }
    let token_enabled = cli.token.is_some();

    let (root, root_canon) = match validate_dir(&root) {
        Ok(v) => v,
        Err(e) => {
            eprintln!("{}", e);
            std::process::exit(1);
        }
    };

    // 默认只记录告警/错误，不记录逐条访问日志；--debug-log 时才写文件，避免平时产生无用日志。
    let default_level = if cli.debug_log {
        "video_server=info"
    } else {
        "video_server=warn"
    };
    let filter =
        EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new(default_level));
    let output = Output::new();
    let log_path = log_file_path();
    if cli.debug_log {
        match std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&log_path)
        {
            Ok(file) => {
                tracing_subscriber::fmt()
                    .with_env_filter(filter)
                    .with_target(false)
                    .with_ansi(false)
                    .with_writer(Mutex::new(file))
                    .init();
            }
            Err(e) => {
                eprintln!(
                    "警告：无法写入日志文件 {}（{}），本次不记录访问日志",
                    log_path.display(),
                    e
                );
                tracing_subscriber::fmt()
                    .with_env_filter(EnvFilter::new("off"))
                    .with_writer(std::io::sink)
                    .init();
            }
        }
    } else {
        tracing_subscriber::fmt()
            .with_env_filter(filter)
            .with_target(false)
            .with_ansi(std::io::stderr().is_terminal())
            .with_writer(std::io::stderr)
            .init();
    }

    let addr = format!("{}:{}", cli.bind, port);
    let listener = match tokio::net::TcpListener::bind(&addr).await {
        Ok(l) => l,
        Err(e) => {
            eprintln!("无法监听 {}: {}", addr, e);
            if e.kind() == std::io::ErrorKind::AddrInUse {
                eprintln!("端口已被占用，请换一个端口，例如: video-server <目录> 8030");
            }
            std::process::exit(1);
        }
    };
    let local_port = listener.local_addr().map(|a| a.port()).unwrap_or(port);

    println!("{}", "=".repeat(52));
    println!("视频服务已启动 (Rust 版, 无需账号密码)");
    println!("共享目录: {}", root.display());
    println!("监听地址: {}", addr);
    println!();
    if cli.bind == "0.0.0.0" || cli.bind == "::" {
        match util::local_ip() {
            Some(ip) => println!("手机浏览器访问:  http://{}:{}", ip, local_port),
            None => println!("手机浏览器访问:  未能识别本机 IP，请用 ipconfig 查看"),
        }
    } else {
        println!("局域网访问:      未开启（需要时加 --bind 0.0.0.0，仅限可信网络）");
    }
    println!("电脑本机访问:    http://127.0.0.1:{}", local_port);
    if cli.debug_log {
        println!("访问日志:        写入 {}", log_path.display());
    }
    if token_enabled {
        println!("访问控制:        已启用 token（首次访问需带 ?t=<TOKEN>）");
    }
    println!();
    println!("播放器手势: 长按画面=快进(倍速右上角可调), 播放键两侧=±5秒");
    println!("放不出来时: 播放器会给出可复制的诊断信息(错误码/服务器响应/编码自查)");
    println!("停止服务: 在本窗口输入 exit 或按 Ctrl+C, 或关闭窗口");
    println!("{}", "=".repeat(52));

    // 保留 main 里的发送端：stdin 关闭导致控制台任务退出时不会误触发关闭。
    let (shutdown_tx, shutdown_rx) = mpsc::unbounded_channel::<()>();
    let started = Instant::now();
    let dirs = Arc::new(SharedDirs::new(DirState::new(root, root_canon)));

    let permits = if cli.max_concurrency == 0 {
        tokio::sync::Semaphore::MAX_PERMITS
    } else {
        cli.max_concurrency
    };
    let state = serve::AppState {
        dirs: dirs.clone(),
        quiet: !cli.debug_log,
        token: cli.token.map(|t| Arc::from(t.into_boxed_str())),
        strict_host: cli.strict_host,
        allowed_hosts: Arc::new(cli.allowed_hosts),
        videos_only: !cli.all_files,
        max_entries: cli.max_entries,
        inflight: Arc::new(tokio::sync::Semaphore::new(permits)),
    };
    let app = axum::Router::<serve::AppState>::new()
        .fallback(serve::handle)
        .with_state(state);

    spawn_console(ConsoleCtx {
        out: output,
        dirs,
        addr: addr.clone(),
        token_enabled,
        started,
        shutdown: shutdown_tx.clone(),
    });

    if let Err(e) = axum::serve(
        listener,
        app.into_make_service_with_connect_info::<SocketAddr>(),
    )
    .with_graceful_shutdown(shutdown_signal(shutdown_rx))
    .await
    {
        eprintln!("服务异常退出: {}", e);
        std::process::exit(1);
    }
    println!("\n已停止服务");
}

/// 日志文件放在 exe 同目录；取不到 exe 路径时退回当前目录。
fn log_file_path() -> PathBuf {
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.join("video-server.log")))
        .unwrap_or_else(|| PathBuf::from("video-server.log"))
}

fn default_root() -> Option<PathBuf> {
    let home = std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME"))?;
    let mut p = PathBuf::from(home);
    p.push("Downloads");
    Some(p)
}

async fn shutdown_signal(mut stop: mpsc::UnboundedReceiver<()>) {
    // Ctrl+C 与控制台 exit 是主通道；Windows 上额外支持 Ctrl+Break（便于自动化验证）。
    #[cfg(windows)]
    {
        let mut brk = match tokio::signal::windows::ctrl_break() {
            Ok(s) => s,
            Err(_) => {
                let _ = tokio::signal::ctrl_c().await;
                return;
            }
        };
        tokio::select! {
            _ = tokio::signal::ctrl_c() => {}
            _ = brk.recv() => {}
            _ = stop.recv() => {}
        }
    }
    #[cfg(not(windows))]
    {
        tokio::select! {
            _ = tokio::signal::ctrl_c() => {}
            _ = stop.recv() => {}
        }
    }
}
