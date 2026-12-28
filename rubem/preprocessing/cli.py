"""The ``rubem preprocess`` sub-application.

Only the standard library and Typer are imported at module level, so that
``rubem preprocess --help`` works in an environment without PCRaster and GDAL;
each command imports what it needs when it runs.
"""

from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated

import typer

from .gee_cli import app as gee_app

app = typer.Typer(
    help=(
        "Prepare model inputs: inspect, align and convert rasters, build series, "
        "interpolate stations."
    ),
    no_args_is_help=True,
    context_settings={"help_option_names": ["-h", "--help"]},
)

app.add_typer(gee_app, name="gee")


@app.command()
def info(
    raster: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="A raster file.")],
) -> None:
    """Print the geometry, no-data value and type of a raster."""
    from .._deps import require_runtime_deps

    require_runtime_deps()
    from ._io import read_raster

    def operation():
        data = read_raster(raster)
        stats = data.statistics()
        print(f"File: {data.source}")
        print(f"Size: {data.cols} columns x {data.rows} rows")
        print(f"Cell: {data.cell_size} (west {data.west}, north {data.north})")
        print(f"Rotated: {'yes' if data.is_rotated else 'no'}")
        print(f"Type: {data.array.dtype}")
        print(f"No-data value: {data.nodata}")
        print(f"Valid cells: {stats.valid_cells} of {data.rows * data.cols}")
        if stats.valid_cells:
            print(f"Range: {stats.minimum} to {stats.maximum}")
        print(f"Projection: {data.projection or 'none'}")

    _run(operation)


def _parse_nodata(value: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation as error:
        raise typer.BadParameter("Expected a numeric no-data value.") from error


InputNoData = Annotated[
    Decimal | None,
    typer.Option(
        "--nodata",
        parser=_parse_nodata,
        metavar="VALUE",
        help="Treat this value as missing in every input, replacing each GeoTIFF's no-data value.",
    ),
]


@app.command("tif2map")
def tif2map_command(
    inputs: Annotated[
        list[Path],
        typer.Argument(exists=True, help="GeoTIFF files or directories of GeoTIFF files."),
    ],
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "-o", "--output-dir", help="Where to write the maps (default: next to each input)."
        ),
    ] = None,
    value_scale: Annotated[
        str, typer.Option("--value-scale", help="PCRaster value scale of the maps.")
    ] = "scalar",
    all_nodata: Annotated[
        str,
        typer.Option(
            "--all-nodata", help="What to do with an all-no-data raster: error, warn or skip."
        ),
    ] = "error",
    nodata: InputNoData = None,
) -> None:
    """Convert GeoTIFF files to PCRaster maps."""
    from .._deps import require_runtime_deps

    require_runtime_deps()
    from ._io import AllNoDataPolicy, ValueScale
    from .conversions import tif2map

    for path in _run(
        lambda: tif2map(
            inputs, output_dir, ValueScale(value_scale), AllNoDataPolicy(all_nodata), nodata=nodata
        )
    ):
        print(path)


@app.command("tif2mapseries")
def tif2mapseries_command(
    input_dir: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, help="Directory of GeoTIFF files.")
    ],
    prefix: Annotated[str, typer.Option("--prefix", help="Series prefix (at most 7 characters).")],
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "-o", "--output-dir", help="Where to write the series (default: the input directory)."
        ),
    ] = None,
    clone: Annotated[
        Path | None,
        typer.Option(
            "--clone",
            exists=True,
            dir_okay=False,
            help="Raster whose geometry every file must share.",
        ),
    ] = None,
    value_scale: Annotated[
        str, typer.Option("--value-scale", help="PCRaster value scale of the maps.")
    ] = "scalar",
    all_nodata: Annotated[
        str,
        typer.Option(
            "--all-nodata", help="What to do with an all-no-data raster: error, warn or skip."
        ),
    ] = "error",
    first_step: Annotated[
        int, typer.Option("--first-step", min=1, help="Step number of the first file.")
    ] = 1,
    nodata: InputNoData = None,
) -> None:
    """Convert a directory of GeoTIFF files to a PCRaster map series."""
    from .._deps import require_runtime_deps

    require_runtime_deps()
    from ._io import AllNoDataPolicy, ValueScale
    from .conversions import tif2mapseries

    for path in _run(
        lambda: tif2mapseries(
            input_dir,
            prefix,
            output_dir,
            clone,
            ValueScale(value_scale),
            AllNoDataPolicy(all_nodata),
            first_step,
            nodata=nodata,
        )
    ):
        print(path)


@app.command("mapseries2tif")
def mapseries2tif_command(
    input_dir: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, help="Directory of the map series.")
    ],
    prefix: Annotated[str, typer.Option("--prefix", help="Series prefix.")],
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "-o",
            "--output-dir",
            help="Where to write the GeoTIFF files (default: the input directory).",
        ),
    ] = None,
    georeference: Annotated[
        Path | None,
        typer.Option(
            "--georeference",
            exists=True,
            dir_okay=False,
            help="Raster whose coordinate reference system is written.",
        ),
    ] = None,
    nodata: Annotated[
        float, typer.Option("--nodata", help="No-data value of the GeoTIFF files.")
    ] = -9999.0,
) -> None:
    """Convert a PCRaster map series to GeoTIFF files."""
    from .._deps import require_runtime_deps

    require_runtime_deps()
    from .conversions import mapseries2tif

    for path in _run(lambda: mapseries2tif(input_dir, prefix, output_dir, georeference, nodata)):
        print(path)


@app.command("minmax")
def minmax_command(
    inputs: Annotated[
        list[Path],
        typer.Argument(
            exists=True, help="GeoTIFF files or directories of GeoTIFF files (the series)."
        ),
    ],
    minimum: Annotated[Path, typer.Option("--min", help="Minimum GeoTIFF to write.")],
    maximum: Annotated[Path, typer.Option("--max", help="Maximum GeoTIFF to write.")],
    georeference: Annotated[
        Path | None,
        typer.Option(
            "--georeference",
            exists=True,
            dir_okay=False,
            help="Raster whose geometry and CRS the outputs follow.",
        ),
    ] = None,
    nodata: Annotated[
        float, typer.Option("--nodata", help="No-data value of the outputs.")
    ] = -9999.0,
) -> None:
    """Write the per-cell minimum and maximum of a raster series (for NDVI extremes)."""
    from .._deps import require_runtime_deps

    require_runtime_deps()
    from .minmax_series import minmax

    for path in _run(lambda: minmax(inputs, minimum, maximum, georeference, nodata)):
        print(path)


@app.command("check-stations")
def check_stations_command(
    stations: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="Monthly rainfall station CSV.")
    ],
    output: Annotated[
        Path,
        typer.Option("-o", "--output", dir_okay=False, help="Station summary CSV to write."),
    ],
    start_year: Annotated[int, typer.Option(min=1, max=9999, help="Calendar year of step 1.")],
    series: Annotated[
        Path | None,
        typer.Option(
            dir_okay=False,
            help="Station-year CSV to write with the double mass and cumulative deviation columns.",
        ),
    ] = None,
    start_month: Annotated[int, typer.Option(min=1, max=12, help="Calendar month of step 1.")] = 1,
    year_start_month: Annotated[
        int, typer.Option(min=1, max=12, help="First month of each reporting year.")
    ] = 1,
    min_months: Annotated[
        int, typer.Option(min=1, max=12, help="Minimum observed months for a station-year total.")
    ] = 12,
    stations_format: Annotated[
        str, typer.Option(help="Station layout: matrix or long.")
    ] = "matrix",
    delimiter: Annotated[str, typer.Option(help="Station file column delimiter.")] = ";",
    significance: Annotated[
        float,
        typer.Option(help="Significance level of each statistic: 0.1, 0.05 or 0.01."),
    ] = 0.01,
    exclude_from_reference: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude-from-reference",
            help="Station to test but keep out of every reference (repeatable).",
        ),
    ] = None,
) -> None:
    """Test monthly rainfall stations for breaks against a regional vector before kriging."""
    from .station_consistency import check_stations

    print(
        _run(
            lambda: check_stations(
                stations,
                output,
                start_year=start_year,
                start_month=start_month,
                year_start_month=year_start_month,
                min_months=min_months,
                stations_format=stations_format,
                delimiter=delimiter,
                series=series,
                significance=significance,
                exclude_from_reference=exclude_from_reference or (),
            )
        )
    )


@app.command("fill-ndvi")
def fill_ndvi_command(
    input_dir: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, help="Monthly NDVI series directory.")
    ],
    prefix: Annotated[str, typer.Option(help="NDVI series prefix.")],
    land_cover: Annotated[
        Path, typer.Option(exists=True, file_okay=False, help="Land cover series directory.")
    ],
    land_cover_prefix: Annotated[str, typer.Option(help="Land cover series prefix.")],
    clone: Annotated[
        Path, typer.Option(exists=True, dir_okay=False, help="Reference raster geometry.")
    ],
    output_dir: Annotated[
        Path,
        typer.Option(
            "-o", "--output-dir", help="New directory for the filled series and audit tables."
        ),
    ],
    last_step: Annotated[int, typer.Option(min=1, help="Last monthly NDVI step (inclusive).")],
    start_year: Annotated[
        int, typer.Option(min=1, max=9999, help="Calendar year of the first selected step.")
    ],
    start_month: Annotated[
        int, typer.Option(min=1, max=12, help="Calendar month of the first selected step.")
    ],
    first_step: Annotated[
        int, typer.Option(min=1, help="First monthly NDVI step (inclusive).")
    ] = 1,
    land_cover_mode: Annotated[
        str,
        typer.Option(
            help="annual (member numbered by calendar year) or steps (carry forward the latest land cover)."
        ),
    ] = "annual",
) -> None:
    """Fill monthly NDVI gaps using observed means by land cover class."""
    from .._deps import require_runtime_deps

    require_runtime_deps()
    from .fill_ndvi import fill_ndvi

    for path in _run(
        lambda: fill_ndvi(
            input_dir,
            prefix,
            land_cover,
            land_cover_prefix,
            clone,
            output_dir,
            first_step=first_step,
            last_step=last_step,
            start_year=start_year,
            start_month=start_month,
            land_cover_mode=land_cover_mode,
        )
    ):
        print(path)


@app.command("krige")
def krige_command(
    stations: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="Station file (CSV).")
    ],
    clone: Annotated[
        Path,
        typer.Option(
            "--clone", exists=True, dir_okay=False, help="Raster whose grid the maps follow."
        ),
    ],
    output_dir: Annotated[
        Path, typer.Option("-o", "--output-dir", help="Where to write the map series.")
    ],
    prefix: Annotated[str, typer.Option("--prefix", help="Series prefix (at most 7 characters).")],
    stations_format: Annotated[
        str,
        typer.Option(
            "--stations-format", help="matrix (x;y;v1;v2;...) or long (step;id;x;y;value)."
        ),
    ] = "matrix",
    delimiter: Annotated[
        str, typer.Option("--delimiter", help="Column delimiter of the station file.")
    ] = ";",
    steps: Annotated[
        int | None, typer.Option("--steps", min=1, help="Steps to interpolate (default: all).")
    ] = None,
    first_step: Annotated[
        int, typer.Option("--first-step", min=1, help="Step number of the first map.")
    ] = 1,
    negative_policy: Annotated[
        str,
        typer.Option(
            "--negative-policy", help="Negative interpolated values: clamp, keep or error."
        ),
    ] = "clamp",
    coordinates_type: Annotated[
        str,
        typer.Option(
            "--coordinates-type",
            help="Kriging metric: auto (from the clone CRS), geographic or euclidean.",
        ),
    ] = "auto",
    variogram_model: Annotated[
        str,
        typer.Option(
            "--variogram-model",
            help=(
                "Variogram model fitted by scikit-gstat and interpolated by PyKrige: "
                "spherical, exponential or gaussian."
            ),
        ),
    ] = "spherical",
    n_lags: Annotated[
        int, typer.Option("--n-lags", min=2, help="Number of lags of the empirical variogram.")
    ] = 25,
    nodata: Annotated[
        float, typer.Option("--nodata", help="Missing value written to the maps.")
    ] = -9999.0,
) -> None:
    """Interpolate station series onto the clone grid with ordinary kriging."""
    from .._deps import require_preprocessing_deps, require_runtime_deps

    require_runtime_deps()
    require_preprocessing_deps()
    from .kriging_series import CoordinatesType, NegativePolicy, krige_file
    from .stations import StationsFormat

    def operation():
        return krige_file(
            stations,
            clone,
            output_dir,
            prefix,
            StationsFormat(stations_format),
            delimiter,
            steps=steps,
            first_step=first_step,
            negative_policy=NegativePolicy(negative_policy),
            coordinates_type=CoordinatesType(coordinates_type),
            variogram_model=variogram_model,
            n_lags=n_lags,
            nodata=nodata,
        )

    for path in _run(operation):
        print(path)


@app.command("rainy-days")
def rainy_days_command(
    source: Annotated[
        Path, typer.Argument(exists=True, help="Station CSV or directory of daily GeoTIFFs.")
    ],
    output: Annotated[
        Path,
        typer.Option("-o", "--output", dir_okay=False, help="Monthly model lookup table to write."),
    ],
    inspection: Annotated[
        Path | None,
        typer.Option(
            "--inspection",
            dir_okay=False,
            help="Inspection CSV (default: <output stem>_stations.csv, or _cells.csv for grids).",
        ),
    ] = None,
    clone: Annotated[
        Path | None,
        typer.Option(
            "--clone", exists=True, dir_okay=False, help="Catchment mask for gridded input."
        ),
    ] = None,
    delimiter: Annotated[
        str, typer.Option("--delimiter", help="Column delimiter of the station CSV.")
    ] = ";",
    threshold: Annotated[
        float,
        typer.Option(
            "--threshold", min=0, help="Positive rainfall threshold for a rainy day (mm/day)."
        ),
    ] = 0.1,
    period: Annotated[
        str | None, typer.Option("--period", help="Inclusive range of years, YYYY-YYYY.")
    ] = None,
    max_missing: Annotated[
        float,
        typer.Option(
            "--max-missing",
            min=0,
            max=1,
            help="Maximum missing fraction of a station-month or cell-month.",
        ),
    ] = 0.0,
) -> None:
    """Build the monthly rainy days lookup table from daily precipitation."""
    from .rainy_days import build_rainy_days

    for path in _run(
        lambda: build_rainy_days(
            source,
            output,
            inspection=inspection,
            clone=clone,
            delimiter=delimiter,
            threshold=threshold,
            period=_parse_period(period),
            max_missing=max_missing,
        )
    ):
        print(path)


def _parse_period(period: str | None) -> tuple[int, int] | None:
    import re

    if period is None:
        return None
    match = re.fullmatch(r"([0-9]{4})-([0-9]{4})", period)
    if not match:
        raise ValueError("--period must be an inclusive year range, e.g. 1991-2020.")
    return int(match[1]), int(match[2])


@app.command("kp")
def kp_command(
    wind: Annotated[
        list[Path],
        typer.Option(
            "--wind",
            exists=True,
            help="Wind speed at 2 m [m/s]: GeoTIFF files or directories of them (the series).",
        ),
    ],
    humidity: Annotated[
        list[Path],
        typer.Option(
            "--humidity",
            exists=True,
            help="Relative humidity [%]: GeoTIFF files or directories of them (the series).",
        ),
    ],
    output_dir: Annotated[
        Path, typer.Option("-o", "--output-dir", help="Where to write the kp series.")
    ],
    prefix: Annotated[
        str,
        typer.Option("--prefix", help="Series prefix (at most 7 characters, 9 with --format tif)."),
    ],
    fetch: Annotated[
        float | None,
        typer.Option(
            "--fetch",
            help="Fetch distance (Class A pan border width) in m, 20 to 30, for the whole grid.",
        ),
    ] = None,
    fetch_raster: Annotated[
        Path | None,
        typer.Option(
            "--fetch-raster",
            exists=True,
            dir_okay=False,
            help="Raster of the fetch distance in m, instead of --fetch.",
        ),
    ] = None,
    output_format: Annotated[
        str,
        typer.Option("--format", help="Format of the members: map (PCRaster) or tif (GeoTIFF)."),
    ] = "map",
    first_step: Annotated[
        int, typer.Option("--first-step", min=1, help="Step number of the first member.")
    ] = 1,
    nodata: Annotated[
        float, typer.Option("--nodata", help="Missing value written to the members.")
    ] = -9999.0,
) -> None:
    """Build the Class A pan coefficient (kp) series from wind speed and relative humidity."""
    from .._deps import require_runtime_deps

    require_runtime_deps()
    from .pan_coefficient_series import OutputFormat, kp_series

    def operation():
        return kp_series(
            wind,
            humidity,
            output_dir,
            prefix,
            fetch_distance=fetch,
            fetch_raster=fetch_raster,
            output_format=OutputFormat(output_format),
            first_step=first_step,
            nodata=nodata,
        )

    for path in _run(operation):
        print(path)


@app.command("align")
def align_command(
    input_path: Annotated[
        Path,
        typer.Argument(
            exists=True, help="One raster or a directory of .tif, .tiff and .map files."
        ),
    ],
    clone: Annotated[
        Path,
        typer.Option(
            "--clone", exists=True, dir_okay=False, help="Raster defining the output grid."
        ),
    ],
    output_dir: Annotated[
        Path,
        typer.Option(
            "-o", "--output-dir", file_okay=False, help="Directory for the aligned GeoTIFFs."
        ),
    ],
    value_scale: Annotated[
        str | None,
        typer.Option(
            "--value-scale",
            help="Scalar, directional, nominal, ordinal or boolean (lowercase). Defaults to the PCRaster tag or scalar.",
        ),
    ] = None,
    resampling: Annotated[
        str | None,
        typer.Option(
            "--resampling",
            help="nearest, mode, bilinear, cubic or average. Defaults to bilinear for scalar and nearest otherwise.",
        ),
    ] = None,
    source_crs: Annotated[
        str | None,
        typer.Option("--source-crs", help="Supply a missing source CRS, e.g. EPSG:4326."),
    ] = None,
    clone_crs: Annotated[
        str | None, typer.Option("--clone-crs", help="Supply a missing clone CRS.")
    ] = None,
    band: Annotated[
        int | None,
        typer.Option(
            "--band",
            min=1,
            help="Band to align, required for multi-band rasters. Adds _bandN to the output names.",
        ),
    ] = None,
) -> None:
    """Reproject and resample rasters onto the clone grid."""
    from .._deps import require_runtime_deps

    require_runtime_deps()
    from ._io import ValueScale
    from .alignment import AlignmentArgumentError, align

    def operation():
        try:
            return align(
                input_path,
                clone,
                output_dir,
                value_scale=ValueScale(value_scale) if value_scale is not None else None,
                resampling=resampling,
                source_crs=source_crs,
                clone_crs=clone_crs,
                band=band,
            )
        except AlignmentArgumentError as error:
            option = "--" + error.parameter.replace("_", "-")
            raise ValueError(f"{error} Check {option}.") from error

    for path in _run(operation):
        print(path)


@app.command("project-land-cover")
def project_land_cover_command(
    clone: Annotated[
        Path, typer.Option(exists=True, dir_okay=False, help="Scenario grid and valid footprint.")
    ],
    projected_erosivity: Annotated[
        Path, typer.Option(exists=True, dir_okay=False, help="Scenario rainfall erosivity (R).")
    ],
    erodibility: Annotated[
        Path, typer.Option(exists=True, dir_okay=False, help="Soil erodibility (K).")
    ],
    ls: Annotated[
        Path,
        typer.Option(exists=True, dir_okay=False, help="Slope length and steepness factor (LS)."),
    ],
    base_cover: Annotated[
        Path, typer.Option(exists=True, dir_okay=False, help="Base-year land cover class IDs.")
    ],
    lookup_table: Annotated[
        list[Path],
        typer.Option(
            exists=True,
            dir_okay=False,
            help="Land use lookup table to check. Repeat for each table.",
        ),
    ],
    output_dir: Annotated[
        Path,
        typer.Option("-o", "--output-dir", file_okay=False, help="Directory for this scenario."),
    ],
    base_ndvi: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="Base-year NDVI in [-1, 1], required for --percent-change.",
        ),
    ] = None,
    base_erosivity: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="Base rainfall erosivity (R), required for --percent-change.",
        ),
    ] = None,
    samples: Annotated[
        Path | None,
        typer.Option(exists=True, dir_okay=False, help="CSV of historical class_id,ndvi samples."),
    ] = None,
    history_ndvi: Annotated[
        list[Path] | None,
        typer.Option(
            exists=True, dir_okay=False, help="Historical NDVI raster. Repeat in period order."
        ),
    ] = None,
    history_cover: Annotated[
        list[Path] | None,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="Land cover raster for the corresponding historical period.",
        ),
    ] = None,
    percent_change: Annotated[
        float | None,
        typer.Option(min=-100, help="Percentage change in each cell's base soil loss."),
    ] = None,
    absolute_tolerance: Annotated[
        float | None, typer.Option(min=0, help="Basin-wide soil loss tolerance in tonnes/ha/year.")
    ] = None,
    fixed_class: Annotated[
        list[int] | None,
        typer.Option(help="Keep this class at its base locations. Repeat for multiple classes."),
    ] = None,
    protected_mask: Annotated[
        Path | None,
        typer.Option(
            exists=True, dir_okay=False, help="Keep base land cover where this raster equals 1."
        ),
    ] = None,
) -> None:
    """Project NDVI and land cover for one soil loss tolerance scenario."""
    from .._deps import require_runtime_deps

    require_runtime_deps()
    from .land_cover import project_land_cover

    def operation():
        historical_ndvi = history_ndvi or []
        historical_cover = history_cover or []
        if len(historical_ndvi) != len(historical_cover):
            raise ValueError(
                "Supply one --history-cover for each --history-ndvi in the same order."
            )
        return project_land_cover(
            clone=clone,
            base_ndvi=base_ndvi,
            base_erosivity=base_erosivity,
            projected_erosivity=projected_erosivity,
            erodibility=erodibility,
            ls=ls,
            base_cover=base_cover,
            lookup_tables=lookup_table,
            output_dir=output_dir,
            samples=samples,
            history=list(zip(historical_ndvi, historical_cover)),
            percent_change=percent_change,
            absolute_tolerance=absolute_tolerance,
            fixed_classes=fixed_class or [],
            protected_mask=protected_mask,
        )

    print(_run(operation))


def _run(operation):
    """Run a tool, turning its input errors into a clean exit."""
    import logging

    from ._io import PreprocessingError

    try:
        return operation()
    except (PreprocessingError, FileNotFoundError, NotADirectoryError, ValueError) as e:
        logging.getLogger(__name__).critical("%s", e)
        raise typer.Exit(code=1) from e
