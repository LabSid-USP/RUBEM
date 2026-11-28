"""Missing observations are optional when reading the kriging station layouts."""

import numpy as np
import pytest

from rubem.preprocessing._io import PreprocessingError
from rubem.preprocessing.kriging_series import MAX_MISSING_CELLS, StationsFormat, read_stations

pytestmark = pytest.mark.unit

LONG_HEADER = "step;id;x;y;value\n"


@pytest.mark.parametrize(
    "layout,content",
    [
        (StationsFormat.MATRIX, "1;2;;2\n3;4;3;\n"),
        (StationsFormat.LONG, LONG_HEADER + "1;a;1;2;\n1;b;3;4;3\n2;a;1;2;2\n"),
    ],
)
def test_blanks_are_gaps_only_when_requested(tmp_path, layout, content):
    path = tmp_path / "stations.csv"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(PreprocessingError, match="non-numeric"):
        read_stations(path, layout)
    stations = read_stations(path, layout, allow_missing=True)
    np.testing.assert_equal(stations.values, [[np.nan, 3], [2, np.nan]])
    np.testing.assert_equal(stations.x, [1, 3])
    np.testing.assert_equal(stations.y, [2, 4])


def test_missing_long_steps_keep_their_calendar_position(tmp_path):
    path = tmp_path / "stations.csv"
    path.write_text(LONG_HEADER + "1;a;1;2;3\n3;b;3;4;6\n", encoding="utf-8")
    stations = read_stations(path, StationsFormat.LONG, allow_missing=True)
    assert stations.ids == ("a", "b")
    np.testing.assert_equal(stations.values, [[3, np.nan], [np.nan, np.nan], [np.nan, 6]])


@pytest.mark.parametrize(
    "layout,content,message",
    [
        (StationsFormat.MATRIX, ";2;3", "non-numeric"),
        (StationsFormat.MATRIX, "1;2;bad", "non-numeric"),
        (StationsFormat.MATRIX, "1;2;nan", "non-finite"),
        (StationsFormat.MATRIX, "1;2;inf", "non-finite"),
        (StationsFormat.MATRIX, "1;2;3;\n3;4;5", "different numbers of columns"),
        (StationsFormat.LONG, LONG_HEADER + "1;a;1;2;bad", "non-numeric"),
        (StationsFormat.LONG, LONG_HEADER + "1;a;;2;3", "non-numeric"),
        (StationsFormat.LONG, LONG_HEADER + "1;a;1;2;-inf", "non-finite"),
        (StationsFormat.LONG, LONG_HEADER + "1;a;inf;2;", "non-finite"),
        (StationsFormat.LONG, LONG_HEADER + "1;a;1;2;\n1;a;1;2;5", "appears twice"),
        (StationsFormat.LONG, LONG_HEADER + "1;a;1;2;\n2;a;9;9;5", "different coordinates"),
        (StationsFormat.LONG, LONG_HEADER + "2;a;1;2;3", "start at 1"),
        (
            StationsFormat.LONG,
            LONG_HEADER + f"1;a;1;2;3\n{MAX_MISSING_CELLS + 3};a;1;2;4",
            "missing cells",
        ),
    ],
)
def test_gap_support_still_rejects_invalid_input(tmp_path, layout, content, message):
    path = tmp_path / "stations.csv"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(PreprocessingError, match=message):
        read_stations(path, layout, allow_missing=True)
