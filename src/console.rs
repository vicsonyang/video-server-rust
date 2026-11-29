//! CMD 控制台：服务运行期间接收 dir / status / help / exit 命令。
//! stdin 由独立线程阻塞读取，经 channel 交给异步任务处理；
//! 访问日志写入文件，不打印到本窗口，命令与日志互不干扰。

use std::io::{self, BufRead, Write};
use std::path::PathBuf;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use tokio::sync::mpsc;

use crate::serve::{validate_dir, DirState, SharedDirs};

const PROMPT: &str = "video> ";

/// 控制台输出与日志输出共用的串行锁。
#[derive(Clone)]
pub struct Output(Arc<Mutex<()>>);

impl Output {
    pub fn new() -> Self {
        Self(Arc::new(Mutex::new(())))
    }

    fn lock(&self) -> MutexGuard<'_, ()> {
        self.0.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn println(&self, line: &str) {
        let _g = self.lock();
        println!("{}", line);
        let _ = io::stdout().flush();
    }

    pub fn prompt(&self) {
        let _g = self.lock();
        print!("{}", PROMPT);
        let _ = io::stdout().flush();
    }
}

pub struct ConsoleCtx {
    pub out: Output,
    pub dirs: Arc<SharedDirs>,
    pub addr: String,
    pub token_enabled: bool,
    pub started: Instant,
    pub shutdown: mpsc::UnboundedSender<()>,
}

/// 启动 stdin 读取线程与命令处理异步任务。
pub fn spawn(ctx: ConsoleCtx) {
    let (tx, mut rx) = mpsc::unbounded_channel::<String>();
    std::thread::Builder::new()
        .name("console-reader".into())
        .spawn(move || {
            let stdin = io::stdin();
            for line in stdin.lock().lines() {
                match line {
                    Ok(s) => {
                        if tx.send(s).is_err() {
                            break;
                        }
                    }
                    Err(_) => break,
                }
            }
        })
        .expect("无法启动控制台读取线程");

    tokio::spawn(async move { run(ctx, &mut rx).await });
}

async fn run(ctx: ConsoleCtx, rx: &mut mpsc::UnboundedReceiver<String>) {
    let out = ctx.out.clone();
    out.println("命令: dir 切换目录 | status 状态 | help 帮助 | exit 停止服务");
    out.prompt();

    loop {
        let Some(line) = rx.recv().await else {
            break;
        };
        let trimmed = line.trim();
        let word = trimmed.split_whitespace().next().unwrap_or("");
        let cmd = word.to_ascii_lowercase();
        // 支持 `dir D:\Movies` 同行写法；没有参数时再进入两步式提问。
        let inline_arg = trimmed[word.len()..].trim();
        match cmd.as_str() {
            "help" | "?" => {
                out.println("dir [路径] 切换视频根目录（省略路径时会提示输入）");
                out.println("status 显示当前视频目录与服务状态");
                out.println("help   显示本帮助");
                out.println("exit   正常关闭 HTTP 服务");
            }
            "status" => {
                let current = ctx.dirs.current();
                let secs = ctx.started.elapsed().as_secs();
                out.println(&format!("当前视频目录: {}", current.root.display()));
                out.println(&format!("监听地址:     {}", ctx.addr));
                out.println(&format!(
                    "运行状态:     正常（已运行 {} 分 {} 秒）",
                    secs / 60,
                    secs % 60
                ));
                out.println(&format!(
                    "访问控制:     {}",
                    if ctx.token_enabled {
                        "已启用 token"
                    } else {
                        "无"
                    }
                ));
                out.println(&format!(
                    "保留旧目录:   {} 个（供在途播放）",
                    ctx.dirs.len().saturating_sub(1)
                ));
            }
            "dir" => {
                if !inline_arg.is_empty() {
                    switch_dir(&ctx, &out, inline_arg);
                } else {
                    out.println("请输入新的视频根目录绝对路径（直接回车取消）:");
                    out.prompt();
                    let raw = match tokio::time::timeout(Duration::from_secs(60), rx.recv()).await {
                        Ok(Some(s)) => s,
                        Ok(None) => break,
                        Err(_) => {
                            out.println("输入超时，已取消，目录未变。");
                            out.prompt();
                            continue;
                        }
                    };
                    switch_dir(&ctx, &out, &raw);
                }
            }
            "exit" | "quit" => {
                out.println("正在停止服务...");
                let _ = ctx.shutdown.send(());
                break;
            }
            "" => {}
            other => out.println(&format!("未知命令: {}（输入 help 查看可用命令）", other)),
        }
        out.prompt();
    }
}

/// 校验并切换目录；失败时保留原目录并打印原因。
fn switch_dir(ctx: &ConsoleCtx, out: &Output, raw: &str) {
    let raw = raw.trim().trim_matches(['"', '\'']);
    if raw.is_empty() {
        out.println("已取消，目录未变。");
        return;
    }
    let path = PathBuf::from(raw);
    if !path.is_absolute() {
        out.println("切换失败，保留原目录: 请输入绝对路径（例如 D:\\Movies）");
        return;
    }
    match validate_dir(&path) {
        Ok((root, canon)) => {
            ctx.dirs.switch(DirState::new(root, canon));
            out.println(&format!("已切换视频目录: {}", path.display()));
        }
        Err(e) => out.println(&format!("切换失败，保留原目录: {}", e)),
    }
}
