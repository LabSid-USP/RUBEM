import logging
from datetime import date, timedelta

import numpy as np
import pytest
from osgeo import gdal

from rubem.preprocessing._io import PreprocessingError, write_geotiff
from rubem.preprocessing.rainy_days import build_rainy_days
from rubem.preprocessing.rainy_days_grid import grid_cell_means

pytestmark = pytest.mark.unit
TRANSFORM = (0.0, 500.0, 0.0, 1500.0, 0.0, -500.0)
LOCAL_CRS = 'LOCAL_CS["Engineering grid",UNIT["metre",1]]'
FOOT_CRS = 'LOCAL_CS["Engineering grid",UNIT["foot",0.3048006096012192]]'


def raster(path, values, crs=""):
    return write_geotiff(path, np.array(values, dtype=np.float32), TRANSFORM, crs, nodata=-9999)


def means(directory, clone, threshold=1.0, max_missing=1.0, period=None):
    """Return the per-cell means of the covered months as lists."""
    result = grid_cell_means(directory, clone, threshold, max_missing, period)
    return {month: cells.tolist() for month, cells in result.items() if cells.size}


@pytest.fixture
def clone(tmp_path):
    return raster(tmp_path / "clone.tif", [[1, 1], [1, 0]])


def test_counts_apply_period_and_preserve_missing_days(tmp_path, clone, caplog):
    # Files outside the period are never opened. A missing date or cell stays missing.
    (tmp_path / "2019-12-31.tif").touch()
    raster(tmp_path / "2020-02-29.tiff", [[2, 4], [-9999, 200]])
    raster(tmp_path / "2021-03-01.tif", [[-9999, np.nan], [np.inf, 100]])

    with caplog.at_level(logging.WARNING):
        assert means(tmp_path, clone, threshold=3, period=(2020, 2021)) == {2: [0.0, 1.0]}
    assert "2021-03-01.tif has no valid catchment cells" in caplog.text


def test_counts_use_physical_units_and_both_raster_masks(tmp_path, clone):
    # In mm the active cells hold 0.5 and a masked 10; 90 lies under the clone mask.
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

    assert means(tmp_path, clone) == {1: [0.0]}
    assert means(tmp_path, clone, threshold=0.5) == {1: [1.0]}


def test_counts_rainy_days_at_each_cell_before_averaging(tmp_path):
    # Basin means of 2, 2, 0.75, 2 and 0 mm would reach 1 mm on three days.
    clone = raster(tmp_path / "clone.tif", [[1, 1], [1, 1]])
    days = [[[4, 4], [0, 0]], [[0, 0], [4, 4]], [[3, 0], [0, 0]], [[2, 2], [2, 2]], [[0] * 2] * 2]
    for day, values in enumerate(days, 1):
        raster(tmp_path / f"2020-01-{day:02}.tif", values)

    cells = means(tmp_path, clone)[1]

    assert cells == [3.0, 2.0, 2.0, 2.0]
    assert np.mean(cells) == 2.25


def test_rain_on_alternate_halves_counts_half_the_days_at_each_cell(tmp_path):
    clone = raster(tmp_path / "clone.tif", [[1, 1], [1, 1]])
    for day in range(1, 32):
        wet_row = day % 2
        raster(tmp_path / f"2001-01-{day:02}.tif", [[4 * wet_row] * 2, [4 * (1 - wet_row)] * 2])

    assert means(tmp_path, clone, max_missing=0) == {1: [16.0, 16.0, 15.0, 15.0]}


def test_missing_fraction_applies_to_each_cell_month(tmp_path):
    # Cell (0, 0) misses 3 of 30 days and cell (0, 1) misses 4: only the first is eligible.
    clone = raster(tmp_path / "clone.tif", [[1, 1]])
    for day in range(1, 31):
        raster(
            tmp_path / f"2020-06-{day:02}.tif",
            [[-9999 if day <= 3 else 2, -9999 if day <= 4 else 0]],
        )

    assert means(tmp_path, clone, max_missing=0.1) == {6: [27.0]}
    assert means(tmp_path, clone, max_missing=4 / 30) == {6: [27.0, 0.0]}


def test_grid_matches_station_mode_with_each_cell_as_station(tmp_path):
    rng = np.random.default_rng(385)
    clone = raster(tmp_path / "clone.tif", [[1, 1, 0], [1, 1, 1]])
    grids = tmp_path / "grids"
    grids.mkdir()
    rows = ["date;station;value"]
    day = date(2020, 1, 1)
    while day.year == 2020:
        values = rng.gamma(0.4, 6.0, size=(2, 3)).astype(np.float32)
        values[rng.random((2, 3)) < 0.03] = -9999
        if rng.random() >= 0.02:
            raster(grids / f"{day}.tif", values)
            for (row, col), value in np.ndenumerate(values):
                if (row, col) != (0, 2):
                    text = "" if value == -9999 else repr(float(value))
                    rows.append(f"{day};cell_{row}_{col};{text}")
        day += timedelta(days=1)
    stations = tmp_path / "stations.csv"
    stations.write_text("\n".join(rows) + "\n", encoding="utf-8")

    options = {"threshold": 1.0, "max_missing": 0.2}
    grid_table, cells = build_rainy_days(grids, tmp_path / "grid.txt", clone=clone, **options)
    station_table, _ = build_rainy_days(stations, tmp_path / "stations.txt", **options)

    assert grid_table.read_bytes() == station_table.read_bytes()
    assert cells.name == "grid_cells.csv"
    assert cells.read_text(encoding="utf-8").splitlines()[0] == (
        "month,cells,rainy_days,minimum,maximum"
    )


@pytest.mark.parametrize("name", ["rain.tif", "20200105.tif", "2020-02-30.tif"])
def test_filenames_require_a_calendar_date(tmp_path, clone, name):
    (tmp_path / name).touch()
    with pytest.raises(PreprocessingError, match="YYYY-MM-DD"):
        means(tmp_path, clone)


def test_rejects_two_files_for_one_day(tmp_path, clone):
    for suffix in (".tif", ".tiff"):
        (tmp_path / f"2020-01-01{suffix}").touch()
    with pytest.raises(PreprocessingError, match="both the raster of 2020-01-01"):
        means(tmp_path, clone)


@pytest.mark.parametrize(
    ("values", "diagnostic"),
    [([[0, 0]], "sets no cell to 1"), ([[1, 2]], "Boolean mask")],
)
def test_requires_a_nonempty_boolean_clone(tmp_path, values, diagnostic):
    clone = raster(tmp_path / "clone.tif", values)
    raster(tmp_path / "2020-01-01.tif", [[1, 1]])
    with pytest.raises(PreprocessingError, match=diagnostic):
        means(tmp_path, clone)


@pytest.mark.parametrize(
    ("values", "diagnostic"),
    [([[1]], "geometry"), ([[1, -1], [2, 3]], "negative precipitation")],
)
def test_rejects_incompatible_precipitation(tmp_path, clone, values, diagnostic):
    raster(tmp_path / "2020-01-01.tif", values)
    with pytest.raises(PreprocessingError, match=diagnostic):
        means(tmp_path, clone)


def test_dated_rasters_must_agree_on_crs_when_clone_has_none(tmp_path, clone):
    for day, crs in ((1, LOCAL_CRS), (2, FOOT_CRS)):
        raster(tmp_path / f"2020-01-{day:02}.tif", [[1, 1], [1, 1]], crs)
    with pytest.raises(PreprocessingError, match="coordinate reference system"):
        means(tmp_path, clone)
