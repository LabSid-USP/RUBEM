"""Méllo Júnior et al. (2023), equations 2, 3, 7, 10–13 and Table 1, pp. 3–7.

https://files.abrhidro.org.br/Eventos/Trabalhos/191/XXV-SBRH0231-1-0-20230801-182105.pdf
"""

import numpy as np
import pytest

from rubem.preprocessing.land_cover_model import Triangle, classify, projected_ndvi

pytestmark = [pytest.mark.unit, pytest.mark.paper]


@pytest.fixture
def table_one():
    # The published (ID, a, b, c) columns retain three decimal places.
    return [
        Triangle(3, 0.635, 0.782, 0.880),
        Triangle(4, 0.282, 0.655, 0.782),
        Triangle(5, 0.577, 0.723, 0.819),
        Triangle(9, 0.656, 0.796, 0.923),
        Triangle(11, 0.498, 0.645, 0.760),
        Triangle(12, 0.402, 0.624, 0.818),
        Triangle(13, 0.395, 0.541, 0.691),
        Triangle(15, 0.412, 0.660, 0.840),
        Triangle(20, 0.239, 0.591, 0.857),
        Triangle(21, 0.457, 0.678, 0.837),
        Triangle(23, -0.020, 0.327, 0.749),
        Triangle(24, 0.303, 0.437, 0.567),
        Triangle(25, 0.035, 0.509, 0.895),
        Triangle(29, 0.561, 0.705, 0.820),
        Triangle(30, 0.252, 0.487, 0.688),
        Triangle(31, 0.052, 0.330, 0.596),
        Triangle(32, 0.269, 0.425, 0.618),
        Triangle(33, 0.129, 0.336, 0.613),
        Triangle(39, 0.118, 0.604, 1.000),
        Triangle(41, 0.308, 0.608, 0.818),
        Triangle(46, 0.460, 0.722, 0.882),
        Triangle(47, 0.410, 0.667, 0.865),
        Triangle(48, 0.337, 0.663, 0.872),
        Triangle(49, 0.657, 0.770, 0.847),
    ]


def test_table_one_worked_example(table_one):
    degrees = np.array([triangle.membership(0.65) for triangle in table_one])
    assert np.count_nonzero(degrees) == 18
    assert table_one[degrees.argmax()].class_id == 4
    assert degrees.sum() == pytest.approx(12.2786, abs=0.02)
    assert np.average(degrees, weights=degrees) == pytest.approx(0.80544, abs=0.001)
    np.testing.assert_array_equal(classify([[0.65]], table_one), [[9]])


@pytest.mark.parametrize(
    ("tolerance", "expected"),
    [({"percent": -20}, 0.8), ({"percent": 20}, 0.7), ({"absolute": 12}, 0.4)],
)
def test_usle_projection_by_hand(tolerance, expected):
    # C_base = (1 - 0.5)/2 = 0.25, W_base = 10 * 0.5 * 4 * 0.25 = 5.
    # T is 4, 6 or 12. Dividing by 20 * 0.5 * 4 = 40 gives CP = 0.1, 0.15 or 0.3.
    result = projected_ndvi([[0.5]], 10, 20, 0.5, 4, **tolerance)
    np.testing.assert_allclose(result, [[expected]])
