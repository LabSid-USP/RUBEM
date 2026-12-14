"""Terrain slope of the DEM in percent, the ``S`` of equation S9.

PCRaster's ``slope`` returns the rise over the run in the unit of the map
(0.12 for a slope of 12 %) and needs horizontal and vertical distances in the
same unit. S9 takes ``S`` in percent, so the ratio is multiplied by 100. A
grid in metres keeps PCRaster's ``slope``. A grid in degrees has cells of
different lengths in metres along x and y, and the length along x changes
with the latitude, which PCRaster's single cell length cannot represent: its
slope is computed here with the same third-order finite difference (Horn) and
the same treatment of missing neighbours, with the lengths of a degree of the
WGS 84 ellipsoid at the latitude of each row.
"""

from __future__ import annotations

import numpy as np
import pcraster as pcr

from .validation.dem_units import DemUnits

_NEIGHBOURS = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


def metres_per_degree(latitude: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Length in metres of a degree of longitude and of latitude on WGS 84.

    :param latitude: Latitudes in degrees.
    :return: The lengths along a parallel (x) and along a meridian (y).
    """
    phi = np.radians(np.asarray(latitude, dtype=np.float64))
    along_x = 111412.84 * np.cos(phi) - 93.5 * np.cos(3 * phi) + 0.118 * np.cos(5 * phi)
    along_y = 111132.954 - 559.822 * np.cos(2 * phi) + 1.175 * np.cos(4 * phi)
    return along_x, along_y


def _filled_window(z: np.ndarray) -> np.ndarray:
    """The grid padded by one cell, missing cells replaced as PCRaster does.

    PCRaster's slope (``CalcDeltaXY`` of ``calc/delta.c``) reads a neighbour
    that is missing or outside the map as the mean of the valid cells of its
    own 3x3 window.
    """
    padded = np.pad(z, 2, constant_values=np.nan)
    valid = ~np.isnan(padded)
    values = np.where(valid, padded, 0.0)
    total = np.zeros_like(padded)
    count = np.zeros_like(padded)
    rows, cols = padded.shape
    for di, dj in _NEIGHBOURS:
        source = (slice(max(di, 0), rows + min(di, 0)), slice(max(dj, 0), cols + min(dj, 0)))
        target = (slice(max(-di, 0), rows + min(-di, 0)), slice(max(-dj, 0), cols + min(-dj, 0)))
        total[target] += values[source]
        count[target] += valid[source]
    with np.errstate(invalid="ignore", divide="ignore"):
        filled = np.where(valid, padded, total / count)
    return filled[1:-1, 1:-1]


def horn_slope(z: np.ndarray, dx: np.ndarray, dy: np.ndarray) -> np.ndarray:
    """Rise over run by the third-order finite difference, with spacing per row.

    :param z: Elevations, NaN where missing.
    :param dx: Cell length along x of each row, in the unit of ``z``.
    :param dy: Cell length along y of each row, in the unit of ``z``.
    :return: The slope as a ratio, NaN where ``z`` is missing.
    """
    z = np.asarray(z, dtype=np.float64)
    window = _filled_window(z)
    rows, cols = z.shape

    def at(di: int, dj: int) -> np.ndarray:
        return window[1 + di : 1 + di + rows, 1 + dj : 1 + dj + cols]

    east = at(-1, 1) + 2 * at(0, 1) + at(1, 1)
    west = at(-1, -1) + 2 * at(0, -1) + at(1, -1)
    south = at(1, -1) + 2 * at(1, 0) + at(1, 1)
    north = at(-1, -1) + 2 * at(-1, 0) + at(-1, 1)
    dz_dx = (east - west) / (8 * np.asarray(dx, dtype=np.float64)[:, None])
    dz_dy = (south - north) / (8 * np.asarray(dy, dtype=np.float64)[:, None])
    return np.where(np.isnan(z), np.nan, np.hypot(dz_dx, dz_dy))


def slope_percent(dem, units: DemUnits, transformation) -> pcr.Field:
    """Terrain slope of the DEM in percent, for equation S9.

    :param dem: The DEM, elevations in metres, on the current clone.
    :param units: The horizontal unit of the grid
        (:func:`~rubem.validation.dem_units.dem_horizontal_units`).
    :param transformation: The six affine components of the grid (GDAL order).
    :return: A scalar field of the slope in percent.
    """
    if not units.degrees:
        return 100 * pcr.slope(dem) / units.metres_per_unit
    _, width, _, y0, _, height = transformation
    # A grid in another angular unit, such as the grad, is converted to degrees first.
    step = units.degrees_per_unit
    z = pcr.pcr2numpy(dem, np.nan).astype(np.float64)
    latitude = (y0 + (np.arange(z.shape[0]) + 0.5) * height) * step
    along_x, along_y = metres_per_degree(latitude)
    ratio = horn_slope(z, abs(width) * step * along_x, abs(height) * step * along_y)
    # A slope is never negative, so -1 cannot be a value.
    missing = -1.0
    return pcr.numpy2pcr(pcr.Scalar, np.where(np.isnan(ratio), missing, 100 * ratio), missing)
