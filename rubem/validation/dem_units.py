"""Horizontal unit of the DEM, which the slope of equation S9 is measured in.

S9 of the supplementary document of the paper takes the terrain slope ``S``
in percent of a rise over a horizontal distance in metres, as WetSpass-M,
where the equation comes from, does. The DEM elevations are in metres, so the
horizontal unit of the grid decides how the slope is computed:

* a geographic coordinate reference system: the grid is in degrees and the
  slope is converted to metres with the length of a degree at the latitude of
  each row;
* a projected (or local) system: the grid is in its linear unit, converted to
  metres by the factor of that unit (1 for the metre);
* no coordinate reference system (a PCRaster map carries none, and neither the
  clone, the georeference raster nor the DEM supplies one): the grid is assumed
  to be in degrees, the case of every published dataset, unless its
  coordinates cannot be longitudes and latitudes, in which case it is taken to
  be in metres.

Every case but a system in metres is reported to the user as a warning.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from osgeo import osr

from ..configuration._problems import Problem

Basis = Literal["crs", "assumed", "coordinates"]


@dataclass(frozen=True)
class DemUnits:
    """How the horizontal distances of the DEM grid are turned into metres.

    :param degrees: Whether the grid is in degrees of longitude and latitude.
    :param metres_per_unit: Metres in one unit of a grid that is not in
        degrees (1 for the metre).
    :param basis: ``"crs"`` when a coordinate reference system says so,
        ``"assumed"`` for the default of a grid without one, ``"coordinates"``
        for a grid without one whose coordinates cannot be degrees.
    :param unit: Name of the unit, for the messages.
    """

    degrees: bool
    metres_per_unit: float
    basis: Basis
    unit: str

    @property
    def message(self) -> str:
        """What was identified and what the slope computation does with it."""
        if self.degrees:
            found = (
                "The DEM grid is in degrees (geographic coordinate reference system)"
                if self.basis == "crs"
                else "The DEM grid has no coordinate reference system and is assumed to be "
                "in degrees, the default"
            )
            return (
                f"{found}; the slope is converted to metres with the length of a degree "
                "at the latitude of each row."
            )
        if self.basis == "coordinates":
            return (
                "The DEM grid has no coordinate reference system and its coordinates "
                "cannot be degrees, so it is taken to be in metres; the slope is not "
                "converted."
            )
        if self.metres_per_unit == 1.0:
            return "The DEM grid is in metres; the slope is not converted."
        return (
            f"The DEM grid is in {self.unit} ({self.metres_per_unit} m); the slope is "
            "converted to metres by that factor."
        )


def _spatial_reference(crs_wkt: str | None) -> osr.SpatialReference | None:
    if not crs_wkt:
        return None
    reference = osr.SpatialReference()
    try:
        # Without GDAL exceptions a bad WKT returns an error code; with them it raises.
        if reference.ImportFromWkt(crs_wkt) != 0:
            return None
    except RuntimeError:
        return None
    return reference


def _could_be_degrees(transformation, cols: int, rows: int) -> bool:
    """Whether every corner of the grid is a valid longitude and latitude."""
    x0, width, _, y0, _, height = transformation
    xs = (x0, x0 + cols * width)
    ys = (y0, y0 + rows * height)
    return all(math.isfinite(v) and -180 <= v <= 180 for v in xs) and all(
        math.isfinite(v) and -90 <= v <= 90 for v in ys
    )


def dem_horizontal_units(
    crs_wkt: str | None, transformation, cols: int, rows: int
) -> DemUnits:
    """Identify the horizontal unit of the DEM grid.

    :param crs_wkt: The reference coordinate reference system as WKT, if any
        (see :func:`~rubem.configuration.output_raster_base.reference_crs`).
    :param transformation: The six affine components of the grid (GDAL order).
    :param cols: Number of columns of the grid.
    :param rows: Number of rows of the grid.
    """
    reference = _spatial_reference(crs_wkt)
    if reference is not None:
        if reference.IsGeographic():
            return DemUnits(True, 1.0, "crs", reference.GetAngularUnitsName() or "degree")
        if reference.IsProjected() or reference.IsLocal():
            factor = float(reference.GetLinearUnits())
            if math.isfinite(factor) and factor > 0:
                name = reference.GetLinearUnitsName() or "unit"
                return DemUnits(False, 1.0 if factor == 1.0 else factor, "crs", name)
    if _could_be_degrees(transformation, cols, rows):
        return DemUnits(True, 1.0, "assumed", "degree")
    return DemUnits(False, 1.0, "coordinates", "metre")


def check_dem_units(units: DemUnits, file) -> Problem | None:
    """The warning that tells the user how the slope of the DEM is computed.

    :return: ``None`` for a grid in metres identified by its coordinate
        reference system; a non-blocking :class:`Problem` otherwise.
    """
    if units.basis == "crs" and not units.degrees and units.metres_per_unit == 1.0:
        return None
    return Problem(
        description="Horizontal unit of the DEM identified for the slope.",
        reason=units.message,
        implication=(
            "The slope of equation S9 is computed in percent of a rise over a horizontal "
            "distance in metres. Supply the coordinate reference system of the DEM, for "
            "example a GeoTIFF georeference raster, to make the unit explicit."
        ),
        file=str(file),
        blocking=False,
    )
