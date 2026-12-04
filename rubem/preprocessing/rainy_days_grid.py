"""Monthly rainy days counted at each active cell of the catchment clone."""

import logging
from calendar import monthrange
from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from itertools import groupby
from pathlib import Path

import numpy as np

from .._paths import PathInput, as_path
from ._io import PreprocessingError, RasterData, _gdal, check_same_geometry, read_raster
from .conversions import TIFF_SUFFIXES
from .rainy_days import _THRESHOLD_TOLERANCE


def _daily_files(directory: Path, clone: Path, period: tuple[int, int] | None) -> dict[date, Path]:
    days = {}
    for path in directory.iterdir():
        if path.suffix.lower() not in TIFF_SUFFIXES or path.resolve() == clone:
            continue
        try:
            day = date.fromisoformat(path.stem)
            if day.isoformat() != path.stem:
                raise ValueError
        except ValueError as exc:
            raise PreprocessingError(f"{path} is not named after a day as YYYY-MM-DD.") from exc
        if period and not period[0] <= day.year <= period[1]:
            continue
        if day in days:
            raise PreprocessingError(f"{days[day]} and {path} are both the raster of {day}.")
        days[day] = path
    if not days:
        bounds = f" within {period[0]} to {period[1]}" if period else ""
        raise PreprocessingError(f"{directory}: no daily raster{bounds}.")
    return days


def _names_a_day(name: str) -> bool:
    """Whether a file name starts with a date, as the daily rasters and their sidecars do."""
    prefix = name[:10]
    try:
        return date.fromisoformat(prefix).isoformat() == prefix
    except ValueError:
        return False


def daily_inputs(directory: PathInput) -> list[Path]:
    """Return the GeoTIFFs and date-named files, such as sidecars, of the daily directory."""
    return [
        path
        for path in as_path(directory).iterdir()
        if path.suffix.lower() in TIFF_SUFFIXES or _names_a_day(path.name)
    ]


def check_outputs_outside_inputs(
    directory: PathInput, clone: PathInput, outputs: Iterable[Path]
) -> None:
    """Reject outputs that would replace a clone file or join the daily raster series.

    The clone's files are those GDAL reads with it, such as an external mask or
    an auxiliary metadata file, and for a VRT its sources and their own files.
    In the daily directory, an output may neither be a GeoTIFF nor start with a
    date, as the rasters and their sidecars do.
    """
    from .alignment import _backing_files

    clone = as_path(clone)
    if not clone.is_file():
        raise FileNotFoundError(f"Raster not found: {clone}")
    gdal = _gdal()
    try:
        # Report a clone that GDAL cannot open before any daily raster is read.
        gdal.OpenEx(str(clone), gdal.OF_RASTER)
    except RuntimeError as e:
        raise PreprocessingError(f"{clone} cannot be opened as a raster: {e}") from e
    clone_files = _backing_files(clone)
    directory = as_path(directory).resolve()
    for output in (as_path(path).resolve() for path in outputs):
        if output in clone_files:
            raise PreprocessingError(f"Output {output} would overwrite a file of the clone.")
        if output.parent == directory and (
            output.suffix.lower() in TIFF_SUFFIXES or _names_a_day(output.name)
        ):
            raise PreprocessingError(
                f"Output {output} would join the daily rasters: choose a name that is neither "
                "a GeoTIFF nor starts with a date, or another directory."
            )


def _active_cells(clone: RasterData) -> np.ndarray:
    """Return the cells with value 1, warning about any value other than 0 and 1.

    The clone is read in physical values, so its NaN, no-data and masked cells
    are NaN and lie outside the catchment without a warning. An infinite value
    is listed with the other values.
    """
    defined = clone.mask() | np.isinf(clone.array)
    others = np.unique(clone.array[defined & (clone.array != 0) & (clone.array != 1)])
    if others.size:
        # The shortest form that reads back as the same value, so that a value such
        # as 1.0000001 does not print as 1, without a trailing ".0" on whole numbers.
        listed = ", ".join(str(float(value)).removesuffix(".0") for value in others[:10])
        logging.getLogger(__name__).warning(
            "%s holds values other than 0 and 1 (%s): only cells with value 1 are inside "
            "the catchment; the others are left out.",
            clone.source,
            listed + (", ..." if others.size > 10 else ""),
        )
    active = defined & (clone.array == 1)
    if not active.any():
        raise PreprocessingError(f"{clone.source} sets no cell to 1.")
    return active


def grid_cell_means(
    directory: PathInput,
    clone: PathInput,
    cutoff: float,
    max_missing: float,
    period: tuple[int, int] | None = None,
) -> dict[int, np.ndarray]:
    """Return, for each calendar month, the mean rainy days of each active cell.

    Each active clone cell is counted as a station would be: a valid value at or
    above the cutoff in mm/day is a rainy day, and an absent raster or a NaN,
    no-data or masked cell is a missing day of that cell. A value inside the
    catchment that is infinite, or negative by more than one part in a million
    of the cutoff, raises :class:`PreprocessingError`; a smaller negative value,
    as a packed zero can decode to, is a dry day. A cell-month enters the mean of
    its calendar month only with at least one observed day and a missing fraction of at most
    ``max_missing``. Each array has one value per active cell, in row-major
    order, and NaN for a cell without eligible years in that month.
    """
    if period and period[0] > period[1]:
        raise PreprocessingError("The period must give the first year before the last.")
    days = _daily_files(as_path(directory), as_path(clone).resolve(), period)
    reference = read_raster(clone, physical_values=True)
    active = _active_cells(reference)
    cells = int(active.sum())
    # Rainy-day totals and eligible years of each cell, by calendar month.
    totals = np.zeros((12, cells), dtype=np.int32)
    years = np.zeros((12, cells), dtype=np.int32)

    # Decoding a packed zero can leave it just below zero, as 3 * 0.3 - 0.9 = -1.1e-16
    # and the float32 terms 3 * 0.1f - 0.3f = -7.5e-9 do. Within the tolerance of the
    # threshold below zero, a reading is such a zero: a dry day.
    floor = -cutoff * _THRESHOLD_TOLERANCE
    months = groupby(sorted(days.items()), key=lambda item: (item[0].year, item[0].month))
    for (year, month), group in months:
        rainy = np.zeros(cells, dtype=np.int32)
        observed = np.zeros(cells, dtype=np.int32)
        for _, path in group:
            raster = read_raster(path, physical_values=True)
            check_same_geometry(reference, raster, "Rainy days")
            # A native PCRaster clone may lack a CRS. Keep the first known CRS for later days.
            if not reference.projection and raster.projection:
                reference = replace(reference, projection=raster.projection, source=raster.source)
            values, valid = raster.array[active], raster.mask()[active]
            if np.isinf(values).any():
                raise PreprocessingError(
                    f"{path} holds infinite precipitation inside the catchment."
                )
            if (values[valid] < floor).any():
                raise PreprocessingError(
                    f"{path} holds negative precipitation inside the catchment."
                )
            if not valid.any():
                logging.getLogger(__name__).warning(
                    "%s has no valid catchment cells and counts as missing.", path
                )
            observed += valid
            rainy += valid & (values >= cutoff)
        length = monthrange(year, month)[1]
        eligible = (observed > 0) & ((length - observed) / length <= max_missing)
        totals[month - 1] += np.where(eligible, rainy, 0)
        years[month - 1] += eligible

    with np.errstate(invalid="ignore"):
        return {month: totals[month - 1] / years[month - 1] for month in range(1, 13)}
