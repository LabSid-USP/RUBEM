from datetime import date

import numpy as np
import pytest
from osgeo import gdal

from rubem.preprocessing._io import PreprocessingError, write_geotiff
from rubem.preprocessing.rainy_days_grid import grid_observations

pytestmark = pytest.mark.unit
TRANSFORM = (0.0, 500.0, 0.0, 1500.0, 0.0, -500.0)
LOCAL_CRS = 'LOCAL_CS["Engineering grid",UNIT["metre",1]]'
FOOT_CRS = 'LOCAL_CS["Engineering grid",UNIT["foot",0.3048006096012192]]'


def raster(path, values, crs=""):
    return write_geotiff(path, np.array(values, dtype=np.float32), TRANSFORM, crs, nodata=-9999)


@pytest.fixture
def clone(tmp_path):
    return raster(tmp_path / "clone.tif", [[1, 1], [1, 0]])


def test_observations_apply_period_and_preserve_missing_days(tmp_path, clone):
    # Files outside the period are never opened. A missing date stays absent.
    (tmp_path / "2019-12-31.tif").touch()
    raster(tmp_path / "2020-02-29.tiff", [[2, 4], [-9999, 200]])
    raster(tmp_path / "2021-03-01.tif", [[-9999, np.nan], [np.inf, 100]])

    assert list(grid_observations(tmp_path, clone, (2020, 2021))) == [
        (date(2020, 2, 29), "clone", 3.0),
        (date(2021, 3, 1), "clone", None),
    ]


def test_mean_uses_physical_units_and_both_raster_masks(tmp_path, clone):
    rain = raster(tmp_path / "2020-01-01.tif", [[5, 100], [900, 80]])
    with gdal.Open(str(clone), gdal.GA_Update) as ds:
        band = ds.GetRasterBand(1)
        band.CreateMaskBand(gdal.GMF_PER_DATASET)
        band.GetMaskBand().WriteArray(np.array([[255, 255], [0, 255]], dtype=np.uint8))
    with gdal.Open(str(rain), gdal.GA_Update) as ds:
        band = ds.GetRasterBand(1)
        band.SetScale(0.1)
        band.CreateMaskBand(gdal.GMF_PER_DATASET)
        band.GetMaskBand().WriteArray(np.array([[255, 0], [255, 255]], dtype=np.uint8))

    assert list(grid_observations(tmp_path, clone)) == [(date(2020, 1, 1), "clone", 0.5)]


@pytest.mark.parametrize("name", ["rain.tif", "20200105.tif", "2020-02-30.tif"])
def test_filenames_require_a_calendar_date(tmp_path, clone, name):
    (tmp_path / name).touch()
    with pytest.raises(PreprocessingError, match="YYYY-MM-DD"):
        list(grid_observations(tmp_path, clone))


def test_rejects_two_files_for_one_day(tmp_path, clone):
    for suffix in (".tif", ".tiff"):
        (tmp_path / f"2020-01-01{suffix}").touch()
    with pytest.raises(PreprocessingError, match="both the raster of 2020-01-01"):
        list(grid_observations(tmp_path, clone))


@pytest.mark.parametrize(
    ("values", "diagnostic"),
    [([[0, 0]], "sets no cell to 1"), ([[1, 2]], "Boolean mask")],
)
def test_requires_a_nonempty_boolean_clone(tmp_path, values, diagnostic):
    clone = raster(tmp_path / "clone.tif", values)
    raster(tmp_path / "2020-01-01.tif", [[1, 1]])
    with pytest.raises(PreprocessingError, match=diagnostic):
        list(grid_observations(tmp_path, clone))


@pytest.mark.parametrize(
    ("values", "diagnostic"),
    [([[1]], "geometry"), ([[1, -1], [2, 3]], "negative precipitation")],
)
def test_rejects_incompatible_precipitation(tmp_path, clone, values, diagnostic):
    raster(tmp_path / "2020-01-01.tif", values)
    with pytest.raises(PreprocessingError, match=diagnostic):
        list(grid_observations(tmp_path, clone))


def test_dated_rasters_must_agree_on_crs_when_clone_has_none(tmp_path, clone):
    for day, crs in ((1, LOCAL_CRS), (2, FOOT_CRS)):
        raster(tmp_path / f"2020-01-{day:02}.tif", [[1, 1], [1, 1]], crs)
    with pytest.raises(PreprocessingError, match="coordinate reference system"):
        list(grid_observations(tmp_path, clone))
