"""Monthly rainy-day climatology from daily precipitation observations."""

from __future__ import annotations

import csv
import math
from calendar import monthrange
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date
from pathlib import Path
from statistics import fmean

import numpy as np

from .._deps import require_runtime_deps
from .._paths import PathInput, as_path
from ._io import AtomicOutput
from .rainy_days_stations import station_observations

# A reading this close below the threshold still reaches it. Binary rounding of
# float32 storage or of a packed scale and offset can leave a value at the
# threshold a few units in the last place short of it.
_THRESHOLD_TOLERANCE = 1e-6


def _station_means(
    observations: Iterable[tuple[date, str, float | None]], cutoff: float, max_missing: float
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
        days[day.day] = None if precipitation is None else precipitation >= cutoff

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


def _monthly_means(values_by_month: Mapping[int, Collection[float]]) -> dict[int, float]:
    """Average the station or cell means of each calendar month with equal weight."""
    means = {}
    missing, zero = [], []
    for month in range(1, 13):
        values = values_by_month.get(month, ())
        if not len(values):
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


def _check_parameters(threshold: float, max_missing: float, period: tuple[int, int] | None) -> None:
    if not math.isfinite(threshold) or threshold <= 0:
        raise ValueError("The rainy-day threshold must be finite and positive.")
    if not 0 <= max_missing <= 1:
        raise ValueError("The maximum missing fraction must be between 0 and 1.")
    if period is not None:
        first, last = period
        if not (isinstance(first, int) and isinstance(last, int) and 1 <= first <= last <= 9999):
            raise ValueError("The period must be an inclusive range of calendar years.")


def _check_outputs(output: Path, inspection: Path, inputs: Iterable[Path]) -> None:
    if output == inspection or (
        output.exists() and inspection.exists() and output.samefile(inspection)
    ):
        raise ValueError("The lookup table and inspection CSV must have different output paths.")
    if output in inspection.parents or inspection in output.parents:
        raise ValueError("An output file cannot be a parent directory of the other output.")
    for target in (output, inspection):
        if target.exists() and not target.is_file():
            raise ValueError(f"The output path must be a regular file: {target}")
        ancestor = next(parent for parent in target.parents if parent.exists())
        if not ancestor.is_dir():
            raise ValueError(f"Cannot create {target}: {ancestor} is not a directory.")
    for target in (output, inspection):
        if target.exists() and any(path.exists() and target.samefile(path) for path in inputs):
            raise ValueError(f"Output {target} would overwrite an input file.")


def _write_tables(
    means: dict[int, float],
    output: Path,
    inspection: Path,
    header: Sequence[str],
    rows: Iterable[Sequence[object]],
) -> None:
    # Finish writing both tables before replacing either destination.
    with AtomicOutput(output) as lookup_tmp, AtomicOutput(inspection) as inspection_tmp:
        lookup_tmp.write_text(
            "".join(f"{month} {mean}\n" for month, mean in means.items()), encoding="ascii"
        )
        with inspection_tmp.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)


def build_rainy_days(
    source: PathInput,
    output: PathInput,
    *,
    inspection: PathInput | None = None,
    clone: PathInput | None = None,
    delimiter: str = ";",
    threshold: float = 0.1,
    period: tuple[int, int] | None = None,
    max_missing: float = 0.0,
) -> tuple[Path, Path]:
    """Build the model and inspection tables from a station CSV or directory of daily grids.

    A day counts as rainy at or above the threshold in mm/day, or within one
    part in a million below it, which absorbs the rounding of float32 or packed
    raster values. Rainy days are
    counted at each station, or at each active clone cell of gridded input, per
    year and month. Missing dates and values count toward the missing fraction
    of a full calendar month, and an eligible month contributes its observed
    count without scaling. The means over the years of each station or cell
    then enter the basin mean of the calendar month with equal weight.

    A grid directory requires a catchment clone whose cells with value 1 are
    inside the catchment. Cells with other values are left out, with a warning
    when the clone holds values other than 0 and 1. The optional period
    selects whole years inclusively. Return the lookup and inspection paths.
    The inspection CSV defaults to ``<output stem>_stations.csv`` with each
    station's monthly means, or ``<output stem>_cells.csv`` with a monthly
    summary over the cells for gridded input: the active clone cells, those
    with eligible years, and the mean, minimum and maximum of their means.
    """
    _check_parameters(threshold, max_missing, period)
    cutoff = threshold * (1 - _THRESHOLD_TOLERANCE)
    source, output = as_path(source), as_path(output)
    if not source.exists():
        raise FileNotFoundError(f"Input not found: {source}")
    gridded = source.is_dir()
    if inspection is not None:
        inspection = as_path(inspection)
    else:
        inspection = output.with_name(f"{output.stem}_{'cells' if gridded else 'stations'}.csv")

    if gridded:
        if clone is None:
            raise ValueError("A directory of daily GeoTIFFs requires a catchment clone.")
        if delimiter != ";":
            raise ValueError("A custom delimiter applies only to station CSV input.")
        require_runtime_deps()
        from .rainy_days_grid import check_outputs_outside_inputs, daily_inputs, grid_cell_means

        clone = as_path(clone)
        inputs = (clone, *daily_inputs(source))
        _check_outputs(output.resolve(), inspection.resolve(), inputs)
        check_outputs_outside_inputs(source, clone, (output.resolve(), inspection.resolve()))
        cell_means = grid_cell_means(source, clone, cutoff, max_missing, period)
        covered = {month: cells[~np.isnan(cells)] for month, cells in cell_means.items()}
        means = _monthly_means(covered)
        header = ("month", "active_cells", "covered_cells", "rainy_days", "minimum", "maximum")
        rows = []
        for month, cells in covered.items():
            extremes = float(cells.min()), float(cells.max())
            rows.append((month, cell_means[month].size, cells.size, means[month], *extremes))
    else:
        if clone is not None:
            raise ValueError("A clone applies only to a directory of daily GeoTIFFs.")
        _check_outputs(output.resolve(), inspection.resolve(), (source,))
        observations = station_observations(source, delimiter, period)
        station_means = _station_means(observations, cutoff, max_missing)
        means = _monthly_means(
            {
                month: [months[month] for months in station_means.values() if month in months]
                for month in range(1, 13)
            }
        )
        header = ("station", "month", "rainy_days")
        rows = [
            (station, month, months.get(month))
            for station, months in sorted(station_means.items())
            for month in range(1, 13)
        ]

    _write_tables(means, output.resolve(), inspection.resolve(), header, rows)
    return output, inspection
