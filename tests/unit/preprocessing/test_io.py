import csv
import os

import numpy as np
import pytest

from rubem.preprocessing._io import (
    AllNoDataPolicy,
    AtomicOutput,
    BandType,
    PreprocessingError,
    RasterData,
    ValueScale,
    apply_all_nodata_policy,
    check_no_collisions,
    check_nodata_collision,
    check_same_geometry,
    natural_sorted,
    read_band_type,
    read_raster,
    write_geotiff,
    write_manifest,
    write_pcraster_map,
)
from tests.helpers.compare import ensure_gdal_drivers
from tests.helpers.synthetic import write_synthetic_dataset

TRANSFORM = (0.0, 500.0, 0.0, 1500.0, 0.0, -500.0)
LOCAL_CRS = 'LOCAL_CS["Engineering grid",UNIT["metre",1]]'
# A different unit, not just a different name: osr.SpatialReference.IsSame()
# ignores the LOCAL_CS name, so this is what makes the two CRSs actually differ.
OTHER_LOCAL_CRS = 'LOCAL_CS["Engineering grid",UNIT["US survey foot",0.304800609601219]]'


def sample(nodata=-9999.0):
    array = np.arange(9, dtype=np.float32).reshape(3, 3)
    array[0, 0] = nodata
    return array


class TestReadWrite:
    @pytest.mark.unit
    @pytest.mark.parametrize(
        "dtype, nodata",
        [
            (np.int64, 1.9),
            (np.int64, float("nan")),
            (np.int64, float("inf")),
            (np.int64, 2**63),
            (np.uint64, -1),
        ],
    )
    def test_64_bit_geotiff_refuses_a_no_data_value_it_cannot_store(self, tmp_path, dtype, nodata):
        ensure_gdal_drivers()
        target = tmp_path / "ids.tif"
        with pytest.raises(PreprocessingError, match="integer no-data"):
            write_geotiff(target, np.array([[1, 2]], dtype=dtype), TRANSFORM, nodata=nodata)
        assert not target.exists()

    @pytest.mark.unit
    def test_mask_band_is_applied_only_on_request(self, tmp_path):
        from osgeo import gdal

        ensure_gdal_drivers()
        target = write_geotiff(
            tmp_path / "masked.tif",
            np.array([[1.0, 2.0, -99.0]], np.float32),
            TRANSFORM,
            nodata=-99,
        )
        dataset = gdal.Open(str(target), gdal.GA_Update)
        dataset.GetRasterBand(1).CreateMaskBand(gdal.GMF_PER_DATASET)
        dataset.GetRasterBand(1).GetMaskBand().WriteArray(np.array([[255, 0, 255]], np.uint8))
        dataset = None

        np.testing.assert_array_equal(read_raster(target).mask(), [[True, True, False]])
        masked = read_raster(target, apply_mask_band=True)
        np.testing.assert_array_equal(masked.array, [[1.0, 2.0, -99.0]])
        np.testing.assert_array_equal(masked.mask(), [[True, False, False]])

    @pytest.mark.unit
    def test_64_bit_geotiff_keeps_an_exact_integer_no_data_value(self, tmp_path):
        ensure_gdal_drivers()
        sentinel = 2**62 + 1
        target = write_geotiff(
            tmp_path / "ids.tif",
            np.array([[sentinel, 2]], dtype=np.int64),
            TRANSFORM,
            nodata=sentinel,
        )
        assert read_raster(target).nodata == sentinel

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "values, expected",
        [
            ([1.5, float("nan"), -9999, 4], (2, 1.5, 4)),
            ([float("inf"), -9999], (0, None, None)),
            ([2**62 + 1], (1, 2**62 + 1, 2**62 + 1)),
        ],
    )
    def test_statistics_use_only_valid_cells(self, values, expected):
        data = RasterData(np.array([values]), -9999, TRANSFORM, "")
        stats = data.statistics()
        # ``item()`` keeps the exact value, so a range that went through float64 fails.
        extrema = [None if v is None else v.item() for v in (stats.minimum, stats.maximum)]
        assert (stats.valid_cells, *extrema) == expected

    @pytest.mark.unit
    @pytest.mark.parametrize("band", [1, 3])
    def test_physical_values_reject_ambiguous_multiband_input(self, tmp_path, band):
        from osgeo import gdal

        path = tmp_path / "quality_and_rain.tif"
        with gdal.GetDriverByName("GTiff").Create(str(path), 1, 1, 2, gdal.GDT_Byte) as dataset:
            dataset.GetRasterBand(1).Fill(2)
            dataset.GetRasterBand(2).Fill(0)
        # The single-band rule comes first, even for a band the raster does not have.
        with pytest.raises(PreprocessingError) as error:
            read_raster(path, band, physical_values=True)
        assert str(error.value) == f"{path}: expected a single-band raster, got 2 bands."

    @pytest.mark.unit
    def test_physical_values_respect_raw_nodata_validity_mask_scale_and_offset(self, tmp_path):
        from osgeo import gdal

        path = tmp_path / "packed.tif"
        raw = np.array([[0, 10, 20, -9999]], dtype=np.int16)
        write_geotiff(path, raw, TRANSFORM, nodata=-9999)
        with gdal.Open(str(path), gdal.GA_Update) as ds:
            band = ds.GetRasterBand(1)
            band.SetScale(0.1)
            band.SetOffset(2.0)
            band.CreateMaskBand(gdal.GMF_PER_DATASET)
            band.GetMaskBand().WriteArray(np.array([[255, 255, 0, 255]], dtype=np.uint8))

        np.testing.assert_array_equal(read_raster(path).array, raw)
        decoded = read_raster(path, physical_values=True)
        np.testing.assert_allclose(decoded.array, [[2, 3, np.nan, np.nan]])
        np.testing.assert_array_equal(decoded.mask(), [[True, True, False, False]])

    @pytest.mark.unit
    def test_physical_values_mask_the_cells_gdal_masks_as_nodata(self, tmp_path):
        # GDAL's no-data mask also covers float readings within its tolerance of
        # the no-data value, such as the float32 neighbors of 1.
        from osgeo import gdal

        one = np.float32(1)
        near = [np.nextafter(one, np.float32(0)), one, np.nextafter(one, np.float32(2))]
        path = write_geotiff(
            tmp_path / "rain.tif", np.array([[*near, 2]], dtype=np.float32), TRANSFORM, nodata=1
        )
        with gdal.Open(str(path)) as ds:
            gdal_mask = ds.GetRasterBand(1).GetMaskBand().ReadAsArray()
        assert gdal_mask.tolist() == [[0, 0, 0, 255]]

        decoded = read_raster(path, physical_values=True)
        np.testing.assert_array_equal(decoded.array, [[np.nan, np.nan, np.nan, 2]])

    @pytest.mark.unit
    def test_physical_values_keep_a_small_difference_of_large_terms(self, tmp_path):
        # The decoding is not rounded toward zero: 2**30 + 1 - 2**30 is 1 mm.
        from osgeo import gdal

        raw = np.array([[2**30 + 1, 2**30 + 4]], dtype=np.int32)
        path = write_geotiff(tmp_path / "packed.tif", raw, TRANSFORM)
        with gdal.Open(str(path), gdal.GA_Update) as ds:
            ds.GetRasterBand(1).SetOffset(-(2.0**30))

        np.testing.assert_array_equal(read_raster(path, physical_values=True).array, [[1, 4]])

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "scale, offset",
        [(0.0, None), (float("nan"), None), (float("inf"), None), (1.0, float("-inf"))],
    )
    def test_physical_values_refuse_a_scale_or_offset_that_cannot_decode(
        self, tmp_path, scale, offset
    ):
        # With a zero scale, an infinite reading would decode to NaN and pass as missing.
        from osgeo import gdal

        path = write_geotiff(tmp_path / "packed.tif", np.array([[2.0, np.inf]]), TRANSFORM)
        with gdal.Open(str(path), gdal.GA_Update) as ds:
            ds.GetRasterBand(1).SetScale(scale)
            if offset is not None:
                ds.GetRasterBand(1).SetOffset(offset)

        with pytest.raises(PreprocessingError, match="packed.tif: band scale .* cannot decode"):
            read_raster(path, physical_values=True)
        np.testing.assert_array_equal(read_raster(path).array, [[2.0, np.inf]])

    @pytest.mark.unit
    def test_geotiff_round_trip_keeps_values_geometry_and_nodata(self, tmp_path):
        ensure_gdal_drivers()
        array = sample()

        written = write_geotiff(tmp_path / "grid.tif", array, TRANSFORM, nodata=-9999.0)
        data = read_raster(written)

        np.testing.assert_array_equal(data.array, array)
        assert data.nodata == -9999.0
        assert data.geotransform == pytest.approx(TRANSFORM)
        assert data.projection == ""
        assert data.source == str(written)
        assert (data.rows, data.cols, data.cell_size, data.west, data.north) == (
            3,
            3,
            500.0,
            0.0,
            1500.0,
        )
        assert not data.is_rotated
        assert data.mask().sum() == 8 and not data.all_nodata()
        assert not list(tmp_path.glob("*.tmp"))

    @pytest.mark.unit
    def test_geotiff_type_can_be_forced(self, tmp_path):
        ensure_gdal_drivers()

        written = write_geotiff(
            tmp_path / "ids.tif", np.ones((2, 2), dtype=np.int64), TRANSFORM, gdal_type="Int32"
        )

        assert read_raster(written).array.dtype == np.int32
        with pytest.raises(PreprocessingError, match="Unsupported data type"):
            write_geotiff(tmp_path / "bad.tif", np.ones((2, 2)), TRANSFORM, gdal_type="NoSuchType")

    @pytest.mark.unit
    def test_pcraster_map_round_trip(self, tmp_path):
        ensure_gdal_drivers()
        array = sample()

        written = write_pcraster_map(
            tmp_path / "grid.map", array, ValueScale.SCALAR, TRANSFORM, nodata=-9999.0
        )
        data = read_raster(written)

        assert data.geotransform == pytest.approx(TRANSFORM)
        assert data.mask().sum() == 8
        np.testing.assert_allclose(data.array[data.mask()], array[array != -9999.0])
        nominal = write_pcraster_map(
            tmp_path / "ids.map",
            np.array([[1, 2], [3, 0]]),
            ValueScale.NOMINAL,
            (0.0, 1.0, 0.0, 2.0, 0.0, -1.0),
        )
        assert read_raster(nominal).array.tolist() == [[1, 2], [3, 0]]

    @pytest.mark.unit
    def test_pcraster_map_refuses_rotation_and_non_square_cells(self, tmp_path):
        with pytest.raises(PreprocessingError, match="north-up"):
            write_pcraster_map(
                tmp_path / "r.map", np.ones((2, 2)), ValueScale.SCALAR, (0, 1, 0.1, 2, 0, -1)
            )
        with pytest.raises(PreprocessingError, match="square cells"):
            write_pcraster_map(
                tmp_path / "r.map", np.ones((2, 2)), ValueScale.SCALAR, (0, 1, 0, 2, 0, -2)
            )

    @pytest.mark.unit
    def test_pcraster_map_refuses_south_up_and_mirrored_geometries(self, tmp_path):
        with pytest.raises(PreprocessingError, match="cell_x > 0 and cell_y < 0"):
            write_pcraster_map(
                tmp_path / "south.map", np.ones((2, 2)), ValueScale.SCALAR, (0, 1, 0, 2, 0, 1)
            )
        with pytest.raises(PreprocessingError, match="cell_x > 0 and cell_y < 0"):
            write_pcraster_map(
                tmp_path / "mirrored.map", np.ones((2, 2)), ValueScale.SCALAR, (0, -1, 0, 2, 0, -1)
            )

    @pytest.mark.unit
    def test_directional_maps_keep_fractional_values(self, tmp_path):
        ensure_gdal_drivers()
        array = np.array([[1.75, 90.0], [180.0, -9999.0]])

        written = write_pcraster_map(
            tmp_path / "aspect.map", array, ValueScale.DIRECTIONAL, TRANSFORM, nodata=-9999.0
        )
        data = read_raster(written)

        assert data.mask().sum() == 3
        np.testing.assert_allclose(data.array[data.mask()], [1.75, 90.0, 180.0])

    @pytest.mark.unit
    @pytest.mark.parametrize("value_scale", [ValueScale.NOMINAL, ValueScale.ORDINAL])
    def test_reserved_int32_value_is_allowed_only_as_nodata(self, tmp_path, value_scale):
        import pcraster as pcr

        missing = np.iinfo(np.int32).min
        array = np.array([[missing, -9999]], dtype=np.int32)
        target = tmp_path / "ids.map"
        with pytest.raises(PreprocessingError, match=f"{missing} is reserved"):
            write_pcraster_map(target, array, value_scale, TRANSFORM)
        assert not target.exists()

        write_pcraster_map(target, array, value_scale, TRANSFORM, nodata=missing)
        np.testing.assert_array_equal(
            pcr.pcr2numpy(pcr.readmap(str(target)), 12345), [[12345, -9999]]
        )

    @pytest.mark.unit
    def test_complex_cells_are_refused(self, tmp_path):
        # Ordering compares complex values by their real part first, so a range check
        # alone would let this cell through and its real part would become missing.
        array = np.array([[-(2**31) + 1j, 7]])
        target = tmp_path / "ids.map"
        with pytest.raises(PreprocessingError, match="cannot store complex cells"):
            write_pcraster_map(target, array, ValueScale.NOMINAL, TRANSFORM)
        assert not target.exists()

    @pytest.mark.unit
    def test_wide_integer_cannot_wrap_to_missing(self, tmp_path):
        array = np.array([[2**31, 7]], dtype=np.uint32)
        with pytest.raises(PreprocessingError, match="outside the usable int32 range"):
            write_pcraster_map(tmp_path / "ids.map", array, ValueScale.NOMINAL, TRANSFORM)

    @pytest.mark.unit
    def test_reading_errors_are_explicit(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            read_raster(tmp_path / "absent.tif")
        broken = tmp_path / "broken.tif"
        broken.write_bytes(b"not a raster")
        with pytest.raises(PreprocessingError, match="cannot be opened"):
            read_raster(broken)
        ensure_gdal_drivers()
        written = write_geotiff(tmp_path / "grid.tif", sample(), TRANSFORM)
        with pytest.raises(PreprocessingError, match="band 2 does not exist"):
            read_raster(written, band=2)
        with pytest.raises(FileNotFoundError):
            read_band_type(tmp_path / "absent.tif")
        with pytest.raises(PreprocessingError, match="cannot be opened"):
            read_band_type(broken)
        with pytest.raises(PreprocessingError, match="band 2 does not exist"):
            read_band_type(written, band=2)

    @pytest.mark.unit
    def test_band_type_names_the_storage_of_the_cells(self, tmp_path):
        from osgeo import gdal

        ensure_gdal_drivers()
        written = write_geotiff(tmp_path / "grid.tif", sample(), TRANSFORM)
        assert read_band_type(written) == BandType(np.dtype(np.float32), "Float32")
        assert str(read_band_type(written)) == "Float32"
        assert read_band_type(written).dtype == read_raster(written).array.dtype

        packed = tmp_path / "mask.tif"
        dataset = gdal.GetDriverByName("GTiff").Create(
            str(packed), 3, 1, 1, gdal.GDT_Byte, options=["NBITS=1"]
        )
        dataset.GetRasterBand(1).WriteArray(np.array([[0, 1, 0]]))
        dataset = None
        assert read_band_type(packed) == BandType(np.dtype(np.uint8), "Byte", bits=1)
        assert str(read_band_type(packed)) == "1-bit Byte"
        assert BandType.of(np.dtype(np.uint8)) == BandType(np.dtype(np.uint8), "Byte")

    @pytest.mark.unit
    def test_the_synthetic_dem_reads_as_a_raster(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        ensure_gdal_drivers()

        data = read_raster(config["RASTERS"]["dem"])

        assert (data.rows, data.cols) == (3, 3)
        assert data.array.min() == pytest.approx(100.0)


class TestContracts:
    @pytest.mark.unit
    def test_atomic_output_replaces_on_success_and_cleans_on_failure(self, tmp_path):
        target = tmp_path / "out.txt"
        with AtomicOutput(target) as temporary:
            temporary.write_text("done", encoding="utf8")
        assert target.read_text(encoding="utf8") == "done"

        with pytest.raises(RuntimeError):
            with AtomicOutput(target) as temporary:
                temporary.write_text("partial", encoding="utf8")
                raise RuntimeError("boom")
        assert target.read_text(encoding="utf8") == "done"
        assert not list(tmp_path.glob("*.tmp"))

    @pytest.mark.unit
    def test_natural_order(self):
        names = ["etp10.tif", "etp2.tif", "etp1.tif", "ETP3.tif"]

        assert [p.name for p in natural_sorted(names)] == [
            "etp1.tif",
            "etp2.tif",
            "ETP3.tif",
            "etp10.tif",
        ]

    @pytest.mark.unit
    def test_collisions_are_refused(self, tmp_path):
        check_no_collisions([("a.tif", tmp_path / "a.map"), ("b.tif", tmp_path / "b.map")])
        with pytest.raises(PreprocessingError, match="would both be written"):
            check_no_collisions([("a.tif", tmp_path / "x.map"), ("b.tif", tmp_path / "x.map")])

    @pytest.mark.unit
    def test_geometry_equality(self):
        reference = RasterData(np.ones((2, 2)), None, TRANSFORM, "", "ref")
        same = RasterData(np.zeros((2, 2)), None, TRANSFORM, "", "same")
        shifted = RasterData(np.zeros((2, 2)), None, (1.0,) + TRANSFORM[1:], "", "shifted")
        bigger = RasterData(np.zeros((3, 2)), None, TRANSFORM, "", "bigger")

        check_same_geometry(reference, same, "series")
        with pytest.raises(PreprocessingError, match="shifted"):
            check_same_geometry(reference, shifted, "series")
        with pytest.raises(PreprocessingError, match="bigger"):
            check_same_geometry(reference, bigger, "series")

    @pytest.mark.unit
    def test_geometry_equality_compares_the_crs_when_both_carry_one(self):
        reference = RasterData(np.ones((2, 2)), None, TRANSFORM, LOCAL_CRS, "ref")
        same_crs_raster = RasterData(np.zeros((2, 2)), None, TRANSFORM, LOCAL_CRS, "same-crs")
        other_crs = RasterData(np.zeros((2, 2)), None, TRANSFORM, OTHER_LOCAL_CRS, "other-crs")
        no_crs = RasterData(np.zeros((2, 2)), None, TRANSFORM, "", "no-crs")

        check_same_geometry(reference, same_crs_raster, "series")
        check_same_geometry(reference, no_crs, "series")
        check_same_geometry(no_crs, same_crs_raster, "series")
        with pytest.raises(PreprocessingError, match="coordinate reference systems"):
            check_same_geometry(reference, other_crs, "series")

    @pytest.mark.unit
    def test_all_nodata_policy(self, caplog):
        empty = RasterData(np.full((2, 2), -9999.0), -9999.0, TRANSFORM, "", "empty.tif")
        full = RasterData(np.ones((2, 2)), -9999.0, TRANSFORM, "", "full.tif")

        assert apply_all_nodata_policy(full, AllNoDataPolicy.ERROR, "series")
        with pytest.raises(PreprocessingError, match="every cell"):
            apply_all_nodata_policy(empty, AllNoDataPolicy.ERROR, "series")
        with caplog.at_level("WARNING"):
            assert apply_all_nodata_policy(empty, AllNoDataPolicy.WARN, "series")
            assert not apply_all_nodata_policy(empty, AllNoDataPolicy.SKIP, "series")
        assert caplog.text.count("every cell") == 2 and "Skipped." in caplog.text

    @pytest.mark.unit
    def test_nodata_collision_is_rejected_only_on_valid_cells(self):
        array = np.array([[0.0, 1.0], [2.0, -9999.0]])
        valid = np.array([[True, True], [True, False]])

        # The default sentinel never collides with these valid cells.
        check_nodata_collision(array, valid, -9999.0, "series")
        # A valid cell (0.0) coincides with the requested no-data value.
        with pytest.raises(PreprocessingError, match="1 valid cell"):
            check_nodata_collision(array, valid, 0.0, "series")
        # nodata=None means "no sentinel"; nothing can collide with it.
        check_nodata_collision(array, valid, None, "series")

    @pytest.mark.unit
    def test_nan_cells_count_as_missing_in_float_rasters(self):
        data = RasterData(np.array([[np.nan, 1.0]]), None, TRANSFORM, "")

        assert data.mask().tolist() == [[False, True]]

    @pytest.mark.unit
    def test_manifest_is_written_atomically(self, tmp_path):
        manifest = write_manifest(tmp_path, [("a.tif", "a.map"), ("b.tif", "b.map")])

        with manifest.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        assert rows == [["source", "target"], ["a.tif", "a.map"], ["b.tif", "b.map"]]
        assert os.listdir(tmp_path) == ["manifest.csv"]
