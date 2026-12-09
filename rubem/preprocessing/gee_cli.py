"""Earth Engine command group. Import scientific and optional dependencies at execution time."""

from pathlib import Path
from typing import Annotated

import typer

from .._deps import require_runtime_deps

app = typer.Typer(help="Download Earth Engine inputs on the model grid.", no_args_is_help=True)


@app.callback()
def options(
    ctx: typer.Context,
    project: Annotated[
        str | None, typer.Option(help="Required registered Earth Engine project.")
    ] = None,
    clone: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="Required model clone; only cells with value 1 receive values.",
        ),
    ] = None,
    output_dir: Annotated[
        Path | None, typer.Option("--output-dir", "-o", help="Required new series directory.")
    ] = None,
    georeference: Annotated[
        Path | None, typer.Option(exists=True, dir_okay=False, help="Same-grid raster with a CRS.")
    ] = None,
    area: Annotated[
        Path | None, typer.Option(exists=True, dir_okay=False, help="Study area polygon file.")
    ] = None,
    start: Annotated[str | None, typer.Option(help="First month, inclusive (YYYY-MM-01).")] = None,
    end: Annotated[
        str | None, typer.Option(help="First month after the series (YYYY-MM-01).")
    ] = None,
    prefix: Annotated[str | None, typer.Option(help="Output filename prefix.")] = None,
    output_format: Annotated[str, typer.Option("--format", help="tif or map.")] = "tif",
    first_step: Annotated[int, typer.Option(min=1, help="First series member number.")] = 1,
):
    """Set grid and output options before the variable name."""
    ctx.obj = {
        "project": project,
        "clone": clone,
        "output_dir": output_dir,
        "georeference": georeference,
        "area": area,
        "start": start,
        "end": end,
        "prefix": prefix,
        "output_format": output_format,
        "first_step": first_step,
    }


def _download(ctx: typer.Context, variable: str, **selection):
    for name in ("project", "clone", "output_dir"):
        if not ctx.obj[name]:
            raise typer.BadParameter(
                f"Missing --{name.replace('_', '-')} before the variable name."
            )
    require_runtime_deps()
    from .cli import _run
    from .gee import download

    for path in _run(lambda: download(variable, **ctx.obj, **selection)):
        typer.echo(path)


@app.command()
def ndvi(ctx: typer.Context, source: str = "modis", statistic: str | None = None):
    """Monthly NDVI from modis or sentinel-2, with a selectable monthly statistic."""
    _download(ctx, "ndvi", source=source, statistic=statistic)


@app.command()
def precipitation(ctx: typer.Context, source: str = "chirps"):
    """Monthly precipitation totals from chirps or br-dwgd."""
    _download(ctx, "precipitation", source=source)


@app.command("rainy-days")
def rainy_days(
    ctx: typer.Context,
    source: str = "chirps",
    threshold: Annotated[
        float,
        typer.Option(help="Positive rainfall threshold for a rainy day (mm/day)."),
    ] = 0.1,
):
    """Count days at or above the threshold and summarize them by calendar month."""
    _download(ctx, "rainy-days", source=source, threshold=threshold)


@app.command()
def pet(ctx: typer.Context):
    """Monthly TerraClimate potential evapotranspiration."""
    _download(ctx, "pet")


@app.command("relative-humidity")
def relative_humidity(ctx: typer.Context, source: str = "fldas"):
    """Monthly relative humidity in percent from fldas or br-dwgd."""
    _download(ctx, "relative-humidity", source=source)


@app.command()
def wind(ctx: typer.Context, source: str = "era5-land"):
    """Monthly 2 m wind speed from era5-land (adjusted from 10 m) or br-dwgd."""
    _download(ctx, "wind", source=source)


@app.command()
def dem(ctx: typer.Context, source: str = "srtm"):
    """Static elevation from srtm or glo30."""
    _download(ctx, "dem", source=source)


@app.command()
def soil(ctx: typer.Context, asset: Annotated[str, typer.Option(help="Readable soil image ID.")]):
    """Download one single-band soil property image."""
    _download(ctx, "soil", asset=asset)
