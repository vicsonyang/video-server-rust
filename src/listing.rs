//! 目录列表页：与 Python 版逐字对齐的 HTML 结构、搜索 / 排序 / 大小 / 修改时间。

use std::time::{SystemTime, UNIX_EPOCH};

use chrono::{DateTime, Datelike, Local};

use crate::util::{html_escape, human_size, quote_component};

pub const VIDEO_EXTS: &[&str] = &[
    "mp4", "m4v", "mkv", "webm", "mov", "avi", "flv", "ts", "wmv", "mpg", "mpeg", "3gp", "ogv",
    "rmvb", "m2ts",
];

pub fn is_video_ext(ext: &str) -> bool {
    VIDEO_EXTS.contains(&ext)
}

pub fn is_video_name(name: &str) -> bool {
    match name.rsplit_once('.') {
        Some((_, ext)) => is_video_ext(&ext.to_ascii_lowercase()),
        None => false,
    }
}

#[derive(Debug, Clone)]
pub struct Entry {
    pub name: String,
    pub is_dir: bool,
    pub size: u64,
    pub mtime: SystemTime,
    pub video: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Order {
    Name,
    Size,
    Time,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Direction {
    Asc,
    Desc,
}

pub struct Params {
    pub search: String,
    pub order: Order,
    pub direction: Direction,
}

impl Params {
    /// 与 Python `_listing_params` 完全一致的默认值与校验。
    pub fn from_query(query: Option<&str>) -> Self {
        // 只解析一次查询串；原先 s/o/d 各解析一遍，重复分配。
        let q = crate::util::query_params(query);
        let get = |key: &str| q.iter().find(|(k, _)| k == key).map(|(_, v)| v.as_str());
        let search = get("s").unwrap_or_default().trim().to_string();
        let order = match get("o").unwrap_or_default() {
            "size" => Order::Size,
            "time" => Order::Time,
            _ => Order::Name,
        };
        let direction = match get("d").unwrap_or_default() {
            "asc" => Direction::Asc,
            "desc" => Direction::Desc,
            _ => {
                if matches!(order, Order::Size | Order::Time) {
                    Direction::Desc
                } else {
                    Direction::Asc
                }
            }
        };
        Self {
            search,
            order,
            direction,
        }
    }

    fn order_str(&self) -> &'static str {
        match self.order {
            Order::Name => "name",
            Order::Size => "size",
            Order::Time => "time",
        }
    }

    fn dir_str(&self) -> &'static str {
        match self.direction {
            Direction::Asc => "asc",
            Direction::Desc => "desc",
        }
    }
}

/// 带缓存 key 的排序：key 每个条目只计算一次，避免 O(n log n) 次重复分配。
/// 用 Reverse 表达降序，保持与原先 `ord.reverse()` 一致的稳定排序语义。
fn sort_cached<K: Ord, F: Fn(&Entry) -> K>(entries: &mut [Entry], key: F, desc: bool) {
    if desc {
        entries.sort_by_cached_key(|e| std::cmp::Reverse(key(e)));
    } else {
        entries.sort_by_cached_key(key);
    }
}

/// 排序规则：先按所选列（目录与文件混排），再稳定地把目录顶到最前面。
pub fn sort_entries(entries: &mut [Entry], params: &Params) {
    let desc = params.direction == Direction::Desc;
    match params.order {
        Order::Name => sort_cached(entries, |e| e.name.to_lowercase(), desc),
        // Python 的 key 是 (not is_dir, size)：目录（not dir = 0）在前
        Order::Size => sort_cached(entries, |e| (!e.is_dir, e.size), desc),
        Order::Time => sort_cached(entries, |e| (!e.is_dir, e.mtime), desc),
    }
    entries.sort_by_key(|e| !e.is_dir);
}

fn sort_link(col: &str, label: &str, params: &Params) -> String {
    let (next_dir, arrow) = if params.order_str() == col {
        let next = if params.direction == Direction::Asc {
            "desc"
        } else {
            "asc"
        };
        let arrow = if params.direction == Direction::Asc {
            " ↑"
        } else {
            " ↓"
        };
        (next, arrow)
    } else if col == "size" || col == "time" {
        ("desc", "")
    } else {
        ("asc", "")
    };

    let mut qs = Vec::new();
    if !params.search.is_empty() {
        qs.push(format!("s={}", quote_component(&params.search)));
    }
    qs.push(format!("o={}", col));
    qs.push(format!("d={}", next_dir));
    let cls = if params.order_str() == col {
        " class=\"on\""
    } else {
        ""
    };
    format!(
        "<a href=\"?{}\"{}>{}{}</a>",
        qs.join("&amp;"),
        cls,
        html_escape(label),
        arrow
    )
}

fn fmt_when(t: SystemTime, this_year: i32) -> String {
    let secs = match t.duration_since(UNIX_EPOCH) {
        Ok(d) => d.as_secs() as i64,
        Err(_) => return "—".to_string(),
    };
    let Some(utc) = DateTime::from_timestamp(secs, 0) else {
        return "—".to_string();
    };
    let dt = utc.with_timezone(&Local);
    if dt.year() == this_year {
        dt.format("%m-%d %H:%M").to_string()
    } else {
        dt.format("%Y-%m-%d").to_string()
    }
}

/// 相对路径按段编码，保留 '/' 作为路径分隔符（搜索结果含子目录路径）。
fn quote_path(path: &str) -> String {
    path.split('/')
        .map(quote_component)
        .collect::<Vec<_>>()
        .join("/")
}

/// `rel` 为空表示根目录。
pub fn render(
    root_display: &str,
    rel: &str,
    base_url: &str,
    params: &Params,
    entries: &[Entry],
    total: usize,
    videos_only: bool,
) -> String {
    use std::fmt::Write as _;

    let root_name = root_display
        .trim_end_matches(['\\', '/'])
        .rsplit(['\\', '/'])
        .next()
        .filter(|s| !s.is_empty())
        .unwrap_or("共享目录");
    let title = if rel.is_empty() { "共享目录" } else { rel };
    let h1 = if rel.is_empty() { root_name } else { rel };

    let mut crumb = String::from("<a href=\"/\">共享目录</a>");
    if !rel.is_empty() {
        let mut acc = String::new();
        for part in rel.split('/').filter(|p| !p.is_empty()) {
            acc.push_str(&quote_component(part));
            acc.push('/');
            let _ = write!(crumb, " / <a href=\"/{}\">{}</a>", acc, html_escape(part));
        }
    }

    let mut out = String::with_capacity(8192);
    out.push_str("<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n");
    out.push_str("<meta charset=\"utf-8\">\n");
    out.push_str(
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, viewport-fit=cover\">\n",
    );
    out.push_str("<meta name=\"color-scheme\" content=\"light dark\">\n");
    out.push_str(&format!("<title>{}</title>\n", html_escape(title)));
    out.push_str("<link rel=\"stylesheet\" href=\"/_static/listing.css\">\n</head>\n<body>\n");
    out.push_str(&format!("<h1>{}</h1>\n", html_escape(h1)));
    out.push_str(&format!("<div class=\"crumb\">{}</div>\n", crumb));
    out.push_str(&format!(
        "<form method=\"get\" action=\"{}\">",
        html_escape(base_url)
    ));
    out.push_str(&format!(
        "<input type=\"search\" name=\"s\" value=\"{}\" placeholder=\"搜索当前目录及子目录（空格分隔多个词）…\" \
         enterkeyhint=\"search\" autocomplete=\"off\" autofocus>",
        html_escape(&params.search)
    ));
    out.push_str(&format!(
        "<input type=\"hidden\" name=\"o\" value=\"{}\">",
        params.order_str()
    ));
    out.push_str(&format!(
        "<input type=\"hidden\" name=\"d\" value=\"{}\">",
        params.dir_str()
    ));
    out.push_str("<button type=\"submit\">搜索</button></form>\n");

    out.push_str("<table>\n<thead><tr>");
    out.push_str(&format!(
        "<th class=\"s-name\">{}</th>",
        sort_link("name", "名称", params)
    ));
    out.push_str(&format!(
        "<th class=\"s-size\">{}</th>",
        sort_link("size", "大小", params)
    ));
    out.push_str(&format!(
        "<th class=\"s-time\">{}</th>",
        sort_link("time", "修改时间", params)
    ));
    out.push_str("</tr></thead>\n<tbody>\n");

    if !rel.is_empty() && params.search.is_empty() {
        out.push_str(
            "<tr><td class=\"s-name\"><span class=\"ic\">↩</span>\
             <a href=\"../\">上一级</a></td>\
             <td class=\"s-size\">—</td><td class=\"s-time\">—</td></tr>\n",
        );
    }

    let this_year = Local::now().year();
    for e in entries {
        let (icon, shown, href) = if e.is_dir {
            (
                "📁",
                format!("{}/", e.name),
                format!("{}/", quote_path(&e.name)),
            )
        } else if e.video {
            ("🎬", e.name.clone(), quote_path(&e.name))
        } else {
            ("📄", e.name.clone(), quote_path(&e.name))
        };
        let size = if e.is_dir {
            "—".to_string()
        } else {
            human_size(e.size)
        };
        let _ = writeln!(
            out,
            "<tr><td class=\"s-name\"><span class=\"ic\">{}</span><a href=\"{}\">{}</a></td>\
             <td class=\"s-size\">{}</td><td class=\"s-time\">{}</td></tr>",
            icon,
            html_escape(&href),
            html_escape(&shown),
            size,
            fmt_when(e.mtime, this_year)
        );
    }

    if entries.is_empty() {
        let msg = if params.search.is_empty() {
            "这个目录是空的".to_string()
        } else {
            format!(
                "没有匹配「{}」的条目（已搜索当前目录及所有子目录）",
                params.search
            )
        };
        out.push_str(&format!(
            "<tr><td colspan=\"3\" class=\"empty\">{}</td></tr>\n",
            html_escape(&msg)
        ));
    }

    out.push_str("</tbody>\n</table>\n");
    let mut foot = if total > entries.len() {
        format!(
            "共 {} 项，仅显示前 {} 项（可调高 --max-entries）",
            total,
            entries.len()
        )
    } else {
        format!("共 {} 项", entries.len())
    };
    if videos_only {
        foot.push_str("（已隐藏非视频文件）");
    }
    if !params.search.is_empty() {
        foot.push_str(&format!(
            "（已按「{}」递归搜索当前目录及子目录）",
            html_escape(&params.search)
        ));
    }
    out.push_str(&format!(
        "<div class=\"foot\">{}<br>点视频文件名即可播放（长按画面快进，播放键两侧 ±5 秒）</div>\n",
        foot
    ));
    out.push_str("</body>\n</html>\n");
    out
}
