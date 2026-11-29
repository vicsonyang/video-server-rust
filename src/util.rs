//! 通用小工具：控制台编码、本机 LAN IP、HTML/URL 转义、MIME、查询串解析、Windows 文件号。

use std::net::IpAddr;

// ---------- Windows FFI（不引入额外 crate） ----------
#[cfg(windows)]
mod win {
    #[link(name = "kernel32")]
    extern "system" {
        pub fn SetConsoleOutputCP(cp: u32) -> i32;
    }
}

/// Windows 控制台默认是 GBK 代码页，中文横幅会乱码；切成 UTF-8。
#[cfg(windows)]
pub fn set_console_utf8() {
    unsafe {
        win::SetConsoleOutputCP(65001);
    }
}

#[cfg(not(windows))]
pub fn set_console_utf8() {}

/// 取本机对外网卡的 IP（UDP connect 不真正发包，只让系统选路由），与 Python 版一致。
pub fn local_ip() -> Option<IpAddr> {
    let s = std::net::UdpSocket::bind("0.0.0.0:0").ok()?;
    s.connect("223.5.5.5:80").ok()?;
    s.local_addr().ok().map(|a| a.ip())
}

// ---------- 文本 ----------

/// 等价 Python html.escape(quote=True)：& < > " '
pub fn html_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#x27;"),
            _ => out.push(c),
        }
    }
    out
}

const HEX: &[u8; 16] = b"0123456789ABCDEF";

/// 等价 Python urllib.parse.quote(s, safe='')：保留 ALPHA / DIGIT / `_ . - ~`，其余按 UTF-8 百分号编码。
pub fn quote_component(s: &str) -> String {
    let mut out = String::with_capacity(s.len() * 3);
    for &b in s.as_bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'-' | b'~') {
            out.push(b as char);
        } else {
            out.push('%');
            out.push(HEX[(b >> 4) as usize] as char);
            out.push(HEX[(b & 0x0F) as usize] as char);
        }
    }
    out
}

/// 等价 Python 的 human_size。
pub fn human_size(n: u64) -> String {
    if n < 1024 {
        return format!("{} B", n);
    }
    let mut v = n as f64;
    for unit in ["KB", "MB", "GB", "TB"] {
        v /= 1024.0;
        if v < 1024.0 {
            return if v < 100.0 {
                format!("{:.1} {}", v, unit)
            } else {
                format!("{:.0} {}", v, unit)
            };
        }
    }
    format!("{:.0} PB", v / 1024.0)
}

/// 视频/常见文件的 Content-Type，与 Python 版 mimetypes 映射保持一致的对外类型。
pub fn content_type(path: &str) -> &'static str {
    let ext = path
        .rsplit_once('.')
        .map(|(_, e)| e.to_ascii_lowercase())
        .unwrap_or_default();
    match ext.as_str() {
        "mp4" | "m4v" => "video/mp4",
        "mkv" => "video/x-matroska",
        "webm" => "video/webm",
        "avi" => "video/x-msvideo",
        "flv" => "video/x-flv",
        "mov" => "video/quicktime",
        "ts" | "m2ts" => "video/mp2t",
        "wmv" => "video/x-ms-wmv",
        "mpg" | "mpeg" => "video/mpeg",
        "3gp" => "video/3gpp",
        "html" | "htm" => "text/html",
        "css" => "text/css",
        "js" => "text/javascript",
        "json" => "application/json",
        "txt" | "log" | "md" => "text/plain",
        "xml" => "text/xml",
        "jpg" | "jpeg" => "image/jpeg",
        "png" => "image/png",
        "gif" => "image/gif",
        "webp" => "image/webp",
        "bmp" => "image/bmp",
        "svg" => "image/svg+xml",
        "ico" => "image/vnd.microsoft.icon",
        "pdf" => "application/pdf",
        "zip" => "application/zip",
        "7z" => "application/x-7z-compressed",
        "rar" => "application/vnd.rar",
        "gz" => "application/gzip",
        "mp3" => "audio/mpeg",
        "wav" => "audio/x-wav",
        "flac" => "audio/x-flac",
        "m4a" => "audio/mp4",
        "aac" => "audio/aac",
        "opus" => "audio/opus",
        "srt" => "application/x-subrip",
        _ => "application/octet-stream",
    }
}

// ---------- 查询串 ----------

/// 等价 urllib.parse.parse_qs（保留空值、'+' 转空格、百分号解码、取第一个值）。
pub fn query_params(query: Option<&str>) -> Vec<(String, String)> {
    let Some(q) = query else {
        return Vec::new();
    };
    let mut out = Vec::new();
    for pair in q.split('&') {
        if pair.is_empty() {
            continue;
        }
        let (k, v) = match pair.split_once('=') {
            Some((k, v)) => (k, v),
            None => (pair, ""),
        };
        let k = decode_form(k);
        let v = decode_form(v);
        out.push((k, v));
    }
    out
}

fn decode_form(s: &str) -> String {
    if s.contains('+') {
        let s = s.replace('+', " ");
        percent_encoding::percent_decode_str(&s)
            .decode_utf8_lossy()
            .into_owned()
    } else {
        percent_encoding::percent_decode_str(s)
            .decode_utf8_lossy()
            .into_owned()
    }
}

/// 取查询串里某个键的第一个值（parse_qs 的 [0] 语义）。
pub fn query_get(query: Option<&str>, key: &str) -> Option<String> {
    query_params(query)
        .into_iter()
        .find(|(k, _)| k == key)
        .map(|(_, v)| v)
}
