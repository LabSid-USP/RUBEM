import numpy as np
import pytest

from rubem.preprocessing._io import PreprocessingError, RasterData, write_geotiff
from rubem.preprocessing.land_cover_model import Triangle
from rubem.preprocessing.land_cover_samples import fit_triangles
from tests.helpers.compare import ensure_gdal_drivers

pytestmark = pytest.mark.unit

TRANSFORM = (0.0, 500.0, 0.0, 1500.0, 0.0, -500.0)
LOCAL_CRS = 'LOCAL_CS["Engineering grid",UNIT["metre",1]]'
OTHER_LOCAL_CRS = 'LOCAL_CS["Engineering grid",UNIT["US survey foot",0.304800609601219]]'


def clone(shape=(2, 2), *, invalid=(), nodata=-9999.0, projection=""):
    array = np.ones(shape, dtype=np.float64)
    for index in invalid:
        array[index] = nodata
    return RasterData(array, nodata, TRANSFORM, projection, "clone")


def assert_population(triangle, values):
    """``triangle`` is the population fit of ``values``, with ``c`` capped at 1."""
    samples = np.asarray(values, dtype=np.float64)
    sigma = float(np.std(samples, dtype=np.float64))
    assert triangle.a == pytest.approx(float(samples.min() - sigma))
    assert triangle.b == pytest.approx(float(samples.mean()))
    assert triangle.c == pytest.approx(min(float(samples.max() + sigma), 1.0))
    assert triangle.a <= triangle.b <= triangle.c
    if samples.min() != samples.max():
        sample_sigma = float(np.std(samples, dtype=np.float64, ddof=1))
        assert triangle.a != pytest.approx(float(samples.min() - sample_sigma))


def write_pair(
    directory,
    name,
    ndvi,
    cover,
    *,
    nodata_ndvi=-9999.0,
    nodata_cover=-9999,
    transform=TRANSFORM,
    projection="",
    cover_dtype=np.int32,
):
    ensure_gdal_drivers()
    ndvi_path = write_geotiff(
        directory / f"{name}-ndvi.tif",
        np.asarray(ndvi, dtype=np.float64),
        transform,
        projection,
        nodata=nodata_ndvi,
    )
    cover_array = np.asarray(cover, dtype=cover_dtype)
    cover_kwargs = {"gdal_type": "Int32"} if np.issubdtype(cover_dtype, np.integer) else {}
    cover_path = write_geotiff(
        directory / f"{name}-cover.tif",
        cover_array,
        transform,
        projection,
        nodata=None if nodata_cover is None else float(nodata_cover),
        **cover_kwargs,
    )
    return ndvi_path, cover_path


def write_table(path, rows):
    path.write_text("class_id,ndvi\n" + "".join(f"{class_id},{ndvi}\n" for class_id, ndvi in rows))
    return path


class TestSampleTable:
    def test_population_triangles_cap_c_and_skip_fixed_classes(self, tmp_path):
        table = write_table(
            tmp_path / "samples.csv",
            [(8, 0.25), (2, -1), (9, 0.9), (2, 0), (4, -0.5), (2, 1), (4, 0), (8, 0.25)],
        )

        fitted = fit_triangles(clone(), table, (), {9})

        assert [item.class_id for item in fitted] == [2, 4, 8]
        by_id = {item.class_id: item for item in fitted}
        assert_population(by_id[2], [-1, 0, 1])
        assert by_id[2].c == 1.0
        assert_population(by_id[4], [-0.5, 0])
        assert by_id[4].c < 1.0
        assert by_id[8] == Triangle(8, 0.25, 0.25, 0.25)

    def test_a_single_sample_is_a_singleton(self, tmp_path):
        table = write_table(tmp_path / "samples.csv", [(3, -1), (3, -1)])

        fitted = fit_triangles(clone(), table, (), set())

        assert fitted == [Triangle(3, -1.0, -1.0, -1.0)]

    @pytest.mark.parametrize(
        ("text", "match"),
        [
            ("", "empty"),
            ("ndvi,class_id\n1,0.2\n", "columns class_id,ndvi"),
            ("class_id,ndvi\n", "NDVI samples to fit"),
            ("class_id,ndvi\n3.00000000000000001,0.2\n", "nonnegative Int32"),
            ("class_id,ndvi\n1,1.01\n", r"outside \[-1, 1\]"),
            ("class_id,ndvi\n-1,0.2\n", "nonnegative Int32"),
            ("class_id,ndvi\n-9999,0.2\n", "nonnegative Int32"),
            ("class_id,ndvi\n-2147483648,0.2\n", "nonnegative Int32"),
            ("class_id,ndvi\n2147483648,0.2\n", "nonnegative Int32"),
            ("class_id,ndvi\n1.5,0.2\n", "nonnegative Int32"),
            ("class_id,ndvi\n1,ndvi\n", "not a number"),
            ("class_id,ndvi\n1,0.2,extra\n", "expected class_id,ndvi"),
        ],
    )
    def test_table_failures(self, tmp_path, text, match):
        table = tmp_path / "samples.csv"
        table.write_text(text)

        with pytest.raises(PreprocessingError, match=match):
            fit_triangles(clone(), table, (), {9})

    def test_only_fixed_samples_leave_no_candidate_classes(self, tmp_path):
        table = write_table(tmp_path / "samples.csv", [(9, 0.2)])
        assert fit_triangles(clone(), table, (), {9}) == []

    def test_missing_table(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="Sample table not found"):
            fit_triangles(clone(), tmp_path / "absent.csv", (), set())


class TestHistoricalRasters:
    def test_pairs_match_the_table_and_ignore_order(self, tmp_path):
        rows = [(2, -1), (2, 0), (4, -0.5), (8, 0.25), (2, 1), (4, 0), (8, 0.25)]
        table = write_table(tmp_path / "samples.csv", rows)
        first = write_pair(
            tmp_path,
            "t1",
            [[-1.0, 0.0], [-0.5, 0.25]],
            [[2, 2], [4, 8]],
        )
        second = write_pair(
            tmp_path,
            "t2",
            [[1.0, 0.0], [0.25, -9999.0]],
            [[2, 4], [8, 9]],
        )
        grid = clone()

        from_table = fit_triangles(grid, table, (), set())
        forward = fit_triangles(grid, None, [first, second], set())
        backward = fit_triangles(grid, None, [second, first], set())

        assert [item.class_id for item in forward] == [2, 4, 8]
        assert forward == backward
        for left, right in zip(from_table, forward, strict=True):
            assert left.class_id == right.class_id
            assert left.a == pytest.approx(right.a)
            assert left.b == pytest.approx(right.b)
            assert left.c == pytest.approx(right.c)
        assert_population(forward[0], [-1, 0, 1])

    def test_joint_mask_drops_nodata_clone_and_fixed_classes(self, tmp_path):
        # The NDVI of 2.0 lies in a cell outside the clone, so it is not checked.
        pair = write_pair(
            tmp_path,
            "masked",
            [[-1.0, -9999.0], [0.0, 2.0]],
            [[3, 3], [3, 3]],
        )
        later = write_pair(
            tmp_path,
            "later",
            [[0.5, -9999.0], [1.0, 0.2]],
            [[3, 3], [9, 3]],
        )

        fitted = fit_triangles(clone(invalid=((1, 1),)), None, [pair, later], {9})

        assert [item.class_id for item in fitted] == [3]
        assert_population(fitted[0], [-1.0, 0.0, 0.5])

    def test_ndvi_outside_the_range_in_the_clone_stops_the_fit(self, tmp_path):
        valid = write_pair(tmp_path, "valid", [[0.2, 0.4], [0.6, 0.8]], [[3, 3], [3, 3]])
        # NDVI still scaled by 10 000; the cell of 9000 is outside the clone.
        scaled = write_pair(tmp_path, "scaled", [[6500.0, -1.5], [0.5, 9000.0]], [[3, 3], [3, 3]])

        with pytest.raises(PreprocessingError) as error:
            fit_triangles(clone(invalid=((1, 1),)), None, [valid, scaled], set())

        message = str(error.value)
        assert str(scaled[0]) in message
        assert "2 cell(s) in the clone have NDVI outside [-1, 1]" in message

    def test_sentinels_are_not_classes_and_zero_is(self, tmp_path):
        missing = int(np.iinfo(np.int32).min)
        pair = write_pair(
            tmp_path,
            "ids",
            [[-1.0, 0.5], [0.5, 1.0]],
            [[0, -9999], [missing, 0]],
            nodata_cover=None,
        )

        fitted = fit_triangles(clone(), None, [pair], set())

        assert [item.class_id for item in fitted] == [0]
        assert_population(fitted[0], [-1.0, 1.0])

    def test_fractional_cover_ids_are_skipped(self, tmp_path):
        pair = write_pair(
            tmp_path,
            "fractional",
            [[0.0, 0.2], [1.0, 0.4]],
            [[4.0, 4.5], [4.0, -9999.0]],
            cover_dtype=np.float64,
            nodata_cover=-9999.0,
        )

        fitted = fit_triangles(clone(), None, [pair], set())

        assert [item.class_id for item in fitted] == [4]
        assert_population(fitted[0], [0.0, 1.0])

    def test_degenerate_raster_class(self, tmp_path):
        pair = write_pair(tmp_path, "flat", np.full((10, 10), 0.3), np.full((10, 10), 6))

        fitted = fit_triangles(clone((10, 10)), None, [pair], set())

        assert fitted == [Triangle(6, 0.3, 0.3, 0.3)]

    def test_float32_class_above_int32_is_excluded(self, tmp_path):
        pair = write_pair(
            tmp_path, "wide", [[0.5, 0.5], [0.5, 0.5]], [[4, 2**31], [4, 4]], cover_dtype=np.float32
        )
        assert fit_triangles(clone(), None, [pair], set()) == [Triangle(4, 0.5, 0.5, 0.5)]

    def test_geometry_and_crs_must_match_the_clone(self, tmp_path):
        other_shape = write_pair(tmp_path, "shape", np.zeros((3, 3)), np.ones((3, 3)))
        with pytest.raises(PreprocessingError, match="does not share the geometry"):
            fit_triangles(clone(), None, [other_shape], set())

        other_crs = write_pair(
            tmp_path,
            "crs",
            [[0.0, 1.0], [0.0, 1.0]],
            [[1, 1], [1, 1]],
            projection=OTHER_LOCAL_CRS,
        )
        with pytest.raises(PreprocessingError, match="coordinate reference systems"):
            fit_triangles(clone(projection=LOCAL_CRS), None, [other_crs], set())

    def test_a_step_with_no_valid_cell_fails_when_nothing_else_remains(self, tmp_path):
        pair = write_pair(
            tmp_path,
            "empty",
            [[-9999.0, -9999.0], [-9999.0, 0.2]],
            [[1, 1], [1, 4]],
        )

        with pytest.raises(PreprocessingError, match="No land-cover class"):
            fit_triangles(clone(invalid=((1, 1),)), None, [pair], {4})

    def test_missing_raster(self, tmp_path):
        present = write_pair(tmp_path, "one", [[0.0, 1.0], [0.0, 1.0]], [[1, 1], [1, 1]])
        missing = (tmp_path / "absent-ndvi.tif", present[1])

        with pytest.raises(FileNotFoundError, match="Raster not found"):
            fit_triangles(clone(), None, [missing], set())


class TestSourceSelection:
    def test_exactly_one_source(self, tmp_path):
        table = write_table(tmp_path / "samples.csv", [(1, 0.0), (1, 1.0)])
        pair = write_pair(tmp_path, "step", [[0.0, 1.0], [0.0, 1.0]], [[1, 1], [1, 1]])

        with pytest.raises(PreprocessingError, match="not both"):
            fit_triangles(clone(), table, [pair], set())
        with pytest.raises(PreprocessingError, match="Pass an NDVI sample table or historical"):
            fit_triangles(clone(), None, (), set())

    def test_a_history_entry_must_be_a_pair(self):
        with pytest.raises(PreprocessingError, match="pair of paths"):
            fit_triangles(clone(), None, [("ndvi.tif",)], set())

    def test_fixed_ids_are_nonnegative_int32(self):
        with pytest.raises(PreprocessingError, match="nonnegative Int32"):
            fit_triangles(clone(), None, (), {-1})
