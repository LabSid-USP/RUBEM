"""Sample an Earth Engine image onto a RUBEM clone grid.

``download_grid`` requests the clone's affine grid through ``getDownloadURL``,
in tiles that stay inside both documented caps, and returns one ``float32``
array. Missing cells are ``-9999``. The clone supplies the extent and the grid
only; its pixel values are not a mask.

``study_region`` is the polygonal area of interest those images are built for:
the clone footprint, or the polygonal features of an OGR vector. Vector
coordinates are read in traditional GIS axis order (longitude then latitude,
or easting then northing), which is the order Earth Engine uses for ``proj``.

Earth Engine is not imported here. Callers pass an initialized ``ee`` module
and an ``ee.Image``.
"""

from __future__ import annotations

import json
import math
import re
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np

from .._paths import as_path
from ._io import (
    PreprocessingError,
    RasterData,
    _gdal,
    check_nodata_collision,
    check_same_geometry,
)

# Leave headroom below the documented 32 MB download cap for TIFF headers.
MAX_DOWNLOAD_BYTES = 30_000_000
MAX_DOWNLOAD_DIMENSION = 10_000
# Value and validity are exported together as Float32 bands.
BYTES_PER_PIXEL = 8
MISSING = -9999.0
_DOWNLOAD_TIMEOUT_S = 120

_EPSG_RE = re.compile(r"^(?:EPSG:)?(\d+)$", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_SECRET_RE = re.compile(r"(?i)\b(token|signature|access_token|id_token|key)=([^&\s'\"<>]+)")


class EarthEngineGridError(PreprocessingError):
    """The clone grid could not be built or downloaded from Earth Engine."""


def study_region(ee: Any, clone: RasterData, vector: Path | None, crs: str) -> Any:
    """Return the study area as an ``ee.Geometry`` in ``crs``.

    Without ``vector``, the geometry is the clone footprint. With ``vector``,
    it is the intersection of that footprint with the polygons on the first layer.
    ``crs`` is an EPSG code (``EPSG:31983`` or ``31983``) or a WKT string.
    Polygon edges are planar in their respective native CRSs.

    :raises EarthEngineGridError: The CRS or the vector cannot be used.
    :raises FileNotFoundError: ``vector`` does not exist.
    """
    _require_grid(clone)
    label, spatial, _wkt = _open_crs(crs)
    _check_clone_crs(clone, spatial)
    footprint = ee.Geometry(_footprint_geojson(clone), proj=label, geodesic=False, evenOdd=True)
    if vector is None:
        return footprint
    try:
        geojson, source = _vector_geojson(as_path(vector))
    except RuntimeError as exc:
        raise EarthEngineGridError(f"Could not read the study area: {exc}") from exc
    # Keep straight edges in their native CRS. Transforming only their endpoints
    # into the clone CRS can displace a long polygon boundary by many pixels.
    area = ee.Geometry(geojson, proj=source, geodesic=False, evenOdd=True)
    _, dx, rx, _, ry, dy = clone.geotransform
    tolerance = 0.01 * min(math.hypot(dx, ry), math.hypot(rx, dy))
    return footprint.intersection(area, maxError=ee.ErrorMargin(tolerance, "projected"), proj=label)


def download_grid(
    image: Any, clone: RasterData, crs: str, inside: np.ndarray | None = None
) -> np.ndarray:
    """Download one single-band ``image`` onto ``clone``.

    The request is ``format="GEO_TIFF"`` with the clone CRS, the window's
    ``crs_transform`` and its ``dimensions``. ``region`` is omitted: the client
    rejects it together with ``crs_transform`` and ``dimensions``.

    ``crs_transform`` is the row-major 3×2 matrix ``ee.Projection`` documents,
    ``[xScale, xShearing, xTranslation, yShearing, yScale, yTranslation]``.
    ``getDownloadURL`` forwards that list to ``reproject`` unchanged. Its own
    docstring lists a different order.

    A single-band GeoTIFF does not reliably carry the Earth Engine mask, so
    the download is the value band plus ``image.mask()``. A validity sample
    greater than zero keeps the value. Values are cast to ``float32`` before
    they are compared with ``-9999``; a kept value that lands on ``-9999`` is
    refused. Given ``inside``, a Boolean array of the clone's shape, only the
    cells it marks are kept: the others are written as missing whatever their
    value. The returned grid's CRS, affine and shape must match the window.

    :raises EarthEngineGridError: Earth Engine, the network, or the returned
        grid cannot satisfy the clone. Signed URLs are not part of the message
        or the cause.
    """
    _require_grid(clone)
    if inside is not None and (
        np.asarray(inside).dtype != bool or np.shape(inside) != (clone.rows, clone.cols)
    ):
        raise ValueError("inside must be a Boolean array with the clone's shape.")
    label, spatial, wkt = _open_crs(crs)
    _check_clone_crs(clone, spatial)
    try:
        prepared = (
            image.unmask(0, sameFootprint=False)
            .addBands(image.mask().unmask(0, sameFootprint=False))
            .toFloat()
        )
    except Exception as exc:
        _raise_clean("The image mask could not be added to the download", exc)
    out = np.full((clone.rows, clone.cols), np.float32(MISSING), dtype=np.float32)
    for row, col, height, width in _windows(clone.rows, clone.cols):
        window = _window_geotransform(clone.geotransform, row, col)
        params = {
            "crs": label,
            "crs_transform": _ee_crs_transform(window),
            "dimensions": [width, height],
            "format": "GEO_TIFF",
        }
        try:
            url = prepared.getDownloadURL(params)
        except Exception as exc:
            _raise_clean("Earth Engine could not start the download", exc)
        if not isinstance(url, str) or not url:
            raise EarthEngineGridError("Earth Engine returned no download URL.")
        try:
            payload = _fetch_bytes(url)
        except EarthEngineGridError:
            raise
        except Exception as exc:
            _raise_clean("Earth Engine download failed", exc)
        kept = None if inside is None else inside[row : row + height, col : col + width]
        out[row : row + height, col : col + width] = _decode_tile(
            payload, window, height, width, wkt, kept
        )
    return out


def _open_crs(crs: str) -> tuple[str, Any, str]:
    """Return the Earth Engine CRS string, the SRS, and a WKT for comparisons."""
    text = str(crs).strip()
    if not text:
        raise EarthEngineGridError("A coordinate reference system is required.")
    osr = _osr()
    spatial = osr.SpatialReference()
    match = _EPSG_RE.fullmatch(text)
    try:
        if match:
            spatial.ImportFromEPSG(int(match.group(1)))
        else:
            spatial.ImportFromWkt(text)
    except (RuntimeError, ValueError) as exc:
        _raise_clean("The coordinate reference system is not EPSG or WKT", exc)
    # ImportFromEPSG installs authority axis order (latitude, longitude).
    # Traditional order has to be set after that, or a later transform swaps axes.
    spatial.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    wkt = spatial.ExportToWkt()
    if not wkt:
        raise EarthEngineGridError("The coordinate reference system cannot be exported.")
    label = f"EPSG:{int(match.group(1))}" if match else wkt
    return label, spatial, wkt


def _check_clone_crs(clone: RasterData, requested: Any) -> None:
    if not clone.projection:
        return
    _label, clone_crs, _wkt = _open_crs(clone.projection)
    if not clone_crs.IsSame(requested):
        raise EarthEngineGridError(
            "The clone raster and the requested coordinate reference system differ."
        )


def _require_grid(clone: RasterData) -> None:
    if clone.array.ndim != 2 or clone.rows < 1 or clone.cols < 1:
        raise EarthEngineGridError("The clone grid must be a non-empty 2-D raster.")
    if len(clone.geotransform) != 6 or not all(math.isfinite(float(v)) for v in clone.geotransform):
        raise EarthEngineGridError("The clone geotransform must be six finite numbers.")


def _footprint_geojson(clone: RasterData) -> dict[str, Any]:
    rows, cols = clone.rows, clone.cols
    corners = [(0, 0), (cols, 0), (cols, rows), (0, rows), (0, 0)]
    ring = [_map_xy(clone.geotransform, col, row) for col, row in corners]
    return {"type": "Polygon", "coordinates": [ring]}


def _map_xy(geotransform: tuple[float, ...], col: float, row: float) -> tuple[float, float]:
    x = geotransform[0] + col * geotransform[1] + row * geotransform[2]
    y = geotransform[3] + col * geotransform[4] + row * geotransform[5]
    return float(x), float(y)


def _vector_geojson(path: Path) -> tuple[dict, str]:
    if not path.is_file():
        raise FileNotFoundError(f"AOI vector not found: {path}")
    ogr, osr = _ogr()
    try:
        dataset = ogr.Open(str(path))
    except RuntimeError as exc:
        _raise_clean(f"{path} cannot be opened as a vector", exc)
    if dataset is None or dataset.GetLayerCount() < 1:
        raise EarthEngineGridError(f"{path} has no layer.")
    layer = dataset.GetLayer(0)
    source = layer.GetSpatialRef()
    if source is None:
        raise EarthEngineGridError(f"{path} has no coordinate reference system.")
    source = source.Clone()
    source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    source_wkt = source.ExportToWkt()
    polygons = ogr.Geometry(ogr.wkbMultiPolygon)
    for feature in layer:
        geometry = feature.GetGeometryRef()
        if geometry is not None:
            _add_polygons(geometry, polygons)
    dataset = None
    if polygons.GetGeometryCount() == 0:
        raise EarthEngineGridError(f"{path} has no polygonal geometry.")
    union = polygons.UnionCascaded()
    if union is None or union.IsEmpty():
        raise EarthEngineGridError(f"{path} has no polygonal geometry.")
    return _as_geojson(union), source_wkt


def _add_polygons(geometry: Any, target: Any) -> None:
    ogr, _osr = _ogr()
    geometry = geometry.Clone()
    geometry.FlattenTo2D()
    kind = ogr.GT_Flatten(geometry.GetGeometryType())
    if kind == ogr.wkbPolygon:
        target.AddGeometry(geometry)
        return
    if kind in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
        for index in range(geometry.GetGeometryCount()):
            _add_polygons(geometry.GetGeometryRef(index), target)
        return
    raise EarthEngineGridError(f"AOI geometry {geometry.GetGeometryName()} is not polygonal.")


def _as_geojson(geometry: Any) -> dict[str, Any]:
    payload = json.loads(geometry.ExportToJson())
    if payload.get("type") not in ("Polygon", "MultiPolygon"):
        raise EarthEngineGridError(f"AOI union is {payload.get('type')}, not a polygon.")
    return {"type": payload["type"], "coordinates": payload["coordinates"]}


def _windows(rows: int, cols: int):
    """Yield ``(row, col, height, width)`` tiles inside both download caps."""
    max_pixels = MAX_DOWNLOAD_BYTES // BYTES_PER_PIXEL
    tile_cols = min(cols, MAX_DOWNLOAD_DIMENSION, max_pixels)
    tile_rows = min(rows, MAX_DOWNLOAD_DIMENSION, max_pixels // tile_cols)
    for row in range(0, rows, tile_rows):
        for col in range(0, cols, tile_cols):
            yield row, col, min(tile_rows, rows - row), min(tile_cols, cols - col)


def _window_geotransform(geotransform: tuple[float, ...], row: int, col: int) -> tuple[float, ...]:
    return (
        geotransform[0] + col * geotransform[1] + row * geotransform[2],
        geotransform[1],
        geotransform[2],
        geotransform[3] + col * geotransform[4] + row * geotransform[5],
        geotransform[4],
        geotransform[5],
    )


def _ee_crs_transform(geotransform: tuple[float, ...]) -> list[float]:
    """GDAL ``(originX, xScale, xShear, originY, yShear, yScale)`` to Earth Engine."""
    origin_x, x_scale, x_shear, origin_y, y_shear, y_scale = geotransform
    return [
        float(x_scale),
        float(x_shear),
        float(origin_x),
        float(y_shear),
        float(y_scale),
        float(origin_y),
    ]


def _fetch_bytes(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=_DOWNLOAD_TIMEOUT_S) as response:
        if response.status != 200:
            raise EarthEngineGridError(f"Earth Engine download failed with HTTP {response.status}.")
        payload = response.read()
    if not payload:
        raise EarthEngineGridError("Earth Engine returned an empty download.")
    return payload


def _decode_tile(
    payload: bytes,
    geotransform: tuple[float, ...],
    rows: int,
    cols: int,
    projection: str,
    kept: np.ndarray | None = None,
) -> np.ndarray:
    gdal = _gdal()
    with tempfile.TemporaryDirectory(prefix="rubem-gee-") as directory:
        path = Path(directory) / "tile.tif"
        path.write_bytes(payload)
        try:
            ds = gdal.OpenEx(str(path), gdal.OF_RASTER, allowed_drivers=["GTiff"])
        except RuntimeError as exc:
            raise EarthEngineGridError("Earth Engine did not return a readable GeoTIFF.") from exc
        try:
            if (ds.RasterYSize, ds.RasterXSize, ds.RasterCount) != (rows, cols, 2):
                raise EarthEngineGridError(
                    f"Expected a {cols}x{rows} GeoTIFF with value and mask bands."
                )
            returned_crs = ds.GetProjection()
            if not returned_crs:
                raise EarthEngineGridError("Earth Engine returned a grid without a CRS.")
            # Both bands share the dataset geometry. Validate it before reading pixels.
            shape = np.broadcast_to(np.uint8(0), (rows, cols))
            expected = RasterData(shape, None, geotransform, projection, "requested window")
            actual = RasterData(shape, None, ds.GetGeoTransform(), returned_crs, "returned tile")
            check_same_geometry(expected, actual, "Earth Engine download")
            values = ds.GetRasterBand(1).ReadAsArray().astype(np.float32, copy=False)
            present = (ds.GetRasterBand(2).ReadAsArray() > 0) & np.isfinite(values)
            if kept is not None:
                present &= kept
        finally:
            ds = None
    check_nodata_collision(values, present, MISSING, "Earth Engine download")
    values[~present] = MISSING
    return values


def _raise_clean(prefix: str, exc: BaseException) -> None:
    """Raise without keeping ``exc``, whose text may hold a signed URL."""
    detail = _redact(str(exc)).strip() or exc.__class__.__name__
    raise EarthEngineGridError(f"{prefix}: {detail}") from None


def _redact(text: str) -> str:
    return _SECRET_RE.sub(r"\1=[redacted]", _URL_RE.sub("[redacted-url]", text))


def _ogr():
    from osgeo import ogr, osr

    ogr.UseExceptions()
    osr.UseExceptions()
    return ogr, osr


def _osr():
    from osgeo import osr

    osr.UseExceptions()
    return osr
