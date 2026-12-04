import csv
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


def means(directory, clone, cutoff=1.0, max_missing=1.0, period=None):
    """Return the means of the cells with eligible years, for the months that have any."""
    result = grid_cell_means(directory, clone, cutoff, max_missing, period)
    covered = {month: cells[~np.isnan(cells)].tolist() for month, cells in result.items()}
    return {month: cells for month, cells in covered.items() if cells}


@pytest.fixture
def clone(tmp_path):
    return raster(tmp_path / "clone.tif", [[1, 1], [1, 0]])


def test_counts_apply_period_and_preserve_missing_days(tmp_path, clone, caplog):
    # Files outside the period are never opened. A missing date or cell stays missing,
    # and values outside the catchment, even infinite ones, are never checked.
    (tmp_path / "2019-12-31.tif").touch()
    raster(tmp_path / "2020-02-29.tiff", [[2, 4], [-9999, 200]])
    raster(tmp_path / "2021-03-01.tif", [[-9999, np.nan], [np.nan, np.inf]])

    with caplog.at_level(logging.WARNING):
        assert means(tmp_path, clone, cutoff=3, period=(2020, 2021)) == {2: [0.0, 1.0]}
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
    assert means(tmp_path, clone, cutoff=0.5) == {1: [1.0]}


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


def test_cells_with_unequal_eligible_years_weigh_equally(tmp_path):
    # Cell A has 1 and 3 rainy days in two Januaries, cell B 6 in its only one.
    # Equal cell weights give 4; pooling the three cell-years would give 3.33.
    clone = raster(tmp_path / "clone.tif", [[1, 1]])
    for year, rainy_a, rainy_b in ((2019, 1, None), (2020, 3, 6)):
        for day in range(1, 32):
            b = -9999 if rainy_b is None else 5 * (day <= rainy_b)
            raster(tmp_path / f"{year}-01-{day:02}.tif", [[5 * (day <= rainy_a), b]])

    cells = means(tmp_path, clone, max_missing=0)[1]

    assert cells == [2.0, 6.0]
    assert np.mean(cells) == 4.0


@pytest.mark.parametrize(
    ("samples", "packing", "threshold"),
    [
        # Packed 9 decodes to 0.09999999999999999 mm, not 0.1.
        (np.array([[9, 8]], dtype=np.int16), (0.01, 0.01), 0.1),
        # Float32 stores 0.7 as 0.69999999.
        (np.array([[0.7, 0.69]], dtype=np.float32), None, 0.7),
        # Packed 3 decodes to -1.1e-16 mm: a dry day, not negative rain.
        (np.array([[3, 4]], dtype=np.int16), (0.3, -0.9), 0.3),
        # With the float scale_factor and add_offset of CF netCDF packing, 3 decodes
        # to -7.5e-9 mm.
        (
            np.array([[3, 4]], dtype=np.int16),
            (float(np.float32(0.1)), float(np.float32(-0.3))),
            0.1,
        ),
    ],
    ids=["packed", "float32", "packed-zero", "float32-packed-zero"],
)
def test_reading_at_the_threshold_counts(tmp_path, samples, packing, threshold):
    clone = raster(tmp_path / "clone.tif", [[1, 1]])
    daily = tmp_path / "daily"
    daily.mkdir()
    for month in range(1, 13):
        path = write_geotiff(
            daily / f"2020-{month:02}-01.tif", samples, TRANSFORM, "", nodata=-9999
        )
        if packing:
            with gdal.Open(str(path), gdal.GA_Update) as ds:
                ds.GetRasterBand(1).SetScale(packing[0])
                ds.GetRasterBand(1).SetOffset(packing[1])

    table, _cells = build_rainy_days(
        daily, tmp_path / "table.txt", clone=clone, threshold=threshold, max_missing=1
    )

    assert table.read_text(encoding="ascii").splitlines() == [f"{m} 0.5" for m in range(1, 13)]


@pytest.mark.parametrize(
    ("name", "diagnostic"),
    [
        ("clone.tif.msk", "file of the clone"),
        ("daily/2020-01-02.tif", "join the daily rasters"),
        ("daily/2020-01-01.tif.aux.xml", "join the daily rasters"),
        ("daily/2020-01-01_RPC.TXT", "join the daily rasters"),
        ("daily/table.TIFF", "join the daily rasters"),
    ],
)
def test_outputs_cannot_replace_clone_files_or_join_the_series(tmp_path, name, diagnostic):
    with gdal.config_option("GDAL_TIFF_INTERNAL_MASK", "NO"):
        clone = raster(tmp_path / "clone.tif", [[1, 1]])
        with gdal.Open(str(clone), gdal.GA_Update) as ds:
            ds.GetRasterBand(1).CreateMaskBand(gdal.GMF_PER_DATASET)
    mask = (tmp_path / "clone.tif.msk").read_bytes()
    daily = tmp_path / "daily"
    daily.mkdir()
    raster(daily / "2020-01-01.tif", [[1, 1]])
    target = tmp_path / name

    with pytest.raises(PreprocessingError, match=diagnostic):
        build_rainy_days(daily, tmp_path / "table.txt", clone=clone, inspection=target)

    assert (tmp_path / "clone.tif.msk").read_bytes() == mask
    assert sorted(p.name for p in daily.iterdir()) == ["2020-01-01.tif"]
    assert not (tmp_path / "table.txt").exists()


def test_outputs_cannot_replace_the_mask_of_a_vrt_clone_source(tmp_path):
    # GetFileList() of a VRT names its sources but not their external masks.
    with gdal.config_option("GDAL_TIFF_INTERNAL_MASK", "NO"):
        source = raster(tmp_path / "source.tif", [[1, 1]])
        with gdal.Open(str(source), gdal.GA_Update) as ds:
            ds.GetRasterBand(1).CreateMaskBand(gdal.GMF_PER_DATASET)
            ds.GetRasterBand(1).GetMaskBand().WriteArray(np.array([[255, 0]], dtype=np.uint8))
    clone = tmp_path / "clone.vrt"
    gdal.Translate(str(clone), str(source), format="VRT").Close()
    mask = tmp_path / "source.tif.msk"
    content = mask.read_bytes()
    daily = tmp_path / "daily"
    daily.mkdir()
    raster(daily / "2020-01-01.tif", [[1, 1]])

    with pytest.raises(PreprocessingError, match="file of the clone"):
        build_rainy_days(daily, tmp_path / "table.txt", clone=clone, inspection=mask)

    assert mask.read_bytes() == content
    assert not (tmp_path / "table.txt").exists()


def test_outputs_cannot_replace_a_linked_daily_sidecar(tmp_path):
    clone = raster(tmp_path / "clone.tif", [[1, 1]])
    daily = tmp_path / "daily"
    daily.mkdir()
    raster(daily / "2020-01-01.tif", [[1, 1]])
    target = tmp_path / "masks" / "january.msk"
    target.parent.mkdir()
    target.write_bytes(b"mask")
    try:
        (daily / "2020-01-01.tif.msk").symlink_to(target)
    except OSError:
        pytest.skip("Creating symbolic links is not permitted here.")

    with pytest.raises(ValueError, match="overwrite an input"):
        build_rainy_days(daily, tmp_path / "table.txt", clone=clone, inspection=target)

    assert target.read_bytes() == b"mask"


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
        values[1, 2] = -9999  # An active cell that never has data.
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
    station_table, by_station = build_rainy_days(stations, tmp_path / "stations.txt", **options)

    assert grid_table.read_bytes() == station_table.read_bytes()
    assert cells.name == "grid_cells.csv"
    with by_station.open(encoding="utf-8", newline="") as stream:
        station_rows = list(csv.DictReader(stream))
    expected = [["month", "active_cells", "covered_cells", "rainy_days", "minimum", "maximum"]]
    for month, (_, mean) in enumerate(
        line.split() for line in grid_table.read_text(encoding="ascii").splitlines()
    ):
        values = [
            float(row["rainy_days"])
            for row in station_rows
            if int(row["month"]) == month + 1 and row["rainy_days"]
        ]
        assert len(values) == 4
        expected.append([str(month + 1), "5", "4", mean, str(min(values)), str(max(values))])
    with cells.open(encoding="utf-8", newline="") as stream:
        assert list(csv.reader(stream)) == expected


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


@pytest.mark.parametrize("values", [[[0, 0]], [[0, 2]]])
def test_requires_a_clone_cell_with_value_one(tmp_path, values):
    clone = raster(tmp_path / "clone.tif", values)
    raster(tmp_path / "2020-01-01.tif", [[1, 1]])
    with pytest.raises(PreprocessingError, match="sets no cell to 1"):
        means(tmp_path, clone)


@pytest.mark.parametrize(
    ("values", "listed"),
    [
        ([[1, 2], [255, 0]], "(2, 255)"),
        ([[1, *range(2, 13)]], "(2, 3, 4, 5, 6, 7, 8, 9, 10, 11, ...)"),
        # A value that rounds to 1 at six significant digits keeps its digits.
        ([[1, 1 + 2**-20]], "(1.0000009536743164)"),
        ([[1, -np.inf]], "(-inf)"),
        # Extreme values print in exponent form instead of dozens of digits.
        (
            [[1, np.finfo(np.float32).max, 2.0**-100]],
            "(7.888609052210118e-31, 3.4028234663852886e+38)",
        ),
    ],
)
def test_clone_cells_other_than_one_are_left_out_with_a_warning(tmp_path, caplog, values, listed):
    clone = raster(tmp_path / "clone.tif", values)
    raster(tmp_path / "2020-01-01.tif", np.full(np.shape(values), 5.0))
    with caplog.at_level(logging.WARNING):
        assert means(tmp_path, clone) == {1: [1.0]}
    assert f"clone.tif holds values other than 0 and 1 {listed}" in caplog.text


@pytest.mark.parametrize(
    ("values", "diagnostic"),
    [
        ([[1]], "geometry"),
        ([[1, -1], [2, 3]], "negative precipitation"),
        # Beyond a millionth of the 1 mm cutoff below zero.
        ([[1, -2e-6], [2, 3]], "negative precipitation"),
        ([[1, np.inf], [2, 3]], r"2020-01-01\.tif holds infinite precipitation"),
        ([[1, 2], [-np.inf, 3]], r"2020-01-01\.tif holds infinite precipitation"),
    ],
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
