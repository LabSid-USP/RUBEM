import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from rubem.configuration.model_configuration_file import ModelConfigurationFile
from rubem.configuration.model_configuration_file_v1 import (
    DirectoryRasterSeries,
    ModelConfigurationFileV1,
    MonthlyRasterSeries,
    RasterFormat,
    TimeSeriesFormat,
)
from tests.helpers.synthetic import write_lai_max_table, write_synthetic_dataset


@pytest.fixture(name="legacy")
def legacy_fixture(tmp_path):
    return ModelConfigurationFile.model_validate(write_synthetic_dataset(str(tmp_path)))


@pytest.fixture(name="document")
def document_fixture(legacy):
    return ModelConfigurationFileV1.from_legacy(legacy, {"title": "synthetic"}).to_dict()


def monthly_spec(prefix="ndvi"):
    return {
        "monthly": [{"month": m, "file_path": f"/maps/{prefix}0000.{m:03d}"} for m in range(1, 13)]
    }


class TestStrictness:
    @pytest.mark.unit
    def test_the_converted_document_validates_and_round_trips(self, document):
        model = ModelConfigurationFileV1.model_validate(document)

        assert model.version == "1.0"
        assert model.metadata.title == "synthetic"
        assert ModelConfigurationFileV1.model_validate(model.to_dict()) == model

    @pytest.mark.unit
    @pytest.mark.parametrize("version", ["0.9", "1", 1.0, None])
    def test_the_version_must_be_1_0(self, document, version):
        document["version"] = version

        with pytest.raises(ValidationError, match="version"):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "section, key",
        [
            (None, "GRID"),
            ("raster_info", "resolution"),
            ("rasters", "sample_locations"),
            ("metadata", "doi"),
        ],
    )
    def test_unknown_keys_are_rejected(self, document, section, key):
        target = document if section is None else document[section]
        target[key] = 1

        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_duplicated_keys_are_an_error_when_reading_a_file(self, tmp_path):
        file = tmp_path / "config.json"
        file.write_text('{"version": "1.0", "version": "1.0"}', encoding="utf8")

        with pytest.raises(ValueError, match="duplicated key"):
            ModelConfigurationFileV1.from_json(file)

    @pytest.mark.unit
    def test_from_json_reads_a_valid_file(self, tmp_path, document):
        file = tmp_path / "config.json"
        file.write_text(json.dumps(document), encoding="utf8")

        assert ModelConfigurationFileV1.from_json(file).to_dict() == document

    @pytest.mark.unit
    def test_the_period_is_ordered_and_iso(self, document):
        document["simulation_period"] = {"start": "2000-02-01", "finish": "2000-01-01"}
        with pytest.raises(ValidationError, match="before finish"):
            ModelConfigurationFileV1.model_validate(document)

        document["simulation_period"] = {"start": "01/01/2000", "finish": "2000-02-01"}
        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.model_validate(document)

        document["simulation_period"] = {
            "start": "2000-01-01",
            "finish": "2000-02-01",
            "alignment": "2000-03-01",
        }
        with pytest.raises(ValidationError, match="alignment"):
            ModelConfigurationFileV1.model_validate(document)


class TestRasterSeriesSpecifications:
    @pytest.mark.unit
    def test_dated_entries_resolve_period_references(self, document):
        document["raster_series"]["landuse"] = [
            {
                "file_path": "/maps/cob.map",
                "from": {"$ref": "#/simulation_period/start"},
                "to": "2000-01-01",
            },
            {
                "file_path": "/maps/cobpr.map",
                "from": "2000-02-01",
                "to": {"$ref": "#/simulation_period/finish"},
            },
        ]

        model = ModelConfigurationFileV1.model_validate(document)

        first, second = model.raster_series.landuse
        assert model.resolve_date(first.from_) == date(2000, 1, 1)
        assert model.resolve_date(first.to) == date(2000, 1, 1)
        assert model.resolve_date(second.to) == model.simulation_period.finish
        assert model.to_dict()["raster_series"]["landuse"][0]["from"] == {
            "$ref": "#/simulation_period/start"
        }

    @pytest.mark.unit
    def test_an_unknown_reference_is_rejected(self, document):
        document["raster_series"]["landuse"] = [
            {"file_path": "/maps/cob.map", "from": {"$ref": "#/nope"}, "to": "2000-02-01"}
        ]

        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_an_empty_dated_series_is_rejected(self, document):
        document["raster_series"]["landuse"] = []

        with pytest.raises(ValidationError, match="at least one entry"):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_monthly_series_need_the_twelve_months_once(self, document):
        document["raster_series"]["ndvi"] = monthly_spec()
        model = ModelConfigurationFileV1.model_validate(document)
        assert isinstance(model.raster_series.ndvi, MonthlyRasterSeries)

        document["raster_series"]["ndvi"] = {"monthly": monthly_spec()["monthly"][:11]}
        with pytest.raises(ValidationError, match="each month 1-12 exactly once"):
            ModelConfigurationFileV1.model_validate(document)

        bad = monthly_spec()
        bad["monthly"][0]["month"] = 13
        document["raster_series"]["ndvi"] = bad
        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_yearly_replacement_needs_both_keys(self, document):
        spec = monthly_spec()
        spec["yearly_from"] = 2010
        document["raster_series"]["ndvi"] = spec
        with pytest.raises(ValidationError, match="given together"):
            ModelConfigurationFileV1.model_validate(document)

        spec["yearly_file_path"] = "/maps/ndvipr.map"
        model = ModelConfigurationFileV1.model_validate(document)
        assert model.raster_series.ndvi.yearly_from == 2010

    @pytest.mark.unit
    def test_directory_series_keep_their_prefix(self, document):
        model = ModelConfigurationFileV1.model_validate(document)

        assert isinstance(model.raster_series.etp, DirectoryRasterSeries)
        assert model.raster_series.etp.files_prefix == "etp"


class TestSimulationOutput:
    @pytest.mark.unit
    def test_formats_are_sets(self, document):
        document["model_simulation_output"]["raster_series"]["formats"] = ["GeoTIFF", "GeoTIFF"]

        with pytest.raises(ValidationError, match="more than once"):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_enabled_variables_need_a_format(self, document):
        document["model_simulation_output"]["raster_series"]["formats"] = []
        with pytest.raises(ValidationError, match="lists no format"):
            ModelConfigurationFileV1.model_validate(document)

        document["model_simulation_output"]["raster_series"] = {"formats": []}
        document["model_simulation_output"]["time_series_samples"]["formats"] = []
        with pytest.raises(ValidationError, match="time_series_samples enables variables"):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_time_series_without_rasters_is_allowed(self, document):
        document["model_simulation_output"]["raster_series"] = {}

        model = ModelConfigurationFileV1.model_validate(document)

        assert model.model_simulation_output.raster_series.enabled() == ()
        assert model.model_simulation_output.time_series_samples.enabled() == (
            "itp",
            "bfw",
            "srn",
            "eta",
            "lfw",
            "rec",
            "smc",
            "rnf",
            "arn",
        )
        assert model.model_simulation_output.time_series_samples.formats == [TimeSeriesFormat.CSV]

    @pytest.mark.unit
    def test_unknown_formats_are_rejected(self, document):
        document["model_simulation_output"]["raster_series"]["formats"] = ["NetCDF"]

        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.model_validate(document)


class TestRasterSeriesNoDataValue:
    @pytest.mark.unit
    @pytest.mark.parametrize("value", [float("nan"), float("inf"), 1e40, -1e40, True, "nope"])
    def test_rejects_non_finite_and_out_of_float32_values(self, document, value):
        document["model_simulation_output"]["raster_series"]["no_data_value"] = value

        with pytest.raises(ValidationError, match="no_data_value"):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_accepts_a_finite_float32_value(self, document):
        document["model_simulation_output"]["raster_series"]["no_data_value"] = -32768

        model = ModelConfigurationFileV1.model_validate(document)

        assert model.model_simulation_output.raster_series.no_data_value == -32768

    @pytest.mark.unit
    @pytest.mark.parametrize("value", [1e-100, -1e-100])
    def test_rejects_values_that_underflow_to_zero_in_float32(self, document, value):
        document["model_simulation_output"]["raster_series"]["no_data_value"] = value

        with pytest.raises(ValidationError, match="no_data_value"):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    @pytest.mark.parametrize("value", [-9999, 0, 1e20])
    def test_accepts_no_data_values_that_do_not_underflow(self, document, value):
        document["model_simulation_output"]["raster_series"]["no_data_value"] = value

        model = ModelConfigurationFileV1.model_validate(document)

        assert model.model_simulation_output.raster_series.no_data_value == value


class TestConversions:
    @pytest.mark.unit
    def test_legacy_round_trips_through_1_0(self, legacy):
        v1 = ModelConfigurationFileV1.from_legacy(legacy)

        assert v1.to_legacy() == legacy
        assert v1.model_simulation_output.raster_series.formats == [
            RasterFormat.PCRASTER_MAP,
            RasterFormat.GEOTIFF,
        ]

    @pytest.mark.unit
    def test_legacy_without_time_series_converts(self, legacy):
        legacy = ModelConfigurationFile.model_validate(
            {
                **legacy.to_dict(),
                "GENERATE_FILE": {**legacy.to_dict()["GENERATE_FILE"], "tss": False},
            }
        )

        v1 = ModelConfigurationFileV1.from_legacy(legacy)

        assert v1.model_simulation_output.time_series_samples.enabled() == ()
        assert v1.model_simulation_output.time_series_samples.formats == []
        assert v1.to_legacy() == legacy

    @pytest.mark.unit
    def test_from_legacy_keeps_raster_formats_when_every_variable_is_disabled(self, legacy):
        disabled = {key: False for key in legacy.to_dict()["GENERATE_FILE"]}
        legacy = ModelConfigurationFile.model_validate(
            {**legacy.to_dict(), "GENERATE_FILE": disabled}
        )

        v1 = ModelConfigurationFileV1.from_legacy(legacy)

        assert v1.model_simulation_output.raster_series.enabled() == ()
        assert v1.model_simulation_output.raster_series.formats == [
            RasterFormat.PCRASTER_MAP,
            RasterFormat.GEOTIFF,
        ]
        assert v1.to_legacy() == legacy

    @pytest.mark.unit
    def test_to_legacy_refuses_what_the_legacy_format_cannot_express(self, document):
        document["raster_series"]["ndvi"] = monthly_spec()
        with pytest.raises(ValueError, match="not a directory series"):
            ModelConfigurationFileV1.model_validate(document).to_legacy()

        document["raster_series"]["ndvi"] = {"dir_path": "/maps/ndvi", "files_prefix": "ndvi"}
        document["model_simulation_output"]["raster_series"] = {"itp": True, "formats": ["GeoTIFF"]}
        with pytest.raises(ValueError, match="without its raster series"):
            ModelConfigurationFileV1.model_validate(document).to_legacy()

        document["model_simulation_output"]["time_series_samples"] = {
            "itp": True,
            "formats": ["PCRasterTSS"],
        }
        with pytest.raises(ValueError, match="only writes CSV"):
            ModelConfigurationFileV1.model_validate(document).to_legacy()

    @pytest.mark.unit
    def test_relative_paths_are_anchored_for_every_series_kind(self, document, tmp_path):
        document["rasters"]["dem"] = "maps/dem.map"
        document["lookup_tables"]["manning"] = "txt/manning.txt"
        document["model_simulation_output"]["dir_path"] = "out"
        document["raster_series"]["etp"] = {"dir_path": "maps/etp", "files_prefix": "etp"}
        document["raster_series"]["ndvi"] = {
            **monthly_spec(),
            "yearly_from": 2005,
            "yearly_file_path": "maps/ndvipr.map",
        }
        document["raster_series"]["ndvi"]["monthly"][0]["file_path"] = "maps/ndvi0000.001"
        document["raster_series"]["landuse"] = [
            {
                "file_path": "maps/cob.map",
                "from": "2000-01-01",
                "to": {"$ref": "#/simulation_period/finish"},
            }
        ]

        anchored = ModelConfigurationFileV1.model_validate(document).resolve_paths(tmp_path)

        assert Path(anchored.rasters.dem) == tmp_path / "maps" / "dem.map"
        assert Path(anchored.lookup_tables.manning) == tmp_path / "txt" / "manning.txt"
        assert Path(anchored.model_simulation_output.dir_path) == tmp_path / "out"
        assert Path(anchored.raster_series.etp.dir_path) == tmp_path / "maps" / "etp"
        assert (
            Path(anchored.raster_series.ndvi.monthly[0].file_path)
            == tmp_path / "maps" / "ndvi0000.001"
        )
        assert (
            Path(anchored.raster_series.ndvi.yearly_file_path) == tmp_path / "maps" / "ndvipr.map"
        )
        assert Path(anchored.raster_series.landuse[0].file_path) == tmp_path / "maps" / "cob.map"
        assert anchored.raster_series.landuse[0].to.ref == "#/simulation_period/finish"
        assert anchored.resolve_paths(None) is anchored

    @pytest.mark.unit
    def test_metadata_dates_are_iso(self, document):
        document["metadata"] = {
            "title": "t",
            "creation_date": "2024-06-01",
            "last_update": "2024-06-02",
        }

        model = ModelConfigurationFileV1.model_validate(document)

        assert model.metadata.creation_date == date(2024, 6, 1)
        document["metadata"]["creation_date"] = "01/06/2024"
        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "value", [0, "946684800", "2000-01-01T00:00:00", "2000/01/01", "01/06/2024"]
    )
    def test_metadata_dates_reject_numeric_timestamps_and_non_iso_strings(self, document, value):
        document["metadata"] = {"title": "t", "creation_date": value}

        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    @pytest.mark.parametrize("value", [0, "946684800", "2000-01-01T00:00:00"])
    def test_simulation_period_dates_reject_numeric_timestamps_and_datetime_strings(
        self, document, value
    ):
        document["simulation_period"] = {"start": value, "finish": "2000-02-01"}

        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    @pytest.mark.parametrize("value", [0, "946684800", "2000-01-01T00:00:00"])
    def test_dated_raster_bounds_reject_numeric_timestamps_and_datetime_strings(
        self, document, value
    ):
        document["raster_series"]["landuse"] = [
            {"file_path": "/maps/cob.map", "from": value, "to": "2000-02-01"}
        ]

        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_from_json_rejects_a_quoted_timestamp(self, tmp_path, document):
        document["simulation_period"]["start"] = "946684800"
        file = tmp_path / "config.json"
        file.write_text(json.dumps(document), encoding="utf8")

        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.from_json(file)


class TestTimeStep:
    @pytest.mark.unit
    def test_without_the_key_the_step_is_monthly_and_the_key_is_left_out(self, document):
        model = ModelConfigurationFileV1.model_validate(document)

        assert model.simulation_period.time_step is None
        assert model.simulation_period.step == "monthly"
        assert "time_step" not in model.to_dict()["simulation_period"]

    @pytest.mark.unit
    @pytest.mark.parametrize("value", ["monthly", "daily"])
    def test_a_declared_key_round_trips(self, document, value):
        document["simulation_period"]["time_step"] = value

        model = ModelConfigurationFileV1.model_validate(document)

        assert model.simulation_period.step == value
        assert model.to_dict()["simulation_period"]["time_step"] == value

    @pytest.mark.unit
    @pytest.mark.parametrize("value", ["weekly", "Daily", 1, None])
    def test_an_unknown_value_is_refused(self, document, value):
        document["simulation_period"]["time_step"] = value
        if value is None:
            # null means absent: monthly step.
            assert ModelConfigurationFileV1.model_validate(document).simulation_period.step == (
                "monthly"
            )
            return

        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_the_legacy_format_refuses_the_daily_step(self, document):
        document["simulation_period"]["time_step"] = "daily"

        with pytest.raises(ValueError, match="monthly time step"):
            ModelConfigurationFileV1.model_validate(document).to_legacy()

    @pytest.mark.unit
    @pytest.mark.parametrize("time_step", [None, "monthly"])
    def test_monthly_requires_the_rainy_days_table(self, document, time_step):
        del document["lookup_tables"]["rainy_days"]
        if time_step:
            document["simulation_period"]["time_step"] = time_step

        with pytest.raises(ValidationError, match="rainy_days is required"):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_the_monthly_error_without_the_table_points_to_the_field(self, document):
        """The error has the location and the type of a missing required field."""
        del document["lookup_tables"]["rainy_days"]

        with pytest.raises(ValidationError) as error:
            ModelConfigurationFileV1.model_validate(document)

        [detail] = error.value.errors()
        assert detail["loc"] == ("lookup_tables", "rainy_days")
        assert detail["type"] == "missing"

    @pytest.mark.unit
    def test_an_invalid_period_does_not_add_the_table_error(self, document):
        del document["lookup_tables"]["rainy_days"]
        document["simulation_period"]["finish"] = document["simulation_period"]["start"]

        with pytest.raises(ValidationError) as error:
            ModelConfigurationFileV1.model_validate(document)

        assert [detail["loc"] for detail in error.value.errors()] == [("simulation_period",)]

    @pytest.mark.unit
    @pytest.mark.parametrize("time_step", ["daily", "monthly"])
    def test_an_empty_table_path_is_absent(self, document, tmp_path, time_step):
        """An empty path is absent, as for lai_max, and does not become the base directory."""
        document["lookup_tables"]["rainy_days"] = ""
        document["simulation_period"]["time_step"] = time_step

        if time_step == "monthly":
            with pytest.raises(ValidationError, match="rainy_days is required"):
                ModelConfigurationFileV1.model_validate(document)
            return
        model = ModelConfigurationFileV1.model_validate(document)
        assert model.lookup_tables.rainy_days is None
        assert model.resolve_paths(tmp_path).lookup_tables.rainy_days is None

    @pytest.mark.unit
    def test_daily_does_not_require_the_rainy_days_table(self, document, tmp_path):
        del document["lookup_tables"]["rainy_days"]
        document["simulation_period"]["time_step"] = "daily"

        model = ModelConfigurationFileV1.model_validate(document)

        assert model.lookup_tables.rainy_days is None
        assert "rainy_days" not in model.to_dict()["lookup_tables"]
        assert model.resolve_paths(tmp_path).lookup_tables.rainy_days is None

    @pytest.mark.unit
    def test_a_declared_monthly_step_still_converts_to_legacy(self, legacy):
        document = ModelConfigurationFileV1.from_legacy(legacy).to_dict()
        document["simulation_period"]["time_step"] = "monthly"

        assert ModelConfigurationFileV1.model_validate(document).to_legacy() == legacy


class TestShortestDailyPeriod:
    @pytest.mark.unit
    @pytest.mark.parametrize("finish", ["2000-01-01", "1999-12-31"])
    def test_a_daily_simulation_needs_at_least_2_days(self, document, finish):
        document["simulation_period"] = {
            "start": "2000-01-01",
            "finish": finish,
            "time_step": "daily",
        }

        with pytest.raises(ValidationError, match="daily simulation needs at least 2 days"):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_two_days_are_accepted(self, document):
        document["simulation_period"] = {
            "start": "2000-01-01",
            "finish": "2000-01-02",
            "time_step": "daily",
        }

        assert ModelConfigurationFileV1.model_validate(document).simulation_period.step == "daily"

    @pytest.mark.unit
    def test_the_monthly_message_is_unchanged(self, document):
        document["simulation_period"] = {"start": "2000-01-01", "finish": "2000-01-01"}

        with pytest.raises(ValidationError) as error:
            ModelConfigurationFileV1.model_validate(document)
        assert "start (2000-01-01) must be before finish (2000-01-01)" in str(error.value)
        assert "daily" not in str(error.value)


class TestChannelRouting:
    ROUTING = {
        "width": "channel/width.map",
        "manning_classes": "channel/manning_classes.map",
        "manning_table": "channel/manning.tbl",
        "slope": "channel/slope.map",
    }

    @staticmethod
    def _daily(document):
        document["simulation_period"]["time_step"] = "daily"
        return document

    @pytest.mark.unit
    def test_without_the_section_there_is_no_routing_and_no_key(self, document):
        model = ModelConfigurationFileV1.model_validate(self._daily(document))

        assert model.channel_routing is None
        assert "channel_routing" not in model.to_dict()

    @pytest.mark.unit
    def test_daily_accepts_the_section_with_24_sub_steps_by_default(self, document):
        document = self._daily(document)
        document["channel_routing"] = dict(self.ROUTING)

        model = ModelConfigurationFileV1.model_validate(document)

        assert model.channel_routing.width == "channel/width.map"
        assert model.channel_routing.sub_steps == 24
        assert model.to_dict()["channel_routing"] == {**self.ROUTING, "sub_steps": 24}

    @pytest.mark.unit
    @pytest.mark.parametrize("time_step", [None, "monthly"])
    def test_monthly_refuses_the_section(self, document, time_step):
        if time_step:
            document["simulation_period"]["time_step"] = time_step
        document["channel_routing"] = dict(self.ROUTING)

        with pytest.raises(ValidationError, match="channel_routing is only accepted"):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "change",
        [{"sub_steps": 0}, {"depth": "channel/depth.map"}],
        ids=["zero_sub_steps", "unknown_key"],
    )
    def test_invalid_values_are_refused(self, document, change):
        document = self._daily(document)
        document["channel_routing"] = {**self.ROUTING, **change}

        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    @pytest.mark.parametrize("key", ["width", "manning_classes", "manning_table", "slope"])
    def test_a_missing_raster_is_refused(self, document, key):
        document = self._daily(document)
        document["channel_routing"] = {k: v for k, v in self.ROUTING.items() if k != key}

        with pytest.raises(ValidationError):
            ModelConfigurationFileV1.model_validate(document)

    @pytest.mark.unit
    def test_relative_paths_are_anchored_on_the_base_directory(self, document, tmp_path):
        document = self._daily(document)
        document["channel_routing"] = {**self.ROUTING, "sub_steps": 6}

        routing = ModelConfigurationFileV1.model_validate(document).resolve_paths(tmp_path)
        routing = routing.channel_routing

        for key, relative in self.ROUTING.items():
            assert Path(getattr(routing, key)) == tmp_path / relative
        assert routing.sub_steps == 6


class TestLeafAreaIndexMaxTable:
    @pytest.mark.unit
    def test_an_absent_table_is_left_out_of_the_document(self, document):
        assert "lai_max" not in document["lookup_tables"]
        assert document["model_constants"]["lai_max_from_table"] is False

        model = ModelConfigurationFileV1.model_validate(document)

        assert model.lookup_tables.lai_max is None

    @pytest.mark.unit
    def test_the_table_and_its_switch_round_trip_through_1_0(self, legacy):
        config = legacy.to_dict()
        table = write_lai_max_table(config)
        config["TABLES"]["lai_max"] = table
        config["CONSTANTS"]["lai_max_from_table"] = True
        legacy = ModelConfigurationFile.model_validate(config)

        v1 = ModelConfigurationFileV1.from_legacy(legacy)

        assert v1.lookup_tables.lai_max == table
        assert v1.model_constants.lai_max_from_table is True
        assert v1.to_dict()["lookup_tables"]["lai_max"] == table
        assert v1.to_dict()["model_constants"]["lai_max_from_table"] is True
        assert v1.to_legacy() == legacy

    @pytest.mark.unit
    def test_an_empty_table_setting_means_not_specified(self, tmp_path, document):
        document["lookup_tables"]["lai_max"] = ""

        model = ModelConfigurationFileV1.model_validate(document)

        assert model.lookup_tables.lai_max is None
        assert model.resolve_paths(tmp_path).lookup_tables.lai_max is None
        assert "lai_max" not in model.to_dict()["lookup_tables"]

    @pytest.mark.unit
    def test_a_relative_table_is_anchored_on_the_base_directory(self, tmp_path, document):
        document["lookup_tables"]["lai_max"] = "txt/lulc/lai_max.txt"

        anchored = ModelConfigurationFileV1.model_validate(document).resolve_paths(tmp_path)

        assert Path(anchored.lookup_tables.lai_max) == tmp_path / "txt" / "lulc" / "lai_max.txt"

    @pytest.mark.unit
    def test_the_schema_documents_the_table_and_its_switch(self):
        schema = ModelConfigurationFileV1.model_json_schema(by_alias=True)

        assert "lai_max" in schema["$defs"]["LookupTables"]["properties"]
        assert "lai_max_from_table" in schema["$defs"]["Constants"]["properties"]
