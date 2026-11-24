"""Labelled offline demo data for the Qt pages.

The Qt spike is still a second window beside the Tk application, and the live
Spansh/journal sources are not wired into it yet.  Every page that needs rows
therefore builds them here, from the same domain classes the real backend
returns, so the layout is exercised without inventing a parallel data model.

The data is deliberately obvious: the pages carry a ``демо`` badge and a note,
and no page claims that these systems exist.  Do not use these builders for
anything except the interface.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stratum_desktop.colonization import (
    COLONY_RANGE_LY,
    ColonizationQuery,
    ColonizationResult,
    StationSummary,
    station_summary,
    system_hit_matches,
)
from stratum_desktop.galaxy import (
    Body,
    BodyHit,
    MarketEntry,
    Station,
    StationSearchPage,
    SystemHit,
    SystemRef,
)
from stratum_desktop.labeling import (
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    SURPRISE_RULE_ERROR,
    SURPRISE_UNEXPECTED_NEGATIVE,
    SURPRISE_UNEXPECTED_POSITIVE,
    Surprise,
)
from stratum_desktop.neutron import NeutronJump, NeutronRoute
from stratum_desktop.stats import CREDITS_PER_STRATUM, DayStat, StatsSnapshot
from stratum_desktop.terraform import (
    LANDABLE_ANY,
    TerraformQuery,
    TerraformResult,
    hit_matches,
)

#: Names offered by the completers.  They are real-looking on purpose, but the
#: page says "демо": a name here is not a promise that the system exists.
SYSTEM_NAMES: tuple[str, ...] = (
    "Sol",
    "Alpha Centauri",
    "Barnard's Star",
    "Wolf 359",
    "Luyten's Star",
    "Tau Ceti",
    "Epsilon Eridani",
    "Ross 128",
    "LHS 3447",
    "Synuefe AA-A d1",
    "Synuefe XR-H d11-102",
    "VY Canis Majoris",
    "Sothis",
    "Robigo",
    "Ceos",
    "Maia",
)

_ROUTE_STOPS = (
    "Alpha Centauri",
    "LHS 3447",
    "Wolf 359",
    "Ross 128",
    "Luyten's Star",
    "Tau Ceti",
    "Epsilon Eridani",
    "Synuefe AA-A d1",
    "Synuefe XR-H d11-102",
    "HIP 23759",
    "Piscium Sector",
    "Outotz LS-K d8-3",
    "HD 148937",
    "VY Canis Majoris",
)


def system(name: str, *, id64: int = 0, x: float = 0.0) -> SystemRef:
    """A deterministic system for the demo; coordinates follow from the name."""
    clean = " ".join(name.split()) or "Демо"
    seed = sum((index + 1) * ord(char) for index, char in enumerate(clean))
    return SystemRef(
        id64=id64 or 7_000_000 + seed,
        name=clean,
        x=x + (seed % 97),
        y=(seed % 53) * 0.7,
        z=(seed % 31) * -1.3,
    )


# --------------------------------------------------------------- neutron ----


def neutron_route(
    start_name: str,
    end_name: str,
    jump_range: float = 50.0,
    *,
    use_neutron: bool = True,
) -> NeutronRoute:
    """A synthetic neutron route between the two typed names."""
    start = system(start_name or "Sol", id64=8_100_001)
    end = system(end_name or "VY Canis Majoris", id64=8_100_999)

    stops = [start.name]
    for name in _ROUTE_STOPS:
        if name in {start.name, end.name}:
            continue
        stops.append(name)
    stops.append(end.name)
    if len(stops) > 16:
        stops = stops[:15] + [end.name]

    jump_count = max(0, len(stops) - 1)
    steps: list[float] = []
    for index in range(1, jump_count + 1):
        neutron = bool(use_neutron and index % 2 == 1)
        if neutron:
            # A boosted jump is roughly two to four times the ship's range.
            factor = 2.2 + 0.35 * (index % 4)
        else:
            factor = 0.72 + 0.06 * (index % 5)
        steps.append(max(1.0, jump_range) * factor)
    distance = sum(steps)

    jumps: list[NeutronJump] = []
    remaining = distance
    for index, name in enumerate(stops):
        if index == 0:
            step = 0.0
        else:
            step = steps[index - 1]
            remaining = max(0.0, remaining - step)
        jumps.append(
            NeutronJump(
                system=system(name, id64=8_100_100 + index),
                distance_ly=step,
                distance_left_ly=remaining,
                fuel_in_tank=max(2.4, 32.0 - (index % 5) * 5.6),
                fuel_used=step * 0.035,
                has_neutron=bool(use_neutron and index > 0 and index % 2 == 1),
                is_scoopable=index % 3 == 0,
                must_refuel=bool(index > 0 and index % 4 == 0),
                must_inject=False,
            )
        )

    return NeutronRoute(
        start=start,
        end=end,
        jumps=tuple(jumps),
        total_ly=distance,
        total_jumps=jump_count,
        neutron_count=sum(1 for jump in jumps if jump.has_neutron),
        refuel_count=sum(1 for jump in jumps if jump.must_refuel),
    )


# ------------------------------------------------------------- terraform ----

_BODY_TEMPLATES = (
    ("High metal content world", "thin carbon dioxide", True, 0.82, 412.0, 0.04, 380.0),
    ("Water world", "nitrogen", True, 0.91, 302.0, 1.02, 1_240.0),
    ("Earth-like world", "nitrogen", True, 0.98, 288.0, 1.00, 2_010.0),
    ("High metal content world", "sulphur dioxide", False, 1.24, 511.0, 0.18, 640.0),
    ("Rocky body", "no atmosphere", True, 0.34, 198.0, 0.00, 96.0),
    ("Water world", "argon", True, 0.88, 315.0, 1.41, 1_870.0),
    ("Metal-rich body", "no atmosphere", True, 1.51, 441.0, 0.00, 220.0),
    ("Icy body", "methane", True, 0.21, 122.0, 0.32, 1_460.0),
    ("Rocky ice world", "nitrogen", False, 0.44, 173.0, 0.07, 780.0),
    ("Ammonia world", "ammonia", True, 0.79, 356.0, 0.61, 2_420.0),
    ("High metal content world", "carbon dioxide", True, 1.04, 398.0, 0.11, 1_080.0),
    ("Water world", "nitrogen", True, 0.86, 296.0, 0.94, 1_610.0),
)


def terraform_result(query: TerraformQuery) -> TerraformResult:
    """Filter the demo bodies through the real local predicate."""
    reference = query.reference
    hits: list[BodyHit] = []
    for index, template in enumerate(_BODY_TEMPLATES):
        subtype, atmosphere, landable, gravity, temperature, pressure, arrival = template
        distance = 4.0 + index * 3.4
        owner = SystemRef(
            id64=9_200_000 + index,
            name=f"{reference.name} {chr(ord('A') + index)}",
            x=reference.x + distance,
            y=reference.y + distance * 0.14,
            z=reference.z - distance * 0.09,
        )
        body = Body(
            id64=9_300_000 + index,
            system_id64=owner.id64,
            name=f"{owner.name} {index + 1}",
            subtype=subtype,
            atmosphere=atmosphere,
            gravity=gravity,
            temperature=temperature,
            pressure=pressure,
            is_landable=landable,
            distance_to_arrival=arrival,
            radius=6_200.0 + index * 310.0,
            earth_masses=0.28 + index * 0.09,
            volcanism="metallic magma" if index % 4 == 0 else "",
            tidally_locked=index % 5 == 0,
            terraformable=True,
        )
        hits.append(BodyHit(body=body, system=owner, distance=distance))

    accepted = tuple(hit for hit in hits if hit_matches(hit, query))
    return TerraformResult(
        query=query,
        hits=accepted[: query.limit],
        scanned=len(hits),
        total=len(accepted),
        limit_reached=len(accepted) > query.limit,
    )


def terraform_query(
    reference_name: str,
    *,
    radius_ly: float = 50.0,
    limit: int = 50,
    subtype: str = "",
    landable: str = LANDABLE_ANY,
    max_arrival_ls: float | None = None,
) -> TerraformQuery:
    return TerraformQuery(
        reference=system(reference_name or "Sol", id64=9_100_001),
        radius_ly=radius_ly,
        limit=limit,
        subtype=subtype,
        landable=landable,
        max_arrival_ls=max_arrival_ls,
    )


# ---------------------------------------------------------- colonisation ----

_COLONY_ROWS = (
    ("Synuefe AA-A d1 A 1", 2.4, 6, 1, 0, 0, 0),
    ("Synuefe AA-A d1 A 2", 4.8, 4, 0, 0, 0, 0),
    ("Synuefe AA-A d1 B 1", 6.1, 7, 2, 1, 0, 0),
    ("Synuefe XR-H d11-102 1", 7.7, 3, 0, 0, 0, 0),
    ("Synuefe XR-H d11-102 2", 9.2, 9, 0, 0, 0, 0),
    ("Synuefe XR-H d11-102 3", 10.6, 5, 1, 1, 0, 0),
    ("Outotz LS-K d8-3 A 1", 12.1, 4, 0, 0, 0, 0),
    ("Outotz LS-K d8-3 A 2", 13.4, 8, 3, 0, 0, 0),
    ("Outotz LS-K d8-3 B 1", 14.6, 2, 0, 0, 0, 0),
)


def colonization_result(
    anchor: SystemRef,
    *,
    hide_occupied: bool = True,
    limit: int = 50,
) -> ColonizationResult:
    """The real claim predicate over a short, hand-built ring."""
    query = ColonizationQuery(
        anchor=anchor,
        radius_ly=COLONY_RANGE_LY,
        limit=limit,
        hide_occupied=hide_occupied,
    )
    hits: list[SystemHit] = []
    for index, (name, distance, bodies, stations, contacts, population, permit) in enumerate(
        _COLONY_ROWS
    ):
        owner = SystemRef(
            id64=9_500_000 + index,
            name=name,
            x=anchor.x + distance,
            y=anchor.y + distance * 0.08,
            z=anchor.z - distance * 0.05,
        )
        hits.append(
            SystemHit(
                system=owner,
                distance=distance,
                population=population,
                is_colonised=bool(population),
                is_being_colonised=bool(permit),
                needs_permit=bool(permit),
                body_count=bodies,
                station_count=stations,
                permanent_station_count=stations,
                colonisation_contacts=contacts,
                construction_depots=0,
            )
        )

    accepted = tuple(hit for hit in hits if system_hit_matches(hit, query))
    return ColonizationResult(
        query=query,
        hits=accepted[:limit],
        scanned=len(hits),
        total=len(accepted),
        limit_reached=len(accepted) > limit,
    )


def demo_stations(anchor: SystemRef) -> StationSearchPage:
    """Three plausible stations, including a construction depot."""
    depot = Station(
        id=1,
        name=f"{anchor.name} Construction Depot",
        type="Construction Depot",
        system_id64=anchor.id64,
        system_name=anchor.name,
        distance_to_arrival=420.0,
        has_market=True,
        has_large_pad=True,
        large_pads=1,
        services=("Commodities", "System Colonisation"),
        market=(
            MarketEntry("Steel", "Metals", sell_price=4_812),
            MarketEntry("Titanium", "Metals", sell_price=9_104),
            MarketEntry("CMM Composite", "Industrial Materials", sell_price=18_440),
        ),
    )
    port = Station(
        id=2,
        name=f"{anchor.name} Orbital",
        type="Coriolis Starport",
        system_id64=anchor.id64,
        system_name=anchor.name,
        distance_to_arrival=96.0,
        has_market=True,
        has_large_pad=True,
        large_pads=4,
        services=("Commodities", "System Colonisation", "Outfitting"),
    )
    carrier = Station(
        id=3,
        name="DEMO-1X",
        type="Fleet Carrier",
        system_id64=anchor.id64,
        system_name=anchor.name,
        services=("Commodities",),
    )
    hits = (depot, port, carrier)
    return StationSearchPage(hits=hits, total=len(hits))


def demo_station_summary(anchor: SystemRef) -> StationSummary:
    return station_summary(demo_stations(anchor).hits)


# ------------------------------------------------------------------ stats ----


def stats_snapshot() -> StatsSnapshot:
    """Thirty days of finds, including today, with a plausible session."""
    today = datetime.now(UTC).date()
    days: list[DayStat] = []
    for offset in range(29, -1, -1):
        day = today - timedelta(days=offset)
        finds = (offset * 7 + 3) % 6
        systems = max(0, finds - (1 if finds > 2 else 0))
        days.append(
            DayStat(
                day=day.isoformat(),
                finds=finds,
                systems=systems,
                credits=finds * CREDITS_PER_STRATUM,
            )
        )
    return StatsSnapshot(
        session_finds=23,
        session_systems=9,
        session_started_at=f"{today.isoformat()}T18:40:00+00:00",
        days=tuple(days),
        credits_per_stratum=CREDITS_PER_STRATUM,
        journal_finds=17,
        journal_systems=7,
    )


# ---------------------------------------------------------------- training ----

_TRAINING_SURPRISES = (
    Surprise(
        kind=SURPRISE_UNEXPECTED_POSITIVE,
        system_id64=9_500_001,
        system_name="Synuefe AA-A d1 A 1",
        body_name="Synuefe AA-A d1 A 1 4 a",
        label=LABEL_POSITIVE,
        predicted=0.18,
        rank=2,
        gate="порог 0.35",
        reason="FSS показал сигнал, модель ждала пустоту",
        evidence=("FSS: 1 сигнал", "DSS: Stratum Tectonicas"),
    ),
    Surprise(
        kind=SURPRISE_UNEXPECTED_NEGATIVE,
        system_id64=9_500_004,
        system_name="Synuefe XR-H d11-102 2",
        body_name="Synuefe XR-H d11-102 2 6 c",
        label=LABEL_NEGATIVE,
        predicted=0.72,
        rank=1,
        gate="порог 0.35",
        reason="модель ждала находку, DSS её не подтвердил",
        evidence=("DSS: 0 образцов", "журнал: посадка была"),
    ),
    Surprise(
        kind=SURPRISE_RULE_ERROR,
        system_id64=9_500_007,
        system_name="Outotz LS-K d8-3 A 1",
        body_name="Outotz LS-K d8-3 A 1 2 b",
        label=LABEL_POSITIVE,
        predicted=0.44,
        rank=3,
        gate="температура 164 K",
        reason="правило отсекло тело, журнал нашёл образец",
        evidence=("FSS: 2 сигнала", "DSS: Stratum Tectonicas"),
    ),
)


def training_demo() -> dict[str, object]:
    """The report text and rows the training card shows in the spike."""
    report = (
        "ДЕМОНСТРАЦИОННЫЙ ОТЧЁТ\n"
        "\n"
        "Кандидата на дообучение нет: в этой базе нет журнала наблюдений.\n"
        "Порог меток для обучения — 20; размеченных меток: 0.\n"
        "P2 (IPS-веса) по умолчанию выключен и не включается на пустых данных.\n"
        "\n"
        "Реальная модель не обучалась, файлы не изменялись.\n"
        "Кнопка «Применить» останется недоступной, пока не появится\n"
        "размеченный holdout и явное разрешение на обучение."
    )
    bias_text = (
        "Смещение не рассчитано.\n"
        "\n"
        "Для отчёта нужен хотя бы один размеченный набор и непустой holdout.\n"
        "P3 требует отдельного разрешения: без него веса не меняются."
    )
    return {
        "summary": "Кандидата нет: размеченных наблюдений 0",
        "detail": "Демо-страница показывает структуру отчёта, а не модель.",
        "report": report,
        "bias_summary": "Отчёт по смещению недоступен",
        "bias_text": bias_text,
        "ips_note": "IPS-веса: P2 выключен, выборка пуста",
        "labels": 0,
        "threshold": 20,
        "holdout": "пуст",
        "candidate": "нет",
        "ips": "выключен",
        "p3": "не разрешён",
        "surprises": _TRAINING_SURPRISES,
    }


__all__ = [
    "SYSTEM_NAMES",
    "colonization_result",
    "demo_station_summary",
    "demo_stations",
    "neutron_route",
    "stats_snapshot",
    "system",
    "terraform_query",
    "terraform_result",
    "training_demo",
]
