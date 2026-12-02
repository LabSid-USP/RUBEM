"""Warp one band of each raster onto the affine grid of a model clone."""

from __future__ import annotations

import logging
import math
from dataclasses import replace
from itertools import batched, chain
from pathlib import Path

import numpy as np
from osgeo import gdal, osr

from .._paths import PathInput, as_path
from ..configuration.output_raster_base import same_crs
from ._io import (
    MANIFEST_NAME,
    PreprocessingError,
    RasterData,
    ValueScale,
    _gdal,
    check_no_collisions,
    check_same_geometry,
    natural_sorted,
    read_raster,
    remove_stale_manifest,
    write_geotiff,
    write_manifest,
)

logger = logging.getLogger(__name__)

# Methods that compute an aligned cell from several source cells' values.
_INTERPOLATING = ("bilinear", "cubic", "average")

# Bands GDAL can warp unchanged. GDAL cannot separate 32-bit integers next to
# a no-data value from it, so those bands go unchanged only without one.
# Floating bands always need a copy, because GDAL does not mask NaN.
_DIRECT_TYPES = tuple(
    getattr(gdal, name)
    for name in ("GDT_Byte", "GDT_Int8", "GDT_UInt16", "GDT_Int16")
    if hasattr(gdal, name)
)
_DIRECT_WITHOUT_NODATA = (gdal.GDT_Int32, gdal.GDT_UInt32)


class AlignmentArgumentError(PreprocessingError):
    """An alignment argument is missing or conflicts with raster metadata."""

    def __init__(self, parameter: str, message: str) -> None:
        super().__init__(parameter, message)
        self.parameter = parameter
        self.message = message

    def __str__(self) -> str:
        return self.message


def _projection(embedded: str, supplied: str | None, label: str) -> str:
    if supplied is None:
        return embedded
    srs = osr.SpatialReference()
    try:
        status = srs.SetFromUserInput(supplied)
    except RuntimeError as exc:
        raise PreprocessingError(f"Invalid {label} CRS: {supplied}.") from exc
    if status != 0:
        raise PreprocessingError(f"Invalid {label} CRS: {supplied}.")
    if embedded and not srs.IsSame(osr.SpatialReference(wkt=embedded)):
        raise PreprocessingError(f"The supplied {label} CRS conflicts with the embedded CRS.")
    return embedded or srs.ExportToWkt()


def _resampling(dataset, scale: ValueScale | None, method: str | None) -> str:
    tag = dataset.GetMetadataItem("PCRASTER_VALUESCALE")
    if tag:
        # GDAL calls PCRaster's directional scale VS_DIRECTION.
        name = "directional" if tag == "VS_DIRECTION" else tag.removeprefix("VS_").lower()
        try:
            tagged = ValueScale(name)
        except ValueError:
            # VS_NOTDETERMINED and the scales of CSF version 1 maps, such as
            # VS_CLASSIFIED, do not say how the values may be resampled.
            if scale is None:
                raise AlignmentArgumentError(
                    "value_scale",
                    f"The source has the PCRaster value scale {tag}. Set the value scale "
                    "of its data.",
                ) from None
            tagged = scale
        if scale is not None and scale != tagged:
            raise AlignmentArgumentError(
                "value_scale",
                f"The source is {tagged}, conflicting with the requested {scale} value scale.",
            )
        scale = tagged
    scale = ValueScale(scale or ValueScale.SCALAR)
    if scale == ValueScale.LDD:
        raise PreprocessingError("An LDD cannot be resampled. Derive it from the aligned DEM.")
    choices = ("nearest", "mode")
    if scale == ValueScale.SCALAR:
        choices = ("bilinear", "cubic", "average", *choices)
    if method is None:
        return choices[0]
    if method not in choices:
        raise PreprocessingError(f"Resampling {scale} data requires one of {', '.join(choices)}.")
    return method


def _band_number(dataset, file: Path, band: int | None) -> int:
    """Return the 1-based band to align."""
    count = dataset.RasterCount
    if count == 0:
        raise PreprocessingError(f"{file} has no raster band.")
    if band is None:
        if count > 1:
            raise AlignmentArgumentError(
                "band",
                f"{file} has {count} bands. Alignment uses one band at a time: choose the "
                "band to align, or extract it first with gdal_translate -b N.",
            )
        return 1
    if not 1 <= band <= count:
        raise AlignmentArgumentError(
            "band", f"{file} has {count} band(s), so band {band} does not exist."
        )
    return band


def _report_band(dataset, file: Path, band_number: int) -> None:
    """Name the aligned band of a multi-band source and count the others."""
    count = dataset.RasterCount
    if count > 1:
        description = dataset.GetRasterBand(band_number).GetDescription()
        logger.warning(
            "Using only band %d%s of %s; the other %d band(s) are left out.",
            band_number,
            f" ({description})" if description else "",
            file,
            count - 1,
        )


def _backing_files(path: Path) -> set[Path]:
    """Return the files GDAL reads for a raster, following VRTs that read other VRTs.

    Plain paths, subdataset names, and nested and inline VRTs are traced.
    Other GDAL connection strings, such as ``vrt://`` or ``/vsisubfile/``, are not.
    """
    # Where readlink exists, GDAL takes the relative sources of a symbolic link
    # to a VRT from its target; elsewhere from the link. Both are protected.
    found, pending = {path.resolve()}, [path.absolute(), path.resolve()]
    while pending:
        current = pending.pop()
        try:
            if not current.is_file():
                continue
            with _gdal().OpenEx(str(current), gdal.OF_RASTER) as dataset:
                names = [_file_of(name) for name in dataset.GetFileList() or ()]
                if dataset.GetDriver().ShortName == "VRT":
                    names.extend(_vrt_sources(current))
        except (OSError, RuntimeError):
            # Sidecars are not rasters, and an unreadable input is reported
            # when it is aligned.
            continue
        for name in names:
            try:
                member = name.resolve()
            except (OSError, ValueError):
                # Not a file name, e.g. an untraced connection string.
                continue
            if member not in found:
                found.add(member)
                pending.append(member)
    return found


def _file_of(name: str) -> Path:
    """Return the file of a GDAL dataset name such as ``GTIFF_DIR:1:stack.tif``."""
    # GDAL 3.8 and later parse the subdataset syntax of each driver.
    subdataset = getattr(gdal, "GetSubdatasetInfo", lambda _: None)(name)
    return Path(subdataset.GetPathComponent() if subdataset else name)


def _vrt_sources(vrt: Path) -> list[Path]:
    """Return every source a VRT names; GetFileList leaves out mask band sources."""
    try:
        # GDAL reads the bytes of the file whatever its encoding; file names
        # are ASCII in practice.
        text = vrt.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return []
    return _xml_sources(text, vrt.parent)


def _xml_sources(text: str, directory: Path) -> list[Path]:
    # GDAL's parser reads the XML as the VRT driver does, without expanding
    # entities, and the driver matches element names in any case.
    try:
        pending = [gdal.ParseXMLString(text)]
    except RuntimeError:
        return []
    sources = []
    while pending:
        node = pending.pop()
        # Metadata, such as a processing history, names no source.
        if not node or node[0] != gdal.CXT_Element or node[1].lower() == "metadata":
            continue
        _, name, *children = node
        if name.lower() in ("sourcefilename", "sourcedataset"):
            value = "".join(child[1] for child in children if child[0] == gdal.CXT_Text).strip()
            if value.startswith("<"):
                # An inline VRT, such as the source a warped VRT embeds.
                sources.extend(_xml_sources(value, directory))
            elif value:
                # GDAL reads a relative name from the VRT directory when
                # relativeToVRT is nonzero and from the working directory
                # otherwise. Both are protected rather than parsing the flag.
                source = _file_of(value)
                sources.extend([directory / source, source])
        pending.extend(children)
    return sources


def _check_coverage(source, clone: RasterData, projection: str) -> None:
    # In a different CRS the clone edges can curve in source pixel space.
    # Test every boundary pixel vertex, independently of the band's no-data mask.
    options = ["SRC_METHOD=GEOTRANSFORM"]
    if projection:
        options.extend([f"SRC_SRS={projection}", f"DST_SRS={clone.projection}"])
    transform = gdal.Transformer(source, None, options)
    west, dx, _, north, _, dy = clone.geotransform
    east, south = west + clone.cols * dx, north + clone.rows * dy
    boundary = chain(
        ((west + i * dx, y) for i in range(clone.cols + 1) for y in (north, south)),
        ((x, north + j * dy) for j in range(1, clone.rows) for x in (west, east)),
    )
    if projection and projection != clone.projection and not same_crs(projection, clone.projection):
        # A projected grid can enclose a singularity (e.g. the pole) while
        # every point on its perimeter is inside the source raster.
        centers = (
            (west + (col + 0.5) * dx, north + (row + 0.5) * dy)
            for row in range(clone.rows)
            for col in range(clone.cols)
        )
        boundary = chain(boundary, centers, _poles_inside(clone))
    # Inverse CRS and affine round trips may place an edge a fraction of a
    # millionth of a source pixel outside an otherwise coincident boundary.
    tolerance = 1e-7
    for points in batched(boundary, 4096):
        pixels, success = transform.TransformPoints(True, points)
        if not all(success) or any(
            not (
                -tolerance <= x <= source.RasterXSize + tolerance
                and -tolerance <= y <= source.RasterYSize + tolerance
            )
            for x, y, _ in pixels
        ):
            raise PreprocessingError(f"{source.GetDescription()} does not cover the clone extent.")


def _poles_inside(clone: RasterData) -> list[tuple[float, float]]:
    """Return the clone coordinates of each geographic pole within the clone extent.

    A pole can lie between the cell centers, for example where four cells meet.
    """
    srs = osr.SpatialReference(wkt=clone.projection)
    try:
        geographic = srs.CloneGeogCS()
    except RuntimeError:
        geographic = None
    if geographic is None:
        # A local coordinate system has no poles.
        return []
    for crs in (srs, geographic):
        crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    west, dx, _, north, _, dy = clone.geotransform
    east, south = west + clone.cols * dx, north + clone.rows * dy
    # Latitudes are in the angular unit of the geographic CRS, e.g. 100 grads.
    quarter_turn = math.pi / 2 / geographic.GetAngularUnits()
    poles = []
    for latitude in (quarter_turn, -quarter_turn):
        try:
            x, y, _ = osr.CoordinateTransformation(geographic, srs).TransformPoint(0.0, latitude)
        except RuntimeError:
            # Projections such as Mercator cannot place a pole.
            continue
        if west <= x <= east and south <= y <= north:
            poles.append((x, y))
    return poles


def _warp_source(source, method: str, band_number: int):
    """Isolate the band, normalize missing samples and encode labels GDAL would round."""
    band = source.GetRasterBand(band_number)
    if gdal.DataTypeIsComplex(band.DataType):
        raise PreprocessingError("Alignment requires real-valued raster data.")
    if band.GetScale() not in (None, 1) or band.GetOffset() not in (None, 0):
        raise PreprocessingError("Unpack the source scale and offset before alignment.")

    # Mode compares wide values as float32. Nearest can also round 64-bit
    # integer identifiers when GDAL converts them to its working type.
    encode = (method == "mode" and gdal.GetDataTypeSize(band.DataType) > 16) or (
        method == "nearest" and band.DataType in (gdal.GDT_Int64, gdal.GDT_UInt64)
    )
    explicit_mask = band.GetMaskFlags() not in (gdal.GMF_ALL_VALID, gdal.GMF_NODATA)
    # gdal.Warp takes every band of a dataset, so a multi-band source is
    # always copied into a single-band one. It also weights a band tagged as
    # alpha by its own opacity, so such a band is copied as plain data.
    if (
        source.RasterCount == 1
        and not encode
        and not explicit_mask
        and band.GetColorInterpretation() != gdal.GCI_AlphaBand
        and (
            band.DataType in _DIRECT_TYPES
            or (band.DataType in _DIRECT_WITHOUT_NODATA and band.GetNoDataValue() is None)
        )
    ):
        return source, None

    values = band.ReadAsArray()
    valid = np.isfinite(values)
    if (sentinel := band.GetNoDataValue()) is not None:
        valid &= values != sentinel
    if explicit_mask:
        valid &= band.GetMaskBand().ReadAsArray() != 0
    # As in gdalwarp, a last alpha band masks the others. The band mask does not
    # report it for every band count, nor when the band has a no-data value.
    # Zero, negative and NaN alpha are transparent.
    last = source.GetRasterBand(source.RasterCount)
    if band_number != source.RasterCount and last.GetColorInterpretation() == gdal.GCI_AlphaBand:
        valid &= last.ReadAsArray() > 0
    if encode:
        labels, indices = np.unique(values[valid], return_inverse=True)
        if labels.size > 2**24 and method == "mode":
            raise PreprocessingError("Too many distinct classes for GDAL mode. Use nearest.")
        samples = np.zeros(values.shape, dtype=np.uint32)
        samples[valid] = indices.ravel() + 1
        dtype, missing = gdal.GDT_UInt32, 0
    else:
        labels = None
        samples = values.astype(np.float64, copy=False)
        samples[~valid] = np.nan
        dtype, missing = gdal.GDT_Float64, float("nan")
    prepared = gdal.GetDriverByName("MEM").Create(
        "", source.RasterXSize, source.RasterYSize, 1, dtype
    )
    prepared.SetGeoTransform(source.GetGeoTransform())
    prepared.GetRasterBand(1).WriteArray(samples)
    prepared.GetRasterBand(1).SetNoDataValue(missing)
    return prepared, labels


def _warp(source, clone: RasterData, method: str, projection: str, band_number: int) -> RasterData:
    nodata = source.GetRasterBand(band_number).GetNoDataValue()
    prepared, labels = _warp_source(source, method, band_number)
    # A pre-created target keeps even non-round origins and pixel sizes exact.
    # NaN distinguishes gaps from valid interpolated values equal to the old sentinel.
    warped = gdal.GetDriverByName("MEM").Create("", clone.cols, clone.rows, 1, gdal.GDT_Float64)
    warped.SetGeoTransform(clone.geotransform)
    warped.SetProjection(clone.projection)
    warped.GetRasterBand(1).SetNoDataValue(float("nan"))
    gdal.Warp(
        warped,
        prepared,
        srcSRS=projection or None,
        dstSRS=clone.projection or None,
        resampleAlg="near" if method == "nearest" else method,
        errorThreshold=0,
        warpOptions=["INIT_DEST=NO_DATA"],
        overviewLevel="NONE",
        transformerOptions=["SRC_METHOD=GEOTRANSFORM"],
        # Horizontal alignment must leave cell values alone even when the
        # input or target CRS includes a vertical reference.
        options=["-novshift"]
        if any(
            crs and osr.SpatialReference(wkt=crs).GetAxesCount() > 2
            for crs in (projection, clone.projection)
        )
        else [],
    )
    result = warped.ReadAsArray()
    valid = np.isfinite(result)
    if labels is not None:
        # Preserve the original class dtype, including large integer identifiers.
        restored = np.zeros(result.shape, dtype=labels.dtype)
        restored[valid] = labels[result[valid].astype(np.intp) - 1]
        result = restored
    if nodata is not None:
        if result.dtype.kind in "iu":
            limits = np.iinfo(result.dtype)
            if not (limits.min <= nodata <= limits.max and nodata == int(nodata)):
                nodata = None
        else:
            # Compare against the sentinel the floating-point output can store.
            nodata = float(nodata)
    if nodata is not None and np.any(result[valid] == nodata):
        # Interpolation produced the sentinel as a legitimate measurement.
        nodata = None
    if not valid.all():
        if nodata is None:
            if labels is not None and labels.dtype in (np.int64, np.uint64):
                # The source has an explicit mask instead of a sentinel. Use
                # a free integer label so no class needs a lossy float cast.
                nodata = int(labels[0]) - 1 if labels.size else 0
                if nodata < np.iinfo(labels.dtype).min:
                    nodata = int(labels[-1]) + 1
                if nodata > np.iinfo(labels.dtype).max:
                    raise PreprocessingError("Masked 64-bit class IDs need a source no-data value.")
            else:
                result = result.astype(np.float64, copy=False)
                nodata = float("nan")
        result[~valid] = nodata
    return RasterData(result, nodata, warped.GetGeoTransform(), warped.GetProjection())


def align(
    input_path: PathInput,
    clone: PathInput,
    output_dir: PathInput,
    value_scale: ValueScale | None = None,
    resampling: str | None = None,
    source_crs: str | None = None,
    clone_crs: str | None = None,
    band: int | None = None,
) -> list[Path]:
    """Align a raster or directory of rasters to a north-up clone and write GeoTIFFs.

    :param band: 1-based band to align from each source. Required for a
        multi-band source. When given, the outputs are named ``{stem}_band{N}.tif``.
    :return: The GeoTIFF files written, in input order.
    """
    path, reference_path, destination = map(as_path, (input_path, clone, output_dir))
    directory = path.is_dir()
    files = (
        natural_sorted(
            p
            for p in path.iterdir()
            if p.is_file() and p.suffix.lower() in (".tif", ".tiff", ".map")
        )
        if directory
        else [path]
    )
    if not files:
        raise PreprocessingError(f"No raster files in {path}.")
    suffix = "" if band is None else f"_band{band}"
    targets = [(p, destination / f"{p.stem}{suffix}.tif") for p in files]
    check_no_collisions(targets)
    protected = {p.resolve() for p in [*files, reference_path]}
    for p in [*files, reference_path]:
        protected |= _backing_files(p)
    if any(target.resolve() in protected for _, target in targets) or (
        directory and (destination / MANIFEST_NAME).resolve() in protected
    ):
        raise PreprocessingError(
            "An output would overwrite an input or the clone. Choose another directory."
        )
    for _, target in targets:
        # GDAL reads these files next to a GeoTIFF; .aux.xml and .aux even
        # replace its transform and no-data value.
        sidecars = [
            Path(f"{target}{ext}")
            for ext in (".msk", ".MSK", ".ovr", ".OVR", ".aux.xml", ".aux", ".AUX")
        ]
        sidecars += [target.with_suffix(".aux"), target.with_suffix(".AUX")]
        if any(sidecar.exists() for sidecar in sidecars):
            raise PreprocessingError(
                f"{target} has GDAL sidecar files. Choose a clean output path."
            )
    reference = read_raster(reference_path)
    if reference.is_rotated or reference.cell_size <= 0 or reference.geotransform[5] >= 0:
        # GDAL gives a clone without georeferencing a south-up identity transform.
        raise PreprocessingError("Alignment requires a georeferenced north-up clone.")
    reference = replace(reference, projection=_projection(reference.projection, clone_crs, "clone"))
    if directory:
        remove_stale_manifest(destination)
    # Series members commonly share an affine grid. Coverage depends only on
    # that geometry and the effective CRS, so check each source grid once.
    covered_grids = set()
    warned_methods = set()
    for file, target in targets:
        if not file.is_file():
            raise FileNotFoundError(f"Raster not found: {file}")
        try:
            with _gdal().OpenEx(str(file), gdal.OF_RASTER) as dataset:
                if dataset.GetGeoTransform(can_return_null=True) is None:
                    raise PreprocessingError(f"{file} has no affine transform.")
                band_number = _band_number(dataset, file, band)
                method = _resampling(dataset, value_scale, resampling)
                projection = _projection(dataset.GetProjection(), source_crs, "source")
                if bool(projection) != bool(reference.projection):
                    missing = "clone" if projection else "source"
                    raise AlignmentArgumentError(
                        f"{missing}_crs",
                        f"{file}: supply the missing {missing} CRS to align these grids.",
                    )
                grid = (
                    dataset.RasterXSize,
                    dataset.RasterYSize,
                    dataset.GetGeoTransform(),
                    projection,
                )
                if grid not in covered_grids:
                    _check_coverage(dataset, reference, projection)
                    covered_grids.add(grid)
                result = _warp(dataset, reference, method, projection, band_number)
                _report_band(dataset, file, band_number)
                if method in _INTERPOLATING and method not in warned_methods:
                    logger.warning(
                        "%s resampling mixes neighboring source cells into each aligned cell. "
                        "Declare values that mark missing data (for example 0 over the sea) as "
                        "no-data, or mask them, before aligning; otherwise set resampling to "
                        "nearest.",
                        method.capitalize(),
                    )
                    warned_methods.add(method)
            check_same_geometry(reference, result, "align")
            write_geotiff(
                target, result.array, reference.geotransform, reference.projection, result.nodata
            )
        except RuntimeError as exc:
            raise PreprocessingError(f"Cannot align {file}: {exc}") from exc
    if directory:
        write_manifest(destination, [(str(file), str(target)) for file, target in targets])
    return [target for _, target in targets]
