import numpy as np
import pytest

from rubem.preprocessing.land_cover_model import Triangle, classify, projected_ndvi

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("triangle", "expected"),
    [
        (Triangle(1, -1, 0, 1), [0, 0.5, 1, 0.5, 0]),
        (Triangle(1, 0, 0, 1), [0, 0, 1, 0.5, 0]),
        (Triangle(1, -1, 0, 0), [0, 0.5, 1, 0, 0]),
        (Triangle(1, 0, 0, 0), [0, 0, 1, 0, 0]),
    ],
)
def test_membership_on_slopes_endpoints_and_peak(triangle, expected):
    np.testing.assert_array_equal(triangle.membership([-1, -0.5, 0, 0.5, 1]), expected)


@pytest.mark.parametrize("vertices", [(0.5, 0, 1), (0, np.nan, 1), (0, 0.5, np.inf)])
def test_unordered_or_nonfinite_triangle(vertices):
    with pytest.raises(ValueError, match="finite and ordered"):
        Triangle(1, *vertices)


def test_classification_preserves_shape_and_negative_ndvi():
    values = [[-0.5, -1, np.nan], [np.inf, 0.6, 1.1]]
    triangle = Triangle(12, -1, -0.5, 1.5)
    result = classify(values, [triangle])
    np.testing.assert_array_equal(result, [[12, np.nan, np.nan], [np.nan, 12, np.nan]])
    assert result.dtype == np.float64


def test_empty_classes_and_singleton():
    np.testing.assert_array_equal(classify([0.5], []), [np.nan])
    np.testing.assert_array_equal(classify([0.5, 0.51], [Triangle(9, 0.5, 0.5, 0.5)]), [9, np.nan])


def test_equidistant_peaks_choose_lower_id_in_either_order():
    # At NDVI = 0.125 only the first triangle contributes, with degree 0.5.
    classes = [Triangle(7, 0, 0.25, 0.5), Triangle(3, 0.5, 0.75, 1)]
    for order in (classes, reversed(classes)):
        np.testing.assert_array_equal(classify([0.125], order), [3])


@pytest.mark.parametrize("tolerance", [{"percent": 0}, {"absolute": 1}])
def test_only_inputs_used_in_each_mode_propagate_missing_values(tolerance):
    values = np.ones((5, 12))
    values[0, :3] = [-1.1, 1.1, np.nan]
    values[1, 3:5] = [-1, np.inf]
    values[2, 5:8] = [0, -1, np.nan]
    values[3, 8:10] = [0, np.inf]
    values[4, 10:] = [-1, np.nan]
    with np.errstate(all="raise"):
        result = projected_ndvi(*values, **tolerance)
    assert np.isnan(result[5:]).all()
    if "percent" in tolerance:
        assert np.isnan(result[:5]).all()
    else:
        np.testing.assert_array_equal(result[:5], [-1] * 5)


def test_absolute_projection_without_base_rasters():
    assert projected_ndvi(None, None, 20, 0.5, 4, absolute=12) == pytest.approx(0.4)
    with pytest.raises(ValueError, match="requires --base-ndvi"):
        projected_ndvi(None, None, 20, 0.5, 4, percent=20)


def test_duplicate_class_ids_are_ambiguous():
    with pytest.raises(ValueError, match="one triangle"):
        classify(0.5, [Triangle(9, 0, 0.5, 1)] * 2)


def test_zero_base_erosivity_and_full_reduction():
    np.testing.assert_array_equal(projected_ndvi([-1, 1], [0, 1], 1, 1, 1, percent=-100), [1, 1])
    np.testing.assert_array_equal(projected_ndvi([-1, 1], 0, 1, 1, 1, percent=20), [1, 1])


def test_absolute_tolerance_keeps_negative_ndvi_and_flags_excess_soil_loss(caplog):
    result = projected_ndvi(0.4, 1, 1, [4, 2, 1], 1, absolute=2)
    np.testing.assert_array_equal(result, [0, -1, np.nan])
    assert "outside [0, 1] in 1 cell" in caplog.text


@pytest.mark.parametrize(
    "tolerance",
    [
        {},
        {"percent": 2, "absolute": 0},
        {"percent": -101},
        {"percent": np.inf},
        {"absolute": -1},
        {"absolute": np.nan},
        {"absolute": [1, 2]},
    ],
)
def test_invalid_tolerance(tolerance):
    with pytest.raises(ValueError):
        projected_ndvi(0, 1, 1, 1, 1, **tolerance)
