import csv
import sys
from html import escape

import numpy as np
import pytest

from rubem.configuration.output_raster_base import same_crs
from rubem.preprocessing._io import (
    PreprocessingError,
    ValueScale,
    read_raster,
    write_geotiff,
    write_pcraster_map,
)
from rubem.preprocessing.alignment import AlignmentArgumentError, align

pytestmark = pytest.mark.unit
TRANSFORM = (0.0, 500.0, 0.0, 1500.0, 0.0, -500.0)


def _raster(path, array, transform=TRANSFORM, crs="", nodata=None):
    return write_geotiff(path, np.asarray(array), transform, projection=crs, nodata=nodata)


def test_bilinear_aligns_shifted_nonround_origin(tmp_path):
    src = _raster(
        tmp_path / "dem.tif", np.arange(16, dtype=np.int16).reshape(4, 4), (0.2, 1, 0, 4.2, 0, -1)
    )
    grid = (0.7, 1, 0, 3.7, 0, -1)
    clone = _raster(tmp_path / "clone.tif", np.ones((2, 3)), grid)
    [out] = align(src, clone, tmp_path / "out")
    aligned = read_raster(out)
    assert aligned.geotransform == grid
    np.testing.assert_allclose(aligned.array, [[2.5, 3.5, 4.5], [6.5, 7.5, 8.5]])


def test_fine_grid_averages_and_coarse_classes_repeat(tmp_path):
    fine = _raster(tmp_path / "fine.tif", np.arange(16, dtype=np.uint8).reshape(4, 4))
    coarse = _raster(tmp_path / "coarse.tif", [[1, 5], [2, 7]], (0, 1000, 0, 1500, 0, -1000))
    [out] = align(fine, coarse, tmp_path / "out", resampling="average")
    np.testing.assert_array_equal(read_raster(out).array, [[2.5, 4.5], [10.5, 12.5]])
    [out] = align(coarse, fine, tmp_path / "out", value_scale=ValueScale.NOMINAL)
    np.testing.assert_array_equal(
        read_raster(out).array, np.repeat(np.repeat([[1, 5], [2, 7]], 2, axis=0), 2, axis=1)
    )


def test_reprojection_samples_expected_longitudes(tmp_path):
    src = _raster(tmp_path / "degrees.tif", [[10, 20, 30, 40]], (-2, 1, 0, 1, 0, -2), "EPSG:4326")
    clone = _raster(
        tmp_path / "mercator.tif",
        np.ones((1, 2)),
        (-100000, 100000, 0, 50000, 0, -100000),
        "EPSG:3857",
    )
    [out] = align(src, clone, tmp_path / "out", resampling="nearest")
    aligned = read_raster(out)
    assert same_crs(aligned.projection, read_raster(clone).projection)
    np.testing.assert_array_equal(aligned.array, [[20, 30]])


@pytest.mark.parametrize("missing", ["source", "clone"])
def test_requires_crs_for_unlabelled_side(tmp_path, missing):
    src = _raster(tmp_path / "src.tif", [[5]], crs="" if missing == "source" else "EPSG:3857")
    clone = _raster(tmp_path / "clone.tif", [[0]], crs="" if missing == "clone" else "EPSG:3857")
    with pytest.raises(PreprocessingError, match=f"missing {missing} CRS"):
        align(src, clone, tmp_path / "out")
    [out] = align(src, clone, tmp_path / "out", **{f"{missing}_crs": "EPSG:3857"})
    assert read_raster(out).projection
    with pytest.raises(PreprocessingError, match="conflicts"):
        align(src, clone, tmp_path / "out", source_crs="EPSG:4326", clone_crs="EPSG:4326")


@pytest.mark.parametrize(
    "scale", [ValueScale.BOOLEAN, ValueScale.ORDINAL, ValueScale.NOMINAL, ValueScale.DIRECTIONAL]
)
def test_interpolation_refused_for_class_and_direction_scales(tmp_path, scale):
    src = _raster(tmp_path / "source.tif", [[1]])
    with pytest.raises(PreprocessingError, match="nearest, mode"):
        align(src, src, tmp_path / "out", value_scale=scale, resampling="bilinear")


def test_directional_pcraster_tag_selects_nearest(tmp_path):
    values = np.array([[0.01, 6.2]])
    directions = write_pcraster_map(
        tmp_path / "direction.map", values, ValueScale.DIRECTIONAL, TRANSFORM
    )
    [out] = align(directions, directions, tmp_path / "out")
    np.testing.assert_array_equal(read_raster(out).array, read_raster(directions).array)
    with pytest.raises(PreprocessingError, match="nearest, mode"):
        align(directions, directions, tmp_path / "out", resampling="average")


@pytest.mark.parametrize("tag", ["VS_NOTDETERMINED", "VS_CLASSIFIED"])
def test_unknown_pcraster_value_scale_needs_an_explicit_one(tmp_path, tag):
    from osgeo import gdal

    src = _raster(tmp_path / "classes.tif", np.array([[1, 2]], dtype=np.int32))
    with gdal.Open(str(src), gdal.GA_Update) as dataset:
        dataset.SetMetadataItem("PCRASTER_VALUESCALE", tag)
    with pytest.raises(AlignmentArgumentError, match=tag) as error:
        align(src, src, tmp_path / "out")
    assert error.value.parameter == "value_scale"
    [out] = align(src, src, tmp_path / "out", value_scale=ValueScale.NOMINAL)
    np.testing.assert_array_equal(read_raster(out).array, [[1, 2]])


def test_clone_without_georeferencing_is_refused(tmp_path):
    from osgeo import gdal

    src = _raster(tmp_path / "source.tif", np.ones((2, 2)))
    clone = tmp_path / "bare.tif"
    gdal.GetDriverByName("GTiff").Create(str(clone), 2, 2, 1, gdal.GDT_Byte).Close()
    with pytest.raises(PreprocessingError, match="georeferenced north-up clone"):
        align(src, clone, tmp_path / "out")


def test_ldd_tag_is_honored_without_an_explicit_scale(tmp_path):
    ldd = write_pcraster_map(tmp_path / "ldd.map", np.array([[5]]), ValueScale.LDD, TRANSFORM)
    with pytest.raises(PreprocessingError, match="LDD"):
        align(ldd, ldd, tmp_path / "out")


def test_directory_writes_natural_order_manifest_and_refuses_partial_rerun(tmp_path):
    src_dir, out = tmp_path / "rasters", tmp_path / "out"
    a = _raster(src_dir / "soil2.tiff", [[1.0, -99.0]], nodata=-99)
    b = _raster(src_dir / "soil10.tif", [[2.0, 3.0]])
    clone = _raster(tmp_path / "clone.tif", [[0.0, 0.0]])
    assert align(src_dir, clone, out) == [out / "soil2.tif", out / "soil10.tif"]
    with (out / "manifest.csv").open(newline="") as f:
        assert list(csv.reader(f)) == [
            ["source", "target"],
            [str(a), str(out / "soil2.tif")],
            [str(b), str(out / "soil10.tif")],
        ]
    np.testing.assert_array_equal(read_raster(out / "soil2.tif").mask(), [[True, False]])
    original = (out / "soil10.tif").read_bytes()
    _raster(b, [[4.0, 5.0]], (0.1, 500, 0, 1500, 0, -500))
    with pytest.raises(PreprocessingError, match="cover"):
        align(src_dir, clone, out)
    assert (out / "soil10.tif").read_bytes() == original
    assert not (out / "manifest.csv").exists()


@pytest.mark.unit
def test_mask_and_nodata_are_both_excluded_from_average(tmp_path):
    from osgeo import gdal

    src = _raster(
        tmp_path / "masked.tif", np.array([[20, -99], [10, 10]], dtype=np.int16), nodata=-99
    )
    with gdal.Open(str(src), gdal.GA_Update) as ds:
        band = ds.GetRasterBand(1)
        band.CreateMaskBand(gdal.GMF_PER_DATASET)
        band.GetMaskBand().WriteArray(np.array([[0, 255], [255, 255]], dtype=np.uint8))
    clone = _raster(tmp_path / "target.tif", np.ones((1, 1)), (0, 1000, 0, 1500, 0, -1000))
    [output] = align(src, clone, tmp_path / "out", resampling="average")
    assert read_raster(output).array.item() == 10


@pytest.mark.unit
@pytest.mark.parametrize("dtype, label", [(np.int32, 2**24 + 1), (np.int64, 2**53 + 1)])
def test_mode_preserves_wide_class_ids_and_missing_samples(tmp_path, dtype, label):
    nodata = int(np.iinfo(dtype).min)
    values = np.array([[label, label + 2], [nodata, label]], dtype=dtype)
    src = _raster(tmp_path / "classes.tif", values, nodata=nodata)
    [output] = align(src, src, tmp_path / "out", value_scale=ValueScale.NOMINAL, resampling="mode")
    aligned = read_raster(output)
    assert aligned.nodata == nodata
    np.testing.assert_array_equal(aligned.array, values)


@pytest.mark.unit
def test_reprojection_detects_interior_gap_at_pole(tmp_path):
    src = _raster(
        tmp_path / "latitude.tif", np.ones((89, 360)), (-180, 1, 0, 89, 0, -1), "EPSG:4326"
    )
    clone = _raster(
        tmp_path / "polar.tif",
        np.ones((16, 16)),
        (-400000, 50000, 0, 400000, 0, -50000),
        "EPSG:3413",
    )
    with pytest.raises(PreprocessingError, match="cover"):
        align(src, clone, tmp_path / "out")


@pytest.mark.parametrize("unit", ["degree", "grad"])
def test_reprojection_detects_a_gap_at_a_pole_where_four_cells_meet(tmp_path, unit):
    import math

    from osgeo import osr

    polar = osr.SpatialReference()
    polar.ImportFromEPSG(3413)
    if unit == "grad":
        # The geographic CRS then places the pole at 100 grads.
        polar.SetAngularUnits("grad", math.pi / 200)
    # The cell centers lie near 89.37 N, inside the source; only the pole is not.
    src = _raster(
        tmp_path / "latitude.tif", np.ones((179, 360)), (-180, 1, 0, 89.4, 0, -1), "EPSG:4326"
    )
    clone = _raster(
        tmp_path / "polar.tif",
        np.ones((2, 2)),
        (-100000, 100000, 0, 100000, 0, -100000),
        polar.ExportToWkt(),
    )
    with pytest.raises(PreprocessingError, match="cover"):
        align(src, clone, tmp_path / "out", resampling="average")


def test_a_source_that_reaches_the_pole_covers_a_polar_clone(tmp_path):
    src = _raster(
        tmp_path / "latitude.tif", np.ones((180, 360)), (-180, 1, 0, 90, 0, -1), "EPSG:4326"
    )
    clone = _raster(
        tmp_path / "polar.tif",
        np.ones((2, 2)),
        (-100000, 100000, 0, 100000, 0, -100000),
        "EPSG:3413",
    )
    [out] = align(src, clone, tmp_path / "out", resampling="average")
    assert read_raster(out).mask().all()


@pytest.mark.unit
def test_interpolated_sentinel_remains_a_valid_value(tmp_path):
    src = _raster(tmp_path / "source.tif", np.array([[-1, 1, 0, 0]], dtype=np.int16), nodata=0)
    clone = _raster(tmp_path / "clone.tif", np.ones((1, 2)), (0, 1000, 0, 1500, 0, -500))
    [output] = align(src, clone, tmp_path / "out", resampling="average")
    data = read_raster(output)
    assert data.array[0, 0] == 0
    np.testing.assert_array_equal(data.mask(), [[True, False]])


@pytest.mark.unit
def test_output_collision_and_stale_mask_leave_files_intact(tmp_path):
    src = _raster(tmp_path / "source.tif", np.ones((2, 2)))
    before = src.read_bytes()
    with pytest.raises(PreprocessingError, match="overwrite"):
        align(src, src, tmp_path)
    assert src.read_bytes() == before
    out = tmp_path / "out"
    out.mkdir()
    (out / "source.tif.msk").write_bytes(b"external mask")
    with pytest.raises(PreprocessingError, match="sidecar"):
        align(src, src, out)
    assert not (out / "source.tif").exists()


@pytest.mark.parametrize("dtype, sentinel", [(np.uint32, -9999), (np.int32, -9999.5)])
def test_masked_classes_with_unrepresentable_source_sentinel(tmp_path, dtype, sentinel):
    from osgeo import gdal

    src = _raster(tmp_path / "classes.tif", np.array([[3, 4]], dtype=dtype), nodata=sentinel)
    with gdal.Open(str(src), gdal.GA_Update) as ds:
        ds.CreateMaskBand(gdal.GMF_PER_DATASET)
        ds.GetRasterBand(1).GetMaskBand().WriteArray(np.array([[0, 255]], dtype=np.uint8))
    [out] = align(src, src, tmp_path / "out", value_scale=ValueScale.NOMINAL, resampling="mode")
    result = read_raster(out)
    np.testing.assert_array_equal(result.mask(), [[False, True]])
    assert result.array[0, 1] == 4


def test_continuous_warp_masks_int64_sentinel_before_float_conversion(tmp_path):
    value = 2**62
    src = _raster(
        tmp_path / "large.tif", np.array([[value, value + 1]], dtype=np.int64), nodata=value + 1
    )
    [out] = align(src, src, tmp_path / "out", resampling="average")
    result = read_raster(out)
    np.testing.assert_array_equal(result.mask(), [[True, False]])
    assert result.array[0, 0] == value


def _multiband(path, bands, descriptions=(), dtype=None, alpha=False):
    from osgeo import gdal

    bands = [np.asarray(values) for values in bands]
    rows, cols = bands[0].shape
    dataset = gdal.GetDriverByName("GTiff").Create(
        str(path), cols, rows, len(bands), gdal.GDT_Byte if dtype is None else dtype
    )
    dataset.SetGeoTransform(TRANSFORM)
    if alpha:
        dataset.GetRasterBand(len(bands)).SetColorInterpretation(gdal.GCI_AlphaBand)
    for number, values in enumerate(bands, start=1):
        dataset.GetRasterBand(number).WriteArray(values)
        if descriptions:
            dataset.GetRasterBand(number).SetDescription(descriptions[number - 1])
    dataset = None
    return path


def _mixing_warnings(caplog):
    return [r.getMessage() for r in caplog.records if "resampling mixes" in r.getMessage()]


def test_interpolation_mixes_an_undeclared_missing_value_into_land_cells(tmp_path):
    # GDAL does not interpolate along a one-row source, hence two rows.
    humidity = np.array([[80, 80, 0, 0]] * 2, dtype=np.int16)
    grid = (0, 1, 0, 2, 0, -1)
    bare = _raster(tmp_path / "bare.tif", humidity, grid)
    declared = _raster(tmp_path / "declared.tif", humidity, grid, nodata=0)
    # The second clone cell centre (x = 1.75) is in a land cell, a quarter cell from
    # its centre towards the sea: bilinear gives 0.75 * 80 + 0.25 * 0 = 60.
    clone = _raster(tmp_path / "clone.tif", np.ones((1, 3)), (0.25, 1, 0, 2, 0, -1))

    [mixed] = align(bare, clone, tmp_path / "mixed")
    np.testing.assert_allclose(read_raster(mixed).array, [[80, 60, 0]])
    [copied] = align(bare, clone, tmp_path / "copied", resampling="nearest")
    np.testing.assert_array_equal(read_raster(copied).array, [[80, 80, 0]])
    [masked] = align(declared, clone, tmp_path / "masked")
    result = read_raster(masked)
    np.testing.assert_array_equal(result.mask(), [[True, True, False]])
    np.testing.assert_allclose(result.array[result.mask()], [80, 80])


@pytest.mark.parametrize(
    "method, expected", [(None, "Bilinear"), ("cubic", "Cubic"), ("average", "Average")]
)
def test_interpolation_warns_once_for_a_directory(tmp_path, caplog, method, expected):
    for name in ("a.tif", "b.tif"):
        _raster(tmp_path / "series" / name, np.ones((4, 4)))
    clone = _raster(tmp_path / "clone.tif", np.ones((4, 4)))
    with caplog.at_level("WARNING"):
        align(tmp_path / "series", clone, tmp_path / "out", resampling=method)
    [message] = _mixing_warnings(caplog)
    assert message.startswith(f"{expected} resampling")
    assert "no-data" in message
    assert "nearest" in message
    assert "--" not in message


@pytest.mark.parametrize("method", ["nearest", "mode"])
def test_selecting_methods_do_not_warn_about_mixing(tmp_path, caplog, method):
    src = _raster(tmp_path / "source.tif", np.ones((2, 2)))
    with caplog.at_level("WARNING"):
        align(src, src, tmp_path / "out", resampling=method)
    assert not _mixing_warnings(caplog)


def test_multiband_source_needs_a_band(tmp_path):
    src = _multiband(tmp_path / "months.tif", [[[1]], [[2]], [[3]]])
    with pytest.raises(AlignmentArgumentError, match=r"has 3 bands.*gdal_translate -b") as error:
        align(src, src, tmp_path / "out")
    assert error.value.parameter == "band"
    assert str(src) in str(error.value)


@pytest.mark.parametrize("band", [0, 4])
def test_band_outside_the_source_is_refused(tmp_path, band):
    src = _multiband(tmp_path / "months.tif", [[[1]], [[2]], [[3]]])
    with pytest.raises(
        AlignmentArgumentError, match=f"3 band.*band {band} does not exist"
    ) as error:
        align(src, src, tmp_path / "out", band=band)
    assert error.value.parameter == "band"


def test_selected_bands_are_reported_and_kept_apart(tmp_path, caplog):
    from osgeo import gdal

    src = _multiband(
        tmp_path / "months.tif",
        [[[1, 2]], [[300, 400]], [[5, 6]]],
        descriptions=("2020_01", "2020_02", "2020_03"),
        dtype=gdal.GDT_Int16,
    )
    clone = _raster(tmp_path / "clone.tif", np.ones((1, 2)))
    with caplog.at_level("WARNING"):
        [second] = align(src, clone, tmp_path / "out", resampling="nearest", band=2)
    assert caplog.messages == [
        f"Using only band 2 (2020_02) of {src}; the other 2 band(s) are left out."
    ]
    [third] = align(src, clone, tmp_path / "out", resampling="nearest", band=3)
    assert [second.name, third.name] == ["months_band2.tif", "months_band3.tif"]
    np.testing.assert_array_equal(read_raster(second).array, [[300, 400]])
    np.testing.assert_array_equal(read_raster(third).array, [[5, 6]])


def test_band_of_a_single_band_source_names_the_output_without_a_warning(tmp_path, caplog):
    src = _raster(tmp_path / "source.tif", [[7]])
    with caplog.at_level("WARNING"):
        [out] = align(src, src, tmp_path / "out", resampling="nearest", band=1)
    assert out.name == "source_band1.tif"
    assert not caplog.records


@pytest.mark.parametrize("count, nodata", [(2, None), (3, None), (2, 99)])
def test_alpha_excludes_samples_of_the_selected_band(tmp_path, count, nodata):
    from osgeo import gdal

    data = [[[20, 10], [10, 10]]] * (count - 1)
    src = _multiband(tmp_path / "alpha.tif", [*data, [[0, 255], [255, 255]]], alpha=True)
    with gdal.Open(str(src), gdal.GA_Update) as dataset:
        if nodata is not None:
            for number in range(1, count + 1):
                dataset.GetRasterBand(number).SetNoDataValue(nodata)
    with gdal.Open(str(src)) as dataset:
        assert dataset.GetRasterBand(count).GetColorInterpretation() == gdal.GCI_AlphaBand
        flags = dataset.GetRasterBand(1).GetMaskFlags()
        # GDAL's own band mask reports the alpha band only in the first case.
        if nodata is not None:
            assert flags == gdal.GMF_NODATA
        elif count == 2:
            assert flags & gdal.GMF_ALPHA
        else:
            assert flags == gdal.GMF_ALL_VALID
    clone = _raster(tmp_path / "clone.tif", np.ones((1, 1)), (0, 1000, 0, 1500, 0, -1000))
    [out] = align(src, clone, tmp_path / "out", resampling="average", band=count - 1)
    assert read_raster(out).array.item() == 10


def test_dataset_mask_excludes_samples_of_the_selected_band(tmp_path):
    from osgeo import gdal

    src = _multiband(tmp_path / "masked.tif", [[[1, 1], [1, 1]], [[20, 10], [10, 10]]])
    with gdal.Open(str(src), gdal.GA_Update) as dataset:
        dataset.CreateMaskBand(gdal.GMF_PER_DATASET)
        dataset.GetRasterBand(1).GetMaskBand().WriteArray(
            np.array([[0, 255], [255, 255]], dtype=np.uint8)
        )
    clone = _raster(tmp_path / "clone.tif", np.ones((1, 1)), (0, 1000, 0, 1500, 0, -1000))
    [out] = align(src, clone, tmp_path / "out", resampling="average", band=2)
    assert read_raster(out).array.item() == 10


def test_source_without_an_affine_transform_is_refused(tmp_path):
    from osgeo import gdal

    src = tmp_path / "bare.tif"
    # The returned dataset is dropped at once, which closes the file.
    gdal.GetDriverByName("GTiff").Create(str(src), 1, 1, 1, gdal.GDT_Byte)
    clone = _raster(tmp_path / "clone.tif", [[0]])
    with pytest.raises(PreprocessingError, match="has no affine transform"):
        align(src, clone, tmp_path / "out")


def _extract_band(source, band, path):
    from osgeo import gdal

    with gdal.Open(str(source)) as dataset:
        gdal.Translate(str(path), dataset, bandList=[band]).Close()
    return path


@pytest.mark.parametrize("dtype_name", ["GDT_Int32", "GDT_Float16"])
def test_extracting_a_band_first_matches_band_selection(tmp_path, dtype_name):
    from osgeo import gdal

    dtype = getattr(gdal, dtype_name, None)
    if dtype is None:
        pytest.skip(f"GDAL {gdal.__version__} has no {dtype_name}")
    if dtype_name == "GDT_Int32":
        # Identifiers next to the sentinel stay valid in an identity alignment.
        values, nodata = [[2147483600, 2147483601], [2147483602, 2147483603]], 2147483601
        clone, method, expected = None, "nearest", [[True, False], [True, True]]
    else:
        # NaN is missing data, so the average keeps the three valid cells.
        values, nodata = [[10, 10], [10, float("nan")]], None
        clone = _raster(tmp_path / "clone.tif", [[0]], (0, 1000, 0, 1500, 0, -1000))
        method, expected = "average", [[True]]
    src = _multiband(tmp_path / "stack.tif", [np.zeros((2, 2)), values], dtype=dtype)
    if nodata is not None:
        with gdal.Open(str(src), gdal.GA_Update) as dataset:
            dataset.GetRasterBand(2).SetNoDataValue(nodata)
    extracted = _extract_band(src, 2, tmp_path / "extracted.tif")
    clone = clone or extracted
    [selected] = align(src, clone, tmp_path / "selected", resampling=method, band=2)
    [single] = align(extracted, clone, tmp_path / "single", resampling=method)
    selected, single = read_raster(selected), read_raster(single)
    np.testing.assert_array_equal(selected.mask(), expected)
    np.testing.assert_array_equal(single.mask(), expected)
    np.testing.assert_array_equal(single.array[single.mask()], selected.array[selected.mask()])


def test_extracting_an_alpha_band_first_matches_band_selection(tmp_path):
    from osgeo import gdal

    opacity = [[0, 25], [100, 255]]
    src = _multiband(tmp_path / "rgba.tif", [[[1, 1], [1, 1]], opacity], alpha=True)
    extracted = _extract_band(src, 2, tmp_path / "opacity.tif")
    with gdal.Open(str(extracted)) as dataset:
        assert dataset.GetRasterBand(1).GetColorInterpretation() == gdal.GCI_AlphaBand
    [selected] = align(src, src, tmp_path / "selected", resampling="nearest", band=2)
    [single] = align(extracted, src, tmp_path / "single", resampling="nearest")
    np.testing.assert_array_equal(read_raster(selected).array, opacity)
    np.testing.assert_array_equal(read_raster(single).array, opacity)


@pytest.mark.parametrize("transparent", [float("nan"), -1.0, 0.0])
def test_non_positive_and_nan_alpha_are_transparent(tmp_path, transparent):
    from osgeo import gdal

    src = _multiband(
        tmp_path / "alpha.tif",
        [[[100.0, 10.0], [10.0, 10.0]], [[transparent, 255.0], [255.0, 255.0]]],
        dtype=gdal.GDT_Float32,
        alpha=True,
    )
    clone = _raster(tmp_path / "clone.tif", np.ones((1, 1)), (0, 1000, 0, 1500, 0, -1000))
    [out] = align(src, clone, tmp_path / "out", resampling="average", band=1)
    assert read_raster(out).array.item() == 10


def test_each_band_keeps_its_own_no_data_value(tmp_path):
    from osgeo import gdal

    # A GeoTIFF holds one no-data value for all bands; a VRT holds one per band.
    first = _raster(tmp_path / "first.tif", np.array([[-99, 5]], dtype=np.int16), nodata=-99)
    second = _raster(tmp_path / "second.tif", np.array([[-88, -99]], dtype=np.int16), nodata=-88)
    src = tmp_path / "bands.vrt"
    gdal.BuildVRT(str(src), [str(first), str(second)], separate=True).Close()
    with gdal.Open(str(src)) as dataset:
        assert [dataset.GetRasterBand(n).GetNoDataValue() for n in (1, 2)] == [-99, -88]
    clone = _raster(tmp_path / "clone.tif", np.ones((1, 2)))
    [out] = align(src, clone, tmp_path / "out", resampling="nearest", band=2)
    result = read_raster(out)
    np.testing.assert_array_equal(result.mask(), [[False, True]])
    assert result.array[0, 1] == -99


def test_wide_integer_band_without_no_data_is_warped_in_place(tmp_path):
    from osgeo import gdal

    from rubem.preprocessing.alignment import _warp_source

    plain = _raster(tmp_path / "plain.tif", np.array([[2147483600, 7]], dtype=np.int32))
    marked = _raster(tmp_path / "marked.tif", np.array([[2147483600, 7]], dtype=np.int32), nodata=7)
    with gdal.Open(str(plain)) as dataset:
        prepared, labels = _warp_source(dataset, "nearest", 1)
        assert prepared is dataset and labels is None
    with gdal.Open(str(marked)) as dataset:
        prepared, _ = _warp_source(dataset, "nearest", 1)
        assert prepared is not dataset


def test_output_cannot_replace_a_file_that_a_vrt_input_reads(tmp_path):
    from osgeo import gdal

    data = tmp_path / "stackdata"
    first = _raster(data / "first.tif", [[1, 2], [3, 4]])
    second = _raster(data / "stack_band2.tif", [[10, 20], [30, 40]])
    before = second.read_bytes()
    vrt = tmp_path / "stack.vrt"
    gdal.BuildVRT(str(vrt), [str(first), str(second)], separate=True).Close()
    clone = _raster(tmp_path / "clone.tif", [[0]], (0, 1000, 0, 1500, 0, -1000))
    with pytest.raises(PreprocessingError, match="overwrite an input"):
        align(vrt, clone, data, band=2)
    assert second.read_bytes() == before


def test_output_cannot_replace_a_file_that_a_nested_vrt_reads(tmp_path):
    from osgeo import gdal

    data = tmp_path / "stackdata"
    first = _raster(data / "first.tif", [[1, 2], [3, 4]])
    second = _raster(data / "outer_band2.tif", [[10, 20], [30, 40]])
    before = second.read_bytes()
    inner = tmp_path / "inner.vrt"
    gdal.BuildVRT(str(inner), [str(second)]).Close()
    outer = tmp_path / "outer.vrt"
    gdal.BuildVRT(str(outer), [str(first), str(inner)], separate=True).Close()
    clone = _raster(tmp_path / "clone.tif", [[0]], (0, 1000, 0, 1500, 0, -1000))
    with pytest.raises(PreprocessingError, match="overwrite an input"):
        align(outer, clone, data, band=2)
    assert second.read_bytes() == before


def test_manifest_cannot_replace_a_file_that_the_clone_reads(tmp_path):
    from osgeo import gdal

    out = tmp_path / "out"
    backing = _raster(out / "manifest.csv", [[0]], (0, 1000, 0, 1500, 0, -1000))
    before = backing.read_bytes()
    clone = tmp_path / "clone.vrt"
    gdal.BuildVRT(str(clone), [str(backing)]).Close()
    src_dir = tmp_path / "series"
    _raster(src_dir / "a.tif", np.ones((2, 2)))
    with pytest.raises(PreprocessingError, match="overwrite an input or the clone"):
        align(src_dir, clone, out)
    assert backing.read_bytes() == before


def _vrt(path, band_source, mask_source=None):
    """Write a 2 x 2 VRT that reads its band, and optionally its mask, relative to itself."""
    mask = (
        '<MaskBand><VRTRasterBand dataType="Byte"><SimpleSource>'
        f'<SourceFilename relativeToVRT="1">{mask_source}</SourceFilename>'
        "<SourceBand>1</SourceBand></SimpleSource></VRTRasterBand></MaskBand>"
        if mask_source
        else ""
    )
    path.write_text(
        '<VRTDataset rasterXSize="2" rasterYSize="2">'
        "<GeoTransform>0, 500, 0, 1500, 0, -500</GeoTransform>"
        '<VRTRasterBand dataType="Float64" band="1"><SimpleSource>'
        f'<SourceFilename relativeToVRT="1">{band_source}</SourceFilename>'
        f"<SourceBand>1</SourceBand></SimpleSource></VRTRasterBand>{mask}</VRTDataset>",
        encoding="utf-8",
    )
    return path


def _parses_subdataset_names():
    from osgeo import gdal

    return hasattr(gdal, "GetSubdatasetInfo")


@pytest.mark.skipif(
    not _parses_subdataset_names(), reason="GDAL before 3.8 cannot parse subdataset names"
)
def test_output_cannot_replace_a_tiff_that_a_vrt_reads_as_a_subdataset(tmp_path):
    out = tmp_path / "out"
    backing = _raster(out / "source.tif", [[1, 2], [3, 4]])
    before = backing.read_bytes()
    vrt = _vrt(tmp_path / "source.vrt", "GTIFF_DIR:1:out/source.tif")
    clone = _raster(tmp_path / "clone.tif", [[0]], (0, 1000, 0, 1500, 0, -1000))
    with pytest.raises(PreprocessingError, match="overwrite an input"):
        align(vrt, clone, out)
    assert backing.read_bytes() == before


def test_output_cannot_replace_the_mask_band_source_of_a_vrt(tmp_path):
    data = tmp_path / "data"
    _raster(data / "values.tif", [[1, 2], [3, 4]])
    mask = _raster(data / "stack.tif", np.array([[0, 255], [255, 255]], dtype=np.uint8))
    before = mask.read_bytes()
    vrt = _vrt(tmp_path / "stack.vrt", "data/values.tif", "data/stack.tif")
    clone = _raster(tmp_path / "clone.tif", [[0]], (0, 1000, 0, 1500, 0, -1000))
    with pytest.raises(PreprocessingError, match="overwrite an input"):
        align(vrt, clone, data)
    assert mask.read_bytes() == before


def _variant_vrt(data, variant):
    """Write data/stack.vrt, whose mask band reads data/stack.tif, in a spelling GDAL accepts."""
    element, attribute, flag, reference = "SourceFilename", "relativeToVRT", "1", "stack.tif"
    prolog, title = "", "precipitation"
    if variant == "latin-1":
        prolog, title = '<?xml version="1.0" encoding="ISO-8859-1"?>', "precipitação"
    elif variant == "attribute-case":
        attribute = "relativetovrt"
    elif variant == "attribute-01":
        flag = "01"
    elif variant == "element-case":
        element = "sourcefilename"
    elif variant == "inline":
        # A long line makes the inline XML an impossible file name.
        inline = (
            '<VRTDataset rasterXSize="2" rasterYSize="2">'
            f'<Metadata><MDI key="note">{"no slash in this text " * 20}</MDI></Metadata>'
            '<VRTRasterBand dataType="Byte" band="1"><SimpleSource>'
            f'<SourceFilename relativeToVRT="0">{data / "stack.tif"}</SourceFilename>'
            "<SourceBand>1</SourceBand></SimpleSource></VRTRasterBand></VRTDataset>"
        )
        flag, reference = "0", escape(inline)
    text = (
        f'{prolog}<VRTDataset rasterXSize="2" rasterYSize="2">'
        f'<Metadata><MDI key="title">{title}</MDI></Metadata>'
        "<GeoTransform>0, 500, 0, 1500, 0, -500</GeoTransform>"
        '<VRTRasterBand dataType="Float64" band="1"><SimpleSource>'
        '<SourceFilename relativeToVRT="1">values.tif</SourceFilename>'
        "<SourceBand>1</SourceBand></SimpleSource></VRTRasterBand>"
        '<MaskBand><VRTRasterBand dataType="Byte"><SimpleSource>'
        f'<{element} {attribute}="{flag}">{reference}</{element}>'
        "<SourceBand>1</SourceBand></SimpleSource></VRTRasterBand></MaskBand></VRTDataset>"
    )
    vrt = data / "stack.vrt"
    vrt.write_bytes(text.encode("latin-1" if variant == "latin-1" else "utf-8"))
    return vrt


@pytest.mark.parametrize(
    "variant",
    ["latin-1", "attribute-case", "attribute-01", "element-case", "inline", "symbolic-link"],
)
def test_vrt_spellings_that_gdal_accepts_keep_their_mask_source_protected(tmp_path, variant):
    data = tmp_path / "data"
    _raster(data / "values.tif", [[1, 2], [3, 4]])
    mask = _raster(data / "stack.tif", np.array([[0, 255], [255, 255]], dtype=np.uint8))
    before = mask.read_bytes()
    vrt = _variant_vrt(data, variant)
    if variant == "symbolic-link":
        if sys.platform == "win32":
            pytest.skip("GDAL follows a symbolic link to a VRT only where readlink exists")
        link = tmp_path / "links" / "stack.vrt"
        link.parent.mkdir()
        try:
            link.symlink_to(vrt)
        except OSError:
            pytest.skip("Creating symbolic links needs a privilege on this system")
        vrt = link
    clone = _raster(tmp_path / "clone.tif", np.zeros((2, 2)))
    # GDAL reads the mask through this spelling.
    [aligned] = align(vrt, clone, tmp_path / "clean", resampling="nearest")
    np.testing.assert_array_equal(read_raster(aligned).mask(), [[False, True], [True, True]])
    with pytest.raises(PreprocessingError, match="overwrite an input"):
        align(vrt, clone, data, resampling="nearest")
    assert mask.read_bytes() == before
    if variant == "symbolic-link":
        from rubem.preprocessing.alignment import _backing_files

        # Without readlink, GDAL would read the mask next to the link instead.
        assert (vrt.parent / "stack.tif").resolve() in _backing_files(vrt)


def test_vrt_metadata_naming_an_output_does_not_protect_it(tmp_path):
    data = tmp_path / "data"
    _raster(data / "values.tif", [[1, 2], [3, 4]])
    vrt = data / "stack.vrt"
    vrt.write_text(
        '<VRTDataset rasterXSize="2" rasterYSize="2">'
        '<Metadata domain="xml:provenance" format="xml"><history>'
        '<SourceFilename relativeToVRT="1">stack.tif</SourceFilename></history></Metadata>'
        "<GeoTransform>0, 500, 0, 1500, 0, -500</GeoTransform>"
        '<VRTRasterBand dataType="Float64" band="1"><SimpleSource>'
        '<SourceFilename relativeToVRT="1">values.tif</SourceFilename>'
        "<SourceBand>1</SourceBand></SimpleSource></VRTRasterBand></VRTDataset>",
        encoding="utf-8",
    )
    clone = _raster(tmp_path / "clone.tif", np.zeros((2, 2)))
    assert align(vrt, clone, data, resampling="nearest") == [data / "stack.tif"]


def test_manifest_cannot_replace_the_mask_band_source_of_the_clone(tmp_path):
    out = tmp_path / "out"
    _raster(tmp_path / "grid.tif", [[1, 2], [3, 4]])
    backing = _raster(out / "manifest.csv", np.full((2, 2), 255, dtype=np.uint8))
    before = backing.read_bytes()
    clone = _vrt(tmp_path / "clone.vrt", "grid.tif", "out/manifest.csv")
    src_dir = tmp_path / "series"
    _raster(src_dir / "a.tif", np.ones((2, 2)))
    with pytest.raises(PreprocessingError, match="overwrite an input or the clone"):
        align(src_dir, clone, out)
    assert backing.read_bytes() == before


@pytest.mark.parametrize(
    "sidecar",
    [
        "source.tif.msk",
        "source.tif.MSK",
        "source.tif.ovr",
        "source.tif.OVR",
        "source.tif.aux.xml",
        "source.tif.aux",
        "source.tif.AUX",
        "source.aux",
        "source.AUX",
    ],
)
def test_stale_sidecars_of_the_output_are_refused(tmp_path, sidecar):
    src = _raster(tmp_path / "source.tif", np.ones((2, 2)))
    out = tmp_path / "out"
    out.mkdir()
    (out / sidecar).write_bytes(b"stale")
    with pytest.raises(PreprocessingError, match="sidecar"):
        align(src, src, out)
    assert not (out / "source.tif").exists()


def test_warnings_wait_until_the_band_is_aligned(tmp_path, caplog):
    from osgeo import gdal

    src = _multiband(tmp_path / "packed.tif", [[[1]], [[2]]], dtype=gdal.GDT_Int16)
    with gdal.Open(str(src), gdal.GA_Update) as dataset:
        dataset.GetRasterBand(2).SetScale(0.01)
    with caplog.at_level("WARNING"), pytest.raises(PreprocessingError, match="scale and offset"):
        align(src, src, tmp_path / "out", band=2)
    assert not caplog.records


def test_directory_of_multiband_sources_lists_band_outputs(tmp_path):
    src_dir, out = tmp_path / "months", tmp_path / "out"
    src_dir.mkdir()
    for name in ("rh2.tif", "rh10.tif"):
        _multiband(src_dir / name, [[[1, 2]], [[3, 4]]])
    clone = _raster(tmp_path / "clone.tif", np.ones((1, 2)))
    written = align(src_dir, clone, out, resampling="nearest", band=2)
    assert written == [out / "rh2_band2.tif", out / "rh10_band2.tif"]
    with (out / "manifest.csv").open(newline="") as f:
        assert list(csv.reader(f))[1:] == [
            [str(src_dir / "rh2.tif"), str(out / "rh2_band2.tif")],
            [str(src_dir / "rh10.tif"), str(out / "rh10_band2.tif")],
        ]
