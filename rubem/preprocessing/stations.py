"""Station coordinates and monthly observations shared by preprocessing tools.

Both readers accept ``allow_missing`` to opt into missing data: blank value
cells, absent long-layout observations and internal long-layout step-label
gaps read as ``NaN``, while malformed tokens, explicitly non-finite values
and coordinate or duplicate errors are refused either way.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import numpy as np

from .._paths import PathInput, as_path
from ._io import PreprocessingError

# Limit the extra cells introduced when a sparse long file becomes a dense matrix.
MAX_MISSING_CELLS = 10_000_000


class StationsFormat(StrEnum):
    MATRIX = "matrix"
    LONG = "long"


@dataclass(frozen=True)
class Stations:
    """Station coordinates and their values per step (``values[step_index, station]``)."""

    x: np.ndarray
    y: np.ndarray
    values: np.ndarray
    ids: tuple[str, ...]

    @property
    def steps(self) -> int:
        return int(self.values.shape[0])


def read_stations_matrix(
    path: PathInput, delimiter: str = ";", *, allow_missing: bool = False
) -> Stations:
    """Read the legacy layout: one row per station, ``x;y;v1;v2;...``.

    With ``allow_missing`` a blank value cell reads as ``NaN``; malformed and
    explicitly non-finite cells, blank coordinates, ragged rows and
    non-finite coordinates are still refused.
    """
    file = as_path(path)
    rows = _read_rows(file, delimiter)
    parsed = []
    for number, row in rows:
        if len(row) < 3:
            raise PreprocessingError(f"{file}: line {number} needs x, y and at least one value.")
        values_row = []
        for column, cell in enumerate(row):
            if allow_missing and column >= 2 and not cell.strip():
                values_row.append(math.nan)
                continue
            try:
                value = float(cell)
            except ValueError as e:
                raise PreprocessingError(f"{file}: line {number} has a non-numeric cell.") from e
            if not math.isfinite(value):
                raise PreprocessingError(f"{file}: line {number} has a non-finite value.")
            values_row.append(value)
        parsed.append(values_row)
    widths = {len(row) for row in parsed}
    if len(widths) != 1:
        raise PreprocessingError(
            f"{file}: the rows have different numbers of columns {sorted(widths)}."
        )
    table = np.array(parsed, dtype=float)
    return Stations(
        x=table[:, 0],
        y=table[:, 1],
        values=table[:, 2:].T.copy(),
        ids=tuple(str(i + 1) for i in range(table.shape[0])),
    )


def read_stations_long(
    path: PathInput, delimiter: str = ";", *, allow_missing: bool = False
) -> Stations:
    """Read the long layout: ``step;id;x;y;value`` with a header line.

    Every station must appear once for every step, with the same coordinates.
    With ``allow_missing`` a station may be absent from a step, its value
    cell may be blank, and the step labels may have internal gaps; each of
    those reads as ``NaN``, and the labels must still start at 1. Malformed
    tokens, explicitly non-finite values and coordinate or duplicate errors
    are still refused, and missing cells are bounded by :data:`MAX_MISSING_CELLS`.
    """
    file = as_path(path)
    rows = _read_rows(file, delimiter)
    if not rows:
        raise PreprocessingError(f"{file}: the station file is empty.")
    header = [cell.strip().lower() for cell in rows[0][1]]
    expected = ["step", "id", "x", "y", "value"]
    if header != expected:
        raise PreprocessingError(
            f"{file}: expected the header {';'.join(expected)}, got {';'.join(header)}."
        )
    coordinates: dict[str, tuple[float, float]] = {}
    values: dict[int, dict[str, float]] = {}
    for number, row in rows[1:]:
        if len(row) != 5:
            raise PreprocessingError(f"{file}: line {number} needs 5 columns.")
        blank_value = allow_missing and not row[4].strip()
        try:
            step = int(row[0])
            station = row[1].strip()
            x, y = float(row[2]), float(row[3])
            value = math.nan if blank_value else float(row[4])
        except ValueError as e:
            raise PreprocessingError(f"{file}: line {number} has a non-numeric cell.") from e
        if not (math.isfinite(x) and math.isfinite(y) and (blank_value or math.isfinite(value))):
            raise PreprocessingError(f"{file}: line {number} has a non-finite value.")
        if step < 1:
            raise PreprocessingError(f"{file}: line {number}: steps start at 1.")
        known = coordinates.setdefault(station, (x, y))
        if known != (x, y):
            raise PreprocessingError(
                f"{file}: station {station} has different coordinates on line {number}."
            )
        if station in values.setdefault(step, {}):
            raise PreprocessingError(f"{file}: station {station} appears twice for step {step}.")
        values[step][station] = value
    steps = sorted(values)
    if allow_missing:
        if not steps or steps[0] != 1:
            raise PreprocessingError(f"{file}: steps must start at 1, got {steps}.")
        if steps[-1] * len(coordinates) - (len(rows) - 1) > MAX_MISSING_CELLS:
            raise PreprocessingError(
                f"{file}: expanding the sparse station file would add more than {MAX_MISSING_CELLS} missing cells."
            )
    elif steps != list(range(1, len(steps) + 1)):
        raise PreprocessingError(f"{file}: steps must run from 1 without gaps, got {steps}.")
    ids = tuple(sorted(coordinates, key=lambda s: (len(s), s)))
    count = steps[-1] if allow_missing else len(steps)
    matrix = (
        np.full((count, len(ids)), math.nan)
        if allow_missing
        else np.empty((count, len(ids)), dtype=float)
    )
    for step in steps:
        observed = values[step]
        if not allow_missing and len(observed) != len(ids):
            missing = [station for station in ids if station not in observed]
            raise PreprocessingError(f"{file}: step {step} lacks the station(s) {missing}.")
        matrix[step - 1] = [observed.get(station, math.nan) for station in ids]
    return Stations(
        x=np.array([coordinates[s][0] for s in ids]),
        y=np.array([coordinates[s][1] for s in ids]),
        values=matrix,
        ids=ids,
    )


def _read_rows(file: Path, delimiter: str) -> list[tuple[int, list[str]]]:
    if not file.is_file():
        raise FileNotFoundError(f"Station file not found: {file}")
    with file.open(encoding="utf-8", newline="") as handle:
        return [
            (number, row)
            for number, row in enumerate(csv.reader(handle, delimiter=delimiter), start=1)
            if any(cell.strip() for cell in row)
        ]


def duplicate_station_coordinates(stations: Stations) -> str | None:
    """Describe coordinates shared by multiple stations, or return ``None``."""
    stations_by_coordinate: dict[tuple[float, float], list[str]] = {}
    for station_id, x, y in zip(stations.ids, stations.x, stations.y):
        stations_by_coordinate.setdefault((float(x), float(y)), []).append(station_id)
    duplicated = {
        coordinate: ids for coordinate, ids in stations_by_coordinate.items() if len(ids) > 1
    }
    if not duplicated:
        return None
    return "; ".join(
        f"stations {', '.join(ids)} share coordinate {coordinate}"
        for coordinate, ids in duplicated.items()
    )


def read_stations(
    path: PathInput, layout: StationsFormat, delimiter: str = ";", *, allow_missing: bool = False
) -> Stations:
    return (
        read_stations_long(path, delimiter, allow_missing=allow_missing)
        if layout is StationsFormat.LONG
        else read_stations_matrix(path, delimiter, allow_missing=allow_missing)
    )
