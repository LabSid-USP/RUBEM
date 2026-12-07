from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

from rubem.configuration.app_settings import DEFAULT_SETTINGS_FILE
from rubem.configuration.input_raster_series import InputRasterSeries
from rubem.configuration.model_configuration import ModelConfiguration
from rubem.configuration.raster_map import RasterBand
from tests.helpers.synthetic import write_synthetic_dataset


class TestModelConfiguration:
    valid_config_input = {
        "SIM_TIME": {"start": "01/01/2019", "end": "01/12/2020"},
        "DIRECTORIES": {
            "output": "test_path",
            "etp": "test_path",
            "prec": "test_path",
            "ndvi": "test_path",
            "kp": "test_path",
            "landuse": "test_path",
        },
        "FILENAME_PREFIXES": {
            "etp_prefix": "etp",
            "prec_prefix": "prec",
            "ndvi_prefix": "ndvi",
            "kp_prefix": "kp",
            "landuse_prefix": "cob",
        },
        "RASTERS": {
            "dem": "test_path/test_file.map",
            "clone": "test_path/test_file.map",
            "ndvi_max": "test_path/test_file.map",
            "ndvi_min": "test_path/test_file.map",
            "soil": "test_path/test_file.map",
            "samples": "test_path/test_file.map",
        },
        "TABLES": {
            "rainydays": "test_path/test_file.txt",
            "a_i": "test_path/test_file.txt",
            "a_o": "test_path/test_file.txt",
            "a_s": "test_path/test_file.txt",
            "a_v": "test_path/test_file.txt",
            "manning": "test_path/test_file.txt",
            "bulk_density": "test_path/test_file.txt",
            "k_sat": "test_path/test_file.txt",
            "t_fcap": "test_path/test_file.txt",
            "t_sat": "test_path/test_file.txt",
            "t_wp": "test_path/test_file.txt",
            "rootzone_depth": "test_path/test_file.txt",
            "k_c_min": "test_path/test_file.txt",
            "k_c_max": "test_path/test_file.txt",
        },
        "GRID": {"grid": 500.0},
        "CALIBRATION": {
            "alpha": 4.5,
            "b": 0.5,
            "w_1": 0.333,
            "w_2": 0.333,
            "w_3": 0.334,
            "rcd": 5.0,
            "f": 0.5,
            "alpha_gw": 0.5,
            "x": 0.5,
        },
        "INITIAL_SOIL_CONDITIONS": {
            "t_ini": 1.0,
            "bfw_ini": 0.1,
            "bfw_lim": 1.0,
            "s_sat_ini": 1.1,
        },
        "CONSTANTS": {"fpar_max": 0.95, "fpar_min": 0.001, "lai_max": 12.0, "i_imp": 2.5},
        "GENERATE_FILE": {
            "itp": True,
            "bfw": True,
            "srn": True,
            "eta": True,
            "lfw": True,
            "rec": True,
            "smc": True,
            "rnf": True,
            "arn": True,
            "tss": True,
        },
        "RASTER_FILE_FORMAT": {"map_raster_series": True, "tiff_raster_series": True},
    }
    valid_config_json_content = """
    {
        "SIM_TIME": {
            "start": "01/01/2019",
            "end": "01/12/2020"
        },
        "DIRECTORIES": {
            "output": "test_path/",
            "etp": "test_path/",
            "prec": "test_path/",
            "ndvi": "test_path/",
            "kp": "test_path/",
            "landuse": "test_path/"
        },
        "FILENAME_PREFIXES": {
            "etp_prefix": "etp",
            "prec_prefix": "prec",
            "ndvi_prefix": "ndvi",
            "kp_prefix": "kp",
            "landuse_prefix": "cob"
        },
        "RASTERS": {
            "dem": "test_path/test_file.map",
            "clone": "test_path/test_file.map",
            "ndvi_max": "test_path/test_file.map",
            "ndvi_min": "test_path/test_file.map",
            "soil": "test_path/test_file.map",
            "samples": "test_path/test_file.map"
        },
        "TABLES": {
            "rainydays": "test_path/test_file.txt",
            "a_i": "test_path/test_file.txt",
            "a_o": "test_path/test_file.txt",
            "a_s": "test_path/test_file.txt",
            "a_v": "test_path/test_file.txt",
            "manning": "test_path/test_file.txt",
            "bulk_density": "test_path/test_file.txt",
            "k_sat": "test_path/test_file.txt",
            "t_fcap": "test_path/test_file.txt",
            "t_sat": "test_path/test_file.txt",
            "t_wp": "test_path/test_file.txt",
            "rootzone_depth": "test_path/test_file.txt",
            "k_c_min": "test_path/test_file.txt",
            "k_c_max": "test_path/test_file.txt"
        },
        "GRID": {
            "grid": 500.0
        },
        "CALIBRATION": {
            "alpha": 4.5,
            "b": 0.5,
            "w_1": 0.333,
            "w_2": 0.333,
            "w_3": 0.334,
            "rcd": 5.0,
            "f": 0.5,
            "alpha_gw": 0.5,
            "x": 0.5
        },
        "INITIAL_SOIL_CONDITIONS": {
            "t_ini": 1.0,
            "bfw_ini": 0.1,
            "bfw_lim": 1.0,
            "s_sat_ini": 1.1
        },
        "CONSTANTS": {
            "fpar_max": 0.95,
            "fpar_min": 0.001,
            "lai_max": 12.0,
            "i_imp": 2.5
        },
        "GENERATE_FILE": {
            "itp": true,
            "bfw": true,
            "srn": true,
            "eta": true,
            "lfw": true,
            "rec": true,
            "smc": true,
            "rnf": true,
            "arn": true,
            "tss": true
        },
        "RASTER_FILE_FORMAT": {
            "map_raster_series": true,
            "tiff_raster_series": true
        }
    }
    """

    @pytest.fixture(autouse=True)
    def setup(self, fs, mocker):
        # The value ranges come from the packaged settings file, which the fake
        # file system must expose.
        fs.add_real_file(str(DEFAULT_SETTINGS_FILE))
        # The fake files carry no raster header; the geometry is read from a stub.
        mocker.patch(
            "rubem.configuration.output_raster_base.read_raster_geometry",
            return_value=(3, 3, (0.0, 1.0, 0.0, 3.0, 0.0, -1.0), ""),
        )
        # The fake tables, the mocked bands and the single-step fake series
        # carry no meaningful content: the content and completeness checks
        # are covered on real data in test_validation_tiers.py.
        mocker.patch("rubem.configuration.model_configuration.check_lookup_tables", return_value=[])
        mocker.patch("rubem.configuration.input_raster_files.check_extremes", return_value=None)
        mocker.patch("rubem.configuration.input_raster_files.check_below_one", return_value=None)
        mocker.patch("rubem.configuration.input_raster_series.check_below_one", return_value=None)
        mocker.patch("rubem.configuration.input_raster_series.check_positive", return_value=None)
        mocker.patch.object(
            InputRasterSeries, "_InputRasterSeries__check_completeness", return_value=[]
        )
        fs.create_file("/test_path/test_file.map", contents="42")
        fs.create_file("/test_path/test_file.tif", contents="42")
        fs.create_file("/test_path/test_file.txt", contents="42")
        fs.create_file("/test_path/etp00000.001", contents="42")
        fs.create_file("/test_path/prec0000.001", contents="42")
        fs.create_file("/test_path/ndvi0000.001", contents="42")
        fs.create_file("/test_path/kp000000.001", contents="42")
        fs.create_file("/test_path/cob00000.001", contents="42")

    @pytest.mark.unit
    def test_init_with_dictionary(self, mocker):
        band_mock = MagicMock(spec=RasterBand)
        band_mock.no_data_value = -9999
        band_mock.data_array = np.ones((3, 3))
        mocker.patch("osgeo.gdal.OpenEx")
        mocker.patch("osgeo.gdal.GetDataTypeName")
        mocker.patch("os.path.getsize", return_value=100)
        mocker.patch("rubem.configuration.raster_map.RasterBand", return_value=band_mock)
        _ = ModelConfiguration(self.valid_config_input)

    @pytest.mark.unit
    def test_init_with_dictionary_optional_ldd(self, mocker):
        band_mock = MagicMock(spec=RasterBand)
        band_mock.no_data_value = -9999
        band_mock.data_array = np.ones((3, 3))
        mocker.patch("osgeo.gdal.OpenEx")
        mocker.patch("osgeo.gdal.GetDataTypeName")
        mocker.patch("os.path.getsize", return_value=100)
        mocker.patch("rubem.configuration.raster_map.RasterBand", return_value=band_mock)
        input_dict = self.valid_config_input.copy()
        input_dict["RASTERS"]["ldd"] = "test_path/test_file.map"
        _ = ModelConfiguration(input_dict)

    @pytest.mark.unit
    def test_init_with_dictionary_optional_samples(self, mocker):
        band_mock = MagicMock(spec=RasterBand)
        band_mock.no_data_value = -9999
        band_mock.data_array = np.ones((3, 3))
        mocker.patch("osgeo.gdal.OpenEx")
        mocker.patch("osgeo.gdal.GetDataTypeName")
        mocker.patch("os.path.getsize", return_value=100)
        mocker.patch("rubem.configuration.raster_map.RasterBand", return_value=band_mock)
        input_dict = self.valid_config_input.copy()
        input_dict["RASTERS"]["samples"] = None
        _ = ModelConfiguration(input_dict)

    @pytest.mark.unit
    def test_init_with_empty_dictionary(self):
        with pytest.raises(Exception):
            _ = ModelConfiguration({})

    @pytest.mark.unit
    def test_init_with_invalid_dictionary(self):
        with pytest.raises(Exception):
            _ = ModelConfiguration({"invalid": "invalid"})

    @pytest.mark.unit
    def test_init_with_incomplete_dictionary(self):
        with pytest.raises(Exception):
            _ = ModelConfiguration({"SIM_TIME": {"start": "01/01/2019", "end": "01/12/2020"}})

    @pytest.mark.unit
    def test_init_with_json_file(self, fs, mocker):
        band_mock = MagicMock(spec=RasterBand)
        band_mock.no_data_value = -9999
        band_mock.data_array = np.ones((3, 3))
        # The relative paths of the JSON content are anchored on the directory
        # of the file, so it lives at the root of the fake file system.
        fs.create_file("/config.json", contents=self.valid_config_json_content)
        mocker.patch("osgeo.gdal.OpenEx")
        mocker.patch("osgeo.gdal.GetDataTypeName")
        mocker.patch("os.path.getsize", return_value=100)
        mocker.patch("rubem.configuration.raster_map.RasterBand", return_value=band_mock)
        loaded = ModelConfiguration("/config.json")

        assert Path(loaded.base_dir) == Path("/config.json").absolute().parent
        assert Path(loaded.raster_files.dem) == Path("/test_path/test_file.map").absolute()

    @pytest.mark.unit
    def test_init_with_not_existent_json_file(self):
        with pytest.raises(Exception):
            _ = ModelConfiguration("/test_path/config.json")

    @pytest.mark.unit
    def test_init_with_empty_json_file(self, fs):
        fs.create_file("/test_path/config.json")
        with pytest.raises(Exception):
            _ = ModelConfiguration("/test_path/config.json")

    @pytest.mark.unit
    def test_init_with_invalid_json_file(self, fs):
        fs.create_file("/test_path/config.json", contents="invalid")
        with pytest.raises(Exception):
            _ = ModelConfiguration("/test_path/config.json")

    @pytest.mark.unit
    def test_init_with_incomplete_json_file(self, fs):
        fs.create_file(
            "/test_path/config.json",
            contents='{"SIM_TIME": {"start": "01/01/2019", "end": "01/12/2020"}}',
        )
        with pytest.raises(Exception):
            _ = ModelConfiguration("/test_path/config.json")


class TestTheLoadedDocumentIsOwned:
    @pytest.mark.unit
    def test_changing_the_dictionary_afterwards_leaves_the_loaded_document_alone(self, tmp_path):
        """The document feeds the rebuild of an isolated run, long after the load."""
        document = write_synthetic_dataset(str(tmp_path))

        loaded = ModelConfiguration(document, validate_input=False)
        document["CALIBRATION"]["alpha"] = 9.0
        document["DIRECTORIES"]["output"] = str(tmp_path / "elsewhere")

        assert loaded.config is not document
        assert loaded.config["CALIBRATION"]["alpha"] == 4.5
        assert loaded.config["DIRECTORIES"]["output"] == str(tmp_path / "out")


class TestTimeStepInTheConfiguration:
    @staticmethod
    def _document(tmp_path, **period):
        from rubem.configuration.model_configuration_file import ModelConfigurationFile
        from rubem.configuration.model_configuration_file_v1 import ModelConfigurationFileV1

        legacy = ModelConfigurationFile.model_validate(write_synthetic_dataset(str(tmp_path)))
        document = ModelConfigurationFileV1.from_legacy(legacy).to_dict()
        document["simulation_period"].update(period)
        return document

    @pytest.mark.unit
    def test_format_1_0_without_the_key_stays_monthly(self, tmp_path):
        loaded = ModelConfiguration(self._document(tmp_path), validate_input=False)

        assert loaded.simulation_period.time_step == "monthly"
        assert (loaded.simulation_period.first_step, loaded.simulation_period.last_step) == (1, 2)

    @pytest.mark.unit
    def test_daily_format_1_0_counts_steps_by_day(self, tmp_path):
        document = self._document(
            tmp_path, start="2000-01-01", finish="2000-01-02", time_step="daily"
        )

        loaded = ModelConfiguration(document, validate_input=False)

        assert loaded.simulation_period.is_daily
        assert (loaded.simulation_period.first_step, loaded.simulation_period.last_step) == (1, 2)

    @pytest.mark.unit
    def test_the_legacy_format_is_always_monthly(self, tmp_path):
        loaded = ModelConfiguration(write_synthetic_dataset(str(tmp_path)), validate_input=False)

        assert loaded.simulation_period.time_step == "monthly"
        assert loaded.channel_routing is None

    @pytest.mark.unit
    def test_the_format_1_0_routing_reaches_the_configuration(self, tmp_path):
        document = self._document(
            tmp_path, start="2000-01-01", finish="2000-01-02", time_step="daily"
        )
        document["channel_routing"] = {
            "width": "width.map",
            "manning_classes": "classes.map",
            "manning_table": "manning.tbl",
            "slope": "slope.map",
            "sub_steps": 12,
        }

        loaded = ModelConfiguration(document, validate_input=False, base_dir=tmp_path)

        assert Path(loaded.channel_routing.width) == tmp_path / "width.map"
        assert Path(loaded.channel_routing.manning_table) == tmp_path / "manning.tbl"
        assert loaded.channel_routing.sub_steps == 12

    @pytest.mark.unit
    def test_format_1_0_without_the_section_has_no_routing(self, tmp_path):
        document = self._document(
            tmp_path, start="2000-01-01", finish="2000-01-02", time_step="daily"
        )

        assert ModelConfiguration(document, validate_input=False).channel_routing is None


class TestRainyDaysTableInTheConfiguration:
    @staticmethod
    def _rainy_days_problems(loaded):
        return [p for p in loaded.problems if "Rainy days" in p.description]

    @pytest.mark.unit
    def test_daily_without_the_table_loads_without_problems(self, tmp_path):
        from tests.helpers.synthetic import write_synthetic_daily_document

        document = write_synthetic_daily_document(str(tmp_path))
        del document["lookup_tables"]["rainy_days"]

        loaded = ModelConfiguration(document)

        assert loaded.lookuptable_files.rainy_days is None
        assert self._rainy_days_problems(loaded) == []

    @pytest.mark.unit
    def test_daily_with_the_table_warns_that_it_is_ignored(self, tmp_path):
        from tests.helpers.synthetic import write_synthetic_daily_document

        document = write_synthetic_daily_document(str(tmp_path))
        # A table that would block the monthly mode (it does not cover the twelve months).
        with open(document["lookup_tables"]["rainy_days"], "w", encoding="utf8") as handle:
            handle.write("1 5\n")

        loaded = ModelConfiguration(document)

        problems = self._rainy_days_problems(loaded)
        assert [p.description for p in problems] == ["Rainy days lookup table is ignored."]
        assert not problems[0].blocking

    @pytest.mark.unit
    def test_monthly_without_the_table_is_blocked(self, tmp_path):
        from rubem.configuration._problems import ConfigurationError
        from rubem.configuration.input_table_files import InputTableFiles

        config = write_synthetic_dataset(str(tmp_path))
        loaded = ModelConfiguration(config, validate_input=False)
        # The file schemas already require the table in monthly mode; the
        # configuration check covers callers that build the tables through the API.
        loaded.lookuptable_files = InputTableFiles(
            **{
                **loaded.lookuptable_files.model_dump(),
                "rainy_days": None,
                "validate_input": False,
            }
        )
        loaded.problems = []

        with pytest.raises(ConfigurationError, match="Rainy days lookup table is not set"):
            loaded._ModelConfiguration__check_inconsistencies(False)

    @pytest.mark.unit
    def test_an_empty_path_in_a_monthly_legacy_file_is_an_absent_table(self, tmp_path):
        """An empty path does not become "." (the working directory); it is absent and blocks."""
        from rubem.configuration._problems import ConfigurationError

        config = write_synthetic_dataset(str(tmp_path))
        config["TABLES"]["rainydays"] = ""

        with pytest.raises(ConfigurationError, match="Rainy days lookup table is not set"):
            ModelConfiguration(config, validate_input=False)

    @pytest.mark.unit
    def test_an_empty_path_in_daily_mode_is_an_absent_table_without_warning(self, tmp_path):
        from tests.helpers.synthetic import write_synthetic_daily_document

        document = write_synthetic_daily_document(str(tmp_path))
        document["lookup_tables"]["rainy_days"] = ""

        loaded = ModelConfiguration(document, base_dir=tmp_path)

        assert loaded.lookuptable_files.rainy_days is None
        assert self._rainy_days_problems(loaded) == []
