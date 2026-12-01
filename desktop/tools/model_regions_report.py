"""Где модель лучше приора: отчёт по регионам и расстояниям.

Воспроизводит измерение из ``docs/model-regions.md``.  Три вопроса:

1. по регионам (ближайшая опорная точка) -- Brier, AUC, оптимальный вес;
2. по расстоянию от Sol -- то же, с бинами;
3. устойчивость веса -- bootstrap по системам, чтобы не принять шум за свойство.

Координаты систем берутся из EDSM (POST пачками, ``showCoordinates``) и
кэшируются: без координат нельзя ни отнести тело к региону, ни разложить по
расстояниям.  Кэш — ``<cache>/coords.json``, по умолчанию рядом с данными.

Запуск:

    python tools/model_regions_report.py
    python tools/model_regions_report.py --refresh   # перезапросить EDSM
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stratum_desktop.galaxy import Body  # noqa: E402
from stratum_desktop.model import (  # noqa: E402
    TrainingRow,
    _SHARED_PRIOR,
    auc,
    brier,
    blend_weight,
    extract_features,
    grouped_oof,
)

DATA = Path(__file__).resolve().parent.parent / "stratum_desktop" / "data"
LABELS = DATA / "spansh_genus_labels.jsonl"
CACHE = DATA / "region_coords.json"

#: Четыре точки, вокруг которых собран корпус (см. provenance файла меток).
ANCHORS: dict[str, tuple[float, float, float]] = {
    "Пузырь (Sol)": (0.0, 0.0, 0.0),
    "Shinrarta Dezhra": (55.71875, 17.59375, 27.15625),
    "Lave": (75.75, 48.75, 70.75),
    "Colonia": (-9530.5, -910.28125, 19808.125),
}

BINS: tuple[tuple[str, float, float], ...] = (
    ("0–50", 0, 50),
    ("50–100", 50, 100),
    ("100–150", 100, 150),
    ("150–200", 150, 200),
    ("200–400", 200, 400),
    ("400–1000", 400, 1000),
    ("1000–5000", 1000, 5000),
    ("5000–15000", 5000, 15000),
    ("15000–21000", 15000, 21000),
    ("21000+", 21000, 22500),
)

EDSM_BATCH = 50
EDSM_INTERVAL = 1.2


def _load_labels() -> list[dict]:
    text = LABELS.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _system_ids(rows: list[dict]) -> list[int]:
    return sorted({int(row["system_id64"]) for row in rows if row.get("system_id64")})


def fetch_coords(ids: list[int], *, refresh: bool) -> dict[str, dict]:
    """Координаты по ``system_id64``, через POST пачками.

    ``GET`` не принимает список: параметр ``systemId64=a,b`` молча отвечает
    только первым.  ``POST`` с JSON-массивом работает, поэтому используется он.
    """
    if CACHE.is_file() and not refresh:
        cached = json.loads(CACHE.read_text(encoding="utf-8"))
        print(f"координаты из кэша: {len(cached)}")
        return cached

    coords: dict[str, dict] = {}
    client = httpx.Client(timeout=40.0, headers={"User-Agent": "StratumHunter/1.0"})
    for start in range(0, len(ids), EDSM_BATCH):
        chunk = ids[start : start + EDSM_BATCH]
        try:
            response = client.post(
                # ``showId`` is what makes the response carry ``id64``: without
                # it EDSM returns names only, and a name cannot be tied back to
                # the ``system_id64`` the label file uses.
                "https://www.edsm.net/api-v1/systems?showCoordinates=1&showId=1",
                json={"systemId64": chunk},
            )
        except (httpx.HTTPError, OSError) as exc:
            print(f"  пачка {start}: {type(exc).__name__}")
            time.sleep(2.0)
            continue
        if response.status_code != 200:
            print(f"  пачка {start}: HTTP {response.status_code}")
            time.sleep(2.0)
            continue
        payload = response.json()
        if isinstance(payload, dict):
            payload = [payload]
        for item in payload or ():
            if not isinstance(item, dict):
                continue
            xy = item.get("coords")
            ident = item.get("id64")
            if not isinstance(xy, dict) or ident is None:
                continue
            coords[str(int(ident))] = {
                "x": float(xy.get("x") or 0.0),
                "y": float(xy.get("y") or 0.0),
                "z": float(xy.get("z") or 0.0),
            }
        time.sleep(EDSM_INTERVAL)

    CACHE.write_text(json.dumps(coords, ensure_ascii=False), encoding="utf-8")
    print(f"координаты сохранены: {len(coords)} -> {CACHE}")
    return coords


def _rows_with_positions(
    rows: list[dict], coords: dict[str, dict]
) -> tuple[list[TrainingRow], list[float], list[str]]:
    """Размеченные строки, расстояние системы от Sol и регион.

    Регион — ближайшая из четырёх опорных точек, а не расстояние до Sol:
    Lave и Shinrarta лежат в пузыре и по одному радиусу не разделяются.
    """
    training: list[TrainingRow] = []
    distances: list[float] = []
    regions: list[str] = []
    for row in rows:
        ident = str(int(row.get("system_id64") or 0))
        xy = coords.get(ident)
        if not xy:
            continue
        point = (xy["x"], xy["y"], xy["z"])
        body = Body(
            id64=int(row.get("id64") or 0),
            system_id64=int(row.get("system_id64") or 0),
            name=str(row["name"]),
            subtype=str(row.get("subtype") or ""),
            atmosphere=str(row.get("atmosphere") or ""),
            gravity=row.get("gravity"),
            temperature=row.get("temperature"),
            pressure=row.get("pressure"),
            is_landable=bool(row.get("is_landable", False)),
            radius=row.get("radius"),
            earth_masses=row.get("earth_masses"),
        )
        training.append(
            TrainingRow(
                features=extract_features(body),
                label=int(row["label"]),
                group=int(row.get("system_id64") or 0),
            )
        )
        distances.append(math.sqrt(point[0] ** 2 + point[1] ** 2 + point[2] ** 2))
        regions.append(
            min(ANCHORS, key=lambda name: math.dist(point, ANCHORS[name]))
        )
    return training, distances, regions


def _block(title: str, indices: list[int], labels: list[int], model: list[float], prior: list[float], groups: list[int]) -> None:
    if len(indices) < 30:
        print(f"  {title:16} {len(indices):>5}  — мало")
        return
    y = [labels[i] for i in indices]
    if len(set(y)) < 2:
        print(f"  {title:16} {len(indices):>5}  — один класс")
        return
    m = [model[i] for i in indices]
    p = [prior[i] for i in indices]
    weight, _ = blend_weight(m, p, y)
    systems = len({groups[i] for i in indices})
    print(
        f"  {title:16} {len(indices):>5} {systems:>6} {sum(y):>4} {sum(y)/len(y):>6.3f} "
        f"{brier(m, y):>8.4f} {brier(p, y):>8.4f} "
        f"{auc(m, y):>7.3f} {auc(p, y):>7.3f} {weight:>5.2f}"
    )


def report(rows: list[dict], coords: dict[str, dict]) -> int:
    training, distances, regions = _rows_with_positions(rows, coords)
    if not training:
        print("нет строк с координатами")
        return 1
    print(f"тел: {len(training)}, систем: {len({r.group for r in training})}")

    out_of_fold = grouped_oof(training)
    if out_of_fold is None:
        print("мало данных для out-of-fold")
        return 1
    model, labels, _ = out_of_fold
    prior = [_SHARED_PRIOR.probability_from_features(row.features) for row in training]
    groups = [row.group for row in training]
    weight, gains = blend_weight(model, prior, labels)

    print(f"\nглобально: вес приора={weight:.2f}")
    print(
        f"  Brier модель={gains['brier_model']:.4f} "
        f"приор={gains['brier_prior']:.4f} смесь={gains['brier_ensemble']:.4f}"
    )

    header = (
        f"  {'блок':16} {'n':>5} {'сист':>6} {'pos':>4} {'base':>6} "
        f"{'BrierM':>8} {'BrierP':>8} {'AUCM':>7} {'AUCP':>7} {'вес':>5}"
    )

    print("\nПО РЕГИОНАМ (ближайшая опорная точка)")
    print(header)
    for name in ANCHORS:
        idx = [i for i, r in enumerate(regions) if r == name]
        _block(name, idx, labels, model, prior, groups)

    print("\nПО РАССТОЯНИЮ ОТ SOL")
    print(header)
    for name, low, high in BINS:
        idx = [i for i, d in enumerate(distances) if low <= d < high]
        _block(name, idx, labels, model, prior, groups)

    _stability(training, labels, model, prior, distances)
    return 0


def _stability(
    training: list[TrainingRow],
    labels: list[int],
    model: list[float],
    prior: list[float],
    distances: list[float],
) -> None:
    """Bootstrap по системам: гуляет ли вес в бинне или он определён.

    21-точечная сетка на маленькой выборке даёт точку, а не свойство.  Если
    интервал широкий, региональный вес был бы подгонкой под шум.
    """
    import random

    rng = random.Random(20261201)
    rounds = 200
    print("\nУСТОЙЧИВОСТЬ ВЕСА (bootstrap по системам, 200 раундов)")
    print(f"  {'расстояние':14} {'n':>5} {'вес':>5} {'5%':>6} {'95%':>6} {'ширина':>7}")
    print("  " + "-" * 52)
    for name, low, high in BINS:
        idx = [i for i, d in enumerate(distances) if low <= d < high]
        if len(idx) < 30:
            continue
        y = [labels[i] for i in idx]
        if len(set(y)) < 2:
            continue
        m = [model[i] for i in idx]
        p = [prior[i] for i in idx]
        point, _ = blend_weight(m, p, y)

        systems: dict[int, list[int]] = {}
        for position, i in enumerate(idx):
            systems.setdefault(training[i].group, []).append(position)
        keys = list(systems)
        samples: list[float] = []
        for _ in range(rounds):
            picked = [rng.choice(keys) for _ in keys]
            positions = [pos for key in picked for pos in systems[key]]
            sample_y = [y[pos] for pos in positions]
            if len(set(sample_y)) < 2:
                continue
            samples.append(
                blend_weight(
                    [m[pos] for pos in positions],
                    [p[pos] for pos in positions],
                    sample_y,
                )[0]
            )
        if not samples:
            continue
        samples.sort()
        low_w = samples[int(0.05 * len(samples))]
        high_w = samples[min(len(samples) - 1, int(0.95 * len(samples)))]
        print(
            f"  {name:14} {len(idx):>5} {point:>5.2f} "
            f"{low_w:>6.2f} {high_w:>6.2f} {high_w - low_w:>7.2f}"
        )
    print("  Широкий интервал значит: вес здесь не определён, а не «равен» точке.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh", action="store_true", help="перезапросить координаты у EDSM"
    )
    args = parser.parse_args(argv)

    if not LABELS.is_file():
        print(f"нет файла меток: {LABELS}")
        return 1
    rows = _load_labels()
    print(f"строк: {len(rows)}")
    coords = fetch_coords(_system_ids(rows), refresh=args.refresh)
    return report(rows, coords)


if __name__ == "__main__":
    raise SystemExit(main())
