"""Exercise the NDVI gap-filling operation on model-named GeoTIFF and PCRaster series."""

import csv

import numpy as np
import pytest

from rubem.file._naming import output_raster_filename, raster_series_filename
from rubem.preprocessing._io import PreprocessingError, read_raster, write_geotiff
from rubem.preprocessing.fill_ndvi import fill_ndvi

pytestmark = pytest.mark.unit
TRANSFORM = (0, 500, 0, 1500, 0, -500)
PROJECTION = 'LOCAL_CS["Engineering grid",UNIT["metre",1]]'


def tiff(directory, prefix, step, values, *, transform=TRANSFORM, projection=PROJECTION):
    return write_geotiff(
        directory / output_raster_filename(prefix, step, "tif"),
        np.array([values], dtype=np.float32),
        transform,
        projection,
        nodata=-99,
    )


def run_fill(directory, clone, first, last, mode="annual"):
    return fill_ndvi(
        directory,
        "ndvi",
        directory,
        "lu",
        clone,
        directory / "filled",
        first_step=first,
        last_step=last,
        start_year=2020,
        start_month=12,
        land_cover_mode=mode,
    )


@pytest.mark.parametrize(("mode", "cover_numbers"), [("annual", (2020, 2021)), ("steps", (1, 6))])
def test_uses_effective_cover_at_a_year_boundary(tmp_path, mode, cover_numbers):
    first = tiff(tmp_path, "lu", cover_numbers[0], [1, 1, 2, -99, -99])
    second = tiff(tmp_path, "lu", cover_numbers[1], [1, 1, 1, -99, -99])
    december = tiff(tmp_path, "ndvi", 5, [np.inf, 0, 0.75, -99, 0.5])
    january = tiff(tmp_path, "ndvi", 6, [-99, 0, 0.75, -99, 0.5])
    (tmp_path / "ndvi0000.000").touch()  # Step zero is outside the model series.
    original = december.read_bytes()

    run_fill(tmp_path, first, 5, 6, mode)

    out = tmp_path / "filled"
    for path, mean in [(december, 0), (january, 0.375)]:
        data = read_raster(out / path.name)
        np.testing.assert_array_equal(data.array, [[mean, 0, 0.75, -99, 0.5]])
        assert data.nodata == -99
        assert data.projection == read_raster(path).projection
        assert data.geotransform == TRANSFORM
    assert december.read_bytes() == original
    with (out / "summary.csv").open(newline="", encoding="utf-8") as stream:
        assert list(csv.reader(stream)) == [
            ["step", "class", "criterion", "cells"],
            ["5", "1", "1", "1"],
            ["6", "1", "1", "1"],
        ]
    with (out / "manifest.csv").open(newline="", encoding="utf-8") as stream:
        assert list(csv.reader(stream)) == [
            ["source", "target"],
            [str(december), str(out / december.name)],
            [str(first), str(out / december.name)],
            [str(january), str(out / january.name)],
            [str(second), str(out / january.name)],
        ]


@pytest.mark.parametrize("failure", ["missing", "geometry", "unobserved"])
def test_failure_on_a_later_member_publishes_nothing(tmp_path, failure):
    clone = tiff(tmp_path, "lu", 2020, [1, 1])
    tiff(tmp_path, "lu", 2021, [1, 2])
    tiff(tmp_path, "ndvi", 1, [0, -99])
    if failure == "missing":
        expected = "Missing NDVI raster for step 2"
    elif failure == "geometry":
        tiff(tmp_path, "ndvi", 2, [0, 0.5], transform=(10, 500, 0, 1500, 0, -500))
        expected = "geometry"
    else:
        tiff(tmp_path, "ndvi", 2, [0, -99])
        expected = "class 2 has no valid NDVI observations in 2021"

    with pytest.raises(PreprocessingError, match=expected):
        run_fill(tmp_path, clone, 1, 2)
    assert not (tmp_path / "filled").exists()


def fill_steps(ndvi_dir, cover_dir, first, last, mode, cover_prefix="cob"):
    return fill_ndvi(
        ndvi_dir,
        "ndvi",
        cover_dir,
        cover_prefix,
        ndvi_dir / "clone.tif",
        ndvi_dir / "filled",
        first_step=first,
        last_step=last,
        start_year=2020,
        start_month=1,
        land_cover_mode=mode,
    )


def series_dirs(tmp_path, *steps):
    ndvi_dir, cover_dir = tmp_path / "ndvi", tmp_path / "cover"
    ndvi_dir.mkdir()
    cover_dir.mkdir()
    for step in steps:
        (ndvi_dir / output_raster_filename("ndvi", step, "tif")).touch()
    return ndvi_dir, cover_dir


def test_names_the_expected_land_cover_file_and_lists_the_prefixed_files(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path, 13)
    # Seven characters before the dot: not the 8.3 series name cob00000.013.
    for name in ("cob0000.025", "cob0000.013", "other.map"):
        (cover_dir / name).touch()

    with pytest.raises(PreprocessingError) as error:
        fill_steps(ndvi_dir, cover_dir, 13, 13, "steps")

    assert str(error.value) == (
        f"Missing land cover at or before step 13: expected cob00000.013 or cob0000013.tif "
        f"in {cover_dir}. Files there that start with 'cob': cob0000.013, cob0000.025."
    )
    assert not (ndvi_dir / "filled").exists()


def test_names_every_annual_name_when_no_file_starts_with_the_prefix(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path, 1)
    (cover_dir / "landuse.map").touch()

    with pytest.raises(PreprocessingError) as error:
        fill_steps(ndvi_dir, cover_dir, 1, 1, "annual", cover_prefix="lu")

    assert str(error.value) == (
        f"Missing land cover for year 2020 (step 1): expected lu000002.020, lu00002020.tif "
        f"or lu2020.tif in {cover_dir}. No file there starts with 'lu'."
    )


def test_names_only_the_format_of_the_members_found(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path, 1)
    (cover_dir / raster_series_filename("cob", 6)).touch()
    (cover_dir / "COB_notes.txt").touch()

    with pytest.raises(PreprocessingError) as error:
        fill_steps(ndvi_dir, cover_dir, 1, 1, "steps")

    assert str(error.value) == (
        f"Missing land cover at or before step 1: expected cob00000.001 in {cover_dir}. "
        "Files there that start with 'cob': cob00000.006, COB_notes.txt."
    )


def test_missing_ndvi_member_lists_every_prefixed_file(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path)
    for month in range(1, 14):
        (ndvi_dir / f"ndvi_{month:02d}.tif").touch()
    (ndvi_dir / "²").mkdir()  # str.isdigit() accepts it, int() does not.

    with pytest.raises(PreprocessingError) as error:
        fill_steps(ndvi_dir, cover_dir, 13, 13, "steps")

    listed = ", ".join(f"ndvi_{month:02d}.tif" for month in range(1, 14))
    assert str(error.value) == (
        f"Missing NDVI raster for step 13: expected ndvi0000.013 or ndvi000013.tif in {ndvi_dir}. "
        f"Files there that start with 'ndvi': {listed}."
    )


def test_a_suffix_that_only_folds_to_tif_is_not_a_member(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path)
    (ndvi_dir / "ndvi000001.t\u0131f").touch()  # Dotless i: matched by IGNORECASE, not a .tif.

    with pytest.raises(PreprocessingError) as error:
        fill_steps(ndvi_dir, cover_dir, 1, 1, "steps")

    assert str(error.value) == (
        f"Missing NDVI raster for step 1: expected ndvi0000.001 or ndvi000001.tif in {ndvi_dir}. "
        "Files there that start with 'ndvi': ndvi000001.t\u0131f."
    )


def test_explains_a_step_the_prefix_leaves_no_digits_for(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path, 13)

    with pytest.raises(PreprocessingError) as error:
        fill_steps(ndvi_dir, cover_dir, 13, 13, "steps", cover_prefix="landcover")

    assert str(error.value) == (
        f"Missing land cover at or before step 13 in {cover_dir}: Time step 13 does not fit "
        "the 1 digits left by the prefix 'landcover'. No file there starts with 'landcover'."
    )


def test_names_an_annual_file_once_when_two_patterns_coincide(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path, 1)

    with pytest.raises(PreprocessingError) as error:
        fill_steps(ndvi_dir, cover_dir, 1, 1, "annual", cover_prefix="canopy")

    assert str(error.value).startswith(
        f"Missing land cover for year 2020 (step 1): expected canopy02.020 or canopy2020.tif "
        f"in {cover_dir}."
    )


@pytest.mark.parametrize("prefix", ["covers/annual", "covers\\annual", ""])
def test_refuses_a_prefix_that_no_file_name_can_start_with(tmp_path, prefix):
    ndvi_dir, cover_dir = series_dirs(tmp_path, 1)

    with pytest.raises(PreprocessingError, match="Land cover prefix"):
        fill_steps(ndvi_dir, cover_dir, 1, 1, "annual", cover_prefix=prefix)


def masked_tiff(path, values, valid):
    from osgeo import gdal

    write_geotiff(path, np.array([values], np.float32), TRANSFORM, PROJECTION, nodata=-99)
    dataset = gdal.Open(str(path), gdal.GA_Update)
    band = dataset.GetRasterBand(1)
    band.CreateMaskBand(gdal.GMF_PER_DATASET)
    band.GetMaskBand().WriteArray(np.array([valid], np.uint8) * 255)
    dataset = None
    return path


def test_cells_outside_the_gdal_mask_are_gaps(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path)
    cover = masked_tiff(
        cover_dir / output_raster_filename("cob", 1, "tif"), [1, 1, 1, 1], [1, 1, 1, 0]
    )
    ndvi = masked_tiff(
        ndvi_dir / output_raster_filename("ndvi", 1, "tif"), [0.25, 0.75, -99, -99], [1, 0, 0, 1]
    )
    (ndvi_dir / "clone.tif").write_bytes(cover.read_bytes())

    fill_steps(ndvi_dir, cover_dir, 1, 1, "steps")

    out = ndvi_dir / "filled"
    np.testing.assert_array_equal(read_raster(out / ndvi.name).array, [[0.25, 0.25, 0.25, -99]])
    with (out / "summary.csv").open(newline="", encoding="utf-8") as stream:
        assert list(csv.reader(stream))[1:] == [["1", "1", "1", "2"]]


def test_output_marker_avoids_values_gdal_reads_as_nodata(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path)
    cover = write_geotiff(
        cover_dir / output_raster_filename("cob", 1, "tif"),
        np.array([[1, 1, 1]], np.float32),
        TRANSFORM,
        PROJECTION,
        nodata=-99,
    )
    # The class mean rounds to 0.50000006, one Float32 step above the no-data value.
    ndvi = write_geotiff(
        ndvi_dir / output_raster_filename("ndvi", 1, "tif"),
        np.array([[0.4, 0.6000001, 0.5]], np.float32),
        TRANSFORM,
        PROJECTION,
        nodata=0.5,
    )
    (ndvi_dir / "clone.tif").write_bytes(cover.read_bytes())

    fill_steps(ndvi_dir, cover_dir, 1, 1, "steps")

    data = read_raster(ndvi_dir / "filled" / ndvi.name, apply_mask_band=True)
    assert data.mask().all()
    np.testing.assert_array_equal(data.array, np.array([[0.4, 0.6000001, 0.50000006]], np.float32))


def test_refuses_a_mask_band_of_another_size(tmp_path):
    from osgeo import gdal

    ndvi_dir, cover_dir = series_dirs(tmp_path)
    cover = tiff(cover_dir, "cob", 1, [1, 1])
    tiff(ndvi_dir, "ndvi", 1, [0.25, -99])
    (ndvi_dir / "clone.tif").write_bytes(cover.read_bytes())
    stale = gdal.GetDriverByName("GTiff").Create(f"{cover}.msk", 1, 1, 1, gdal.GDT_Byte)
    stale.SetMetadataItem("INTERNAL_MASK_FLAGS_1", str(gdal.GMF_PER_DATASET))
    stale.GetRasterBand(1).Fill(255)
    stale = None

    with pytest.raises(PreprocessingError, match="mask band has 1 x 1 cells, not 2 x 1"):
        fill_steps(ndvi_dir, cover_dir, 1, 1, "steps")


def test_reads_annual_geotiffs_whose_prefix_has_a_dot(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path)
    cover = write_geotiff(
        cover_dir / "lu.v2020.tif",
        np.array([[1, 1]], np.float32),
        TRANSFORM,
        PROJECTION,
        nodata=-99,
    )
    ndvi = tiff(ndvi_dir, "ndvi", 1, [0.25, -99])
    (ndvi_dir / "clone.tif").write_bytes(cover.read_bytes())

    fill_steps(ndvi_dir, cover_dir, 1, 1, "annual", cover_prefix="lu.v")

    np.testing.assert_array_equal(
        read_raster(ndvi_dir / "filled" / ndvi.name).array, [[0.25, 0.25]]
    )


def test_a_last_alpha_band_masks_a_band_with_a_nodata_value(tmp_path):
    from osgeo import gdal

    ndvi_dir, cover_dir = series_dirs(tmp_path)
    cover = tiff(cover_dir, "cob", 1, [1, 1, 1, 1])
    ndvi = ndvi_dir / output_raster_filename("ndvi", 1, "tif")
    dataset = gdal.GetDriverByName("GTiff").Create(str(ndvi), 4, 1, 2, gdal.GDT_Byte, ["ALPHA=YES"])
    dataset.SetGeoTransform(TRANSFORM)
    dataset.SetProjection(PROJECTION)
    dataset.GetRasterBand(1).SetNoDataValue(255)
    dataset.GetRasterBand(1).WriteArray(np.array([[10, 90, 255, 30]], np.uint8))
    dataset.GetRasterBand(2).WriteArray(np.array([[255, 0, 0, 255]], np.uint8))
    dataset = None
    (ndvi_dir / "clone.tif").write_bytes(cover.read_bytes())

    fill_steps(ndvi_dir, cover_dir, 1, 1, "steps")

    out = ndvi_dir / "filled"
    np.testing.assert_array_equal(read_raster(out / ndvi.name).array, [[10, 20, 20, 30]])
    with (out / "summary.csv").open(newline="", encoding="utf-8") as stream:
        assert list(csv.reader(stream))[1:] == [["1", "1", "1", "2"]]


def test_a_value_near_the_nodata_value_stays_an_observation(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path)
    cover = tiff(cover_dir, "cob", 1, [1, 1, 1])
    # GDAL's own no-data mask would hide -0.9999999; RUBEM compares no-data exactly.
    ndvi = write_geotiff(
        ndvi_dir / output_raster_filename("ndvi", 1, "tif"),
        np.array([[0.5, -0.9999999, -1.0]], np.float32),
        TRANSFORM,
        PROJECTION,
        nodata=-1.0,
    )
    (ndvi_dir / "clone.tif").write_bytes(cover.read_bytes())

    fill_steps(ndvi_dir, cover_dir, 1, 1, "steps")

    data = read_raster(ndvi_dir / "filled" / ndvi.name, apply_mask_band=True)
    assert data.mask().all()
    expected = np.float32((np.float64(0.5) + np.float32(-0.9999999)) / 2)
    np.testing.assert_array_equal(data.array, [[0.5, np.float32(-0.9999999), expected]])


@pytest.mark.parametrize("option", ["prefix", "land_cover_prefix"])
def test_refuses_a_step_prefix_that_leaves_no_digit(tmp_path, option):
    ndvi_dir, cover_dir = series_dirs(tmp_path, 1)
    prefixes = {"prefix": "ndvi", "land_cover_prefix": "cob", option: "ndvi_month"}

    with pytest.raises(PreprocessingError, match="'ndvi_month' leaves no digit for the step"):
        fill_ndvi(
            ndvi_dir,
            prefixes["prefix"],
            cover_dir,
            prefixes["land_cover_prefix"],
            ndvi_dir / "clone.tif",
            ndvi_dir / "filled",
            first_step=1,
            last_step=1,
            start_year=2020,
            start_month=1,
            land_cover_mode="steps",
        )


def test_a_source_nodata_beyond_the_output_type_is_replaced(tmp_path):
    ndvi_dir, cover_dir = series_dirs(tmp_path)
    cover = tiff(cover_dir, "cob", 1, [1, -99])
    ndvi = ndvi_dir / output_raster_filename("ndvi", 1, "tif")
    write_geotiff(ndvi, np.array([[100, 7]], np.int16), TRANSFORM, PROJECTION, nodata=1e39)
    from osgeo import gdal

    dataset = gdal.Open(str(ndvi), gdal.GA_Update)
    dataset.GetRasterBand(1).CreateMaskBand(gdal.GMF_PER_DATASET)
    dataset.GetRasterBand(1).GetMaskBand().WriteArray(np.array([[255, 0]], np.uint8))
    dataset = None
    (ndvi_dir / "clone.tif").write_bytes(cover.read_bytes())

    fill_steps(ndvi_dir, cover_dir, 1, 1, "steps")

    data = read_raster(ndvi_dir / "filled" / ndvi.name)
    assert data.nodata == np.finfo(np.float32).min
    np.testing.assert_array_equal(data.array, [[100, np.finfo(np.float32).min]])


def test_native_pcraster_round_trip_includes_projection_and_valid_sentinel(tmp_path):
    import pcraster as pcr
    from osgeo import gdal

    pcr.setclone(1, 4, 500, 0, 1500)
    clone = tiff(tmp_path, "lu", 2020, [1, 1, 2, -99])
    source = tmp_path / raster_series_filename("ndvi", 1)
    pcr.report(
        pcr.numpy2pcr(pcr.Scalar, np.array([[-9999, -99, 0, -99]], np.float32), -99), str(source)
    )
    ds = gdal.Open(str(source), gdal.GA_Update)
    ds.SetProjection(PROJECTION)
    ds = None

    run_fill(tmp_path, clone, 1, 1)

    target = tmp_path / "filled" / source.name
    data = read_raster(target)
    assert data.projection == read_raster(source).projection
    assert data.geotransform == TRANSFORM
    np.testing.assert_array_equal(
        pcr.pcr2numpy(pcr.readmap(str(target)), -99), [[-9999, -9999, 0, -99]]
    )


def test_fill_converts_neighbor_means_between_band_encodings(tmp_path):
    transform = (0, 1, 0, 3, 0, -1)
    clone = write_geotiff(tmp_path / "lu00002020.tif", np.ones((1, 2), np.uint8), transform)
    for step, samples, scale, offset in (
        (1, [0, -9], 0.01, 0.25),
        (2, [-9, -9], 0.02, -0.25),
        (3, [10, 30], 0.01, 0.25),
    ):
        write_geotiff(
            tmp_path / f"ndvi{step:06d}.tif",
            np.array([samples], np.int16),
            transform,
            nodata=-9,
            scale=scale,
            offset=offset,
        )
    paths = fill_ndvi(
        tmp_path,
        "ndvi",
        tmp_path,
        "lu",
        clone,
        tmp_path / "filled",
        start_year=2020,
        start_month=1,
        first_step=1,
        last_step=3,
    )
    start, middle, end = map(read_raster, paths)
    np.testing.assert_array_equal(start.array, [[0, 0]])
    np.testing.assert_allclose(middle.array, [[30, 30]])
    np.testing.assert_array_equal(end.array, [[10, 30]])
    assert (middle.scale, middle.offset) == (0.02, -0.25)


def test_fill_refuses_to_round_observed_large_integers(tmp_path):
    from osgeo import gdal

    transform = (0, 1, 0, 3, 0, -1)
    clone = write_geotiff(tmp_path / "lu00002020.tif", np.ones((1, 2), np.uint8), transform)
    write_geotiff(tmp_path / "ndvi000001.tif", np.array([[2**53 + 1, -1]], np.int64), transform)

    with gdal.Open(str(tmp_path / "ndvi000001.tif"), gdal.GA_Update) as ds:
        ds.GetRasterBand(1).SetNoDataValue(-1)
    with pytest.raises(PreprocessingError, match="preserve all observed values"):
        fill_ndvi(
            tmp_path,
            "ndvi",
            tmp_path,
            "lu",
            clone,
            tmp_path / "filled",
            start_year=2020,
            start_month=1,
            first_step=1,
            last_step=1,
        )
    assert not (tmp_path / "filled").exists()


def test_a_fill_equal_to_source_nodata_remains_valid(tmp_path):
    # A cloudy product uses zero as its own marker, but the observed class mean is zero.
    clone = write_geotiff(
        tmp_path / "land_cover2020.tif", np.array([[1, 1, 1, -1]], np.int16), TRANSFORM, nodata=-1
    )
    write_geotiff(
        tmp_path / "vegetatio1.tif", np.array([[-0.5, 0.5, 0, 0]], np.float32), TRANSFORM, nodata=0
    )
    [path] = fill_ndvi(
        tmp_path,
        "vegetatio",
        tmp_path,
        "land_cover",
        clone,
        tmp_path / "filled",
        first_step=1,
        last_step=1,
        start_year=2020,
        start_month=1,
    )
    data = read_raster(path)
    assert data.mask().tolist() == [[True, True, True, False]]
    assert data.array[0, 2] == 0
    assert np.isfinite(data.nodata)


def test_refuses_geometry_that_pcraster_cannot_store(tmp_path):
    rotated = (0, 500, 5, 1500, 0, -500)
    clone = tiff(tmp_path, "lu", 2020, [1, 1], transform=rotated)
    # GDAL can read a rotated GeoTIFF under a PCRaster series name.
    write_geotiff(
        tmp_path / raster_series_filename("ndvi", 1), np.array([[0.1, 0.2]], np.float32), rotated
    )
    with pytest.raises(PreprocessingError, match="Cannot write PCRaster member"):
        run_fill(tmp_path, clone, 1, 1)
    assert not (tmp_path / "filled").exists()
