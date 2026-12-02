"""The ``rubem preprocess`` sub-application.

Only the standard library and Typer are imported at module level, so that
``rubem preprocess --help`` works in an environment without PCRaster and GDAL;
each command imports what it needs when it runs.
"""

from pathlib import Path
from typing import Annotated

import typer

app = typer.Typer(
    help="Prepare model inputs: inspect and convert rasters, build series, interpolate stations.",
    no_args_is_help=True,
    context_settings={"help_option_names": ["-h", "--help"]},
)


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
        valid_count, value_range = data.statistics()
        print(f"File: {data.source}")
        print(f"Size: {data.cols} columns x {data.rows} rows")
        print(f"Cell: {data.cell_size} (west {data.west}, north {data.north})")
        print(f"Rotated: {'yes' if data.is_rotated else 'no'}")
        print(f"Type: {data.array.dtype}")
        print(f"No-data value: {data.nodata}")
        print(f"Valid cells: {valid_count} of {data.rows * data.cols}")
        if value_range is not None:
            print(f"Range: {value_range[0]} to {value_range[1]}")
        print(f"Projection: {data.projection or 'none'}")

    _run(operation)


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
) -> None:
    """Convert GeoTIFF files to PCRaster maps."""
    from .._deps import require_runtime_deps

    require_runtime_deps()
    from ._io import AllNoDataPolicy, ValueScale
    from .conversions import tif2map

    for path in _run(
        lambda: tif2map(inputs, output_dir, ValueScale(value_scale), AllNoDataPolicy(all_nodata))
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
    from .kriging_series import CoordinatesType, NegativePolicy, StationsFormat, krige_file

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


def _run(operation):
    """Run a tool, turning its input errors into a clean exit."""
    import logging

    from ._io import PreprocessingError

    try:
        return operation()
    except (PreprocessingError, FileNotFoundError, NotADirectoryError, ValueError) as e:
        logging.getLogger(__name__).critical("%s", e)
        raise typer.Exit(code=1) from e
