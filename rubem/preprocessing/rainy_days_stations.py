"""Read daily precipitation observations from a long or wide station CSV."""

import csv
from collections.abc import Iterator
from datetime import date
from pathlib import Path


def station_observations(
    path: Path, delimiter: str, period: tuple[int, int] | None
) -> Iterator[tuple[date, str, float | None]]:
    """Yield one observation per station-day, preserving blank cells as missing."""
    if len(delimiter) != 1 or delimiter in '\r\n"':
        raise ValueError(
            "The CSV delimiter must be a single character other than a quote or newline."
        )
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, delimiter=delimiter, strict=True)
        try:
            rows = (row for row in reader if row and (len(row) != 1 or row[0].strip()))
            header = [name.strip() for name in next(rows, [])]
            fields = [name.casefold() for name in header]
            if len(header) < 2 or fields[0] != "date":
                raise ValueError(f"{path}: expected a date column followed by station columns.")
            if not all(header) or len(set(header)) != len(header):
                raise ValueError(f"{path}: column names must be nonempty and unique.")
            long_layout = fields == ["date", "station", "value"]
            if not long_layout and {"station", "value"}.issubset(fields):
                raise ValueError(
                    f"{path}: a long station CSV must have exactly date, station, value in that order."
                )
            for row in rows:
                location = f"{path}, line {reader.line_num}"
                if len(row) != len(header):
                    raise ValueError(f"{location}: expected {len(header)} columns, got {len(row)}.")
                try:
                    day = date.fromisoformat(row[0].strip())
                    if day.isoformat() != row[0].strip():
                        raise ValueError
                except ValueError as exc:
                    raise ValueError(
                        f"{location}: expected a YYYY-MM-DD date, got {row[0]!r}."
                    ) from exc
                if period and not period[0] <= day.year <= period[1]:
                    continue
                pairs = [(row[1].strip(), row[2])] if long_layout else zip(header[1:], row[1:])
                for station, field in pairs:
                    try:
                        value = float(field) if field.strip() else None
                    except ValueError as exc:
                        raise ValueError(
                            f"{location}: invalid precipitation {field!r} for {station}."
                        ) from exc
                    yield day, station, value
        except csv.Error as exc:
            raise ValueError(f"{path}, line {reader.line_num}: {exc}") from exc
