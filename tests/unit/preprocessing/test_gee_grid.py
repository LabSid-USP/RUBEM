"""Exercise affine requests, masks and polygon transforms using real GDAL datasets."""

import io
import json
import traceback
import urllib.error
from unittest.mock import MagicMock, Mock, patch

import numpy as np
import pytest
from osgeo import gdal, osr

from rubem.preprocessing import gee_grid as grid
from rubem.preprocessing._io import PreprocessingError, RasterData

pytestmark = pytest.mark.unit

GT = (100.0, 10.0, 1.5, 200.0, 2.5, -8.0)


def wkt(code):
    osr.UseExceptions()
    crs = osr.SpatialReference()
    crs.ImportFromEPSG(code)
    return crs.ExportToWkt()


def clone(shape=(2, 3), transform=GT, code=31983):
    # An empty clone still defines the entire output grid.
    return RasterData(np.full(shape, grid.MISSING), grid.MISSING, transform, wkt(code))


def source():
    image = MagicMock()
    prepared = image.unmask.return_value.addBands.return_value.toFloat.return_value
    return image, prepared


def payload(tmp_path, values, mask, transform=GT, projection=None):
    gdal.UseExceptions()
    path = tmp_path / "response.tif"
    data = gdal.GetDriverByName("GTiff").Create(
        str(path), values.shape[1], values.shape[0], 1 if mask is None else 2, gdal.GDT_Float64
    )
    data.SetGeoTransform(transform)
    data.SetProjection(wkt(31983) if projection is None else projection)
    data.GetRasterBand(1).WriteArray(values)
    if mask is not None:
        data.GetRasterBand(2).WriteArray(mask)
    data = None
    return path.read_bytes()


def test_tiled_affine_and_explicit_mask(tmp_path, monkeypatch):
    # Force tiles in both axes, with a partial column on the eastern edge.
    monkeypatch.setattr(grid, "MAX_DOWNLOAD_DIMENSION", 2)
    monkeypatch.setattr(grid, "MAX_DOWNLOAD_BYTES", 2 * grid.BYTES_PER_PIXEL)
    image, prepared = source()
    transforms = [
        [10, 1.5, x, 2.5, -8, y] for x, y in [(100, 200), (120, 205), (101.5, 192), (121.5, 197)]
    ]
    tiles = [([0, 2], [1, 0]), ([3], [1]), ([4, 5], [1, 1]), ([grid.MISSING], [0])]
    for_url = {}

    def url(params):
        index = len(for_url)
        assert params == {
            "crs": "EPSG:31983",
            "crs_transform": transforms[index],
            "dimensions": [len(tiles[index][0]), 1],
            "format": "GEO_TIFF",
        }
        x, y = transforms[index][2], transforms[index][5]
        values, valid = tiles[index]
        address = f"https://example.invalid/{index}"
        for_url[address] = payload(
            tmp_path, np.array([values]), np.array([valid]), (x, 10, 1.5, y, 2.5, -8)
        )
        return address

    prepared.getDownloadURL.side_effect = url
    monkeypatch.setattr(grid, "_fetch_bytes", lambda address: for_url[address])
    data = grid.download_grid(image, clone(), "EPSG:31983")
    np.testing.assert_equal(data, [[0, grid.MISSING, 3], [4, 5, grid.MISSING]])
    assert data.dtype == np.float32
    image.unmask.assert_called_once_with(0, sameFootprint=False)
    image.mask.return_value.unmask.assert_called_once_with(0, sameFootprint=False)
    image.unmask.return_value.addBands.assert_called_once_with(
        image.mask.return_value.unmask.return_value
    )


def test_cells_outside_the_catchment_are_missing_and_unchecked(tmp_path, monkeypatch):
    # Each tile keeps the cells of its slice of the catchment. A valid sample equal
    # to the sentinel is refused only inside the catchment.
    monkeypatch.setattr(grid, "MAX_DOWNLOAD_DIMENSION", 2)
    monkeypatch.setattr(grid, "MAX_DOWNLOAD_BYTES", 2 * grid.BYTES_PER_PIXEL)
    image, prepared = source()
    values = np.array([[7, grid.MISSING, 9], [4, 5, 6]])
    tiles = {}

    def url(params):
        a, b, c, d, e, f = params["crs_transform"]
        row, col, height, width = list(grid._windows(2, 3))[len(tiles) % 4]
        address = f"https://example.invalid/{len(tiles)}"
        window = values[row : row + height, col : col + width]
        tiles[address] = payload(tmp_path, window, np.ones_like(window), (c, a, b, f, d, e))
        return address

    prepared.getDownloadURL.side_effect = url
    monkeypatch.setattr(grid, "_fetch_bytes", lambda address: tiles[address])
    inside = np.array([[True, False, True], [False, True, True]])
    data = grid.download_grid(image, clone(), "EPSG:31983", inside)
    np.testing.assert_equal(data, [[7, grid.MISSING, 9], [grid.MISSING, 5, 6]])
    assert len(tiles) == 4
    inside[0, 1] = True
    with pytest.raises(PreprocessingError, match="already equal the no-data value"):
        grid.download_grid(image, clone(), "EPSG:31983", inside)


@pytest.mark.parametrize(
    "inside", [np.ones((1, 3), bool), np.ones((3, 4), bool), np.ones((2, 3), np.uint8)]
)
def test_catchment_must_be_boolean_on_the_clone_grid(inside):
    image, prepared = source()
    with pytest.raises(ValueError, match="Boolean array with the clone's shape"):
        grid.download_grid(image, clone(), "EPSG:31983", inside)
    prepared.getDownloadURL.assert_not_called()


def test_real_request_limits_cover_grid_without_overlap():
    windows = list(grid._windows(5000, 10001))
    assert sum(h * w for _, _, h, w in windows) == 5000 * 10001
    assert all(h <= 10000 and w <= 10000 and h * w * 8 < 32_000_000 for _, _, h, w in windows)
    assert {c for _, c, _, _ in windows} == {0, 10000}


@pytest.mark.parametrize(
    "problem", ["shape", "band-count", "crs", "missing-crs", "transform", "sentinel", "invalid"]
)
def test_bad_response_is_rejected(tmp_path, problem):
    values = np.ones((1, 1)) if problem == "shape" else np.ones((2, 3))
    mask = None if problem == "band-count" else np.ones_like(values)
    crs = {"crs": wkt(4326), "missing-crs": ""}.get(problem)
    transform = (101, *GT[1:]) if problem == "transform" else GT
    if problem == "sentinel":
        values[0, 0] = -9999.0004
    content = (
        b"unreadable" if problem == "invalid" else payload(tmp_path, values, mask, transform, crs)
    )
    with pytest.raises(PreprocessingError):
        grid._decode_tile(content, GT, 2, 3, wkt(31983))


def test_http_and_request_errors_hide_download_urls():
    image, prepared = source()
    secret = "https://example.invalid/download?token=private"
    prepared.getDownloadURL.return_value = secret
    with (
        patch("urllib.request.urlopen", side_effect=urllib.error.URLError(secret)),
        pytest.raises(PreprocessingError) as failure,
    ):
        grid.download_grid(image, clone(), "EPSG:31983")
    assert secret not in "".join(traceback.format_exception(failure.value))
    prepared.getDownloadURL.side_effect = RuntimeError(secret)
    with pytest.raises(PreprocessingError) as failure:
        grid.download_grid(image, clone(), "EPSG:31983")
    assert secret not in "".join(traceback.format_exception(failure.value))


def test_http_download():
    response = io.BytesIO(b"tile")
    response.status = 200
    with patch("urllib.request.urlopen", return_value=response):
        assert grid._fetch_bytes("https://example.invalid") == b"tile"


def test_rotated_clone_uses_corner_coordinates():
    ee = Mock()
    grid.study_region(ee, clone(), None, "EPSG:31983")
    ring = ee.Geometry.call_args.args[0]["coordinates"][0]
    np.testing.assert_allclose(
        ring, [(100, 200), (130, 207.5), (133, 191.5), (103, 184), (100, 200)]
    )
    assert ee.Geometry.call_args.kwargs == dict(proj="EPSG:31983", geodesic=False, evenOdd=True)


def test_vector_in_geographic_coordinates_is_clipped_in_projected_crs(tmp_path):
    # A 0..1 degree square in Web Mercator, with a square hole, clipped by a 100 km clone.
    path = tmp_path / "basin.geojson"
    path.write_text(
        json.dumps(
            {
                "type": "Polygon",
                "coordinates": [
                    [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]],
                    [[0.2, 0.4], [0.2, 0.5], [0.3, 0.5], [0.3, 0.4], [0.2, 0.4]],
                ],
            }
        )
    )
    ee = Mock()
    footprint, area = Mock(), Mock()
    ee.Geometry.side_effect = [footprint, area]
    result = grid.study_region(
        ee, clone((10, 10), (0, 10000, 0, 100000, 0, -10000), 3857), path, "EPSG:3857"
    )
    assert result is footprint.intersection.return_value
    source_geometry = ee.Geometry.call_args_list[1]
    outer, hole = source_geometry.args[0]["coordinates"]
    np.testing.assert_allclose(np.amax(outer, axis=0), [1, 1])
    np.testing.assert_allclose(np.amin(hole, axis=0), [0.2, 0.4])
    assert osr.SpatialReference(source_geometry.kwargs["proj"]).IsSame(
        osr.SpatialReference(wkt(4326))
    )
    ee.ErrorMargin.assert_called_once_with(100, "projected")
    footprint.intersection.assert_called_once_with(
        area, maxError=ee.ErrorMargin.return_value, proj="EPSG:3857"
    )


@pytest.mark.parametrize("crs", ["", "invalid", "EPSG:4326"])
def test_invalid_or_conflicting_crs_fails_before_creating_remote_geometry(crs):
    ee = Mock()
    with pytest.raises(grid.EarthEngineGridError, match="coordinate reference system"):
        grid.study_region(ee, clone(), None, crs)
    ee.Geometry.assert_not_called()


@pytest.mark.parametrize(
    "geometry, message",
    [
        ({"type": "Point", "coordinates": [0, 0]}, "not polygonal"),
        (None, "no polygonal geometry"),
    ],
)
def test_study_area_requires_polygonal_features(tmp_path, geometry, message):
    vector = tmp_path / "area.geojson"
    vector.write_text(json.dumps({"type": "Feature", "properties": {}, "geometry": geometry}))
    with pytest.raises(grid.EarthEngineGridError, match=message):
        grid.study_region(Mock(), clone(), vector, "EPSG:31983")


@pytest.mark.parametrize("status, message", [(200, "empty download"), (503, "HTTP 503")])
def test_incomplete_download_is_reported_to_python_callers(status, message):
    response = io.BytesIO(b"")
    response.status = status
    with (
        patch("urllib.request.urlopen", return_value=response),
        pytest.raises(grid.EarthEngineGridError, match=message),
    ):
        grid._fetch_bytes("https://example.invalid")
