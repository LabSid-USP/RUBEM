"""Fill monthly NDVI gaps with observed land-cover class means (supplement §3.1.5)."""

import csv
import logging
import os
import re
from bisect import bisect_right
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from .._paths import PathInput, as_path
from ..configuration.raster_series_resolver import step_to_date
from ..file._naming import (
    OUTPUT_RASTER_NAME_LENGTH,
    RASTER_SERIES_BASENAME_LENGTH,
    geotiff_series_pattern,
    output_raster_filename,
    raster_series_filename,
    raster_series_pattern,
)
from ..file._readers import is_geotiff
from ._io import (
    PreprocessingError,
    RasterData,
    _gdal,
    check_same_geometry,
    read_raster,
    write_geotiff,
    write_manifest,
)
from ._ndvi_statistics import fill_plan, month_statistics

progress = logging.getLogger("rubem.progress")


@dataclass(frozen=True)
class _Month:
    step: int
    year: int
    ndvi: Path
    cover: Path


def _members(directory: Path, prefix: str, *, annual: bool = False) -> dict[int, Path]:
    """Index the model series once, retaining the actual spelling of each name."""
    maps = raster_series_pattern(prefix) if _fits_map_names(prefix) else None
    tiffs = (
        geotiff_series_pattern(prefix)
        if not annual or len(prefix) < OUTPUT_RASTER_NAME_LENGTH
        else None
    )
    annual_tiff = (
        re.compile(rf"{re.escape(prefix)}[0-9]{{4}}\.tiff?", re.IGNORECASE) if annual else None
    )
    members = {}
    formats = set()
    for path in directory.iterdir():
        if not path.is_file():
            continue
        if maps and maps.fullmatch(path.name):
            digits = path.name[len(prefix) :].replace(".", "")
            raster_format = "PCRaster"
        elif is_geotiff(path) and (
            (tiffs and tiffs.fullmatch(path.name))
            or (annual_tiff and annual_tiff.fullmatch(path.name))
        ):
            digits = path.stem[len(prefix) :]
            raster_format = "GeoTIFF"
        else:
            continue
        key = int(digits)
        if key == 0:
            continue
        if key in members:
            raise PreprocessingError(f"Duplicate series member {key}: {members[key]} and {path}.")
        formats.add(raster_format)
        members[key] = path
    if len(formats) > 1:
        raise PreprocessingError(f"The {prefix} series in {directory} mixes PCRaster and GeoTIFF.")
    return members


def _fits_map_names(prefix: str) -> bool:
    """Whether the prefix can start an 8.3 PCRaster series name, whose dot separates the step."""
    return len(prefix) < RASTER_SERIES_BASENAME_LENGTH and "." not in prefix


def _missing_member(
    what: str, directory: Path, prefix: str, key: int, members: dict[int, Path], *, annual: bool
) -> PreprocessingError:
    """Name the file that would hold a missing member and list the files that start with the prefix.

    Only the names :func:`_members` recognizes are given, in the format of the
    members already found; other names are not accepted.
    """
    known = next(iter(members.values()), None)
    geotiff = None if known is None else is_geotiff(known)
    expected = []
    reason = ""
    if geotiff is not True and _fits_map_names(prefix):
        try:
            expected.append(raster_series_filename(prefix, key))
        except ValueError as error:
            reason = str(error)
    if geotiff is not False:
        if not annual or len(prefix) < OUTPUT_RASTER_NAME_LENGTH:
            try:
                expected.append(output_raster_filename(prefix, key, "tif"))
            except ValueError as error:
                reason = reason or str(error)
        if annual:
            expected.append(f"{prefix}{key:04d}.tif")
    # A six-character annual prefix gives the same GeoTIFF name in both patterns.
    expected = list(dict.fromkeys(expected))
    if expected:
        names = expected[-1]
        if len(expected) > 1:
            names = f"{', '.join(expected[:-1])} or {names}"
        message = f"Missing {what}: expected {names} in {directory}."
    else:
        message = f"Missing {what} in {directory}: {reason}"
    # Match the prefix as _members does, case-insensitively.
    starts = re.compile(re.escape(prefix), re.IGNORECASE)
    found = sorted(
        (path.name for path in directory.iterdir() if path.is_file() and starts.match(path.name)),
        key=lambda name: (name.casefold(), name),
    )
    if not found:
        return PreprocessingError(f"{message} No file there starts with '{prefix}'.")
    return PreprocessingError(
        f"{message} Files there that start with '{prefix}': {', '.join(found)}."
    )


def _read_months(months: list[_Month], clone: RasterData):
    # Annual and sparse land cover series usually reuse a map for many months.
    reference = clone
    previous = None
    for month in months:
        if month.cover != previous:
            cover = read_raster(month.cover, apply_mask_band=True)
            check_same_geometry(reference, cover, "Land cover")
            if not reference.projection and cover.projection:
                reference = replace(clone, projection=cover.projection)
            previous = month.cover
        ndvi = read_raster(month.ndvi, apply_mask_band=True)
        check_same_geometry(reference, ndvi, "NDVI")
        if not reference.projection and ndvi.projection:
            reference = replace(clone, projection=ndvi.projection)
        yield ndvi, cover


def _fill_values(
    ndvi: RasterData, cover: RasterData, plan: dict[int, tuple[int, float]], path: Path
) -> np.ndarray:
    valid = ndvi.mask()
    # PCRaster scalar maps store Float32. Promote integer TIFFs so means can be fractional.
    dtype = np.result_type(ndvi.array.dtype, np.float32) if is_geotiff(path) else np.float32
    values = ndvi.array.astype(dtype)
    if values.dtype != ndvi.array.dtype:
        with np.errstate(invalid="ignore", over="ignore"):
            restored = values[valid].astype(ndvi.array.dtype)
        if not np.array_equal(restored, ndvi.array[valid]):
            raise PreprocessingError(
                f"{path}: the output cannot preserve all observed values exactly."
            )
    values[~valid] = np.nan
    gaps = ~valid & cover.mask()
    for category, (_, mean) in plan.items():
        encoded = (mean - ndvi.offset) / ndvi.scale
        if not np.isfinite(encoded) or abs(encoded) > np.finfo(dtype).max:
            raise PreprocessingError(
                f"{path}: the fill value for class {category} is out of range."
            )
        values[gaps & (cover.array == category)] = encoded
    return values


def _reads_as(values: np.ndarray, marker: float) -> bool:
    """Whether a value equals the no-data marker or lies close enough for GDAL to mask it.

    GDAL's no-data mask treats floating-point values within a few units of
    single precision of the marker as missing; a wider margin keeps clear of it.
    """
    values = values.astype(np.float64)
    near = np.abs(values - marker) <= 4 * np.finfo(np.float32).eps * np.abs(values + marker)
    return bool(np.any((values == marker) | near))


def _write_member(target: Path, ndvi: RasterData, values: np.ndarray) -> None:
    if is_geotiff(target):
        # RUBEM validators compare no-data by equality, so prefer a finite marker.
        missing = ndvi.nodata
        if (
            missing is None
            or not np.isfinite(missing)
            or abs(missing) > float(np.finfo(values.dtype).max)
            or _reads_as(values, missing)
        ):
            missing = None
            if np.isnan(values).any():
                missing = np.finfo(values.dtype).min
                while _reads_as(values, missing):
                    missing = np.nextafter(missing, values.dtype.type(0))
        if missing is not None:
            values[np.isnan(values)] = missing
        write_geotiff(
            target,
            values,
            ndvi.geotransform,
            ndvi.projection,
            nodata=missing,
            scale=ndvi.scale,
            offset=ndvi.offset,
        )
        return

    gdal = _gdal()
    # GDAL stores a PCRaster CRS in an adjacent .aux.xml, published with the series.
    try:
        with gdal.GetDriverByName("PCRaster").Create(
            str(target),
            ndvi.cols,
            ndvi.rows,
            1,
            gdal.GDT_Float32,
            options=["PCRASTER_VALUESCALE=VS_SCALAR"],
        ) as dataset:
            dataset.SetGeoTransform(ndvi.geotransform)
            if ndvi.projection:
                dataset.SetProjection(ndvi.projection)
            band = dataset.GetRasterBand(1)
            if ndvi.scale != 1:
                band.SetScale(ndvi.scale)
            if ndvi.offset != 0:
                band.SetOffset(ndvi.offset)
            missing = band.GetNoDataValue()
            if np.any(values == missing):
                raise PreprocessingError(
                    f"{target.name}: a value equals the PCRaster no-data value."
                )
            values[~np.isfinite(values)] = missing
            band.WriteArray(values)
            dataset.FlushCache()
    except RuntimeError as exc:
        raise PreprocessingError(f"Cannot write PCRaster member {target.name}: {exc}") from exc


def fill_ndvi(
    input_dir: PathInput,
    prefix: str,
    land_cover: PathInput,
    land_cover_prefix: str,
    clone: PathInput,
    output_dir: PathInput,
    *,
    first_step: int,
    last_step: int,
    start_year: int,
    start_month: int,
    land_cover_mode: str = "annual",
) -> list[Path]:
    """Write a new NDVI series, its fill counts and manifest. The start date labels first_step."""
    if first_step < 1 or first_step > last_step:
        raise PreprocessingError("Steps must satisfy 1 <= first step <= last step.")
    if land_cover_mode not in {"annual", "steps"}:
        raise PreprocessingError("Land cover mode must be annual or steps.")
    annual = land_cover_mode == "annual"
    for label, value, by_step in (
        ("NDVI", prefix, True),
        ("Land cover", land_cover_prefix, not annual),
    ):
        if not value or any(sep in value for sep in {"/", "\\", os.sep}):
            raise PreprocessingError(
                f"{label} prefix {value!r} must be the nonempty start of a file name, "
                "without a path separator."
            )
        if by_step and len(value) >= OUTPUT_RASTER_NAME_LENGTH:
            raise PreprocessingError(
                f"{label} prefix {value!r} leaves no digit for the step: step-numbered "
                f"series names take at most {OUTPUT_RASTER_NAME_LENGTH - 1} prefix characters."
            )
    start = date(start_year, start_month, 1)
    destination = as_path(output_dir)
    if destination.exists() or destination.is_symlink():
        raise PreprocessingError(f"Choose a new output directory: {destination} already exists.")

    ndvi_dir, cover_dir = as_path(input_dir), as_path(land_cover)
    members = _members(ndvi_dir, prefix)
    covers = _members(cover_dir, land_cover_prefix, annual=annual)
    cover_steps = sorted(covers)
    months = []
    for step in range(first_step, last_step + 1):
        if step not in members:
            raise _missing_member(
                f"NDVI raster for step {step}", ndvi_dir, prefix, step, members, annual=False
            )
        year = step_to_date(step - first_step + 1, start).year
        if annual:
            if year not in covers:
                raise _missing_member(
                    f"land cover for year {year} (step {step})",
                    cover_dir,
                    land_cover_prefix,
                    year,
                    covers,
                    annual=True,
                )
            cover = covers[year]
        else:
            index = bisect_right(cover_steps, step)
            if index == 0:
                raise _missing_member(
                    f"land cover at or before step {step}",
                    cover_dir,
                    land_cover_prefix,
                    step,
                    covers,
                    annual=False,
                )
            cover = covers[cover_steps[index - 1]]
        months.append(_Month(step, year, members[step], cover))

    reference = read_raster(clone)
    statistics = [month_statistics(ndvi, cover) for ndvi, cover in _read_months(months, reference)]
    plans = fill_plan(statistics, [month.year for month in months])

    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        # Renaming the complete directory publishes the maps and their GDAL sidecars together.
        stage = Path(temporary) / "series"
        stage.mkdir()
        with (stage / "summary.csv").open("w", newline="", encoding="utf-8") as stream:
            summary = csv.writer(stream)
            summary.writerow(("step", "class", "criterion", "cells"))
            for month, stats, plan, (ndvi, cover) in zip(
                months, statistics, plans, _read_months(months, reference), strict=True
            ):
                values = _fill_values(ndvi, cover, plan, month.ndvi)
                counts = [0, 0, 0]
                for category, (criterion, _) in plan.items():
                    count = stats.gaps[category]
                    counts[criterion - 1] += count
                    summary.writerow((month.step, category, criterion, count))
                _write_member(stage / month.ndvi.name, ndvi, values)
                progress.info(
                    "Step %d filled cells: criterion 1=%d, 2=%d, 3=%d", month.step, *counts
                )
        paths = [destination / month.ndvi.name for month in months]
        write_manifest(
            stage,
            (
                (str(source), str(target))
                for month, target in zip(months, paths, strict=True)
                for source in (month.ndvi, month.cover)
            ),
        )
        stage.rename(destination)
    return paths
