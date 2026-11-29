"""Сбор датасета «экран → ядро или нет», размеченного журналом.

Зачем: игра не отдаёт состав астероида до запуска геологоразведчика — ни в
журнал, ни в ``Status.json``, ни в какой-либо файл.  Проверено на 422 журналах:
события импульсной волны не существует, а ``MotherlodeMaterial`` появляется
только в ``ProspectedAsteroid``, то есть после дрона.

Значит единственный непроверенный канал — экран.  Чтобы по нему что-то узнать,
нужен датасет, а размечать вручную тысячи кадров никто не станет.  Этот
инструмент делает разметку автоматически:

1. непрерывно снимает экран с заданной частотой;
2. следит за журналом и ждёт ``ProspectedAsteroid``;
3. когда событие появилось, берёт кадр, снятый **до** запуска дрона
   (медиана задержки от ``LaunchDrone`` до состава — 11 секунд, поэтому кадр
   берётся с отступом назад по времени);
4. кладёт рядом ``.json`` с меткой из журнала: ядро, минерал, ``Content``,
   ``Remaining``.

Выход — пары «картинка + метка», готовые к обучению.  Разметка приходит из
журнала, то есть она точная: это не догадка по картинке, а факт из игры.

Запуск (пока идёт игра):

    python tools/core_dataset.py --out D:\\core-dataset --seconds 3600

Проверка без игры (на синтетическом журнале):

    python tools/core_dataset.py --self-test

Инструмент ничего не пишет в игру: он только читает её файлы и снимает экран
средствами Windows.  Процесс игры не открывается.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import struct
import sys
import time
import zlib
from collections import deque
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

# --------------------------------------------------------------------------- #
# Захват экрана: Win32 через GDI, без внешних библиотек
# --------------------------------------------------------------------------- #

user32 = ctypes.windll.user32 if sys.platform == "win32" else None
gdi32 = ctypes.windll.gdi32 if sys.platform == "win32" else None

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


def grab_screen() -> tuple[int, int, bytes] | None:
    """Снять весь основной экран. Возвращает (ширина, высота, BGRA)."""
    if user32 is None or gdi32 is None:
        return None
    width = user32.GetSystemMetrics(SM_CXSCREEN)
    height = user32.GetSystemMetrics(SM_CYSCREEN)
    if width <= 0 or height <= 0:
        return None
    screen = user32.GetDC(0)
    memory = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
    gdi32.SelectObject(memory, bitmap)
    gdi32.BitBlt(memory, 0, 0, width, height, screen, 0, 0, SRCCOPY)

    info = BITMAPINFO()
    info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    info.bmiHeader.biWidth = width
    info.bmiHeader.biHeight = -height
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
    """Записать PNG из BGRA, без внешних зависимостей."""
    rows = bytearray()
    stride = width * 4
    for y in range(height):
        rows.append(0)
        line = bgra[y * stride : (y + 1) * stride]
        rgb = bytearray(width * 3)
        for x in range(width):
            base = x * 4
            rgb[x * 3] = line[base + 2]
            rgb[x * 3 + 1] = line[base + 1]
            rgb[x * 3 + 2] = line[base]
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
        + chunk(b"IDAT", zlib.compress(bytes(rows), 3))
        + chunk(b"IEND", b"")
    )


# --------------------------------------------------------------------------- #
# Признаки кадра: что измерять вместо «посмотреть глазами»
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class FrameFeatures:
    """Числа, описывающие кадр в области прицела.

    Астероид с подсветкой импульсной волной отличается от обычного яркостью и
    площадью пятна, поэтому измеряются именно они.  Позже на этих числах можно
    обучать модель; кадры сохраняются рядом, чтобы можно было проверить признаки
    глазами или обучить что-то серьёзнее.
    """

    width: int = 0
    height: int = 0
    #: Доля пикселей ярче порога.
    bright_share: float = 0.0
    #: Средняя яркость.
    mean_luma: float = 0.0
    #: Самая яркая точка.
    peak_luma: float = 0.0
    #: Площадь самого крупного яркого пятна, в пикселях.
    spot_area: int = 0
    #: Рамка этого пятна.
    spot_width: int = 0
    spot_height: int = 0
    #: Средний цвет пятна.
    spot_red: int = 0
    spot_green: int = 0
    spot_blue: int = 0
    #: Насколько пятно тянет в тёплое: R - B.
    spot_warmth: int = 0
    #: Заполненность рамки: 1.0 — идеальный прямоугольник.
    spot_fill: float = 0.0

    def as_dict(self) -> dict[str, object]:
        return {
            key: getattr(self, key)
            for key in (
                "width", "height", "bright_share", "mean_luma", "peak_luma",
                "spot_area", "spot_width", "spot_height", "spot_red",
                "spot_green", "spot_blue", "spot_warmth", "spot_fill",
            )
        }


def frame_features(
    width: int,
    height: int,
    bgra: bytes,
    *,
    step: int = 4,
    centre_share: float = 0.42,
) -> FrameFeatures:
    """Измерить яркое пятно вокруг центра кадра.

    Область ограничена центром: прицел у астероида, а не у края экрана, поэтому
    HUD по углам не искажает измерения.
    """
    half_w = int(width * centre_share / 2)
    half_h = int(height * centre_share / 2)
    cx, cy = width // 2, height // 2
    x0, x1 = max(0, cx - half_w), min(width, cx + half_w)
    y0, y1 = max(0, cy - half_h), min(height, cy + half_h)

    samples: list[float] = []
    points: list[tuple[int, int, float, int, int, int]] = []
    for y in range(y0, y1, step):
        for x in range(x0, x1, step):
            base = (y * width + x) * 4
            b, g, r = bgra[base], bgra[base + 1], bgra[base + 2]
            luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
            samples.append(luma)
            points.append((x, y, luma, r, g, b))

    if not samples:
        return FrameFeatures(width=width, height=height)
    samples.sort()
    peak = samples[-1]
    median = samples[len(samples) // 2]
    # Порог: на четверть пути от медианы к пику, но не ниже 120.
    threshold = max(120.0, median + (peak - median) * 0.55)
    bright = [point for point in points if point[2] >= threshold]

    feature = FrameFeatures(
        width=width,
        height=height,
        bright_share=len(bright) / len(points),
        mean_luma=sum(samples) / len(samples),
        peak_luma=peak,
    )
    if not bright:
        return feature

    # Связные области среди ярких точек (соседство через шаг сетки).
    remaining = {(x, y): (x, y, luma, r, g, b) for x, y, luma, r, g, b in bright}
    groups: list[list[tuple[int, int, float, int, int, int]]] = []
    while remaining:
        start = next(iter(remaining))
        stack = [start]
        group = []
        while stack:
            key = stack.pop()
            item = remaining.pop(key, None)
            if item is None:
                continue
            group.append(item)
            x, y = item[0], item[1]
            for dx in (-step, 0, step):
                for dy in (-step, 0, step):
                    if dx == 0 and dy == 0:
                        continue
                    neighbour = (x + dx, y + dy)
                    if neighbour in remaining:
                        stack.append(neighbour)
        if len(group) >= 6:
            groups.append(group)
    if not groups:
        return feature

    largest = max(groups, key=len)
    xs = [item[0] for item in largest]
    ys = [item[1] for item in largest]
    spot_width = max(xs) - min(xs) + step
    spot_height = max(ys) - min(ys) + step
    box = spot_width * spot_height
    reds = sum(item[3] for item in largest) // len(largest)
    greens = sum(item[4] for item in largest) // len(largest)
    blues = sum(item[5] for item in largest) // len(largest)
    return FrameFeatures(
        width=width,
        height=height,
        bright_share=feature.bright_share,
        mean_luma=feature.mean_luma,
        peak_luma=feature.peak_luma,
        spot_area=len(largest),
        spot_width=spot_width,
        spot_height=spot_height,
        spot_red=reds,
        spot_green=greens,
        spot_blue=blues,
        spot_warmth=reds - blues,
        spot_fill=len(largest) * step * step / box if box else 0.0,
    )


# --------------------------------------------------------------------------- #
# Журнал: ждём событие дрона и метим кадр
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Reading:
    """Один ``ProspectedAsteroid`` как метка для кадра."""

    timestamp: datetime
    is_core: bool
    motherlode: str
    content: str
    remaining: float | None
    materials: tuple[tuple[str, float], ...]
    system: str
    raw: str


def parse_reading(line: str, system: str) -> Reading | None:
    try:
        payload = json.loads(line)
    except ValueError:
        return None
    if payload.get("event") != "ProspectedAsteroid":
        return None
    materials = []
    for item in payload.get("Materials") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "")
        try:
            proportion = float(item.get("Proportion") or 0.0)
        except (TypeError, ValueError):
            proportion = 0.0
        if name:
            materials.append((name.casefold(), proportion))
    if not materials:
        return None
    stamp = str(payload.get("timestamp") or "")
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    content = str(payload.get("Content") or "")
    content = content.replace("$AsteroidMaterialContent_", "").strip("$; ").casefold()
    remaining = payload.get("Remaining")
    try:
        remaining_value = float(remaining) if remaining is not None else None
    except (TypeError, ValueError):
        remaining_value = None
    return Reading(
        timestamp=when,
        is_core=bool(payload.get("MotherlodeMaterial")),
        motherlode=str(payload.get("MotherlodeMaterial") or ""),
        content=content,
        remaining=remaining_value,
        materials=tuple(materials),
        system=system,
        raw=line.strip(),
    )


@dataclass
class BufferedFrame:
    """Кадр вместе с его признаками и временем съёмки."""

    took_at: datetime
    features: FrameFeatures
    path: Path | None = None


#: Сколько секунд назад брать кадр относительно события дрона.
#:
#: Медиана задержки от ``LaunchDrone`` до ``ProspectedAsteroid`` -- 11 секунд по
#: 248 сопоставлениям; берём 20, чтобы попасть в момент, когда астероид ещё перед
#: кораблём и дрон только запущен.
DEFAULT_LOOKBACK = 20.0


@dataclass
class Collector:
    """Копит кадры и сохраняет размеченные пары."""

    out_dir: Path
    journal_dir: Path
    lookback: float = DEFAULT_LOOKBACK
    keep_frames: int = 120
    save_images: bool = True
    interval: float = 0.5
    buffer: deque[BufferedFrame] = field(default_factory=deque)
    saved: int = 0
    cores: int = 0
    plain: int = 0
    errors: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        (self.out_dir / "frames").mkdir(exist_ok=True)

    # -- журнал ---------------------------------------------------------- #

    def newest_journal(self) -> Path | None:
        files = sorted(self.journal_dir.glob("Journal.*.log"))
        return files[-1] if files else None

    def read_new_lines(self, path: Path, offset: int) -> tuple[list[str], int]:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                handle.seek(offset)
                data = handle.read()
                return data.splitlines(), handle.tell()
        except OSError:
            return [], offset

    # -- кадры ----------------------------------------------------------- #

    def take_frame(self) -> BufferedFrame | None:
        grabbed = grab_screen()
        if grabbed is None:
            return None
        width, height, bgra = grabbed
        frame = BufferedFrame(
            took_at=datetime.now(UTC),
            features=frame_features(width, height, bgra),
        )
        if self.save_images:
            path = self.out_dir / "frames" / (
                frame.took_at.strftime("%Y%m%dT%H%M%S%f") + ".png"
            )
            try:
                write_png(path, width, height, bgra)
                frame.path = path
            except OSError as exc:
                self.errors.append(f"не удалось сохранить кадр: {exc}")
        self.buffer.append(frame)
        while len(self.buffer) > self.keep_frames:
            self.buffer.popleft()
        return frame

    def frame_for(self, reading: Reading) -> BufferedFrame | None:
        """Кадр, снятый примерно ``lookback`` секунд до события."""
        if not self.buffer:
            return None
        target = reading.timestamp - timedelta(seconds=self.lookback)
        best = min(
            self.buffer,
            key=lambda frame: abs((frame.took_at - target).total_seconds()),
        )
        # Если ближайший кадр далеко от цели, лучше не выдавать мусор.
        if abs((best.took_at - target).total_seconds()) > max(10.0, self.lookback):
            return None
        return best

    def record(self, reading: Reading, frame: BufferedFrame) -> Path:
        """Сохранить пару «кадр + метка» и вернуть путь к метке."""
        stamp = reading.timestamp.strftime("%Y%m%dT%H%M%S")
        label = {
            "is_core": reading.is_core,
            "motherlode": reading.motherlode,
            "content": reading.content,
            "remaining": reading.remaining,
            "materials": [
                {"name": name, "proportion": round(proportion, 4)}
                for name, proportion in reading.materials
            ],
            "system": reading.system,
            "taken_at": reading.timestamp.isoformat(),
            "frame_took_at": frame.took_at.isoformat(),
            "frame": str(frame.path.relative_to(self.out_dir)) if frame.path else "",
            "features": frame.features.as_dict(),
            "reading": reading.raw,
            "lookback_seconds": self.lookback,
        }
        path = self.out_dir / f"{stamp}-{'core' if reading.is_core else 'plain'}.json"
        path.write_text(
            json.dumps(label, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        self.saved += 1
        if reading.is_core:
            self.cores += 1
        else:
            self.plain += 1
        return path

    # -- цикл ------------------------------------------------------------ #

    def run(self, *, seconds: float, verbose: bool = True) -> dict[str, object]:
        started = time.monotonic()
        journal = self.newest_journal()
        if journal is None:
            return {"error": "в папке нет Journal.*.log", "saved": 0}
        system = ""
        offset = journal.stat().st_size
        next_frame = 0.0
        next_journal = 0.0

        if verbose:
            print(f"журнал: {journal}")
            print(f"папка:  {self.out_dir}")
            print(f"кадр каждые {self.interval:.2f} с, отступ {self.lookback:.0f} с")
            print("ждём замеров дроном…")

        while time.monotonic() - started < seconds:
            now = time.monotonic()
            if now >= next_frame:
                self.take_frame()
                next_frame = now + self.interval
            if now >= next_journal:
                current = self.newest_journal()
                if current is not None and current != journal:
                    journal = current
                    offset = 0
                lines, offset = self.read_new_lines(journal, offset)
                for line in lines:
                    if '"StarSystem"' in line:
                        try:
                            system = str(json.loads(line).get("StarSystem") or system)
                        except ValueError:
                            pass
                    reading = parse_reading(line, system)
                    if reading is None:
                        continue
                    frame = self.frame_for(reading)
                    if frame is None:
                        self.errors.append("кадр для замера не найден в буфере")
                        continue
                    path = self.record(reading, frame)
                    if verbose:
                        mark = "ЯДРО" if reading.is_core else "обычный"
                        print(f"  {mark:<8} {reading.system} -> {path.name}")
                next_journal = now + 0.5
            time.sleep(0.05)

        return {
            "saved": self.saved,
            "cores": self.cores,
            "plain": self.plain,
            "errors": self.errors[-5:],
        }


# --------------------------------------------------------------------------- #
# Самопроверка и точка входа
# --------------------------------------------------------------------------- #


def self_test(out_dir: Path) -> int:
    """Проверить логику без игры: синтетический кадр и синтетический журнал."""
    print("== захват экрана ==")
    grabbed = grab_screen()
    if grabbed is None:
        print("  недоступен на этой платформе")
    else:
        width, height, bgra = grabbed
        print(f"  снято {width}x{height}")
        features = frame_features(width, height, bgra)
        print(f"  яркость средняя {features.mean_luma:.1f}, пик {features.peak_luma:.0f}")
        print(f"  пятно: площадь {features.spot_area}, рамка "
              f"{features.spot_width}x{features.spot_height}, тёплость "
              f"{features.spot_warmth:+d}")
        path = out_dir / "selftest-frame.png"
        out_dir.mkdir(parents=True, exist_ok=True)
        write_png(path, width, height, bgra)
        print(f"  записано: {path}")

    print("\n== разбор журнала ==")
    core_line = (
        '{"timestamp":"2026-11-25T20:25:54Z","event":"ProspectedAsteroid",'
        '"Materials":[{"Name":"Monazite","Proportion":43.1}],'
        '"Content":"$AsteroidMaterialContent_High;","Remaining":100.0,'
        '"MotherlodeMaterial":"Monazite"}'
    )
    plain_line = (
        '{"timestamp":"2026-11-25T20:26:10Z","event":"ProspectedAsteroid",'
        '"Materials":[{"Name":"Gallite","Proportion":50.5}],'
        '"Content":"$AsteroidMaterialContent_Medium;","Remaining":100.0}'
    )
    core = parse_reading(core_line, "Diso")
    plain = parse_reading(plain_line, "Diso")
    assert core is not None and core.is_core and core.motherlode == "Monazite"
    assert plain is not None and not plain.is_core
    print(f"  ядро:    {core.motherlode} content={core.content}")
    print(f"  обычный: content={plain.content}")

    print("\n== сопоставление кадра и метки ==")
    collector = Collector(out_dir=out_dir, journal_dir=out_dir, save_images=False)
    now = datetime.now(UTC)
    collector.buffer.append(
        BufferedFrame(took_at=now - timedelta(seconds=20), features=FrameFeatures())
    )
    collector.buffer.append(
        BufferedFrame(took_at=now, features=FrameFeatures())
    )
    reading = Reading(
        timestamp=now,
        is_core=True,
        motherlode="Monazite",
        content="high",
        remaining=100.0,
        materials=(("monazite", 43.1),),
        system="Diso",
        raw=core_line,
    )
    frame = collector.frame_for(reading)
    assert frame is not None
    age = (now - frame.took_at).total_seconds()
    print(f"  выбран кадр возрастом {age:.1f} с (ожидалось ~{DEFAULT_LOOKBACK:.0f})")
    assert 15 <= age <= 25, age
    path = collector.record(reading, frame)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["is_core"] is True
    assert payload["motherlode"] == "Monazite"
    print(f"  метка записана: {path.name}")
    print("\nсамопроверка пройдена")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("core-dataset"))
    parser.add_argument("--journal-dir", type=Path, default=None)
    parser.add_argument("--seconds", type=float, default=3600.0)
    parser.add_argument("--interval", type=float, default=0.5)
    parser.add_argument("--lookback", type=float, default=DEFAULT_LOOKBACK)
    parser.add_argument("--no-images", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        return self_test(args.out)

    journal_dir = args.journal_dir
    if journal_dir is None:
        home = Path.home()
        journal_dir = (
            home / "Saved Games" / "Frontier Developments" / "Elite Dangerous"
        )
    if not journal_dir.is_dir():
        print(f"папка журналов не найдена: {journal_dir}")
        print("укажите её через --journal-dir")
        return 1

    collector = Collector(
        out_dir=args.out,
        journal_dir=journal_dir,
        lookback=args.lookback,
        interval=args.interval,
        save_images=not args.no_images,
    )
    print("Сбор датасета. Остановить: Ctrl+C.")
    try:
        summary = collector.run(seconds=args.seconds)
    except KeyboardInterrupt:
        summary = {"saved": collector.saved, "cores": collector.cores,
                   "plain": collector.plain, "errors": collector.errors[-5:]}
        print("\nостановлено вручную")
    print("\n== итог ==")
    for key, value in summary.items():
        print(f"  {key}: {value}")
    print(f"\nдатасет: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
