"""Publish Earth Engine rasters, their source recipe and the series manifest together."""

from __future__ import annotations

import json
import logging
import os
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from dateutil.relativedelta import relativedelta

from ..file._naming import output_raster_filename, raster_series_filename
from ._io import (
    PreprocessingError,
    RasterData,
    ValueScale,
    _gdal,
    check_same_geometry,
    read_raster,
    write_geotiff,
    write_manifest,
    write_pcraster_map,
)
from .gee_grid import MISSING, download_grid, study_region
from .gee_products import build_image, product_info

_PREFIX = {
    "ndvi": "ndvi",
    "precipitation": "prec",
    "rainy-days": "wetdays",
    "pet": "etp",
    "relative-humidity": "rh",
    "wind": "wind",
    "dem": "dem",
    "soil": "soil",
}


def _initialize(project):
    try:
        import ee
    except ImportError as exc:
        raise PreprocessingError(
            "Install the Earth Engine client with pip install 'rubem[gee]'."
        ) from exc
    try:
        ee.Initialize(project=project)
    except Exception as exc:
        raise PreprocessingError(
            "Earth Engine initialization failed. Check your credentials, network connection "
            f"and access to the registered Cloud project {project!r}."
        ) from exc
    return ee


def _periods(variable, start, end):
    if variable in {"dem", "soil"}:
        if start is not None or end is not None:
            raise PreprocessingError("Static rasters do not take start or end dates.")
        return [(None, None)]
    if not start or not end:
        raise PreprocessingError("Monthly series need start and end dates (YYYY-MM-01).")
    try:
        first, stop = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError as exc:
        raise PreprocessingError("Dates must be calendar dates in YYYY-MM-01 form.") from exc
    if first >= stop or first.day != 1 or stop.day != 1:
        raise PreprocessingError(
            "Give whole calendar months with a start date before the exclusive end date."
        )
    periods = []
    while first < stop:
        following = first + relativedelta(months=1)
        periods.append((first.isoformat(), following.isoformat()))
        first = following
    return periods


def _active_cells(clone: RasterData) -> np.ndarray:
    """Mark the catchment: the clone cells with value 1.

    Cells with any other value, or missing in the clone, are outside. A clone
    with values other than 0 and 1 draws a warning; one without a cell set to 1
    stops the run.
    """
    defined = clone.mask()
    others = np.unique(clone.array[defined & (clone.array != 0) & (clone.array != 1)])
    if others.size:
        logging.getLogger(__name__).warning(
            "%s holds values other than 0 and 1 (%s): only cells with value 1 are inside "
            "the catchment; the others are left out.",
            clone.source,
            ", ".join(f"{value:g}" for value in others[:10]),
        )
    active = defined & (clone.array == 1)
    if not active.any():
        raise PreprocessingError(f"{clone.source} sets no cell to 1.")
    return active


def _rainy_days_table(directory, members, inside):
    """Average wet-day counts across years at each cell, then across the catchment's cells.

    ``inside`` marks the catchment cells (value 1 in the clone). Cells outside
    it, and cells without a count in any year (outside ``--area`` or masked by
    the source), do not enter the mean.
    """
    by_month = defaultdict(list)
    for start, name in members:
        by_month[date.fromisoformat(start).month].append(directory / name)
    lines = []
    for month, files in sorted(by_month.items()):
        total = np.zeros(inside.shape, dtype=np.float64)
        count = np.zeros(inside.shape, dtype=np.int32)
        for file in files:
            raster = read_raster(file)
            valid = raster.mask()
            total[valid] += raster.array[valid]
            count[valid] += 1
        covered = (count > 0) & inside
        if not covered.any():
            raise PreprocessingError(f"rainy-days month {month}: no catchment cell has a count.")
        lines.append(f"{month} {np.mean(total[covered] / count[covered]):.12g}\n")
    (directory / "rainy_days.txt").write_text("".join(lines), encoding="ascii")


def download(
    variable: str,
    *,
    project: str,
    clone: Path,
    output_dir: Path,
    area: Path | None = None,
    georeference: Path | None = None,
    start: str | None = None,
    end: str | None = None,
    prefix: str | None = None,
    output_format: str = "tif",
    first_step: int = 1,
    source: str | None = None,
    statistic: str | None = None,
    asset: str | None = None,
    threshold: float | None = None,
) -> list[Path]:
    """Download a static image or a half-open range of whole calendar months.

    Only clone cells with value 1 receive values; the other cells are written
    as missing. ``threshold`` is the rainy-day threshold in mm/day
    (``rainy-days`` only, 0.1 by default); a day counts when its precipitation
    is at or above it, or within one part in a million below it.
    """
    if not project or not project.strip():
        raise PreprocessingError("A registered Earth Engine project is required.")
    recipe = product_info(variable, source, statistic, asset, threshold)
    periods = _periods(variable, start, end)
    prefix = _PREFIX[variable] if prefix is None else prefix
    if not prefix or any(char in prefix for char in ("/", "\\", ".", ":")):
        raise PreprocessingError("Choose a filename prefix without dots or path separators.")
    if output_format not in {"map", "tif"}:
        raise PreprocessingError("The output format must be map or tif.")
    if variable in {"dem", "soil"}:
        if first_step != 1:
            raise PreprocessingError("The first step only applies to a monthly series.")
        names = [f"{prefix}.{output_format}"]
    elif output_format == "tif":
        names = [
            output_raster_filename(prefix, i, "tif")
            for i in range(first_step, first_step + len(periods))
        ]
    else:
        names = [
            raster_series_filename(prefix, i) for i in range(first_step, first_step + len(periods))
        ]

    destination = Path(os.path.abspath(output_dir))
    if destination.exists() or destination.is_symlink():
        raise PreprocessingError(f"Choose a new output directory: {destination} already exists.")
    grid = read_raster(clone)
    # Cells with value 1 are inside the catchment; the others are written as missing.
    inside = _active_cells(grid)
    crs = grid.projection
    if georeference:
        reference = read_raster(georeference)
        check_same_geometry(grid, reference, "georeference")
        crs = crs or reference.projection
    if not crs:
        raise PreprocessingError(
            "The clone needs a CRS. Supply a georeference raster with the same grid."
        )

    if output_format == "map" and (
        grid.is_rotated
        or grid.cell_size <= 0
        or not np.isclose(-grid.geotransform[5], grid.cell_size, rtol=1e-9, atol=0)
    ):
        raise PreprocessingError("PCRaster maps need north-up square cells.")

    ee = _initialize(project)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as work:
        # Download into staging so a failed request leaves the destination available for retry.
        staging = Path(work) / "download"
        staging.mkdir()
        try:
            region = study_region(ee, grid, area, crs)
            for (begin, stop), name in zip(periods, names, strict=True):
                image = build_image(ee, variable, recipe, region, begin, stop)
                data = download_grid(image, grid, crs)
                data[~inside] = MISSING
                if not (np.isfinite(data) & (data != MISSING)).any():
                    raise PreprocessingError(
                        f"{variable} {begin or name}: no valid cells inside the catchment."
                    )
                if output_format == "map":
                    write_pcraster_map(
                        staging / name, data, ValueScale.SCALAR, grid.geotransform, MISSING
                    )
                else:
                    write_geotiff(staging / name, data, grid.geotransform, crs, MISSING)
        except ee.EEException as exc:
            raise PreprocessingError(
                f"Could not build {variable} from Earth Engine: {exc}"
            ) from exc

        members = [(begin, name) for (begin, _), name in zip(periods, names, strict=True)]
        if variable == "rainy-days":
            _rainy_days_table(staging, members, inside)
        provenance = {
            "variable": variable,
            "recipe": recipe,
            "project": project,
            "start_inclusive": start,
            "end_exclusive": end,
            "format": output_format,
            "nodata": _output_nodata(staging / names[0]),
            "downloaded_utc": datetime.now(UTC).isoformat(),
            "clone": str(clone),
            "area": str(area) if area else None,
            "georeference": str(georeference) if georeference else None,
            "grid": {
                "crs": crs,
                "gdal_transform": grid.geotransform,
                "width": grid.cols,
                "height": grid.rows,
            },
            "members": [
                {"start": begin, "end_exclusive": stop, "file": name}
                for (begin, stop), name in zip(periods, names, strict=True)
            ],
        }
        (staging / "provenance.json").write_text(
            json.dumps(provenance, indent=2) + "\n", encoding="utf-8"
        )
        write_manifest(
            staging,
            [
                (
                    recipe["collection"]
                    if begin is None
                    else f"{recipe['collection']} [{begin}, {stop})",
                    str(destination / name),
                )
                for (begin, stop), name in zip(periods, names, strict=True)
            ],
        )
        _publish(staging, destination)
    return [destination / name for name in names]


def _publish(staging: Path, destination: Path) -> None:
    """Publish a complete directory without overwriting another run."""
    reserved = False
    try:
        # POSIX rename can replace an existing empty directory. Reserve the name
        # exclusively first. On Windows rename itself refuses an existing target.
        if os.name != "nt":
            destination.mkdir()
            reserved = True
        staging.rename(destination)
    except FileExistsError as exc:
        raise PreprocessingError(
            f"Another process created {destination} during the download."
        ) from exc
    except OSError as exc:
        if reserved and not any(destination.iterdir()):
            destination.rmdir()
        raise PreprocessingError(f"Could not publish the downloaded series: {exc}") from exc


def _output_nodata(path: Path) -> float:
    """Read the persisted sentinel; the PCRaster driver uses its native missing value."""
    dataset = _gdal().Open(str(path))
    try:
        return dataset.GetRasterBand(1).GetNoDataValue()
    finally:
        dataset = None
