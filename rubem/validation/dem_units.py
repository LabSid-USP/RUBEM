"""Horizontal unit of the DEM, which the slope of equation S9 is measured in.

S9 of the supplementary document of the paper takes the terrain slope ``S``
in percent of a rise over a horizontal distance in metres, as WetSpass-M,
where the equation comes from, does. The DEM elevations are in metres, so the
horizontal unit of the grid decides how the slope is computed:

* a geographic coordinate reference system: the grid is in its angular unit
  (degrees, or another unit such as the grad, converted to degrees) and the
  slope is converted to metres with the length of a degree at the latitude of
  each row;
* a projected or local system: the grid is in its linear unit, converted to
  metres by the factor of that unit (1 for the metre);
* no coordinate reference system (a PCRaster map carries none, and neither the
  clone, the georeference raster nor the DEM supplies one): the grid is assumed
  to be in degrees, the case of every published dataset, unless its
  coordinates cannot be longitudes and latitudes (in either the ±180° or the
  0–360° convention), in which case it is taken to be in metres. A grid whose
  coordinates can be longitudes and latitudes but whose cell size also equals
  the declared grid size in metres is ambiguous: the unit is not assumed and
  the validation stops, asking for the coordinate reference system.

Every other case but a projected system in metres is reported to the user as a
warning that does not stop the run. When the system is known, the warning
recommends a DEM in a projected system in metres; when it is not, it asks for
the coordinate reference system that makes the unit explicit.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from osgeo import osr

from ..configuration._problems import Problem
from .grid_cell_size import TOLERANCE

Basis = Literal["crs", "assumed", "ambiguous", "coordinates"]

_RECOMMENDATION = (
    " The recommended input is a DEM in a projected coordinate reference system in metres."
)


@dataclass(frozen=True)
class DemUnits:
    """How the horizontal distances of the DEM grid are turned into metres.

    :param degrees: Whether the grid is in degrees of longitude and latitude.
    :param metres_per_unit: Metres in one unit of a grid that is not in
        degrees (1 for the metre).
    :param basis: ``"crs"`` when a coordinate reference system says so,
        ``"assumed"`` for the default of a grid without one, ``"ambiguous"`` for
        a grid without one that can be in degrees or in metres (the validation
        stops; without validation the default, degrees, is kept),
        ``"coordinates"`` for a grid without one whose coordinates cannot be
        degrees.
    :param unit: Name of the unit, for the messages.
    :param degrees_per_unit: Degrees in one unit of a grid in an angular unit
        (1 for the degree, 0.9 for the grad).
    :param local: Whether the coordinate reference system is a local one, not
        tied to the Earth.
    """

    degrees: bool
    metres_per_unit: float
    basis: Basis
    unit: str
    degrees_per_unit: float = 1.0
    local: bool = False

    @property
    def ambiguity(self) -> str:
        """Why a grid without a coordinate reference system can be in either unit."""
        return (
            "The DEM grid has no coordinate reference system; its coordinates can be "
            "longitudes and latitudes, and its cell size equals the declared grid size "
            "in metres, so it can be in degrees or in metres."
        )

    @property
    def message(self) -> str:
        """What was identified and what the slope computation does with it."""
        if self.degrees:
            if self.basis == "ambiguous":
                found = f"{self.ambiguity} It is taken to be in degrees, the default"
            elif self.basis != "crs":
                found = (
                    "The DEM grid has no coordinate reference system and is assumed to be "
                    "in degrees, the default"
                )
            elif self.degrees_per_unit == 1.0:
                found = "The DEM grid is in degrees (geographic coordinate reference system)"
            else:
                found = (
                    f"The DEM grid is in {self.unit} (geographic coordinate reference system), "
                    f"{self.degrees_per_unit:.12g} degree each"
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
        if self.local:
            where = f"The DEM grid has a local coordinate reference system in {self.unit}"
        elif self.metres_per_unit == 1.0:
            return "The DEM grid is in metres; the slope is not converted."
        else:
            where = f"The DEM grid is in {self.unit}"
        if self.metres_per_unit == 1.0:
            return f"{where}; the slope is not converted."
        return (
            f"{where} ({self.metres_per_unit} m); the slope is converted to metres by that factor."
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
    """Whether every corner of the grid is a valid longitude and latitude.

    Longitudes are accepted in either the ±180° or the 0–360° convention. The
    bounded comparisons are false for NaN and infinite values.
    """
    x0, width, _, y0, _, height = transformation
    xs = (x0, x0 + cols * width)
    ys = (y0, y0 + rows * height)
    longitude_ok = all(-180 <= v <= 180 for v in xs) or all(0 <= v <= 360 for v in xs)
    return longitude_ok and all(-90 <= v <= 90 for v in ys)


def _matches_grid_size(transformation, grid_size: float | None) -> bool:
    """Whether both cell dimensions equal the declared grid size in metres."""
    if grid_size is None or not math.isfinite(grid_size) or grid_size <= 0:
        return False
    return all(
        abs(abs(float(transformation[i])) - grid_size) / grid_size <= TOLERANCE for i in (1, 5)
    )


def dem_horizontal_units(
    crs_wkt: str | None, transformation, cols: int, rows: int, *, grid_size: float | None = None
) -> DemUnits:
    """Identify the horizontal unit of the DEM grid.

    :param crs_wkt: The reference coordinate reference system as WKT, if any
        (see :func:`~rubem.configuration.output_raster_base.reference_crs`).
    :param transformation: The six affine components of the grid (GDAL order).
    :param cols: Number of columns of the grid.
    :param rows: Number of rows of the grid.
    :param grid_size: The declared cell size in metres. A grid without a
        coordinate reference system whose coordinates can be degrees and whose
        cell size equals it is ambiguous.
    """
    reference = _spatial_reference(crs_wkt)
    if reference is not None:
        if reference.IsGeographic():
            # GDAL gives the angular unit in radians.
            step = math.degrees(float(reference.GetAngularUnits()))
            if math.isfinite(step) and step > 0:
                name = reference.GetAngularUnitsName() or "degree"
                return DemUnits(True, 1.0, "crs", name, degrees_per_unit=step)
        elif reference.IsProjected() or reference.IsLocal():
            factor = float(reference.GetLinearUnits())
            if math.isfinite(factor) and factor > 0:
                name = reference.GetLinearUnitsName() or "unit"
                local = not reference.IsProjected()
                return DemUnits(False, factor, "crs", name, local=local)
    if _could_be_degrees(transformation, cols, rows):
        if _matches_grid_size(transformation, grid_size):
            return DemUnits(True, 1.0, "ambiguous", "degree")
        return DemUnits(True, 1.0, "assumed", "degree")
    return DemUnits(False, 1.0, "coordinates", "metre")


def check_dem_units(units: DemUnits, file) -> Problem | None:
    """The warning that tells the user how the slope of the DEM is computed.

    :return: ``None`` for a grid in metres identified by a projected coordinate
        reference system; a blocking :class:`Problem` for an ambiguous grid
        without one; a non-blocking :class:`Problem` otherwise.
    """
    if units.basis == "ambiguous":
        return Problem(
            description="Horizontal unit of the DEM is ambiguous.",
            reason=units.ambiguity,
            implication=(
                "The slope of equation S9 needs the horizontal distance in metres, and "
                "the two units give very different slopes. Supply the coordinate "
                "reference system of the DEM, for example a GeoTIFF georeference raster, "
                "to make the unit explicit."
            ),
            file=str(file),
            blocking=True,
        )
    known = units.basis == "crs"
    if known and not units.degrees and not units.local and units.metres_per_unit == 1.0:
        return None
    implication = (
        "The slope of equation S9 is computed in percent of a rise over a horizontal "
        "distance in metres."
    )
    if not known:
        implication += (
            " Supply the coordinate reference system of the DEM, for example a GeoTIFF "
            "georeference raster, to make the unit explicit."
        )
    else:
        if units.degrees:
            implication += (
                " The length of a degree is that of the WGS 84 ellipsoid at the centre of each row."
            )
        elif units.local:
            implication += (
                " A local system is not tied to the Earth; its unit is taken as declared."
            )
        implication += _RECOMMENDATION
    return Problem(
        description="Horizontal unit of the DEM identified for the slope.",
        reason=units.message,
        implication=implication,
        file=str(file),
        blocking=False,
    )
