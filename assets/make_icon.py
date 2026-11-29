#!/usr/bin/env python3
"""生成桌面快捷方式用的 .ico（纯标准库，不依赖 PIL）。

画一个圆角深蓝方块 + 白色播放三角，多尺寸各画一遍（16/32/48/64/128/256），
每档 4 倍超采样再降采样，保证 16px 下也清晰。

用法: python make_icon.py <输出.ico>
"""
import struct
import sys
import zlib

BG = (47, 111, 237)      # 与目录页强调色一致 #2f6fed
FG = (255, 255, 255)
SIZES = [16, 32, 48, 64, 128, 256]
SS = 4                   # 超采样倍数


def rounded_rect_hit(x, y, w, h, r):
    """判断点是否落在圆角矩形内。"""
    if x < 0 or y < 0 or x >= w or y >= h:
        return False
    # 四角用圆判断
    cx = min(max(x, r), w - r)
    cy = min(max(y, r), h - r)
    dx, dy = x - cx, y - cy
    return dx * dx + dy * dy <= r * r or (r <= x < w - r) or (r <= y < h - r)


def triangle_hit(x, y, w, h):
    """播放三角：顶点朝右，等腰。"""
    # 三角形包围盒
    left = w * 0.32
    right = w * 0.74
    top = h * 0.24
    bottom = h * 0.76
    if x < left or x > right or y < top or y > bottom:
        return False
    # 从顶点向左，允许的半高随 x 线性增大
    t = (x - left) / (right - left)          # 0 在左(底边) 1 在右(顶点)
    half = (bottom - top) / 2 * (1 - t)
    mid = (top + bottom) / 2
    return abs(y - mid) <= half


def render(size):
    """返回 RGBA 字节串（size x size）。"""
    big = size * SS
    r = big * 0.22
    # 先在大图上算，再降采样
    acc = [[[0, 0, 0, 0] for _ in range(size)] for _ in range(size)]
    for by in range(big):
        row = acc[by // SS]
        for bx in range(big):
            # 命中测试必须用大图坐标；只有累加器索引用降采样坐标
            if not rounded_rect_hit(bx, by, big, big, r):
                continue
            color = FG if triangle_hit(bx, by, big, big) else BG
            a = row[bx // SS]
            a[0] += color[0]
            a[1] += color[1]
            a[2] += color[2]
            a[3] += 255
    out = bytearray()
    n = SS * SS
    for row in acc:
        for px in row:
            if px[3] == 0:
                out += bytes((0, 0, 0, 0))
            else:
                out += bytes((px[0] // n, px[1] // n, px[2] // n, px[3] // n))
    return bytes(out)


def png_bytes(w, h, rgba):
    raw = bytearray()
    stride = w * 4
    for y in range(h):
        raw.append(0)                       # filter type 0
        raw += rgba[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)   # 8bit RGBA
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else "video-server.ico"
    images = []
    for s in SIZES:
        print(f"  渲染 {s}x{s} ...", flush=True)
        images.append((s, png_bytes(s, s, render(s))))

    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    entries = b""
    offset = 6 + 16 * count
    body = b""
    for s, data in images:
        dim = 0 if s >= 256 else s
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        body += data
        offset += len(data)

    with open(out_path, "wb") as f:
        f.write(header + entries + body)
    print(f"已写入 {out_path}")


if __name__ == "__main__":
    main()
