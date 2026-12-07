"""Checks of the channel routing rasters.

The channel is the cells where the width raster has a value greater than
zero. In every channel cell the kinematic wave needs a positive slope and a
Manning n: alpha = (n P^(2/3) / sqrt(S))^beta is infinite with S = 0 and
undefined without n. A raster that does not meet this is not corrected here:
the problem is blocking and says how many cells fail and where the first one
is, so that the data is corrected at its source.

The connection of the channel network to the outlet depends on the LDD, which
may be generated from the DEM at the start of the run; it is therefore checked
by the model when it reads the LDD, not here.
"""

from __future__ import annotations

import logging
import math

import numpy as np
from osgeo import gdal

from ..configuration._problems import Problem
from ..configuration.channel_routing import ChannelRouting
from ..configuration.output_raster_base import read_raster_geometry
from .lookup_tables import LookupTableError, read_lookup_table

logger = logging.getLogger(__name__)

_IMPLICATION = "The kinematic wave cannot be computed in these channel cells."


def _read(path: str) -> np.ndarray:
    """The first band of the raster as float64, with ``nan`` in place of NoData."""
    gdal.UseExceptions()
    dataset = gdal.OpenEx(path, gdal.GA_ReadOnly)
    try:
        band = dataset.GetRasterBand(1)
        values = band.ReadAsArray().astype(np.float64)
        no_data = band.GetNoDataValue()
    finally:
        dataset = None
    if no_data is not None:
        values[values == no_data] = np.nan
    return values


def _first_cell(mask: np.ndarray) -> str:
    row, col = (int(index[0]) for index in np.nonzero(mask))
    return f"row {row}, column {col}"


def _covers(key: str, value: float) -> bool:
    """Whether the key of a PCRaster table (a number or an interval) contains ``value``."""
    if key[0] not in "[<":
        return float(key) == value
    low_text, high_text = (part.strip() for part in key[1:-1].split(","))
    if low_text:
        low = float(low_text)
        if value < low or (key[0] == "<" and value == low):
            return False
    if high_text:
        high = float(high_text)
        if value > high or (key[-1] == ">" and value == high):
            return False
    return True


def check_channel_routing(routing: ChannelRouting, clone: str) -> list[Problem]:
    """Check the rasters and the table of the channel routing.

    :param routing: The channel routing inputs.
    :param clone: The clone raster, whose grid the channel rasters must share.

    :return: The problems found, all blocking.
    """
    problems = []
    rasters = (routing.width, routing.manning_classes, routing.slope)
    try:
        clone_geometry = read_raster_geometry(clone)[:3]
    except (FileNotFoundError, RuntimeError, ValueError):
        # The clone is checked with the other rasters; without it there is nothing to compare.
        return problems
    for path in rasters:
        try:
            geometry = read_raster_geometry(path)[:3]
        except (FileNotFoundError, RuntimeError, ValueError) as error:
            problems.append(
                Problem(
                    description="Channel routing raster cannot be read.",
                    reason=str(error),
                    implication=_IMPLICATION,
                    file=path,
                    blocking=True,
                )
            )
            continue
        cols, rows, transform = geometry
        same = (cols, rows) == clone_geometry[:2] and all(
            abs(a - b) <= 1e-9 * max(1.0, abs(a)) for a, b in zip(transform, clone_geometry[2])
        )
        if not same:
            problems.append(
                Problem(
                    description="Channel routing raster does not share the clone grid.",
                    reason=(
                        f"{cols} x {rows} cells with transform {transform}; the clone has "
                        f"{clone_geometry[0]} x {clone_geometry[1]} cells with transform "
                        f"{clone_geometry[2]}."
                    ),
                    implication=_IMPLICATION,
                    file=path,
                    blocking=True,
                )
            )
    if problems:
        return problems

    width = _read(routing.width)
    channel = np.isfinite(width) & (width > 0)
    if not channel.any():
        return [
            Problem(
                description="Channel routing has no channel cell.",
                reason="The width raster has no cell with a value greater than zero.",
                implication="There is no channel to route the discharge along.",
                file=routing.width,
                blocking=True,
            )
        ]
    logger.info("Channel routing: %d channel cells.", int(channel.sum()))

    slope = _read(routing.slope)
    bad_slope = channel & ~(np.isfinite(slope) & (slope > 0))
    if bad_slope.any():
        problems.append(
            Problem(
                description="Channel slope is not positive in every channel cell.",
                reason=(
                    f"{int(bad_slope.sum())} channel cell(s) have a slope that is zero, "
                    f"negative or missing (first at {_first_cell(bad_slope)}); the kinematic "
                    "wave needs S > 0 [m/m]."
                ),
                implication=_IMPLICATION,
                file=routing.slope,
                blocking=True,
            )
        )

    classes = _read(routing.manning_classes)
    no_class = channel & ~np.isfinite(classes)
    if no_class.any():
        problems.append(
            Problem(
                description="Manning class is missing in channel cells.",
                reason=(
                    f"{int(no_class.sum())} channel cell(s) have no Manning class (first at "
                    f"{_first_cell(no_class)})."
                ),
                implication=_IMPLICATION,
                file=routing.manning_classes,
                blocking=True,
            )
        )

    try:
        rows = read_lookup_table(routing.manning_table)
    except (OSError, LookupTableError) as error:
        problems.append(
            Problem(
                description="Channel Manning table cannot be read.",
                reason=str(error),
                implication=_IMPLICATION,
                file=routing.manning_table,
                blocking=True,
            )
        )
        return problems

    invalid = [keys[0] for keys, value in rows if not (math.isfinite(value) and value > 0)]
    if invalid:
        problems.append(
            Problem(
                description="Channel Manning table has values that are not positive.",
                reason=f"Class(es) {invalid} have a Manning n that is not greater than zero.",
                implication=_IMPLICATION,
                file=routing.manning_table,
                blocking=True,
            )
        )
    used = sorted({float(value) for value in classes[channel & np.isfinite(classes)]})
    missing = [value for value in used if not any(_covers(keys[0], value) for keys, _ in rows)]
    if missing:
        listed = [int(value) if value.is_integer() else value for value in missing]
        problems.append(
            Problem(
                description="Channel Manning table does not cover every channel class.",
                reason=f"Class(es) {listed} of the channel cells are not in the table.",
                implication=_IMPLICATION,
                file=routing.manning_table,
                blocking=True,
            )
        )
    return problems
