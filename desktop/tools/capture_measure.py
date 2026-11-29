"""Захват кадра и измерение ярких пятен — без Pillow, только stdlib.

Зачем: чтобы найти астероид с ядром визуально, нужны числовые данные о том, как
он выглядит.  Скрипт снимает экран, ищет компактные пятна (кандидаты на
подсветку) и печатает их параметры: положение, площадь, яркость, цвет.

Использование:
    python capture_measure.py                 # один кадр, карта яркости
    python capture_measure.py --save out.png  # сохранить кадр
    python capture_measure.py --series 10     # 10 замеров с интервалом 1 с

Вывод пригоден для сравнения "ядро" против "обычный": важны площадь, яркость и
цвет пятна, а не картинка целиком.
"""
from __future__ import annotations

import argparse
import ctypes
import struct
import sys
import time
import zlib
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

SM_CXSCREEN = 0
SM_CYSCREEN = 1
SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def grab(x: int = 0, y: int = 0, width: int = 0, height: int = 0):
    """Снять область экрана. Возвращает (ширина, высота, bytes BGRA)."""
    if width <= 0:
        width = user32.GetSystemMetrics(SM_CXSCREEN)
    if height <= 0:
        height = user32.GetSystemMetrics(SM_CYSCREEN)

    screen = user32.GetDC(0)
    memory = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
    gdi32.SelectObject(memory, bitmap)

    gdi32.BitBlt(memory, 0, 0, width, height, screen, x, y, SRCCOPY)

    info = BITMAPINFO()
    info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    info.bmiHeader.biWidth = width
    info.bmiHeader.biHeight = -height  # сверху вниз
    info.bmiHeader.biPlanes = 1
    info.bmiHeader.biBitCount = 32
    info.bmiHeader.biCompression = 0

    buffer = ctypes.create_string_buffer(width * height * 4)
    gdi32.GetDIBits(memory, bitmap, 0, height, buffer, ctypes.byref(info), DIB_RGB_COLORS)

    gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(memory)
    user32.ReleaseDC(0, screen)
    return width, height, buffer.raw


def write_png(path: Path, width: int, height: int, bgra: bytes) -> None:
    """Записать PNG из BGRA без внешних библиотек."""
    rows = bytearray()
    stride = width * 4
    for y in range(height):
        rows.append(0)  # фильтр None
        line = bgra[y * stride : (y + 1) * stride]
        rgb = bytearray(width * 3)
        for x in range(width):
            b, g, r = line[x * 4], line[x * 4 + 1], line[x * 4 + 2]
            rgb[x * 3 : x * 3 + 3] = bytes((r, g, b))
        rows += rgb

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(rows), 6))
        + chunk(b"IEND", b"")
    )


def luma_of(bgra: bytes, width: int, x: int, y: int) -> float:
    i = (y * width + x) * 4
    b, g, r = bgra[i], bgra[i + 1], bgra[i + 2]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def analyse(width: int, height: int, bgra: bytes, *, step: int = 3) -> None:
    """Найти яркие пятна и напечатать их параметры."""
    samples = []
    for y in range(0, height, step):
        for x in range(0, width, step):
            value = luma_of(bgra, width, x, y)
            samples.append(value)
    samples.sort()
    n = len(samples)
    if n == 0:
        return
    p999 = samples[int(0.999 * n)]
    p99 = samples[int(0.99 * n)]

    print(f"  яркость: медиана {samples[n // 2]:5.0f}  99% {p99:5.0f}  99.9% {p999:5.0f}  max {samples[-1]:5.0f}")

    threshold = max(p999, 120.0)
    points = [
        (x, y)
        for y in range(0, height, step)
        for x in range(0, width, step)
        if luma_of(bgra, width, x, y) >= threshold
    ]
    if not points:
        print("  ярких пятен нет")
        return

    groups: list[list[tuple[int, int]]] = []
    remaining = set(points)
    for point in points:
        if point not in remaining:
            continue
        stack = [point]
        group = []
        while stack:
            current = stack.pop()
            if current not in remaining:
                continue
            remaining.discard(current)
            group.append(current)
            cx, cy = current
            for dx in (-step, 0, step):
                for dy in (-step, 0, step):
                    neighbour = (cx + dx, cy + dy)
                    if neighbour in remaining:
                        stack.append(neighbour)
        if len(group) >= 8:
            groups.append(group)

    groups.sort(key=len, reverse=True)
    print(f"  пятен >=8 точек: {len(groups)}")
    for index, group in enumerate(groups[:8], 1):
        xs = [p[0] for p in group]
        ys = [p[1] for p in group]
        colours = []
        for gx, gy in group:
            i = (gy * width + gx) * 4
            colours.append((bgra[i + 2], bgra[i + 1], bgra[i]))
        avg = tuple(sum(c[k] for c in colours) // len(colours) for k in range(3))
        peak = max(luma_of(bgra, width, gx, gy) for gx, gy in group)
        warm = avg[0] - avg[2]
        print(
            f"   {index}. ({sum(xs) // len(xs):>4},{sum(ys) // len(ys):>4})"
            f" точек {len(group):>4}"
            f" рамка {max(xs) - min(xs)}x{max(ys) - min(ys)}"
            f" rgb{avg} пик {peak:.0f} тёплость {warm:+d}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", type=Path, default=None)
    parser.add_argument("--series", type=int, default=1)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--step", type=int, default=3)
    args = parser.parse_args()

    for shot in range(args.series):
        start = time.perf_counter()
        width, height, bgra = grab()
        elapsed = (time.perf_counter() - start) * 1000
        print(f"кадр {shot + 1}/{args.series}  {width}x{height}  захват {elapsed:.0f} мс")
        analyse(width, height, bgra, step=args.step)
        if args.save:
            name = args.save
            if args.series > 1:
                name = args.save.with_name(f"{args.save.stem}-{shot + 1:02d}{args.save.suffix}")
            write_png(name, width, height, bgra)
            print(f"  сохранено: {name}")
        print()
        if shot + 1 < args.series:
            time.sleep(args.interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
