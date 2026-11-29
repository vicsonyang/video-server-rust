#!/usr/bin/env python3
"""生成测试素材（不入库，需要时现生成）。

用法:  python tests/make_fixtures.py [输出目录，默认 ./fixtures]

需要 ffmpeg 在 PATH 里。生成内容与 tests/*.py 断言的条目名一致：
  test.mp4                         30 s / 640x360 / H.264 + AAC，约 1 MB
  中文 文件名 #1 & 特殊.mp4         同 test.mp4 的副本（测中文与 URL 特殊字符）
  .hidden.mp4                      同 test.mp4 的副本（测隐藏文件过滤）
  long-720p.mp4                    90 s / 1280x720，约 69 MB（测吞吐与拖动）
  readme.txt                       非视频文件（测默认过滤与 --all-files）
  子目录 测试/嵌套视频.mkv          同 test.mp4 的副本（测递归搜索与子目录）
  indexdir/index.html              测目录内 index.html 优先
  secret_outside.txt               放在 fixtures 的**上一级**，测路径穿越被拒

注意 secret_outside.txt 必须落在共享根目录之外，脚本按 [输出目录]/../ 写入。
"""
import os
import shutil
import subprocess
import sys

OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "fixtures")
SMALL = os.path.join(OUT, "test.mp4")
LONG = os.path.join(OUT, "long-720p.mp4")
SUBDIR = os.path.join(OUT, "子目录 测试")
INDEXDIR = os.path.join(OUT, "indexdir")
SECRET = os.path.join(os.path.dirname(OUT.rstrip("\\/")), "secret_outside.txt")


def run(cmd):
    print("+", " ".join(cmd))
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        print(p.stdout[-2000:])
        print(p.stderr[-2000:])
        sys.exit(f"ffmpeg 失败: {p.returncode}")


def main():
    if shutil.which("ffmpeg") is None:
        sys.exit("找不到 ffmpeg，请先安装并加进 PATH")
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(SUBDIR, exist_ok=True)
    os.makedirs(INDEXDIR, exist_ok=True)

    if not os.path.exists(SMALL):
        run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=30",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=30",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "32", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", SMALL,
        ])

    if not os.path.exists(LONG):
        run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25:duration=90",
            "-f", "lavfi", "-i", "sine=frequency=330:duration=90",
            "-c:v", "libx264", "-preset", "veryfast", "-b:v", "6000k",
            "-maxrate", "7000k", "-bufsize", "12M", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", LONG,
        ])

    copies = {
        os.path.join(OUT, "中文 文件名 #1 & 特殊.mp4"): SMALL,
        os.path.join(OUT, ".hidden.mp4"): SMALL,
        os.path.join(SUBDIR, "嵌套视频.mkv"): SMALL,   # 内容其实是 mp4，只为测扩展名与路径
    }
    for dst, src in copies.items():
        if not os.path.exists(dst):
            shutil.copyfile(src, dst)

    readme = os.path.join(OUT, "readme.txt")
    if not os.path.exists(readme):
        with open(readme, "w", encoding="utf-8", newline="\r\n") as f:
            f.write("plain text fixture\r\n")

    index = os.path.join(INDEXDIR, "index.html")
    if not os.path.exists(index):
        with open(index, "w", encoding="utf-8", newline="") as f:
            f.write("<html>index</html>")

    if not os.path.exists(SECRET):
        with open(SECRET, "w", encoding="utf-8", newline="") as f:
            f.write("TOP SECRET OUTSIDE ROOT")

    total = 0
    for root, _, files in os.walk(OUT):
        for n in files:
            total += os.path.getsize(os.path.join(root, n))
    print(f"\n素材目录: {OUT}")
    print(f"文件总大小: {total / 1e6:.1f} MB")
    print(f"穿越测试文件: {SECRET}")


if __name__ == "__main__":
    main()
