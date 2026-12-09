import numpy as np
import pytest

from rubem.preprocessing._io import PreprocessingError, RasterData
from rubem.preprocessing._ndvi_statistics import MonthStatistics, fill_plan, month_statistics

pytestmark = pytest.mark.unit


def raster(array: np.ndarray, nodata: float | None = None) -> RasterData:
    return RasterData(array, nodata, (0, 1, 0, 0, 0, -1), "")


def test_month_statistics_use_each_rasters_mask():
    ndvi = raster(
        np.array([[0, -5, np.nan, np.inf], [-9999, 0.75, -5, 0.5]], dtype=np.float32),
        nodata=-5,
    )
    cover = raster(np.array([[0, 0, 0, 1], [1, -42, -42, 2]]), nodata=-42)

    stats = month_statistics(ndvi, cover)

    assert stats.means == {0: 0.0, 1: -9999.0, 2: 0.5}
    assert stats.gaps == {0: 2, 1: 1}


def test_month_statistics_accumulate_in_float64_and_preserve_integer_class_ids():
    large_id = 2**63
    tiny_ndvi = 2**-25
    ndvi = raster(np.array([[1, tiny_ndvi, -1, 0.75]], dtype=np.float32))
    cover = raster(np.array([[large_id, large_id, large_id, large_id + 1]], dtype=np.uint64))

    stats = month_statistics(ndvi, cover)

    assert stats.means == {large_id: tiny_ndvi / 3, large_id + 1: 0.75}
    assert stats.gaps == {}


def test_month_statistics_accept_integer_valued_float_land_cover():
    ndvi = raster(np.array([[np.nan, 0.5]]))
    cover = raster(np.array([[-2.0, np.nan]]))

    assert month_statistics(ndvi, cover) == MonthStatistics({}, {-2: 1})


def test_month_statistics_reject_fractional_land_cover_ids():
    ndvi = raster(np.array([[0.5]]))
    cover = raster(np.array([[1.5]]))

    with pytest.raises(PreprocessingError, match="integer class IDs"):
        month_statistics(ndvi, cover)


def test_month_statistics_allow_an_empty_land_cover_domain():
    ndvi = raster(np.array([[np.nan, 0.5]]))
    cover = raster(np.array([[-2, -2]]), nodata=-2)

    assert month_statistics(ndvi, cover) == MonthStatistics({}, {})


def test_fill_plan_uses_local_mean_first_and_only_plans_for_gap_classes():
    months = [
        MonthStatistics({0: 0.75, 1: 0.25}, {}),
        MonthStatistics({0: 0.0, 4: 0.25}, {0: 1, 1: 3}),
        MonthStatistics({0: 0.5, 1: 0.75}, {}),
    ]

    assert fill_plan(months, [2020, 2020, 2020]) == [{}, {0: (1, 0.0), 1: (2, 0.5)}, {}]


def test_fill_plan_uses_a_single_observed_neighbor_at_each_endpoint():
    months = [
        MonthStatistics({}, {0: 1}),
        MonthStatistics({0: 0.0}, {}),
        MonthStatistics({}, {0: 1}),
    ]

    assert fill_plan(months, [2020, 2020, 2020]) == [{0: (2, 0.0)}, {}, {0: (2, 0.0)}]


def test_fill_plan_can_use_neighbors_across_calendar_years():
    months = [
        MonthStatistics({1: 0.75}, {}),
        MonthStatistics({}, {1: 1}),
        MonthStatistics({1: 0.25}, {}),
    ]

    assert fill_plan(months, [2020, 2021, 2021]) == [{}, {1: (2, 0.5)}, {}]


def test_fill_plan_falls_back_to_equally_weighted_observed_means_from_the_same_year():
    cover = raster(np.array([[1, 1, 1]]))
    months = [
        month_statistics(raster(np.array([values])), cover)
        for values in (
            (0.0, 0.0, 0.0),
            (0.25, 0.25, 0.25),
            (0.75, np.nan, np.nan),
            (np.nan, np.nan, np.nan),
            (np.nan, np.nan, np.nan),
        )
    ]

    assert fill_plan(months, [2019, 2020, 2020, 2020, 2020]) == [
        {},
        {},
        {1: (1, 0.75)},
        {1: (3, 0.5)},
        {1: (3, 0.5)},
    ]


def test_fill_plan_rejects_a_year_without_observations_even_with_an_adjacent_mean():
    months = [MonthStatistics({1: 0.75}, {}), MonthStatistics({2: 0.5}, {1: 1})]

    with pytest.raises(PreprocessingError, match=r"class 1 has no valid NDVI observations in 2021"):
        fill_plan(months, [2020, 2021])
