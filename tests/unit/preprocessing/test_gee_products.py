"""Evaluate the Earth Engine recipes on single-pixel granules without credentials."""

import json
import math
import operator
from fractions import Fraction
from statistics import mean, median
from unittest.mock import Mock

import numpy as np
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
        # A masked (NaN) mask masks the sample, as in Earth Engine.
        return self if valid and not math.isnan(valid) else Pixel(math.nan)

    def where(self, test, value):
        return Pixel(value) if test else self

    def rename(self, name):
        return self

    def clip(self, region):
        return self


def granule(properties=None, **bands):
    image = Mock()
    image.select.side_effect = lambda name: Pixel(bands[name])
    image.get.side_effect = lambda name: (properties or {})[name]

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
    result.sort.return_value = result  # fixtures are listed in time order
    result.map.side_effect = lambda function: collection([function(image) for image in images])
    if images:
        result.first.return_value = images[0]
    if all(isinstance(image, Pixel) for image in images):
        valid = [value for value in images if math.isfinite(value)]
        result.count.return_value = Pixel(len(valid))
        # The mosaic shows the last valid value, as later images are on top.
        result.mosaic.return_value = Pixel(valid[-1] if valid else math.nan)
        for name, reducer in [
            ("mean", mean),
            ("median", median),
            ("min", min),
            ("max", max),
            ("sum", sum),
        ]:
            getattr(result, name).return_value = Pixel(reducer(valid) if valid else math.nan)
    return result


def monthly(variable, images, *, source=None, statistic=None, end="2024-03-01", **options):
    ee = Mock()
    ee.Number.side_effect = Pixel
    observations = collection(images)
    ee.ImageCollection.return_value = observations
    info = product_info(variable, source, statistic, **options)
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


@pytest.mark.parametrize(("variable", "expected"), [("precipitation", 0.15), ("rainy-days", 1)])
def test_chirps_counts_days_at_or_above_the_threshold_and_requires_all_days(variable, expected):
    images = [Pixel(0)] * 27 + [Pixel(0.05), Pixel(0.1)]
    assert monthly(variable, images) == pytest.approx(expected)
    assert monthly(variable, [Pixel(0)] * 29) == 0
    assert math.isnan(monthly(variable, images[:-1]))
    assert math.isnan(monthly(variable, images[:-1] + [Pixel(math.nan)]))


def test_rainy_day_threshold_is_selectable():
    images = [Pixel(0)] * 26 + [Pixel(0.05), Pixel(0.1), Pixel(1.0)]
    assert monthly("rainy-days", images, threshold=0.05) == 3
    assert monthly("rainy-days", images, threshold=1.0) == 1
    assert monthly("rainy-days", images, threshold=1.5) == 0


@pytest.mark.parametrize(
    ("reading", "rainy"),
    [
        (np.float32(0.7), 1),  # 0.69999999 mm, the float32 reading of 0.7 mm
        (0.7 * (1 - 1e-6), 1),  # the cutoff itself
        (np.nextafter(0.7 * (1 - 1e-6), 0), 0),
        (0.7 * (1 - 2e-6), 0),
    ],
)
def test_rainy_day_threshold_absorbs_float32_and_packing_rounding(reading, rainy):
    # Python doubles stand in for Earth Engine, which decodes and compares in double precision.
    images = [Pixel(0)] * 28 + [Pixel(reading)]
    assert monthly("rainy-days", images, threshold=0.7) == rainy


def test_rainy_day_recipe_records_threshold():
    info = product_info("rainy-days")
    assert info["threshold_mm"] == 0.1
    assert info["threshold_relative_tolerance"] == 1e-6
    assert info["formula"] == "sum of days with decoded precipitation >= 0.1 * (1 - 1e-06) mm"
    assert product_info("rainy-days", "br-dwgd", threshold=2.5)["threshold_mm"] == 2.5
    assert "threshold_mm" not in product_info("precipitation")


@pytest.mark.parametrize("threshold", [np.float32(0.25), np.int64(1), Fraction(1, 4)])
def test_numeric_thresholds_are_recorded_as_json_floats(threshold):
    info = product_info("rainy-days", threshold=threshold)
    assert type(info["threshold_mm"]) is float
    assert json.loads(json.dumps(info))["threshold_mm"] == float(threshold)


@pytest.mark.parametrize(
    ("variable", "threshold", "message"),
    [
        ("rainy-days", 0, "finite and positive"),
        ("rainy-days", -1, "finite and positive"),
        ("rainy-days", math.nan, "finite and positive"),
        ("rainy-days", math.inf, "finite and positive"),
        ("rainy-days", True, "finite and positive"),
        ("rainy-days", "0.1", "finite and positive"),
        ("precipitation", 0.1, "only be selected for rainy days"),
    ],
)
def test_invalid_rainy_day_threshold(variable, threshold, message):
    with pytest.raises(ValueError, match=message):
        product_info(variable, threshold=threshold)


@pytest.mark.parametrize(
    ("variable", "options", "expected"),
    [
        ("precipitation", {}, 225 + 225 / 32767),
        ("rainy-days", {}, 1),
        ("rainy-days", {"threshold": 0.005}, 2),
    ],
)
def test_br_dwgd_unpacks_each_day_and_treats_quantized_zero_as_dry(variable, options, expected):
    images = [granule(pr=-32767)] * 27 + [granule(pr=-32766), granule(pr=0)]
    assert monthly(variable, images, source="br-dwgd", **options) == pytest.approx(expected)
    assert math.isnan(
        monthly(variable, images[:-1] + [granule(pr=-32768)], source="br-dwgd", **options)
    )


def test_br_dwgd_precipitation_uses_the_exact_packing_scale():
    # Sixteen steps above the packed zero: 0.10987 mm with 225 / 32767, while the
    # rounded scale 0.00686666 would give 0.11002 mm and count a rainy day at 0.11 mm.
    images = [granule(pr=-32767)] * 28 + [granule(pr=-32751)]
    precipitation = monthly("precipitation", images, source="br-dwgd")
    assert precipitation == pytest.approx(16 * 225 / 32767, abs=1e-9)
    assert monthly("rainy-days", images, source="br-dwgd", threshold=0.11) == 0


# Packing of BR-DWGD v3.2.4: unsigned bytes, 0 is the fill value.
BR_DWGD_PACKING = {
    "u2": (0.0590551181102362, -0.0590551181102362),
    "RH": (0.393700787401575, -0.393700787401575),
}


def packed_day(band, raw, step=1):
    mult, add = (value * step for value in BR_DWGD_PACKING[band])
    return granule({f"BAND_{band}_MULT": mult, f"BAND_{band}_ADD": add}, **{band: raw})


@pytest.mark.parametrize(("variable", "band"), [("wind", "u2"), ("relative-humidity", "RH")])
def test_br_dwgd_averages_daily_values_decoded_with_each_image_packing(variable, band):
    mult, _ = BR_DWGD_PACKING[band]
    calm = packed_day(band, 1)  # decodes to zero and stays valid
    finer = packed_day(band, 69, step=0.5)  # its own packing decodes it to 34 steps
    images = [packed_day(band, 35)] * 27 + [finer, calm]
    expected = 28 * 34 * mult / 29
    assert monthly(variable, images, source="br-dwgd") == pytest.approx(expected)
    assert math.isnan(monthly(variable, images[:-1], source="br-dwgd"))
    fill = packed_day(band, 0)
    assert math.isnan(monthly(variable, images[:-1] + [fill], source="br-dwgd"))


@pytest.mark.parametrize(
    ("variable", "band", "units"), [("wind", "u2", "m/s"), ("relative-humidity", "RH", "%")]
)
def test_br_dwgd_daily_recipe_names_band_and_per_image_packing(variable, band, units):
    info = product_info(variable, "br-dwgd")
    assert info["collection"] == "projects/ee-alexandrexavier/assets/BR-DWGD"
    assert info["bands"] == [band]
    assert info["units"] == units
    assert info["statistic"] == "mean of the daily values"
    assert info["scale_factor"] == f"BAND_{band}_MULT property of each image"
    assert info["offset"] == f"BAND_{band}_ADD property of each image"
    assert "height_conversion_factor" not in info
    assert json.loads(json.dumps(info)) == info


def test_pet_scales_monthly_depth_to_mm():
    assert monthly("pet", [granule(pet=967)]) == pytest.approx(96.7)


def test_relative_humidity_from_kelvin_pascals_and_specific_humidity():
    image = granule(Tair_f_tavg=293.15, Psurf_f_tavg=100000, Qair_f_tavg=0.01)
    assert monthly("relative-humidity", [image]) == pytest.approx(68.83058)


def test_wind_averages_hourly_speeds_before_applying_fao56_height_conversion():
    # Opposite winds cancel in a mean vector but not in the mean speed.
    images = [
        granule(u_component_of_wind_10m=3, v_component_of_wind_10m=4),
        granule(u_component_of_wind_10m=-3, v_component_of_wind_10m=-4),
    ]
    february_2024_hours = 29 * 24
    assert monthly("wind", images * (february_2024_hours // 2)) == pytest.approx(
        5 * 0.74795, abs=0.0001
    )
    assert math.isnan(monthly("wind", images * (february_2024_hours // 2 - 1)))
    assert math.isnan(monthly("wind", images * 12))


def test_wind_recipe_names_the_hourly_collection_and_statistic():
    info = product_info("wind")
    assert info["collection"] == "ECMWF/ERA5_LAND/HOURLY"
    assert info["statistic"] == "mean of the hourly wind speeds"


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
    older, newer = granule(B8=3000, B4=1000), granule(B8=4000, B4=1000)
    assert monthly("ndvi", [older], source="sentinel-2") == 0.5
    latest = {"source": "sentinel-2", "statistic": "latest"}
    assert monthly("ndvi", [older, newer], **latest) == pytest.approx(0.6)
    # A cell the newest scene does not cover keeps the previous scene's value.
    assert monthly("ndvi", [older, granule(B8=0, B4=0)], **latest) == 0.5


def test_latest_sentinel_value_sorts_scenes_oldest_first():
    ee = Mock()
    images = collection([granule(B8=3000, B4=1000)])
    ee.ImageCollection.return_value = images
    info = product_info("ndvi", "sentinel-2", "latest")
    build_image(ee, "ndvi", info, "region", "2020-01-01", "2020-02-01")
    images.sort.assert_called_once_with("system:time_start")


@pytest.mark.parametrize("variable", ["pet", "relative-humidity"])
def test_monthly_source_rejects_duplicate_images(variable):
    with pytest.raises(ValueError, match="Expected one monthly image"):
        monthly(variable, [Mock(), Mock()])
