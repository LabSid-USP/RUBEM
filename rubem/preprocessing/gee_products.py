"""Earth Engine image recipes and the provenance recorded for each RUBEM input."""

import math
import numbers
from datetime import date

from ._io import PreprocessingError

_SOURCES = {
    "ndvi": ("modis", "sentinel-2"),
    "precipitation": ("chirps", "br-dwgd"),
    "rainy-days": ("chirps", "br-dwgd"),
    "pet": ("terraclimate",),
    "relative-humidity": ("fldas", "br-dwgd"),
    "wind": ("era5-land", "br-dwgd"),
    "dem": ("srtm", "glo30"),
    "soil": ("asset",),
}

_DATASETS = {
    "modis": ("MODIS/061/MOD13Q1", ["NDVI", "SummaryQA", "DetailedQA"]),
    "sentinel-2": ("COPERNICUS/S2_SR_HARMONIZED", ["B8", "B4"]),
    "chirps": ("UCSB-CHG/CHIRPS/DAILY", ["precipitation"]),
    "br-dwgd": ("projects/ee-alexandrexavier/assets/BR-DWGD", ["pr"]),
    "terraclimate": ("IDAHO_EPSCOR/TERRACLIMATE", ["pet"]),
    "fldas": ("NASA/FLDAS/NOAH01/C/GL/M/V001", ["Tair_f_tavg", "Qair_f_tavg", "Psurf_f_tavg"]),
    "era5-land": (
        "ECMWF/ERA5_LAND/HOURLY",
        ["u_component_of_wind_10m", "v_component_of_wind_10m"],
    ),
    "srtm": ("USGS/SRTMGL1_003", ["elevation"]),
    "glo30": ("COPERNICUS/DEM/GLO30_2024_1", ["DEM"]),
}

# BR-DWGD keeps every daily variable as a band of one collection.
_BR_DWGD_BANDS = {
    "precipitation": "pr",
    "rainy-days": "pr",
    "wind": "u2",
    "relative-humidity": "RH",
}

_UNITS = {
    "ndvi": "1",
    "precipitation": "mm",
    "rainy-days": "days",
    "pet": "mm",
    "relative-humidity": "%",
    "wind": "m/s",
    "dem": "m",
    "soil": "as supplied",
}

# FAO Irrigation and Drainage Paper 56, equation 47, for z = 10 m.
_WIND_10M_TO_2M = 4.87 / math.log(67.8 * 10 - 5.42)

_DEFAULT_RAINY_DAY_THRESHOLD_MM = 0.1
# A reading this close below the threshold still reaches it. Binary rounding of
# float32 storage or of a packed scale and offset can leave a value at the
# threshold a few units in the last place short of it.
_THRESHOLD_TOLERANCE = 1e-6


def product_info(variable, source=None, statistic=None, asset=None, threshold=None) -> dict:
    """Validate a product selection and return its JSON-serializable recipe.

    ``threshold`` is the daily precipitation in mm at or above which a day counts
    as rainy; a value up to one part in a million below it also counts. It
    applies only to ``rainy-days`` and defaults to 0.1 mm.
    """
    if variable not in _SOURCES:
        raise PreprocessingError(f"Unknown Earth Engine variable: {variable!r}")
    options = _SOURCES[variable]
    if source is None:
        source = options[0]
    if source not in options:
        raise PreprocessingError(
            f"Unknown source {source!r} for {variable}. Choose {', '.join(options)}."
        )
    if statistic is not None and variable != "ndvi":
        raise PreprocessingError("A statistic can only be selected for NDVI.")
    if threshold is not None and variable != "rainy-days":
        raise PreprocessingError("A threshold can only be selected for rainy days.")
    if variable == "soil":
        if not isinstance(asset, str) or not asset.strip():
            raise PreprocessingError(
                "Soil requires an explicit single-band Earth Engine image asset ID."
            )
        collection, bands = asset.strip(), []
    else:
        if asset is not None:
            raise PreprocessingError("An asset ID can only be supplied for soil.")
        collection, bands = _DATASETS[source]
        if source == "br-dwgd":
            bands = [_BR_DWGD_BANDS[variable]]

    info = dict(
        variable=variable,
        source=source,
        collection=collection,
        bands=list(bands),
        units=_UNITS[variable],
        scale_factor=1,
        offset=0,
        masks=["native source mask"],
    )
    if variable == "ndvi":
        if statistic is None:
            statistic = "median" if source == "sentinel-2" else "mean"
        statistics = (
            ("mean", "min", "max", "median", "latest")
            if source == "sentinel-2"
            else ("mean", "min", "max")
        )
        if statistic not in statistics:
            raise PreprocessingError(f"Choose an NDVI statistic from {statistics}.")
        info.update(statistic=statistic)
        if source == "modis":
            info["scale_factor"] = 0.0001
            info["masks"].extend(["SummaryQA == 0", "(DetailedQA & 3) < 2"])
        else:
            info["masks"].extend(["CLOUDY_PIXEL_PERCENTAGE < 30", "B8 + B4 > 0"])
            info["formula"] = "(B8 - B4) / (B8 + B4); common reflectance scale cancels"
    elif variable in ("precipitation", "rainy-days"):
        info["statistic"] = "sum"
        info["masks"].append("every day in the requested window has valid precipitation")
        if source == "br-dwgd":
            # scale_factor of the BR-DWGD v3.2.4 files, 225 / 32767: packed -32767 is 0 mm.
            info.update(scale_factor=0.00686666463209937, offset=225, packed_zero=-32767)
            info["masks"].append("pr >= -32767")
        if variable == "rainy-days":
            threshold = _DEFAULT_RAINY_DAY_THRESHOLD_MM if threshold is None else threshold
            if (
                isinstance(threshold, bool)
                or not isinstance(threshold, numbers.Real)
                or not math.isfinite(threshold)
                or threshold <= 0
            ):
                raise PreprocessingError("The rainy-day threshold must be finite and positive.")
            threshold = float(threshold)  # NumPy and Fraction values are not JSON numbers
            info["threshold_mm"] = threshold
            info["threshold_relative_tolerance"] = _THRESHOLD_TOLERANCE
            info["formula"] = (
                f"sum of days with decoded precipitation >= {threshold} mm "
                f"* (1 - {_THRESHOLD_TOLERANCE:g})"
            )
    elif variable == "pet":
        info.update(statistic="monthly source image", scale_factor=0.1)
    elif source == "br-dwgd":  # daily 2 m wind speed or relative humidity
        band = bands[0]
        info.update(
            statistic="mean of the daily values",
            scale_factor=f"BAND_{band}_MULT property of each image",
            offset=f"BAND_{band}_ADD property of each image",
        )
        info["masks"].extend(
            [
                f"decoded {band} >= -0.5 * BAND_{band}_MULT (drops the packed fill value)",
                "every day in the requested window has a valid value",
            ]
        )
        if variable == "wind":
            info["wind_height_m"] = 2
    elif variable == "wind":
        info.update(
            statistic="mean of the hourly wind speeds",
            formula="sqrt(u10^2 + v10^2) * 4.87 / ln(67.8 * 10 - 5.42) (FAO-56 eq. 47)",
            wind_height_m=2,
            height_conversion_factor=_WIND_10M_TO_2M,
        )
        info["masks"].append("every hour in the requested window has valid wind components")
    elif variable == "relative-humidity":
        info.update(
            statistic="derived from monthly mean FLDAS fields",
            formula="0.263 * p[Pa] * q[kg/kg] / exp(17.67 * (T[K] - 273.16) / (T[K] - 29.65))",
        )
    return info


def _modis_ndvi(image, scale):
    # DetailedQA bits 0 and 1 together encode VI quality (MOD13Q1.061).
    quality = image.select("DetailedQA").bitwiseAnd(3)
    return (
        image.select("NDVI")
        .updateMask(image.select("SummaryQA").eq(0))
        .updateMask(quality.lt(2))
        .multiply(scale)
    )


def _sentinel_ndvi(image):
    total = image.select("B8").add(image.select("B4"))
    return image.normalizedDifference(["B8", "B4"]).updateMask(total.gt(0))


def _decode_br_dwgd(image, info):
    # Floating point leaves a residual of about 1e-13 on the packed zero; keep it dry.
    raw = image.select("pr")
    decoded = raw.multiply(info["scale_factor"]).add(info["offset"])
    return decoded.where(raw.eq(info["packed_zero"]), 0).updateMask(raw.gte(info["packed_zero"]))


def _decode_br_dwgd_daily(ee, image, band):
    # u2 and RH are packed with a scale and offset stored on each image. Neither
    # quantity is negative: a value below minus half a step is the fill value.
    step = ee.Number(image.get(f"BAND_{band}_MULT"))
    decoded = image.select(band).multiply(step).add(ee.Number(image.get(f"BAND_{band}_ADD")))
    return decoded.updateMask(decoded.gte(step.multiply(-0.5)))


def _relative_humidity(image):
    temperature = image.select("Tair_f_tavg")
    pressure = image.select("Psurf_f_tavg")
    humidity = image.select("Qair_f_tavg")
    exponent = temperature.subtract(273.16).multiply(17.67).divide(temperature.subtract(29.65))
    return pressure.multiply(humidity).multiply(0.263).divide(exponent.exp())


def _wind_speed(image):
    return image.select("u_component_of_wind_10m").hypot(image.select("v_component_of_wind_10m"))


def build_image(ee, variable, info, region, start=None, end=None):
    """Build one single-band image clipped to the region, using an exclusive end date."""
    source = info["source"]
    dataset = info["collection"]
    static = variable in ("dem", "soil")
    if static and (start is not None or end is not None):
        raise PreprocessingError(f"{variable} is static and takes no date range.")
    if not static and (not start or not end):
        raise PreprocessingError(f"{variable} requires a start and exclusive end date.")
    if source in ("srtm", "asset"):
        image = ee.Image(dataset)
        if source == "srtm":
            image = image.select("elevation")
        else:
            bands = image.bandNames().getInfo()
            if len(bands) != 1:
                raise PreprocessingError(f"Soil asset {dataset} needs one band, found {bands}.")
            info["bands"] = bands
        return image.rename(variable).clip(region)

    collection = ee.ImageCollection(dataset).filterBounds(region)
    if not static:
        collection = collection.filterDate(start, end)
    if source == "sentinel-2":
        collection = collection.filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 30))
    single_monthly_image = variable == "pet" or (
        variable == "relative-humidity" and source == "fldas"
    )
    count = collection.limit(2 if single_monthly_image else 1).size().getInfo()
    if not count:
        period = "" if static else f" in [{start}, {end})"
        raise PreprocessingError(f"No images from {dataset} intersect the region{period}.")

    if single_monthly_image and count != 1:
        raise PreprocessingError(f"Expected one monthly image from {dataset} in [{start}, {end}).")

    if info.get("statistic") == "latest":
        # The mosaic puts later scenes on top; masked cells show the previous scene.
        image = collection.sort("system:time_start").map(_sentinel_ndvi).mosaic()
    elif variable == "ndvi":
        if source == "modis":
            observations = collection.map(lambda image: _modis_ndvi(image, info["scale_factor"]))
        else:
            observations = collection.map(_sentinel_ndvi)
        image = getattr(observations, info["statistic"])()
    elif variable in ("precipitation", "rainy-days"):
        daily = collection.select(info["bands"])
        if source == "br-dwgd":
            daily = daily.map(lambda image: _decode_br_dwgd(image, info))
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days
        complete = daily.count().eq(days)
        if variable == "rainy-days":
            cutoff = info["threshold_mm"] * (1 - info["threshold_relative_tolerance"])
            daily = daily.map(lambda image: image.gte(cutoff))
        image = daily.sum().updateMask(complete)
    elif variable == "pet":
        image = collection.first().select("pet").multiply(info["scale_factor"])
    elif source == "br-dwgd":  # daily u2 or RH
        band = info["bands"][0]
        daily = collection.map(lambda image: _decode_br_dwgd_daily(ee, image, band))
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days
        image = daily.mean().updateMask(daily.count().eq(days))
    elif variable == "relative-humidity":
        image = _relative_humidity(collection.first())
    elif variable == "wind":
        # Average the hourly speeds; averaging the components first cancels opposite winds.
        speeds = collection.map(_wind_speed)
        hours = (date.fromisoformat(end) - date.fromisoformat(start)).days * 24
        image = (
            speeds.mean()
            .updateMask(speeds.count().eq(hours))
            .multiply(info["height_conversion_factor"])
        )
    else:  # Copernicus DEM tiles cover different parts of the region.
        image = collection.select("DEM").mosaic()
    return image.rename(variable.replace("-", "_")).clip(region)
