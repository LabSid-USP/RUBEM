"""Conversions between GeoTIFF files and PCRaster maps and map series."""

from __future__ import annotations

import logging
import os
import shlex
from collections.abc import Sequence
from dataclasses import replace
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, Context, Decimal
from pathlib import Path

import numpy as np

from .._paths import PathInput, as_path
from ..file._naming import get_raster_series_filepath, output_raster_filename, raster_series_pattern
from ._io import (
    MANIFEST_NAME,
    AllNoDataPolicy,
    BandType,
    PreprocessingError,
    RasterData,
    ValueScale,
    apply_all_nodata_policy,
    check_no_collisions,
    check_nodata_collision,
    check_not_manifest,
    check_same_geometry,
    dtype_for_nodata,
    natural_sorted,
    read_band_type,
    read_raster,
    remove_stale_manifest,
    write_geotiff,
    write_manifest,
    write_pcraster_map,
)

logger = logging.getLogger(__name__)

TIFF_SUFFIXES = (".tif", ".tiff")


def _tiff_files(inputs: Sequence[PathInput]) -> list[Path]:
    """Expand directories into their GeoTIFF files, in natural order, and check the rest."""
    files: list[Path] = []
    for item in inputs:
        path = as_path(item)
        if path.is_dir():
            files.extend(
                natural_sorted(p for p in path.iterdir() if p.suffix.lower() in TIFF_SUFFIXES)
            )
        elif path.is_file():
            files.append(path)
        else:
            raise FileNotFoundError(f"Input not found: {path}")
    if not files:
        raise PreprocessingError("No GeoTIFF file to convert.")
    return files


# Wide enough that no decimal built from a binary float is ever rounded.
_UNROUNDED = Context(prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN)


def _exact(value: float | Decimal) -> Decimal:
    """``value`` as an exact decimal, never through ``str`` or a narrower float."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, np.integer)):
        return Decimal(int(value))
    if not np.isfinite(value):
        return Decimal(repr(float(value)))  # nan, inf or -inf
    # Exact for every binary float, including a long double wider than a Python float. The
    # integer is never formatted, so Python's limit on int-to-str digits does not apply.
    numerator, denominator = value.as_integer_ratio()
    exponent = denominator.bit_length() - 1  # The denominator is a power of two.
    return Decimal(numerator * 5**exponent).scaleb(-exponent, _UNROUNDED)


def _stored(marker: Decimal, dtype: np.dtype, bits: int | None = None) -> int | float | None:
    """The value a band stores for a finite ``marker``, or ``None`` if it cannot store it exactly.

    A floating band reads ``marker`` as a double, the form GDAL keeps no-data values in, so
    ``0.1`` fits Float64 but not Float32 and ``-9999`` fits Float32 but not Float16. ``bits``
    is the bit depth of a packed band (GeoTIFF ``NBITS``). Complex bands store nothing.
    """
    if not marker.is_finite() or dtype.kind not in "iuf":
        return None
    if dtype.kind in "iu":
        if marker != marker.to_integral_value():
            return None
        limits = np.iinfo(dtype)
        low, high = int(limits.min), int(limits.max)
        if bits is not None and bits < dtype.itemsize * 8:
            low, high = (
                (0, 2**bits - 1) if dtype.kind == "u" else (-(2 ** (bits - 1)), 2 ** (bits - 1) - 1)
            )
        return int(marker) if low <= marker <= high else None
    value = float(marker)
    if not np.isfinite(value) or marker not in (Decimal(repr(value)), Decimal.from_float(value)):
        return None  # No double holds the marker, so GDAL could not keep it either.
    storage = np.float16 if bits == 16 else dtype.type
    with np.errstate(over="ignore"):
        return value if float(storage(value)) == value else None


def _float_bits_supported(band: BandType) -> bool:
    return band.bits is None or band.bits in (16, band.dtype.itemsize * 8)


def _quoted(path: str) -> str:
    """``path`` quoted for the user's shell, so that a suggested command can be pasted as is.

    ``cmd.exe`` reads ``&`` or ``^`` as syntax unless they are inside double quotes, and a
    Windows path cannot contain a double quote, so a Windows path is always quoted.
    """
    return f'"{path}"' if os.name == "nt" else shlex.quote(path)


def _declare_instead(source: str) -> str:
    """How to mark the missing cells of ``source`` when ``--nodata`` cannot."""
    return (
        "Declare the no-data value in the header of each input instead (for example, "
        f"gdal_edit.py -a_nodata VALUE {_quoted(source)}) and run the conversion again "
        "without --nodata."
    )


def _band_nodata(value: float | Decimal, band: BandType, source: str) -> int | float | None:
    """Convert a ``--nodata`` override to the band's no-data value.

    Integer markers stay exact, including Int64 and UInt64 values above 2**53. A
    non-finite marker on a floating band leaves only its non-finite cells missing.

    :raises PreprocessingError: If the band cannot store ``value`` exactly, so that
        the override never replaces the declared no-data value with none or rounds it.
    """
    kind = band.dtype.kind
    if kind not in "iuf" or (kind == "f" and not _float_bits_supported(band)):
        raise PreprocessingError(
            f"{source}: --nodata does not support its {band} data type. " + _declare_instead(source)
        )
    marker = _exact(value)
    if kind == "f" and not marker.is_finite():
        return None
    stored = _stored(marker, band.dtype, band.bits)
    if stored is None:
        raise PreprocessingError(
            f"{source}: --nodata {value} does not fit in its {band} data type, so it cannot "
            "mark the missing cells of this layer. " + _declare_instead(source)
        )
    return stored


def _check_inputs(files: Sequence[Path], nodata: float | Decimal | None) -> None:
    """Before writing anything, reject a complex band or one that cannot store ``nodata``."""
    for file in files:
        band = read_band_type(file)
        if band.dtype.kind == "c":
            raise PreprocessingError(
                f"{file}: PCRaster maps cannot store the complex cells of its {band} data "
                "type. Convert the band to a real data type first."
            )
        if nodata is not None:
            _band_nodata(nodata, band, str(file))


def _convert_map(
    target: Path,
    source: RasterData,
    value_scale: ValueScale,
    nodata: float | Decimal | None,
    all_nodata: AllNoDataPolicy,
    label: str,
) -> bool:
    """Apply the input mask and report ambiguous markers for each converted file."""
    data = (
        source
        if nodata is None
        else replace(
            source, nodata=_band_nodata(nodata, BandType.of(source.array.dtype), source.source)
        )
    )
    if not apply_all_nodata_policy(data, all_nodata, label):
        return False
    # The cells the writer keeps, which it compares with the no-data value as mask() does.
    valid = data.mask()
    # Compare as a double, so that a Float16 band does not round -9999 to its -10000 cells.
    minus_9999 = data.array == np.float64(-9999)
    kept = int(np.count_nonzero(valid & minus_9999))
    restored = 0
    if nodata is not None:
        # The cells the declared value masked and the override keeps, other than the -9999
        # cells counted above. A declared value that overflows the band's type to infinity
        # matches only infinite cells, which stay missing.
        with np.errstate(over="ignore"):
            restored = int(np.count_nonzero(valid & ~source.mask() & ~minus_9999))
    del valid, minus_9999  # Free both full-size masks before the writer allocates its own.
    if kept and value_scale in (ValueScale.BOOLEAN, ValueScale.LDD):
        raise PreprocessingError(
            f"{source.source}: -9999 is invalid for a {value_scale} map. "
            "Use --nodata -9999 if these cells are missing."
        )
    # Report before writing, so that a cell the writer refuses comes with its explanation.
    if kept:
        logger.warning(
            "%s: kept %d cell(s) equal to -9999 as data. "
            "Use --nodata -9999 to mark them as missing in place of the current no-data value.",
            data.source,
            kept,
        )
    if restored:
        logger.warning(
            "%s: kept %d cell(s) with the declared no-data value %s as data "
            "because --nodata overrides it.",
            data.source,
            restored,
            source.nodata,
        )
    write_pcraster_map(target, data.array, value_scale, data.geotransform, data.nodata)
    logger.info("Wrote %s", target)
    return True


def tif2map(
    inputs: Sequence[PathInput],
    output_dir: PathInput | None = None,
    value_scale: ValueScale = ValueScale.SCALAR,
    all_nodata: AllNoDataPolicy = AllNoDataPolicy.ERROR,
    nodata: float | Decimal | None = None,
) -> list[Path]:
    """Convert GeoTIFF files (or directories of them) to PCRaster maps.

    Each output is named after its input with the ``.map`` suffix, in
    ``output_dir`` (default: next to the input). The value scale decides the
    PCRaster type. Supplying ``nodata`` replaces each source's no-data value;
    every source must be able to hold it, or nothing is written. A complex
    source is refused before anything is written.

    :return: The maps written, in order.
    """
    files = _tiff_files(inputs)
    targets = [
        (
            file,
            (as_path(output_dir) if output_dir is not None else file.parent) / f"{file.stem}.map",
        )
        for file in files
    ]
    check_no_collisions(targets)
    _check_inputs(files, nodata)
    written: list[Path] = []
    for source, target in targets:
        data = read_raster(source)
        if _convert_map(target, data, value_scale, nodata, all_nodata, "tif2map"):
            written.append(target)
    return written


def tif2mapseries(
    input_dir: PathInput,
    prefix: str,
    output_dir: PathInput | None = None,
    clone: PathInput | None = None,
    value_scale: ValueScale = ValueScale.SCALAR,
    all_nodata: AllNoDataPolicy = AllNoDataPolicy.ERROR,
    first_step: int = 1,
    nodata: float | Decimal | None = None,
) -> list[Path]:
    """Convert a directory of GeoTIFF files to a PCRaster map series.

    The files are taken in natural order and written as ``<prefix>`` plus the
    PCRaster 8.3 step suffix, starting at ``first_step``. Every file must share
    the geometry of the first one (or of ``clone`` when given). A skipped
    all-no-data raster still consumes its step, so the numbering follows the
    file order, but no map is left at its target. ``manifest.csv`` is written
    last, after removing any leftover from an earlier run, so its presence
    means the run completed. Supplying ``nodata`` replaces each source's no-data
    value; every source must be able to hold it, or nothing is written. A
    complex source is refused before anything is written.

    :return: The maps written, in order.
    """
    files = _tiff_files([input_dir])
    destination = as_path(output_dir) if output_dir is not None else as_path(input_dir)
    reference = read_raster(clone) if clone is not None else None
    targets = [
        (file, Path(get_raster_series_filepath(destination, prefix, first_step + index)))
        for index, file in enumerate(files)
    ]
    check_no_collisions(targets)
    check_not_manifest(input_dir, destination, "The input")
    check_not_manifest(clone, destination, "The clone")
    _check_inputs(files, nodata)
    remove_stale_manifest(destination)
    written: list[Path] = []
    manifest: list[tuple[str, str]] = []
    for source, target in targets:
        data = read_raster(source)
        if reference is None:
            reference = data
        else:
            check_same_geometry(reference, data, "tif2mapseries")
        if not _convert_map(target, data, value_scale, nodata, all_nodata, "tif2mapseries"):
            target.unlink(missing_ok=True)
            continue
        written.append(target)
        manifest.append((str(source), str(target)))
    write_manifest(destination, manifest)
    return written


def mapseries2tif(
    input_dir: PathInput,
    prefix: str,
    output_dir: PathInput | None = None,
    georeference: PathInput | None = None,
    nodata: float = -9999.0,
) -> list[Path]:
    """Convert a PCRaster map series to GeoTIFF files.

    The members of the series (``<prefix>`` plus the 8.3 step suffix) become
    ``<prefix><step>.tif`` files, named like the model outputs, in
    ``output_dir`` (default: the input directory). ``georeference`` lends its
    coordinate reference system; it must share the series geometry. Without a
    ``georeference``, every member must still share the geometry of the first
    one, but the GeoTIFF files carry no projection. A source value that the
    GeoTIFF band cannot represent (an integer type too narrow for ``nodata``,
    or a fractional ``nodata`` on an integer value scale) promotes the band
    to a type that can. A member is rejected if a valid cell already equals
    ``nodata``, which would make it unreadable as data. ``manifest.csv`` is
    written last, after removing any leftover from an earlier run, so its
    presence means the run completed.

    :return: The GeoTIFF files written, in order.
    """
    directory = as_path(input_dir)
    if not directory.is_dir():
        raise NotADirectoryError(f"Input directory not found: {directory}")
    pattern = raster_series_pattern(prefix)
    members = natural_sorted(
        p for p in directory.iterdir() if p.is_file() and pattern.match(p.name)
    )
    if not members:
        raise PreprocessingError(f"No member of the series '{prefix}' in {directory}.")
    destination = as_path(output_dir) if output_dir is not None else directory
    reference: RasterData | None = read_raster(georeference) if georeference is not None else None
    projection = reference.projection if reference is not None else ""
    targets = []
    for member in members:
        digits = member.name[len(prefix) :].replace(".", "")
        targets.append((member, destination / output_raster_filename(prefix, int(digits), "tif")))
    check_no_collisions(targets)
    check_not_manifest(georeference, destination, "The georeference")
    remove_stale_manifest(destination)
    written: list[Path] = []
    manifest: list[tuple[str, str]] = []
    for source, target in targets:
        data = read_raster(source)
        if reference is None:
            reference = data
        else:
            check_same_geometry(reference, data, "mapseries2tif")
        array = data.array
        target_dtype = dtype_for_nodata(array.dtype, nodata)
        valid = data.mask()
        check_nodata_collision(array, valid, nodata, "mapseries2tif")
        remap = data.nodata is not None and data.nodata != nodata
        if target_dtype != array.dtype:
            array = array.astype(target_dtype)
        elif remap:
            array = array.copy()
        if remap:
            array[~valid] = nodata
        write_geotiff(target, array, data.geotransform, projection, nodata)
        logger.info("Wrote %s", target)
        written.append(target)
        manifest.append((str(source), str(target)))
    write_manifest(destination, manifest)
    return written
