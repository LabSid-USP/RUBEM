import numpy as np
import pytest

from rubem.configuration.channel_routing import ChannelRouting
from rubem.validation.channel_routing import check_channel_routing
from tests.helpers.synthetic import (
    CHANNEL_ROW,
    COLS,
    MISSING,
    ROWS,
    write_synthetic_channel,
    write_synthetic_dataset,
)


def _channel(value):
    array = np.full((ROWS, COLS), MISSING)
    array[CHANNEL_ROW, :] = value
    return array


@pytest.fixture(name="clone")
def clone_fixture(tmp_path):
    return write_synthetic_dataset(str(tmp_path))["RASTERS"]["clone"]


def _check(tmp_path, clone, **maps):
    routing = ChannelRouting(**write_synthetic_channel(tmp_path, **maps))
    return check_channel_routing(routing, clone)


class TestChannelRasters:
    @pytest.mark.unit
    def test_valid_rasters_have_no_problem(self, tmp_path, clone):
        assert _check(tmp_path, clone) == []

    @pytest.mark.unit
    @pytest.mark.parametrize("value", [0.0, -0.01, MISSING], ids=["zero", "negative", "missing"])
    def test_a_non_positive_channel_slope_blocks(self, tmp_path, clone, value):
        slope = _channel(0.01)
        slope[CHANNEL_ROW, 1] = value

        problems = _check(tmp_path, clone, slope=slope)

        assert [p.description for p in problems] == [
            "Channel slope is not positive in every channel cell."
        ]
        assert problems[0].blocking
        assert "1 channel cell(s)" in problems[0].reason
        assert f"row {CHANNEL_ROW}, column 1" in problems[0].reason

    @pytest.mark.unit
    def test_the_slope_outside_the_channel_is_not_checked(self, tmp_path, clone):
        slope = np.zeros((ROWS, COLS))
        slope[CHANNEL_ROW, :] = 0.01

        assert _check(tmp_path, clone, slope=slope) == []

    @pytest.mark.unit
    def test_a_missing_class_in_the_channel_blocks(self, tmp_path, clone):
        classes = _channel(1)
        classes[CHANNEL_ROW, 2] = MISSING

        problems = _check(tmp_path, clone, classes=classes)

        assert [p.description for p in problems] == ["Manning class is missing in channel cells."]
        assert problems[0].blocking

    @pytest.mark.unit
    def test_a_class_missing_from_the_table_blocks(self, tmp_path, clone):
        classes = _channel(1)
        classes[CHANNEL_ROW, 0] = 2

        problems = _check(tmp_path, clone, classes=classes)

        assert [p.description for p in problems] == [
            "Channel Manning table does not cover every channel class."
        ]
        assert "[2]" in problems[0].reason

    @pytest.mark.unit
    def test_an_interval_of_the_table_covers_the_class(self, tmp_path, clone):
        classes = _channel(2)

        assert _check(tmp_path, clone, classes=classes, table="[1,3] 0.03\n") == []

    @pytest.mark.unit
    @pytest.mark.parametrize("value", ["0", "-0.03"])
    def test_a_non_positive_n_blocks(self, tmp_path, clone, value):
        problems = _check(tmp_path, clone, table=f"1 {value}\n")

        assert [p.description for p in problems] == [
            "Channel Manning table has values that are not positive."
        ]

    @pytest.mark.unit
    def test_an_unreadable_table_blocks(self, tmp_path, clone):
        problems = _check(tmp_path, clone, table="1 a\n")

        assert [p.description for p in problems] == ["Channel Manning table cannot be read."]

    @pytest.mark.unit
    def test_no_channel_cell_blocks(self, tmp_path, clone):
        problems = _check(tmp_path, clone, width=np.full((ROWS, COLS), 0.0))

        assert [p.description for p in problems] == ["Channel routing has no channel cell."]
        assert problems[0].blocking

    @pytest.mark.unit
    def test_a_missing_raster_blocks(self, tmp_path, clone):
        section = write_synthetic_channel(tmp_path)
        section["slope"] = str(tmp_path / "does_not_exist.map")

        problems = check_channel_routing(ChannelRouting(**section), clone)

        assert [p.description for p in problems] == ["Channel routing raster cannot be read."]
        assert problems[0].blocking

    @pytest.mark.unit
    def test_a_raster_on_another_grid_blocks(self, tmp_path, clone):
        import pcraster as pcr

        section = write_synthetic_channel(tmp_path)
        pcr.setclone(2, 2, 500.0, 0.0, 1000.0)
        other = str(tmp_path / "other_grid.map")
        pcr.report(pcr.scalar(5.0), other)
        section["width"] = other

        problems = check_channel_routing(ChannelRouting(**section), clone)

        assert [p.description for p in problems] == [
            "Channel routing raster does not share the clone grid."
        ]


class TestCheckInTheConfiguration:
    @staticmethod
    def _document(tmp_path, **maps):
        from tests.helpers.synthetic import write_synthetic_daily_document

        document = write_synthetic_daily_document(str(tmp_path))
        document["channel_routing"] = write_synthetic_channel(tmp_path, **maps)
        return document

    @pytest.mark.unit
    def test_valid_rasters_load_without_a_channel_problem(self, tmp_path):
        from rubem.configuration.model_configuration import ModelConfiguration

        loaded = ModelConfiguration(self._document(tmp_path))

        assert [p for p in loaded.problems if "Channel" in p.description] == []

    @pytest.mark.unit
    def test_a_zero_slope_blocks_the_load(self, tmp_path):
        from rubem.configuration._problems import ConfigurationError
        from rubem.configuration.model_configuration import ModelConfiguration

        slope = _channel(0.01)
        slope[CHANNEL_ROW, 0] = 0.0

        with pytest.raises(ConfigurationError, match="Channel slope is not positive"):
            ModelConfiguration(self._document(tmp_path, slope=slope))

    @pytest.mark.unit
    def test_without_validation_the_rasters_are_not_checked(self, tmp_path):
        from rubem.configuration.model_configuration import ModelConfiguration

        slope = _channel(0.01)
        slope[CHANNEL_ROW, 0] = 0.0

        loaded = ModelConfiguration(self._document(tmp_path, slope=slope), validate_input=False)

        assert loaded.channel_routing is not None
