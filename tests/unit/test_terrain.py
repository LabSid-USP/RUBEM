import numpy as np
import pcraster as pcr
import pytest

from rubem.terrain import horn_slope, metres_per_degree, slope_percent
from rubem.validation.dem_units import DemUnits

pytestmark = pytest.mark.unit

METRES = DemUnits(False, 1.0, "crs", "metre")
DEGREES = DemUnits(True, 1.0, "crs", "degree")


def _field(values):
    array = np.asarray(values, dtype=np.float32)
    return pcr.numpy2pcr(pcr.Scalar, np.nan_to_num(array, nan=-9999.0), -9999.0)


def _array(field):
    return pcr.pcr2numpy(field, np.nan)


def test_the_degree_lengths_are_those_of_the_wgs84_ellipsoid():
    # The closed forms on the ellipsoid: the radius of the parallel and the
    # meridian radius of curvature, times pi / 180.
    a, e2 = 6378137.0, 0.00669437999014
    latitude = np.array([0.0, -10.0, -25.5, 45.0, 70.0])
    phi = np.radians(latitude)
    w = np.sqrt(1 - e2 * np.sin(phi) ** 2)
    parallel = np.pi * a * np.cos(phi) / (180 * w)
    meridian = np.pi * a * (1 - e2) / (180 * w**3)

    along_x, along_y = metres_per_degree(latitude)

    np.testing.assert_allclose(along_x, parallel, atol=1.0)
    np.testing.assert_allclose(along_y, meridian, atol=1.0)


def test_the_own_slope_is_pcraster_slope_on_a_square_grid_with_gaps():
    rng = np.random.default_rng(413)
    dem = rng.uniform(0, 50, (9, 11))
    dem[3, 4] = dem[0, 0] = dem[8, 10] = dem[6, 8] = np.nan
    pcr.setclone(9, 11, 30.0, 0.0, 0.0)

    expected = _array(pcr.slope(_field(dem)))
    computed = horn_slope(dem, np.full(9, 30.0), np.full(9, 30.0))

    np.testing.assert_array_equal(np.isnan(computed), np.isnan(expected))
    np.testing.assert_allclose(computed, expected, rtol=1e-6)


def test_a_ten_percent_ramp_in_metres_gives_ten():
    # 30 m cells rising 3 m eastwards: a 10 % slope.
    pcr.setclone(5, 5, 30.0, 0.0, 0.0)
    ramp = np.tile(np.arange(5, dtype=np.float64) * 3.0, (5, 1))

    slope = _array(slope_percent(_field(ramp), METRES, (0.0, 30.0, 0.0, 0.0, 0.0, -30.0)))

    np.testing.assert_allclose(slope[1:-1, 1:-1], 10.0, rtol=1e-6)
    interior = slope[1:-1, 1:-1]
    np.testing.assert_allclose(interior / (10 + interior), 0.5, rtol=1e-6)


def test_a_grid_in_feet_is_converted_by_its_factor():
    pcr.setclone(5, 5, 100.0, 0.0, 0.0)
    ramp = np.tile(np.arange(5, dtype=np.float64) * 3.048, (5, 1))
    feet = DemUnits(False, 0.3048, "crs", "foot")

    slope = _array(slope_percent(_field(ramp), feet, (0.0, 100.0, 0.0, 0.0, 0.0, -100.0)))

    # 3.048 m over 100 ft (30.48 m) is 10 %.
    np.testing.assert_allclose(slope[1:-1, 1:-1], 10.0, rtol=1e-6)


def test_a_ramp_in_degrees_is_measured_in_metres_at_the_latitude_of_each_row():
    # 1/216 degree cells near 25.5 S, rising 4.65 m per cell eastwards.
    cell = 1 / 216
    rows, cols = 7, 6
    transformation = (-49.69, cell, 0.0, -25.2259, 0.0, -cell)
    pcr.setclone(rows, cols, cell, -49.69, -25.2259)
    ramp = np.tile(np.arange(cols, dtype=np.float64) * 4.65, (rows, 1))

    slope = _array(slope_percent(_field(ramp), DEGREES, transformation))

    latitude = -25.2259 - (np.arange(rows) + 0.5) * cell
    along_x, _ = metres_per_degree(latitude)
    expected = 100 * 4.65 / (cell * along_x)
    np.testing.assert_allclose(
        slope[1:-1, 1:-1], np.broadcast_to(expected[1:-1, None], (rows - 2, cols - 2)), rtol=1e-6
    )
    # About 1 %; PCRaster's slope of the same grid is 4.65 / (1/216), about 1004.
    assert 0.9 < float(np.nanmean(slope[1:-1, 1:-1])) < 1.1


def test_a_grid_in_grads_gives_the_slope_of_the_same_grid_in_degrees():
    # 0.001 grad is 0.0009 degree, and 50.0045 grads is 45.00405 degrees: the two
    # grids cover the same ground, so a ramp rising both ways has the same slope.
    rows, cols = 5, 5
    ramp = np.add.outer(np.arange(rows) * 7.0, np.arange(cols) * 5.0)
    grads = DemUnits(True, 1.0, "crs", "grad", degrees_per_unit=0.9)
    slopes = []
    for units, cell, top in [(grads, 0.001, 50.0045), (DEGREES, 0.0009, 45.00405)]:
        pcr.setclone(rows, cols, cell, 0.0, top)
        transformation = (0.0, cell, 0.0, top, 0.0, -cell)
        slopes.append(_array(slope_percent(_field(ramp), units, transformation)))

    np.testing.assert_allclose(slopes[0], slopes[1], rtol=1e-12)
    # Measured in degrees as if they were grads, the cells would be 10 % longer.
    assert 1.0 < float(np.mean(slopes[0][1:-1, 1:-1])) < 100.0


def test_a_ramp_without_a_system_has_the_same_slope_in_both_longitude_conventions():
    # The same 1/216 degree grid at 49.69 W, written as -49.69 and as 310.31.
    from rubem.validation.dem_units import dem_horizontal_units

    step = 1 / 216
    north = -25.5 + 1.5 * step
    ramp = np.tile([0.0, 4.655, 9.31], (3, 1))
    slopes = []
    for west in (-49.69, 310.31):
        transformation = (west, step, 0.0, north, 0.0, -step)
        pcr.setclone(3, 3, step, west, north)
        units = dem_horizontal_units(None, transformation, 3, 3)
        slopes.append(float(_array(slope_percent(_field(ramp), units, transformation))[1, 1]))

    np.testing.assert_allclose(slopes, [1.0, 1.0], atol=0.001)


def test_missing_cells_stay_missing_in_degrees():
    cell = 1 / 216
    pcr.setclone(4, 4, cell, -49.69, -25.2259)
    dem = np.arange(16, dtype=np.float64).reshape(4, 4)
    dem[1, 2] = np.nan

    slope = _array(slope_percent(_field(dem), DEGREES, (-49.69, cell, 0, -25.2259, 0, -cell)))

    assert np.isnan(slope[1, 2])
    assert np.isfinite(np.delete(slope.ravel(), 6)).all()
