"""Daily precipitation averaged over the true cells of the catchment clone."""

import logging
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np

from .._paths import PathInput, as_path
from ._io import PreprocessingError, RasterData, check_same_geometry, read_raster
from .conversions import TIFF_SUFFIXES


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


def _active_cells(clone: RasterData) -> np.ndarray:
    defined = clone.mask()
    if (defined & (clone.array != 0) & (clone.array != 1)).any():
        raise PreprocessingError(f"{clone.source} is not a Boolean mask: expected 0 or 1.")
    active = defined & (clone.array == 1)
    if not active.any():
        raise PreprocessingError(f"{clone.source} sets no cell to 1.")
    return active


def grid_observations(
    directory: PathInput, clone: PathInput, period: tuple[int, int] | None = None
) -> Iterator[tuple[date, str, float | None]]:
    """Yield one catchment mean per dated raster; a day without valid cells is missing."""
    if period and period[0] > period[1]:
        raise PreprocessingError("The period must give the first year before the last.")
    days = _daily_files(as_path(directory), as_path(clone).resolve(), period)
    reference = read_raster(clone, physical_values=True)
    active = _active_cells(reference)
    for day, path in sorted(days.items()):
        raster = read_raster(path, physical_values=True)
        check_same_geometry(reference, raster, "Rainy days")
        # A native PCRaster clone may lack a CRS. Keep the first known CRS for later days.
        if not reference.projection and raster.projection:
            reference = replace(reference, projection=raster.projection, source=raster.source)
        values = raster.array[active & raster.mask()]
        if (values < 0).any():
            raise PreprocessingError(f"{path} holds negative precipitation inside the catchment.")
        if not values.size:
            logging.getLogger(__name__).warning(
                "%s has no valid catchment cells and counts as missing.", path
            )
        yield day, "clone", float(values.mean()) if values.size else None
