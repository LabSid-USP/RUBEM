import importlib
import os
import shlex
import sys
from decimal import Decimal

import numpy as np
import pytest

from rubem.cli import main
from rubem.preprocessing._io import (
    AllNoDataPolicy,
    BandType,
    PreprocessingError,
    ValueScale,
    read_raster,
    write_geotiff,
    write_pcraster_map,
)
from rubem.preprocessing.conversions import _band_nodata, mapseries2tif, tif2map, tif2mapseries
from tests.helpers.compare import ensure_gdal_drivers
from tests.helpers.synthetic import series_name, write_synthetic_dataset

TRANSFORM = (0.0, 500.0, 0.0, 1500.0, 0.0, -500.0)
LOCAL_CRS = 'LOCAL_CS["Engineering grid",UNIT["metre",1]]'


def require_band_type(dtype):
    """Skip on a GDAL that cannot write a band of ``dtype``."""
    from osgeo import gdal

    if dtype is np.float16 and not hasattr(gdal, "GDT_Float16"):
        pytest.skip("Float16 bands need GDAL 3.11 or later.")


def declared(dtype):
    """A no-data value to declare, except on 64-bit integer bands, which need an int from GDAL."""
    return None if np.dtype(dtype).kind in "iu" and np.dtype(dtype).itemsize == 8 else 1


def geotiffs(directory, count=3, nodata=-9999.0, transform=TRANSFORM, names=None):
    """Write ``count`` 3x3 GeoTIFFs whose values equal their index, one missing cell each."""
    ensure_gdal_drivers()
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for index in range(1, count + 1):
        array = np.full((3, 3), float(index), dtype=np.float32)
        array[0, 0] = nodata
        name = names[index - 1] if names else f"etp{index}.tif"
        written.append(write_geotiff(directory / name, array, transform, nodata=nodata))
    return written


class TestTif2Map:
    @pytest.mark.unit
    def test_converts_files_and_directories_next_to_the_inputs(self, tmp_path):
        files = geotiffs(tmp_path / "in")
        single = geotiffs(tmp_path / "single", count=1)

        written = tif2map([single[0], tmp_path / "in"])

        assert [p.name for p in written] == ["etp1.map", "etp1.map", "etp2.map", "etp3.map"]
        assert written[0].parent == tmp_path / "single" and files[0].exists()
        data = read_raster(tmp_path / "in" / "etp2.map")
        assert data.geotransform == pytest.approx(TRANSFORM)
        assert data.mask().sum() == 8 and data.array[data.mask()].tolist() == [2.0] * 8

    @pytest.mark.unit
    def test_value_scales_and_output_directory(self, tmp_path):
        ensure_gdal_drivers()
        ids = write_geotiff(
            tmp_path / "ids.tif", np.array([[1, 2], [3, 4]], dtype=np.int32), TRANSFORM
        )

        written = tif2map([ids], tmp_path / "out", value_scale=ValueScale.NOMINAL)

        assert written == [tmp_path / "out" / "ids.map"]
        assert read_raster(written[0]).array.tolist() == [[1, 2], [3, 4]]

    @pytest.mark.unit
    def test_collisions_and_missing_inputs_are_refused(self, tmp_path):
        geotiffs(tmp_path / "a", count=1)
        geotiffs(tmp_path / "b", count=1)

        with pytest.raises(PreprocessingError, match="would both be written"):
            tif2map([tmp_path / "a", tmp_path / "b"], tmp_path / "out")
        with pytest.raises(FileNotFoundError):
            tif2map([tmp_path / "absent.tif"])
        (tmp_path / "empty").mkdir()
        with pytest.raises(PreprocessingError, match="No GeoTIFF file"):
            tif2map([tmp_path / "empty"])

    @pytest.mark.unit
    @pytest.mark.parametrize("override", [False, True])
    def test_all_nodata_policy(self, tmp_path, caplog, override):
        ensure_gdal_drivers()
        empty = write_geotiff(
            tmp_path / "empty.tif",
            np.full((2, 2), -9999.0, np.float32),
            TRANSFORM,
            nodata=None if override else -9999.0,
        )

        nodata = -9999 if override else None
        with pytest.raises(PreprocessingError, match="every cell"):
            tif2map([empty], nodata=nodata)
        assert tif2map([empty], nodata=nodata, all_nodata=AllNoDataPolicy.SKIP) == []
        with caplog.at_level("WARNING"):
            assert tif2map([empty], nodata=nodata, all_nodata=AllNoDataPolicy.WARN) == [
                tmp_path / "empty.map"
            ]
        assert "every cell" in caplog.text

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "dtype, marker",
        [
            (np.uint8, Decimal("nan")),
            (np.uint8, -9999.0),
            (np.int32, Decimal("2.5")),
            (np.uint16, Decimal("70000")),
            (np.float32, Decimal("-1e39")),
            (np.float32, Decimal("1e-50")),
            (np.float16, Decimal("-9999")),
            (np.float16, Decimal("-9990")),
            (np.float16, Decimal("-9.99e3")),
            (np.float32, Decimal("16777217")),
            (np.float32, Decimal("0.1")),
            (np.float32, Decimal("0.100000000")),
            (np.float32, 0.1),
            (np.float32, Decimal("-3.4028235e+38")),
            (np.float64, Decimal("9007199254740993")),
            (np.float64, 2**53 + 1),
            (np.float64, Decimal("1e309")),
            (np.int16, Decimal("inf")),
            (np.uint64, Decimal(2**64)),
            # Their exact values have more digits than Python formats from an int.
            *(
                pytest.param(
                    np.float64,
                    extreme,
                    marks=pytest.mark.skipif(
                        np.finfo(np.longdouble).nmant <= 52, reason="long double is a double here"
                    ),
                )
                for extreme in (np.finfo(np.longdouble).max, np.finfo(np.longdouble).tiny)
            ),
        ],
    )
    def test_override_that_does_not_fit_the_data_type_is_rejected(self, tmp_path, dtype, marker):
        require_band_type(dtype)
        ensure_gdal_drivers()
        array = np.array([[1, 0]], dtype)
        src = write_geotiff(tmp_path / "grid.tif", array, TRANSFORM, nodata=declared(dtype))

        with pytest.raises(PreprocessingError, match="does not fit"):
            tif2map([src], nodata=marker)
        assert not src.with_suffix(".map").exists()

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "dtype, value, marker",
        [
            (np.uint8, 255, Decimal("255")),
            (np.int16, -32768, Decimal("-32768")),
            (np.float32, -3.4028234663852886e38, Decimal("-3.4028234663852886e+38")),
            (np.float32, 2.0**-24, 2.0**-24),
            (np.float32, -9999, Decimal("-9999.000")),
            (np.float16, -9992, Decimal("-9.992e3")),
            (np.float64, 0.1, Decimal("0.100000000")),
            (np.float64, 0.1, 0.1),
            (np.int64, -(2**63), Decimal(-(2**63))),
            (np.uint64, 2**64 - 1, Decimal(2**64 - 1)),
        ],
    )
    def test_override_at_the_data_type_limit_is_applied(self, tmp_path, dtype, value, marker):
        require_band_type(dtype)
        ensure_gdal_drivers()
        array = np.array([[value, 1]], dtype)
        src = write_geotiff(tmp_path / "grid.tif", array, TRANSFORM, nodata=declared(dtype))

        (target,) = tif2map([src], nodata=marker)
        np.testing.assert_array_equal(read_raster(target).mask(), [[False, True]])

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "gdal_type, options, unfit, message, fitting",
        [
            ("Byte", ["NBITS=1"], "255", "does not fit in its 1-bit Byte data type", "1"),
            ("UInt16", ["NBITS=12"], "65535", "does not fit in its 12-bit UInt16 data type", "1"),
        ],
    )
    def test_override_must_fit_the_band_storage(
        self, tmp_path, gdal_type, options, unfit, message, fitting
    ):
        from osgeo import gdal

        ensure_gdal_drivers()
        src = tmp_path / "grid.tif"
        dataset = gdal.GetDriverByName("GTiff").Create(
            str(src), 3, 1, 1, gdal.GetDataTypeByName(gdal_type), options=options
        )
        band = dataset.GetRasterBand(1)
        band.SetNoDataValue(0)
        band.WriteArray(np.array([[0, 1, 0]]))
        dataset.SetGeoTransform(TRANSFORM)
        dataset = band = None

        with pytest.raises(PreprocessingError, match=message):
            tif2map([src], nodata=Decimal(unfit))
        assert not src.with_suffix(".map").exists()
        if fitting is not None:
            (target,) = tif2map([src], nodata=Decimal(fitting))
            np.testing.assert_array_equal(read_raster(target).mask(), [[True, False, True]])

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "dtype, cells, marker, valid",
        [
            # np.float32(0.1) is not 0.1: it must mask its own value only.
            (np.float64, [float(np.float32(0.1)), 0.1], np.float32(0.1), [False, True]),
            # This float is 1234567890123456768 exactly, not its shorter repr.
            (
                np.int64,
                [1234567890123456768, 1234567890123456800],
                1.2345678901234568e18,
                [False, True],
            ),
            (np.int16, [-9999, 7], np.int16(-9999), [False, True]),
            pytest.param(
                np.int64,
                [2**53, 2**53 + 1],
                np.longdouble(str(2**53 + 1)),
                [True, False],
                marks=pytest.mark.skipif(
                    np.finfo(np.longdouble).nmant <= 52, reason="long double is a double here"
                ),
            ),
        ],
    )
    def test_python_values_are_taken_at_their_exact_value(
        self, tmp_path, dtype, cells, marker, valid
    ):
        ensure_gdal_drivers()
        src = write_geotiff(tmp_path / "grid.tif", np.array([cells], dtype), TRANSFORM)

        (target,) = tif2map([src], nodata=marker)
        np.testing.assert_array_equal(read_raster(target).mask(), [valid])

    @pytest.mark.unit
    def test_a_trapped_float_operation_does_not_break_the_conversion(self, tmp_path):
        import decimal

        ensure_gdal_drivers()
        src = write_geotiff(tmp_path / "grid.tif", np.array([[-9999, 1]], np.float32), TRANSFORM)
        with decimal.localcontext() as context:
            context.traps[decimal.FloatOperation] = True
            tif2map([src])
            (target,) = tif2map([src], nodata=-9999.0)
        np.testing.assert_array_equal(read_raster(target).mask(), [[False, True]])

    @pytest.mark.unit
    @pytest.mark.parametrize("name", ["land $year.tif", "a&b.tif"])
    def test_the_suggested_command_quotes_the_path_for_the_shell(self, tmp_path, name):
        ensure_gdal_drivers()
        src = write_geotiff(tmp_path / name, np.array([[1, 0]], np.uint8), TRANSFORM, nodata=1)

        with pytest.raises(PreprocessingError) as error:
            tif2map([src], nodata=-9999)
        quoted = f'"{src}"' if os.name == "nt" else f"'{src}'"
        assert f"gdal_edit.py -a_nodata VALUE {quoted}) and run" in str(error.value)

    @pytest.mark.unit
    def test_a_float16_band_reports_no_minus_9999_cells(self, tmp_path, caplog):
        require_band_type(np.float16)
        ensure_gdal_drivers()
        src = write_geotiff(tmp_path / "half.tif", np.array([[-10000, 5]], np.float16), TRANSFORM)

        with caplog.at_level("WARNING"):
            (target,) = tif2map([src])
        assert "-9999" not in caplog.text
        np.testing.assert_array_equal(read_raster(target).array, [[-10000, 5]])

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "cell, declared_value, restored",
        [
            # The band compares -9999 as a Float16, -10000, so the header masked this cell.
            (-10000, -9999.0, True),
            # 100000 overflows a Float16 to inf, but an infinite cell stays missing.
            pytest.param(
                np.inf, 100000.0, False, marks=pytest.mark.filterwarnings("error::RuntimeWarning")
            ),
        ],
    )
    def test_a_float16_band_reports_the_cells_the_override_restores(
        self, tmp_path, caplog, cell, declared_value, restored
    ):
        from osgeo import gdal

        require_band_type(np.float16)
        ensure_gdal_drivers()
        src = tmp_path / "half.tif"
        dataset = gdal.GetDriverByName("GTiff").Create(str(src), 2, 1, 1, gdal.GDT_Float16)
        dataset.GetRasterBand(1).SetNoDataValue(declared_value)
        dataset.GetRasterBand(1).WriteArray(np.array([[cell, 5]], np.float16))
        dataset.SetGeoTransform(TRANSFORM)
        dataset = None
        with np.errstate(over="ignore"):
            assert not read_raster(src).mask()[0, 0]

        with caplog.at_level("WARNING"):
            (target,) = tif2map([src], nodata=Decimal(0))

        np.testing.assert_array_equal(read_raster(target).mask(), [[restored, True]])
        report = f"kept 1 cell(s) with the declared no-data value {declared_value} as data"
        assert (report in caplog.text) is restored

    @pytest.mark.unit
    @pytest.mark.parametrize("command", ["tif2map", "tif2mapseries"])
    @pytest.mark.parametrize("gdal_type", ["CInt16", "CFloat32"])
    @pytest.mark.parametrize("override", [None, Decimal(-9999)], ids=["band-nodata", "override"])
    def test_a_complex_band_is_refused_before_writing(self, tmp_path, command, gdal_type, override):
        from osgeo import gdal

        ensure_gdal_drivers()
        inputs, output = tmp_path / "in", tmp_path / "out"
        write_geotiff(inputs / "a.tif", np.array([[1, 2]], np.float32), TRANSFORM)
        src = inputs / "b.tif"
        dataset = gdal.GetDriverByName("GTiff").Create(
            str(src), 2, 1, 1, gdal.GetDataTypeByName(gdal_type)
        )
        # Neither the imaginary part nor the reserved int32 value may reach the map.
        dataset.GetRasterBand(1).WriteArray(np.array([[-(2**31) + 1j, -9999 + 1j]]))
        dataset.SetGeoTransform(TRANSFORM)
        dataset = None
        output.mkdir()
        manifest = output / "manifest.csv"
        manifest.write_text("source,target\n", encoding="utf-8")

        with pytest.raises(PreprocessingError) as error:
            if command == "tif2map":
                tif2map([inputs], output, ValueScale.NOMINAL, nodata=override)
            else:
                tif2mapseries(
                    inputs, "grid", output, value_scale=ValueScale.NOMINAL, nodata=override
                )

        assert str(error.value).startswith(
            f"{src}: PCRaster maps cannot store the complex cells of its {gdal_type} data type."
        )
        assert sorted(path.name for path in output.iterdir()) == ["manifest.csv"]
        assert manifest.read_text(encoding="utf-8") == "source,target\n"

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "band",
        [
            BandType(np.dtype(np.float32), "Float32", bits=24),
            BandType(np.dtype(np.complex64), "CFloat32"),
        ],
        ids=str,
    )
    def test_an_unsupported_band_type_rejects_the_override(self, band):
        with pytest.raises(PreprocessingError, match=f"does not support its {band} data type"):
            _band_nodata(Decimal(1), band, "grid.tif")

    @pytest.mark.unit
    def test_restored_cells_are_reported_when_the_writer_refuses_them(self, tmp_path, caplog):
        ensure_gdal_drivers()
        reserved = int(np.iinfo(np.int32).min)
        src = write_geotiff(
            tmp_path / "landuse.tif",
            np.array([[reserved, -9999, 3]], np.int32),
            TRANSFORM,
            nodata=reserved,
        )

        with caplog.at_level("WARNING"), pytest.raises(PreprocessingError, match="is reserved"):
            tif2map([src], value_scale=ValueScale.NOMINAL, nodata=Decimal(-9999))

        # The report says why a cell that the source marked as missing reached the writer.
        assert "landuse.tif: kept 1 cell(s) with the declared no-data value -2147483648" in (
            caplog.text
        )
        assert not src.with_suffix(".map").exists()


class TestTif2MapSeries:
    @pytest.mark.unit
    def test_natural_order_and_pcraster_names(self, tmp_path):
        names = ["etp10.tif", "etp2.tif", "etp1.tif"]
        geotiffs(tmp_path / "in", count=3, names=names)

        written = tif2mapseries(tmp_path / "in", "etp", tmp_path / "out")

        assert [p.name for p in written] == [
            series_name("etp", 1),
            series_name("etp", 2),
            series_name("etp", 3),
        ]
        # etp1.tif carries value 3 (third written), so step 1 reads it
        assert read_raster(written[0]).array[1, 1] == 3.0
        manifest = (tmp_path / "out" / "manifest.csv").read_text(encoding="utf8").splitlines()
        assert manifest[0] == "source,target" and len(manifest) == 4
        assert manifest[1].endswith(series_name("etp", 1))

    @pytest.mark.unit
    def test_first_step_and_skipped_rasters_keep_the_numbering(self, tmp_path):
        ensure_gdal_drivers()
        files = geotiffs(tmp_path / "in", count=2)
        write_geotiff(
            tmp_path / "in" / "etp3.tif",
            np.full((3, 3), -9999.0, np.float32),
            TRANSFORM,
            nodata=-9999.0,
        )
        (tmp_path / "in" / "notes.txt").write_text("ignored", encoding="utf8")

        written = tif2mapseries(
            tmp_path / "in", "etp", first_step=5, all_nodata=AllNoDataPolicy.SKIP
        )

        assert [p.name for p in written] == [series_name("etp", 5), series_name("etp", 6)]
        assert not (tmp_path / "in" / series_name("etp", 7)).exists()
        assert files[0].exists()

    @pytest.mark.unit
    def test_geometry_must_match_the_clone_or_the_first_file(self, tmp_path):
        geotiffs(tmp_path / "in", count=2)
        ensure_gdal_drivers()
        shifted = (1.0,) + TRANSFORM[1:]
        write_geotiff(tmp_path / "in" / "etp3.tif", np.ones((3, 3), np.float32), shifted)

        with pytest.raises(PreprocessingError, match="does not share the geometry"):
            tif2mapseries(tmp_path / "in", "etp", tmp_path / "out")
        assert not (tmp_path / "out" / "manifest.csv").exists()

        clone = write_geotiff(tmp_path / "clone.tif", np.ones((4, 4), np.float32), TRANSFORM)
        with pytest.raises(PreprocessingError, match="does not share the geometry"):
            tif2mapseries(tmp_path / "in", "etp", tmp_path / "out2", clone=clone)

    @pytest.mark.unit
    def test_long_prefixes_are_refused_before_writing(self, tmp_path):
        geotiffs(tmp_path / "in", count=1)

        with pytest.raises(ValueError, match="shorter than 8"):
            tif2mapseries(tmp_path / "in", "prefix08", tmp_path / "out")

    @pytest.mark.unit
    def test_a_clone_named_like_the_output_manifest_is_refused(self, tmp_path):
        ensure_gdal_drivers()
        (tmp_path / "out").mkdir()
        clone = write_geotiff(
            tmp_path / "out" / "manifest.csv", np.ones((2, 2), np.float32), TRANSFORM
        )
        write_geotiff(tmp_path / "in" / "etp1.tif", np.ones((2, 2), np.float32), TRANSFORM)

        with pytest.raises(PreprocessingError, match="manifest of the output directory"):
            tif2mapseries(tmp_path / "in", "etp", output_dir=tmp_path / "out", clone=clone)

        assert clone.is_file()

    @pytest.mark.unit
    def test_a_stale_manifest_does_not_survive_a_failing_run(self, tmp_path):
        geotiffs(tmp_path / "in", count=2)
        ensure_gdal_drivers()
        shifted = (1.0,) + TRANSFORM[1:]
        write_geotiff(tmp_path / "in" / "etp3.tif", np.ones((3, 3), np.float32), shifted)
        (tmp_path / "out").mkdir()
        (tmp_path / "out" / "manifest.csv").write_text("source,target\nstale,stale\n", "utf8")

        with pytest.raises(PreprocessingError, match="does not share the geometry"):
            tif2mapseries(tmp_path / "in", "etp", tmp_path / "out")

        assert not (tmp_path / "out" / "manifest.csv").exists()

    @pytest.mark.unit
    def test_skipping_a_raster_removes_a_stale_target(self, tmp_path):
        geotiffs(tmp_path / "in", count=1)
        write_geotiff(
            tmp_path / "in" / "etp2.tif",
            np.full((3, 3), -9999.0, np.float32),
            TRANSFORM,
            nodata=-9999.0,
        )
        stale_target = tmp_path / "out" / series_name("etp", 2)
        stale_target.parent.mkdir(parents=True)
        stale_target.write_bytes(b"leftover from an earlier run")

        written = tif2mapseries(
            tmp_path / "in", "etp", tmp_path / "out", all_nodata=AllNoDataPolicy.SKIP
        )

        assert [p.name for p in written] == [series_name("etp", 1)]
        assert not stale_target.exists()


class TestMapSeries2Tif:
    @pytest.mark.unit
    def test_the_synthetic_precipitation_series_becomes_geotiffs(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        ensure_gdal_drivers()
        georeference = write_geotiff(
            tmp_path / "georef.tif", np.ones((3, 3), np.float32), TRANSFORM, LOCAL_CRS
        )

        written = mapseries2tif(
            config["DIRECTORIES"]["prec"], "prec", tmp_path / "tif", georeference
        )

        assert [p.name for p in written] == ["prec000001.tif", "prec000002.tif"]
        data = read_raster(written[0])
        assert "Engineering grid" in data.projection
        assert data.nodata == -9999.0
        assert data.geotransform == pytest.approx(TRANSFORM)
        assert (tmp_path / "tif" / "manifest.csv").is_file()

    @pytest.mark.unit
    def test_missing_series_and_geometry_mismatch(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        with pytest.raises(PreprocessingError, match="No member of the series"):
            mapseries2tif(config["DIRECTORIES"]["prec"], "xyz")
        with pytest.raises(NotADirectoryError):
            mapseries2tif(tmp_path / "absent", "prec")
        ensure_gdal_drivers()
        other = write_geotiff(tmp_path / "other.tif", np.ones((4, 4), np.float32), TRANSFORM)
        with pytest.raises(PreprocessingError, match="does not share the geometry"):
            mapseries2tif(config["DIRECTORIES"]["prec"], "prec", tmp_path / "tif", other)

    @pytest.mark.unit
    def test_the_no_data_value_is_remapped(self, tmp_path):
        ensure_gdal_drivers()
        (tmp_path / "series").mkdir()

        array = np.array([[1.0, -9999.0], [2.0, 3.0]])
        write_pcraster_map(
            tmp_path / "series" / series_name("v", 1),
            array,
            ValueScale.SCALAR,
            (0, 1, 0, 2, 0, -1),
            -9999.0,
        )

        written = mapseries2tif(tmp_path / "series", "v", nodata=-1.0)

        data = read_raster(written[0])
        assert data.nodata == -1.0 and data.array[0, 1] == -1.0 and data.mask().sum() == 3

    @pytest.mark.unit
    def test_the_first_member_is_the_geometry_reference_without_a_georeference(self, tmp_path):
        ensure_gdal_drivers()
        (tmp_path / "series").mkdir()
        write_pcraster_map(
            tmp_path / "series" / series_name("v", 1),
            np.array([[1.0, 2.0], [3.0, 4.0]]),
            ValueScale.SCALAR,
            TRANSFORM,
        )
        write_pcraster_map(
            tmp_path / "series" / series_name("v", 2),
            np.array([[1.0, 2.0], [3.0, 4.0]]),
            ValueScale.SCALAR,
            (1.0,) + TRANSFORM[1:],
        )

        with pytest.raises(PreprocessingError, match="does not share the geometry"):
            mapseries2tif(tmp_path / "series", "v")

    @pytest.mark.unit
    def test_no_georeference_leaves_the_projection_empty(self, tmp_path):
        ensure_gdal_drivers()
        (tmp_path / "series").mkdir()
        write_pcraster_map(
            tmp_path / "series" / series_name("v", 1),
            np.array([[1.0, 2.0], [3.0, 4.0]]),
            ValueScale.SCALAR,
            TRANSFORM,
        )

        written = mapseries2tif(tmp_path / "series", "v")

        assert read_raster(written[0]).projection == ""

    @pytest.mark.unit
    def test_a_no_data_value_the_source_type_cannot_hold_promotes_the_band(self, tmp_path):
        ensure_gdal_drivers()
        (tmp_path / "series").mkdir()
        write_pcraster_map(
            tmp_path / "series" / series_name("b", 1),
            np.array([[1.0, 0.0], [1.0, np.nan]]),
            ValueScale.BOOLEAN,
            TRANSFORM,
        )

        written = mapseries2tif(tmp_path / "series", "b")

        data = read_raster(written[0])
        assert data.array.dtype == np.int16
        assert data.nodata == -9999.0
        assert data.array[data.mask()].tolist() == [1, 0, 1]
        assert data.array[~data.mask()].tolist() == [-9999]

    @pytest.mark.unit
    def test_a_no_data_value_float32_cannot_hold_exactly_promotes_to_float64(self, tmp_path):
        ensure_gdal_drivers()
        (tmp_path / "series").mkdir()
        write_pcraster_map(
            tmp_path / "series" / series_name("v", 1),
            np.array([[1.0, 2.0], [3.0, 4.0]]),
            ValueScale.SCALAR,
            TRANSFORM,
        )

        # 1e40 overflows float32 to inf; a naive round-trip comparison of the
        # overflowed inf against the original value would wrongly call them
        # equal (NEP 50 casts the Python scalar down to the array's dtype for
        # the comparison), so this also guards against that pitfall.
        written = mapseries2tif(tmp_path / "series", "v", nodata=1e40)

        data = read_raster(written[0])
        assert data.array.dtype == np.float64
        assert data.nodata == pytest.approx(1e40)

    @pytest.mark.unit
    def test_a_fractional_no_data_value_is_refused_on_an_integer_value_scale(self, tmp_path):
        ensure_gdal_drivers()
        (tmp_path / "series").mkdir()
        write_pcraster_map(
            tmp_path / "series" / series_name("b", 1),
            np.array([[1.0, 0.0], [1.0, np.nan]]),
            ValueScale.BOOLEAN,
            TRANSFORM,
        )

        with pytest.raises(PreprocessingError, match="fractional"):
            mapseries2tif(tmp_path / "series", "b", nodata=-9999.5)

    @pytest.mark.unit
    def test_a_clone_named_like_the_output_manifest_is_refused(self, tmp_path):
        ensure_gdal_drivers()
        (tmp_path / "out").mkdir()
        clone = write_geotiff(
            tmp_path / "out" / "manifest.csv", np.ones((2, 2), np.float32), TRANSFORM
        )
        write_geotiff(tmp_path / "in" / "etp1.tif", np.ones((2, 2), np.float32), TRANSFORM)

        with pytest.raises(PreprocessingError, match="manifest of the output directory"):
            tif2mapseries(tmp_path / "in", "etp", output_dir=tmp_path / "out", clone=clone)

        assert clone.is_file()

    @pytest.mark.unit
    def test_a_stale_manifest_does_not_survive_a_failing_run(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        ensure_gdal_drivers()
        other = write_geotiff(tmp_path / "other.tif", np.ones((4, 4), np.float32), TRANSFORM)
        (tmp_path / "tif").mkdir()
        (tmp_path / "tif" / "manifest.csv").write_text("source,target\nstale,stale\n", "utf8")

        with pytest.raises(PreprocessingError, match="does not share the geometry"):
            mapseries2tif(config["DIRECTORIES"]["prec"], "prec", tmp_path / "tif", other)

        assert not (tmp_path / "tif" / "manifest.csv").exists()

    @pytest.mark.unit
    def test_an_integer_source_with_a_valid_zero_refuses_no_data_zero(self, tmp_path):
        ensure_gdal_drivers()
        (tmp_path / "series").mkdir()
        write_pcraster_map(
            tmp_path / "series" / series_name("b", 1),
            np.array([[0.0, 1.0], [1.0, np.nan]]),
            ValueScale.BOOLEAN,
            TRANSFORM,
        )

        with pytest.raises(PreprocessingError, match="valid cell"):
            mapseries2tif(tmp_path / "series", "b", nodata=0)

        # The default sentinel does not collide with any valid cell.
        written = mapseries2tif(tmp_path / "series", "b")
        assert read_raster(written[0]).nodata == -9999.0

    @pytest.mark.unit
    def test_a_floating_source_with_a_valid_zero_refuses_no_data_zero(self, tmp_path):
        ensure_gdal_drivers()
        (tmp_path / "series").mkdir()
        write_pcraster_map(
            tmp_path / "series" / series_name("v", 1),
            np.array([[0.0, 1.5], [2.5, np.nan]]),
            ValueScale.SCALAR,
            TRANSFORM,
        )

        with pytest.raises(PreprocessingError, match="valid cell"):
            mapseries2tif(tmp_path / "series", "v", nodata=0.0)

        written = mapseries2tif(tmp_path / "series", "v")
        assert read_raster(written[0]).nodata == -9999.0


class TestCommands:
    @pytest.mark.unit
    @pytest.mark.parametrize("command", ["tif2map", "tif2mapseries"])
    @pytest.mark.parametrize(
        "value_scale,dtype",
        [
            (ValueScale.SCALAR, np.float32),
            (ValueScale.DIRECTIONAL, np.float32),
            (ValueScale.NOMINAL, np.int32),
            (ValueScale.ORDINAL, np.int32),
        ],
    )
    def test_preserves_valid_minus_9999(
        self, tmp_path, capsys, restore_logging, command, value_scale, dtype
    ):
        import pcraster as pcr

        ensure_gdal_drivers()
        inputs = tmp_path / "in"
        write_geotiff(inputs / "grid1.tif", np.array([[-9999, 7, -9999]], dtype=dtype), TRANSFORM)
        write_geotiff(
            inputs / "grid2.tif", np.array([[-9999, 7, -1]], dtype=dtype), TRANSFORM, nodata=-1
        )
        args = [
            "preprocess",
            command,
            str(inputs),
            "-o",
            str(tmp_path / "out"),
            "--value-scale",
            value_scale,
        ]
        if command == "tif2mapseries":
            args.extend(["--prefix", "grid"])

        main(args)

        captured = capsys.readouterr()
        warnings = [line for line in captured.err.splitlines() if "-9999" in line]
        assert len(warnings) == 2
        for filename, count in [("grid1.tif", 2), ("grid2.tif", 1)]:
            (warning,) = [line for line in warnings if filename in line]
            assert f"kept {count} cell(s) equal to -9999 as data" in warning
            assert "--nodata -9999" in warning
        first, second = (pcr.readmap(path) for path in captured.out.splitlines())
        np.testing.assert_array_equal(pcr.pcr2numpy(first, 12345), [[-9999, 7, -9999]])
        np.testing.assert_array_equal(pcr.pcr2numpy(second, 12345), [[-9999, 7, 12345]])

    @pytest.mark.unit
    @pytest.mark.parametrize("command", ["tif2map", "tif2mapseries"])
    @pytest.mark.parametrize("override", [False, True], ids=["band-nodata", "override"])
    def test_masks_minus_9999_without_warning(
        self, tmp_path, capsys, restore_logging, command, override
    ):
        ensure_gdal_drivers()
        inputs = tmp_path / "in"
        for name, old_marker in [("first", -1), ("second", 0)]:
            write_geotiff(
                inputs / f"{name}.tif",
                np.array([[-9999, old_marker, np.nan, 3]], dtype=np.float32),
                TRANSFORM,
                nodata=old_marker if override else -9999,
            )
        args = ["preprocess", command, str(inputs), "-o", str(tmp_path / "out")]
        if command == "tif2mapseries":
            args.extend(["--prefix", "grid"])
        if override:
            args.extend(["--nodata", "-9999"])

        main(args)

        captured = capsys.readouterr()
        assert "--nodata -9999" not in captured.err
        if override:
            for name, old_marker in [("first", -1), ("second", 0)]:
                assert (
                    f"{name}.tif: kept 1 cell(s) with the declared no-data value {old_marker}"
                    in captured.err
                )
        else:
            assert "kept" not in captured.err
        paths = captured.out.splitlines()
        assert len(paths) == 2
        for path, old_marker in zip(paths, [-1, 0], strict=True):
            data = read_raster(path)
            np.testing.assert_array_equal(data.mask(), [[False, True, False, True]])
            np.testing.assert_array_equal(data.array[data.mask()], [old_marker, 3])

    @pytest.mark.unit
    @pytest.mark.parametrize("marker, first_is_valid", [("nan", True), ("2.5", False)])
    def test_override_is_applied_before_integer_conversion(
        self, tmp_path, restore_logging, marker, first_is_valid
    ):
        ensure_gdal_drivers()
        src = write_geotiff(
            tmp_path / "ids.tif", np.array([[2.5, 1.0, np.nan]], np.float32), TRANSFORM, nodata=1
        )
        main(["preprocess", "tif2map", str(src), "--value-scale", "nominal", "--nodata", marker])
        np.testing.assert_array_equal(
            read_raster(src.with_suffix(".map")).mask(), [[first_is_valid, True, False]]
        )

    @pytest.mark.unit
    def test_invalid_override_is_rejected_before_writing(self, tmp_path, restore_logging):
        (src,) = geotiffs(tmp_path, count=1)
        with pytest.raises(SystemExit) as error:
            main(["preprocess", "tif2map", str(src), "--nodata", "unknown"])
        assert error.value.code == 2
        assert not src.with_suffix(".map").exists()

    @pytest.mark.unit
    @pytest.mark.parametrize("dtype", [np.int64, np.uint64])
    def test_cli_masks_only_the_exact_integer(self, tmp_path, restore_logging, dtype):
        ensure_gdal_drivers()
        marker = 2**53 + 1
        src = write_geotiff(
            tmp_path / "ids.tif", np.array([[marker - 1, marker]], dtype), TRANSFORM
        )
        main(["preprocess", "tif2map", str(src), "--nodata", str(marker)])
        np.testing.assert_array_equal(read_raster(src.with_suffix(".map")).mask(), [[True, False]])

    @pytest.mark.unit
    @pytest.mark.parametrize("scale", [ValueScale.BOOLEAN, ValueScale.LDD])
    def test_restricted_scale_reports_invalid_minus_9999(
        self, tmp_path, capsys, restore_logging, scale
    ):
        ensure_gdal_drivers()
        src = write_geotiff(tmp_path / "ids.tif", np.array([[1, -9999]], np.int32), TRANSFORM)
        args = ["preprocess", "tif2map", str(src), "--value-scale", scale]
        with pytest.raises(SystemExit) as error:
            main(args)
        assert error.value.code == 1
        assert "ids.tif: -9999 is invalid" in capsys.readouterr().err
        assert not src.with_suffix(".map").exists()
        main([*args, "--nodata", "-9999"])
        np.testing.assert_array_equal(read_raster(src.with_suffix(".map")).mask(), [[True, False]])

    @pytest.mark.unit
    @pytest.mark.parametrize("command", ["tif2map", "tif2mapseries"])
    def test_override_that_does_not_fit_an_input_stops_before_writing(
        self, tmp_path, capsys, restore_logging, command
    ):
        from osgeo import gdal

        ensure_gdal_drivers()
        inputs, output = tmp_path / "in", tmp_path / "out"
        area = np.array([[-9999, 3, 4], [1, 2, 5]], np.float32)
        write_geotiff(inputs / "area.tif", area, TRANSFORM)
        land_use = write_geotiff(
            inputs / "uso.tif",
            np.array([[255, 3, 4], [1, 2, 255]], np.uint8),
            TRANSFORM,
            nodata=255,
        )
        output.mkdir()
        manifest = output / "manifest.csv"
        manifest.write_text("source,target\n", encoding="utf-8")
        stale = output / ("area.map" if command == "tif2map" else series_name("grid", 1))
        stale.write_bytes(b"earlier run")
        args = ["preprocess", command, str(inputs), "-o", str(output), "--value-scale", "nominal"]
        if command == "tif2mapseries":
            args.extend(["--prefix", "grid"])

        with pytest.raises(SystemExit) as error:
            main([*args, "--nodata", "-9999"])

        assert error.value.code == 1
        message = capsys.readouterr().err
        byte = gdal.GetDataTypeName(gdal.GDT_Byte)
        assert f"{land_use}: --nodata -9999 does not fit in its {byte} data type" in message
        quoted = f'"{land_use}"' if os.name == "nt" else shlex.quote(str(land_use))
        assert f"gdal_edit.py -a_nodata VALUE {quoted}) and run" in message
        assert "run the conversion again without --nodata" in message
        assert sorted(path.name for path in output.iterdir()) == sorted(
            ["manifest.csv", stale.name]
        )
        assert manifest.read_text(encoding="utf-8") == "source,target\n"
        assert stale.read_bytes() == b"earlier run"

        # Following the advice: declare the marker in the header and drop --nodata.
        write_geotiff(inputs / "area.tif", area, TRANSFORM, nodata=-9999)
        main(args)

        first, second = (read_raster(path) for path in capsys.readouterr().out.splitlines())
        np.testing.assert_array_equal(first.mask(), [[False, True, True], [True, True, True]])
        np.testing.assert_array_equal(second.mask(), [[False, True, True], [True, True, False]])
        np.testing.assert_array_equal(second.array[second.mask()], [3, 4, 1, 2])

    @pytest.mark.unit
    def test_tif2map_prints_the_maps_written(self, tmp_path, capsys, restore_logging):
        geotiffs(tmp_path / "in", count=2)

        main(
            [
                "preprocess",
                "tif2map",
                str(tmp_path / "in"),
                "-o",
                str(tmp_path / "out"),
                "--value-scale",
                "scalar",
            ]
        )

        assert capsys.readouterr().out.splitlines() == [
            str(tmp_path / "out" / "etp1.map"),
            str(tmp_path / "out" / "etp2.map"),
        ]

    @pytest.mark.unit
    def test_tif2mapseries_and_back(self, tmp_path, capsys, restore_logging):
        geotiffs(tmp_path / "in", count=2)

        main(
            [
                "preprocess",
                "tif2mapseries",
                str(tmp_path / "in"),
                "--prefix",
                "etp",
                "-o",
                str(tmp_path / "series"),
            ]
        )
        main(
            [
                "preprocess",
                "mapseries2tif",
                str(tmp_path / "series"),
                "--prefix",
                "etp",
                "-o",
                str(tmp_path / "back"),
            ]
        )

        assert sorted(os.listdir(tmp_path / "back")) == [
            "etp0000001.tif",
            "etp0000002.tif",
            "manifest.csv",
        ]

    @pytest.mark.unit
    def test_tool_errors_exit_with_one(self, tmp_path, capsys, restore_logging):
        (tmp_path / "empty").mkdir()

        with pytest.raises(SystemExit) as error:
            main(["preprocess", "tif2map", str(tmp_path / "empty")])

        assert error.value.code == 1
        assert "No GeoTIFF file" in capsys.readouterr().err

    @pytest.mark.unit
    def test_an_unknown_value_scale_exits_with_one(self, tmp_path, capsys, restore_logging):
        geotiffs(tmp_path / "in", count=1)

        with pytest.raises(SystemExit) as error:
            main(["preprocess", "tif2map", str(tmp_path / "in"), "--value-scale", "fuzzy"])

        assert error.value.code == 1


class TestDeprecatedModules:
    @pytest.mark.unit
    @pytest.mark.parametrize("name", ["tif2map", "tif2pcrtss", "pcrtss2tif"])
    def test_importing_the_legacy_modules_warns(self, name):
        sys.modules.pop(f"rubem.preprocessing.{name}", None)

        with pytest.warns(DeprecationWarning, match="rubem.preprocessing.conversions"):
            module = importlib.import_module(f"rubem.preprocessing.{name}")

        assert module is not None
