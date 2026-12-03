"""Monthly rainy-day climatology from daily precipitation observations."""

from __future__ import annotations

import csv
import math
from calendar import monthrange
from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from statistics import fmean

from .._deps import require_runtime_deps
from .._paths import PathInput, as_path
from ._io import AtomicOutput
from .rainy_days_stations import station_observations


def _station_means(
    observations: Iterable[tuple[date, str, float | None]], threshold: float, max_missing: float
) -> dict[str, dict[int, float]]:
    days_by_month: dict[tuple[str, int, int], dict[int, bool | None]] = defaultdict(dict)
    for day, station, precipitation in observations:
        if not station.strip():
            raise ValueError(f"Missing station identifier on {day}.")
        days = days_by_month[station, day.year, day.month]
        if day.day in days:
            raise ValueError(f"Duplicate observation for station {station!r} on {day}.")
        if precipitation is not None and (not math.isfinite(precipitation) or precipitation < 0):
            raise ValueError(
                f"Precipitation for station {station!r} on {day} must be finite and nonnegative, "
                f"got {precipitation}."
            )
        days[day.day] = None if precipitation is None else precipitation >= threshold

    counts: dict[str, dict[int, list[int]]] = {}
    for (station, year, month), days in days_by_month.items():
        by_month = counts.setdefault(station, {})
        month_length = monthrange(year, month)[1]
        observed = [rainy for rainy in days.values() if rainy is not None]
        if observed and (month_length - len(observed)) / month_length <= max_missing:
            by_month.setdefault(month, []).append(sum(observed))

    return {
        station: {month: fmean(years) for month, years in by_month.items()}
        for station, by_month in counts.items()
    }


def _monthly_means(station_means: dict[str, dict[int, float]]) -> dict[int, float]:
    means = {}
    missing, zero = [], []
    for month in range(1, 13):
        values = [months[month] for months in station_means.values() if month in months]
        if not values:
            missing.append(month)
        else:
            means[month] = fmean(values)
            if means[month] == 0:
                zero.append(month)

    problems = []
    if missing:
        problems.append(f"no coverage for months {missing}")
    if zero:
        problems.append(f"zero mean rainy days for months {zero}")
    if problems:
        raise ValueError("Cannot write the rainy days lookup table: " + "; ".join(problems) + ".")
    return means


def write_rainy_days(
    observations: Iterable[tuple[date, str, float | None]],
    output: Path,
    station_output: Path,
    *,
    threshold: float = 1.0,
    max_missing: float = 0.0,
) -> None:
    """Write the twelve basin means and a CSV of the underlying station means.

    Each observation is a date, station identifier and precipitation in mm/day.
    At or above the threshold, a day counts as rainy. Missing dates and explicit
    missing values count toward the missing fraction of a full calendar month.
    An eligible month contributes its observed rainy-day count without scaling.
    Each station contributes equally to the basin mean for months it covers.
    """
    if not math.isfinite(threshold) or threshold <= 0:
        raise ValueError("The rainy-day threshold must be finite and positive.")
    if not 0 <= max_missing <= 1:
        raise ValueError("The maximum missing fraction must be between 0 and 1.")

    output, station_output = Path(output).resolve(), Path(station_output).resolve()
    if output == station_output or (
        output.exists() and station_output.exists() and output.samefile(station_output)
    ):
        raise ValueError("The lookup table and per-station CSV must have different output paths.")
    if output in station_output.parents or station_output in output.parents:
        raise ValueError("An output file cannot be a parent directory of the other output.")
    for target in (output, station_output):
        if target.exists() and not target.is_file():
            raise ValueError(f"The output path must be a regular file: {target}")

    station_means = _station_means(observations, threshold, max_missing)
    means = _monthly_means(station_means)

    # Finish writing both tables before replacing either destination.
    with AtomicOutput(output) as lookup_tmp, AtomicOutput(station_output) as station_tmp:
        lookup_tmp.write_text(
            "".join(f"{month} {mean}\n" for month, mean in means.items()), encoding="ascii"
        )
        with station_tmp.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("station", "month", "rainy_days"))
            for station, months in sorted(station_means.items()):
                for month in range(1, 13):
                    writer.writerow((station, month, months.get(month)))


def build_rainy_days(
    source: PathInput,
    output: PathInput,
    *,
    per_station: PathInput | None = None,
    clone: PathInput | None = None,
    delimiter: str = ";",
    threshold: float = 1.0,
    period: tuple[int, int] | None = None,
    max_missing: float = 0.0,
) -> tuple[Path, Path]:
    """Build the model and inspection tables from a station CSV or directory of daily grids.

    A grid directory requires a Boolean catchment clone. The optional period
    selects whole years inclusively. Return the lookup and inspection paths,
    defaulting the latter to ``<output stem>_stations.csv`` beside the lookup.
    """
    source, output = as_path(source), as_path(output)
    station_output = (
        as_path(per_station)
        if per_station is not None
        else output.with_name(f"{output.stem}_stations.csv")
    )
    if period is not None:
        first, last = period
        if not (isinstance(first, int) and isinstance(last, int) and 1 <= first <= last <= 9999):
            raise ValueError("The period must be an inclusive range of calendar years.")

    if source.is_dir():
        if clone is None:
            raise ValueError("A directory of daily GeoTIFFs requires a catchment clone.")
        if delimiter != ";":
            raise ValueError("A custom delimiter applies only to station CSV input.")
        require_runtime_deps()
        from .conversions import TIFF_SUFFIXES
        from .rainy_days_grid import grid_observations

        clone = as_path(clone)
        observations = grid_observations(source, clone, period)
        inputs = (clone, *(p for p in source.iterdir() if p.suffix.lower() in TIFF_SUFFIXES))
    else:
        if clone is not None:
            raise ValueError("A clone applies only to a directory of daily GeoTIFFs.")
        observations = station_observations(source, delimiter, period)
        inputs = (source,)

    for target in (output, station_output):
        if target.exists() and any(path.exists() and target.samefile(path) for path in inputs):
            raise ValueError(f"Output {target} would overwrite an input file.")
    write_rainy_days(
        observations, output, station_output, threshold=threshold, max_missing=max_missing
    )
    return output, station_output
