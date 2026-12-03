"""Evaluate the Earth Engine recipes on single-pixel granules without credentials."""

import json
import math
import operator
from statistics import mean, median
from unittest.mock import Mock

import pytest

from rubem.preprocessing.gee_products import build_image, product_info

pytestmark = pytest.mark.unit


def binary(operation):
    def apply(left, right):
        return Pixel(operation(left, right))

    return apply


class Pixel(float):
    """A masked sample is NaN. The fixtures model one cell across time."""

    add = binary(operator.add)
    subtract = binary(operator.sub)
    multiply = binary(operator.mul)
    divide = binary(operator.truediv)
    hypot = binary(math.hypot)
    eq = binary(operator.eq)
    lt = binary(operator.lt)
    gt = binary(operator.gt)
    gte = binary(operator.ge)

    def exp(self):
        return Pixel(math.exp(self))

    def bitwiseAnd(self, bits):
        return Pixel(int(self) & bits)

    def updateMask(self, valid):
        return self if valid else Pixel(math.nan)

    def where(self, test, value):
        return Pixel(value) if test else self

    def rename(self, name):
        return self

    def clip(self, region):
        return self


def granule(**bands):
    image = Mock()
    image.select.side_effect = lambda name: Pixel(bands[name])

    def ndvi(names):
        nir, red = (bands[name] for name in names)
        return Pixel((nir - red) / (nir + red) if nir + red else 0)

    image.normalizedDifference.side_effect = ndvi
    return image


def collection(images):
    result = Mock()
    result.filterBounds.return_value = result
    result.filterDate.return_value = result
    result.filter.return_value = result
    result.limit.side_effect = lambda n: Mock(
        size=lambda: Mock(getInfo=lambda: min(n, len(images)))
    )
    result.select.return_value = result
    result.map.side_effect = lambda function: collection([function(image) for image in images])
    if images:
        result.first.return_value = images[0]
    if all(isinstance(image, Pixel) for image in images):
        valid = [value for value in images if math.isfinite(value)]
        result.count.return_value = Pixel(len(valid))
        for name, reducer in [
            ("mean", mean),
            ("median", median),
            ("min", min),
            ("max", max),
            ("sum", sum),
        ]:
            getattr(result, name).return_value = Pixel(reducer(valid) if valid else math.nan)
    return result


def monthly(variable, images, *, source=None, statistic=None, end="2024-03-01"):
    ee = Mock()
    observations = collection(images)
    ee.ImageCollection.return_value = observations
    info = product_info(variable, source, statistic)
    image = build_image(ee, variable, info, "region", "2024-02-01", end)
    ee.ImageCollection.assert_called_once_with(info["collection"])
    observations.filterDate.assert_called_once_with("2024-02-01", end)
    observations.filterBounds.assert_called_once_with("region")
    if source == "sentinel-2":
        ee.Filter.lt.assert_called_once_with("CLOUDY_PIXEL_PERCENTAGE", 30)
        observations.filter.assert_called_once_with(ee.Filter.lt.return_value)
    return image


@pytest.mark.parametrize(("statistic", "expected"), [("mean", 0.3), ("min", -0.1), ("max", 0.7)])
def test_modis_ndvi_filters_quality_before_monthly_statistic(statistic, expected):
    images = [
        granule(NDVI=-1000, SummaryQA=0, DetailedQA=0),
        granule(NDVI=7000, SummaryQA=0, DetailedQA=5),  # quality 1, unrelated bit 2 set
        granule(NDVI=10000, SummaryQA=1, DetailedQA=0),
        granule(NDVI=-2000, SummaryQA=0, DetailedQA=2),
    ]
    assert monthly("ndvi", images, statistic=statistic) == pytest.approx(expected)


@pytest.mark.parametrize(("statistic", "expected"), [("mean", 0.15), ("min", -0.2), ("max", 0.5)])
def test_sentinel_reduces_ratios_of_each_scene(statistic, expected):
    images = [granule(B8=6000, B4=2000), granule(B8=800, B4=1200), granule(B8=0, B4=0)]
    assert monthly("ndvi", images, source="sentinel-2", statistic=statistic) == pytest.approx(
        expected
    )


@pytest.mark.parametrize(("variable", "expected"), [("precipitation", 0.25), ("rainy-days", 1)])
def test_chirps_uses_strict_positive_rain_and_requires_all_days(variable, expected):
    images = [Pixel(0)] * 28 + [Pixel(0.25)]
    assert monthly(variable, images) == expected
    assert monthly(variable, [Pixel(0)] * 29) == 0
    assert math.isnan(monthly(variable, images[:-1]))
    assert math.isnan(monthly(variable, images[:-1] + [Pixel(math.nan)]))


@pytest.mark.parametrize(
    ("variable", "expected"), [("precipitation", 225.00701844), ("rainy-days", 2)]
)
def test_br_dwgd_unpacks_each_day_and_treats_quantized_zero_as_dry(variable, expected):
    images = [granule(pr=-32767)] * 27 + [granule(pr=-32766), granule(pr=0)]
    assert monthly(variable, images, source="br-dwgd") == pytest.approx(expected)
    assert math.isnan(monthly(variable, images[:-1] + [granule(pr=-32768)], source="br-dwgd"))


def test_pet_scales_monthly_depth_to_mm():
    assert monthly("pet", [granule(pet=967)]) == pytest.approx(96.7)


def test_relative_humidity_from_kelvin_pascals_and_specific_humidity():
    image = granule(Tair_f_tavg=293.15, Psurf_f_tavg=100000, Qair_f_tavg=0.01)
    assert monthly("relative-humidity", [image]) == pytest.approx(68.83058)


def test_wind_averages_magnitudes_before_applying_fao56_height_conversion():
    images = [
        granule(u_component_of_wind_10m=3, v_component_of_wind_10m=4),
        granule(u_component_of_wind_10m=-3, v_component_of_wind_10m=-4),
    ]
    assert math.isnan(monthly("wind", images))
    assert monthly("wind", images * 12) == pytest.approx(5 * 0.74795, abs=0.0001)


@pytest.mark.parametrize("variable", ["precipitation", "rainy-days", "wind", "ndvi"])
def test_empty_window_reports_collection_and_month(variable):
    with pytest.raises(ValueError, match=r"No images from .*2024-02-01, 2024-03-01"):
        monthly(variable, [])


def test_static_dem_selects_only_elevation_and_mosaics_copernicus_tiles():
    ee = Mock()
    build_image(ee, "dem", product_info("dem"), "region")
    ee.Image.assert_called_once_with("USGS/SRTMGL1_003")
    ee.Image.return_value.select.assert_called_once_with("elevation")
    tiles = collection([Mock()])
    ee.ImageCollection.return_value = tiles
    build_image(ee, "dem", product_info("dem", "glo30"), "region")
    ee.ImageCollection.assert_called_once_with("COPERNICUS/DEM/GLO30_2024_1")
    tiles.filterBounds.assert_called_once_with("region")
    tiles.filterDate.assert_not_called()
    tiles.select.assert_called_once_with("DEM")
    tiles.select.return_value.mosaic.assert_called_once_with()


def test_soil_provenance_names_explicit_single_band_image():
    asset = "projects/example/assets/soil/bulk-density"
    ee = Mock()
    info = product_info("soil", asset=asset)
    assert json.loads(json.dumps(info)) == info
    assert info["collection"] == asset
    ee.Image.return_value.bandNames.return_value.getInfo.return_value = ["clay"]
    build_image(ee, "soil", info, "region")
    assert info["bands"] == ["clay"]
    ee.Image.assert_called_once_with(asset)
    ee.Image.return_value.rename.assert_called_once_with("soil")


@pytest.mark.parametrize(
    ("variable", "kwargs"),
    [
        ("ndvi", {"statistic": "median"}),
        ("pet", {"statistic": "max"}),
        ("ndvi", {"source": "chirps"}),
        ("dem", {"asset": "some/asset"}),
        ("soil", {"asset": "  "}),
        ("soil", {}),
        ("unknown", {}),
    ],
)
def test_invalid_product_selection(variable, kwargs):
    with pytest.raises(ValueError):
        product_info(variable, **kwargs)


@pytest.mark.parametrize(
    ("variable", "start", "end"),
    [("dem", "2000-01-01", None), ("ndvi", None, None), ("ndvi", "2000-01-01", None)],
)
def test_static_and_monthly_dates_are_distinct(variable, start, end):
    with pytest.raises(ValueError, match="date"):
        build_image(Mock(), variable, product_info(variable), "region", start, end)


def test_sentinel_defaults_to_median_and_can_use_most_recent_scene():
    info = product_info("ndvi", "sentinel-2")
    assert info["statistic"] == "median" and info["scale_factor"] == 1
    scene = granule(B8=3000, B4=1000)
    assert monthly("ndvi", [scene], source="sentinel-2") == 0.5
    ee = Mock()
    images = collection([scene])
    images.sort.return_value.first.return_value = scene
    ee.ImageCollection.return_value = images
    info = product_info("ndvi", "sentinel-2", "latest")
    assert build_image(ee, "ndvi", info, "region", "2020-01-01", "2020-02-01") == 0.5
    images.sort.assert_called_once_with("system:time_start", False)


@pytest.mark.parametrize("variable", ["pet", "relative-humidity"])
def test_monthly_source_rejects_duplicate_images(variable):
    with pytest.raises(ValueError, match="Expected one monthly image"):
        monthly(variable, [Mock(), Mock()])
