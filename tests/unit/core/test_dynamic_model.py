import logging
import os
import shutil

import pytest

from rubem.configuration.model_configuration import ModelConfiguration
from rubem.core import DynamicFrameworkWrapper
from tests.helpers.compare import compare_csv, compare_rasters
from tests.helpers.synthetic import (
    COLS,
    MISSING,
    ROWS,
    series_name,
    write_lai_max_table,
    write_synthetic_daily_document,
    write_synthetic_dataset,
)
from tests.unit.core.test_core import expected_outputs, run_model

STEP_FLUXES = (
    "current_interception",
    "current_total_real_evapotranspiration",
    "current_surface_runoff",
    "current_lateral_flow",
    "current_recharge",
    "current_cell_total_discharge",
    "accumulated_cell_total_discharge",
    "current_runoff",
)
INITIAL_ONLY = (
    "dem",
    "initial_soil_moist_content",
    "initial_baseflow",
    "initial_soil_sat_zone_storage",
    "initial_cell_total_flow",
)
CARRIED_STATE = (
    "ldd",
    "slope",
    "ndvi_min",
    "ndvi_max",
    "previous_ndvi",
    "previous_landuse",
    "previous_baseflow",
    "current_baseflow",
    "previous_soil_moist_content",
    "current_soil_moist_content",
    "previous_soil_sat_zone_storage",
    "current_soil_sat_zone_storage",
    "previous_cell_total_flow",
    "baseflow_threshold",
    "soil_hydraulic_conductivity_coef",
    "soil_bulk_density",
    "soil_rootzone_depth",
    "soil_moist_content_sat_point",
    "soil_moisture_content_wilting_point",
    "soil_moisture_content_field_capacity",
)


class TestDynamicModelBehavior:
    @pytest.mark.unit
    def test_ndvi_and_landuse_gaps_fall_back_to_the_previous_step(self, tmp_path):
        """Missing NDVI/LULC steps after the first reuse the previous raster.

        The gap run is compared with two controls: one whose second-step
        rasters duplicate the first step, which it must reproduce exactly, and
        the untouched dataset, whose distinct second-step NDVI it must not
        reproduce. Checking only that the outputs exist would pass for any
        fallback value.
        """
        gap_dir = tmp_path / "gap"
        duplicate_dir = tmp_path / "duplicate"
        distinct_dir = tmp_path / "distinct"

        gap_config = write_synthetic_dataset(str(gap_dir))
        os.remove(gap_dir / "maps" / "ndvi" / series_name("ndvi", 2))
        os.remove(gap_dir / "maps" / "lulc" / series_name("cob", 2))
        run_model(str(gap_dir), validate_input=False, config=gap_config)

        duplicate_config = write_synthetic_dataset(str(duplicate_dir))
        for directory, prefix in (("ndvi", "ndvi"), ("lulc", "cob")):
            maps = duplicate_dir / "maps" / directory
            shutil.copyfile(maps / series_name(prefix, 1), maps / series_name(prefix, 2))
        run_model(str(duplicate_dir), config=duplicate_config)

        run_model(str(distinct_dir))

        missing = [n for n in expected_outputs() if not (gap_dir / "out" / n).is_file()]
        assert not missing, f"missing outputs: {missing}"

        for variable in ("itp", "eta", "srn"):
            name = series_name(variable, 2)
            same = compare_rasters(gap_dir / "out" / name, duplicate_dir / "out" / name)
            assert same.equal, f"{name} differs from the duplicated-input control:\n{same.report()}"

        interception = series_name("itp", 2)
        assert not compare_rasters(
            gap_dir / "out" / interception, distinct_dir / "out" / interception
        ), "the fallback reproduced the second-step NDVI instead of the first"

    @pytest.mark.unit
    def test_ndvi_at_the_crop_coefficient_threshold_takes_the_minimum_branch(self, tmp_path):
        """A cell whose NDVI equals 1.1 * NDVI_min gets kc = kc_min (issue #320).

        The documented rule is kc = kc_min whenever NDVI <= 1.1 * NDVI_min, so
        the first-step evapotranspiration of a run whose NDVI sits exactly on
        the threshold must reproduce the run whose NDVI equals NDVI_min. Two
        strict comparisons around the threshold left that cell with kc = 0 and
        no vegetated-area evapotranspiration at all. A third run above the
        threshold, whose kc is interpolated, must differ, so that a constant
        output cannot pass.
        """
        import numpy as np
        import pcraster as pcr

        threshold_dir = tmp_path / "threshold"
        below_dir = tmp_path / "below"
        above_dir = tmp_path / "above"

        runs = [
            (directory, write_synthetic_dataset(str(directory)))
            for directory in (threshold_dir, below_dir, above_dir)
        ]
        # The threshold is the Float32 product PCRaster evaluates from the
        # ndvi_min raster the model reads: the Python literal 1.1 * 0.2 rounds
        # to a Float32 below it and would take the kc_min branch with any
        # comparison operator.
        ndvi_min = pcr.readmap(str(threshold_dir / "maps" / "ndvi" / "ndvi_min.map"))
        threshold = float(pcr.pcr2numpy(1.1 * ndvi_min, np.nan)[0, 0])
        below = float(pcr.pcr2numpy(ndvi_min, np.nan)[0, 0])
        # Write every step-1 NDVI raster while the synthetic clone is still set;
        # each model run replaces the PCRaster clone.
        for (directory, _), value in zip(runs, (threshold, below, 0.6), strict=True):
            ndvi = pcr.numpy2pcr(
                pcr.Scalar, np.full((ROWS, COLS), value, dtype=np.float32), MISSING
            )
            pcr.report(ndvi, str(directory / "maps" / "ndvi" / series_name("ndvi", 1)))
        for directory, config in runs:
            run_model(str(directory), config=config)

        name = series_name("eta", 1)
        same = compare_rasters(threshold_dir / "out" / name, below_dir / "out" / name)
        assert same.equal, (
            f"{name} at NDVI = 1.1 * NDVI_min differs from the NDVI = NDVI_min control:\n"
            f"{same.report()}"
        )
        assert not compare_rasters(threshold_dir / "out" / name, above_dir / "out" / name).equal, (
            "the threshold run reproduced the interpolated kc of the above-threshold control"
        )

    @pytest.mark.unit
    def test_disabling_tss_produces_no_time_series(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        config["GENERATE_FILE"]["tss"] = False

        run_model(str(tmp_path), config=config)

        output_dir = tmp_path / "out"
        assert not list(output_dir.glob("tss_*.csv"))
        assert not list(output_dir.glob("*.tss"))

    @pytest.mark.unit
    def test_disabling_a_variable_skips_its_rasters_and_time_series(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        config["GENERATE_FILE"]["itp"] = False

        run_model(str(tmp_path), config=config)

        output_dir = tmp_path / "out"
        assert not list(output_dir.glob("itp*"))
        assert not (output_dir / "tss_itp.csv").exists()
        assert (output_dir / "bfw00000.001").is_file()
        assert (output_dir / "tss_bfw.csv").is_file()

    @pytest.mark.unit
    def test_stale_tss_files_in_the_output_directory_are_left_alone(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        stale = tmp_path / "out" / "stale.tss"
        stale.write_text("1 42.0\n", encoding="utf8")

        run_model(str(tmp_path), config=config)

        assert stale.exists()
        assert not (tmp_path / "out" / "stale.csv").exists()

    @pytest.mark.unit
    def test_a_kept_tss_file_carries_the_pcraster_header(self, tmp_path):
        """The kept time series are in the form PCRaster's own tools read."""
        from rubem.configuration.model_configuration_file import ModelConfigurationFile
        from rubem.configuration.model_configuration_file_v1 import ModelConfigurationFileV1

        legacy = ModelConfigurationFile.model_validate(write_synthetic_dataset(str(tmp_path)))
        document = ModelConfigurationFileV1.from_legacy(legacy).to_dict()
        document["model_simulation_output"]["time_series_samples"]["formats"] = ["PCRasterTSS"]

        DynamicFrameworkWrapper.load(ModelConfiguration(document)).run()

        tss = tmp_path / "out" / "tss_arn.tss"
        lines = tss.read_text(encoding="utf8").splitlines()
        # Title, number of columns (the time step column included), the
        # ``timestep`` line and one line per station id of the dataset.
        assert lines[:4] == ["timeseries scalar", "3", "timestep", "1"]
        assert lines[3:5] == ["1", "2"]
        data = [line.split() for line in lines[5:] if line.strip()]
        assert [row[0] for row in data] == ["1", "2"]
        assert all(len(row) == 3 for row in data)

    @pytest.mark.unit
    def test_missing_first_ndvi_step_raises_a_clear_error(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        os.remove(tmp_path / "maps" / "ndvi" / "ndvi0000.001")

        with pytest.raises(RuntimeError, match="NDVI raster.*no previous raster"):
            run_model(str(tmp_path), validate_input=False, config=config)

    @pytest.mark.unit
    def test_missing_first_landuse_step_raises_a_clear_error(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        os.remove(tmp_path / "maps" / "lulc" / "cob00000.001")

        with pytest.raises(RuntimeError, match="land-use raster.*no previous raster"):
            run_model(str(tmp_path), validate_input=False, config=config)


class TestStateRelease:
    """Per-step fields are dropped once reported; the carried state survives."""

    @pytest.mark.unit
    def test_step_fluxes_and_initial_rasters_are_released_after_the_run(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        wrapper = DynamicFrameworkWrapper.load(ModelConfiguration(config, validate_input=False))
        model = wrapper.dynamic_model_concept

        wrapper.run()

        held = [name for name in STEP_FLUXES + INITIAL_ONLY if getattr(model, name) is not None]
        assert not held, f"still referenced after the run: {held}"
        dropped = [name for name in CARRIED_STATE if getattr(model, name) is None]
        assert not dropped, f"carried state released: {dropped}"

    @pytest.mark.unit
    def test_the_release_does_not_change_the_outputs(self, tmp_path):
        """The reported rasters are built before the release; a run that keeps
        every released field alive (the release methods patched to no-ops)
        must reproduce the normal run step for step."""
        from unittest.mock import patch

        from rubem._dynamic_model import RainfallRunoffBalanceEnhancedModel

        released = tmp_path / "released"
        reference = tmp_path / "reference"
        run_model(str(released))
        with (
            patch.object(
                RainfallRunoffBalanceEnhancedModel,
                "_RainfallRunoffBalanceEnhancedModel__release_initial_state",
                lambda self: None,
            ),
            patch.object(
                RainfallRunoffBalanceEnhancedModel,
                "_RainfallRunoffBalanceEnhancedModel__release_step_state",
                lambda self: None,
            ),
        ):
            run_model(str(reference))

        for name in expected_outputs():
            if not name.endswith((".tif", ".001", ".002")):
                continue
            result = compare_rasters(released / "out" / name, reference / "out" / name)
            assert result.equal, f"{name}:\n{result.report()}"


class TestLeafAreaIndexMaxTable:
    """The maximum leaf area index of each land use class comes from the table."""

    @pytest.mark.unit
    def test_a_lai_max_table_equal_to_the_constant_reproduces_the_constant_run(self, tmp_path):
        """Reading the maximum leaf area index from the table must not move
        any output when every land use class carries the constant."""
        reference = tmp_path / "constant"
        run_model(str(reference))

        tabled = tmp_path / "table"
        config = write_synthetic_dataset(str(tabled))
        constant = config["CONSTANTS"]["lai_max"]
        config["TABLES"]["lai_max"] = write_lai_max_table(config, {3: constant, 4: constant})
        config["CONSTANTS"]["lai_max_from_table"] = True
        run_model(str(tabled), config=config)

        for name in expected_outputs():
            compare = compare_csv if name.endswith(".csv") else compare_rasters
            result = compare(reference / "out" / name, tabled / "out" / name, rtol=0.0, atol=0.0)
            assert result.equal, f"{name}:\n{result.report()}"

    @pytest.mark.unit
    def test_a_lai_max_table_gives_each_land_use_class_its_own_maximum(self, tmp_path):
        """Step 1 is land use class 3 and step 2 class 4. With the table {3: 9, 4: 4}
        the first step must reproduce every output of a run with the constant 9,
        and the interception of the second step the one of a run with the
        constant 4: the interception of a step depends on the inputs of the step
        only, not on the state carried from the previous one."""
        runs = {}
        for constant in (12.0, 9.0, 4.0):
            base = tmp_path / f"constant_{constant:g}"
            config = write_synthetic_dataset(str(base))
            config["CONSTANTS"]["lai_max"] = constant
            run_model(str(base), config=config)
            runs[constant] = base / "out"

        tabled = tmp_path / "table"
        config = write_synthetic_dataset(str(tabled))
        config["TABLES"]["lai_max"] = write_lai_max_table(config, {3: 9.0, 4: 4.0})
        config["CONSTANTS"]["lai_max_from_table"] = True
        run_model(str(tabled), config=config)
        out = tabled / "out"

        for name in expected_outputs(timesteps=1):
            if name.endswith(".csv"):
                continue
            result = compare_rasters(runs[9.0] / name, out / name, rtol=0.0, atol=0.0)
            assert result.equal, f"{name}:\n{result.report()}"
        second = series_name("itp", 2)
        result = compare_rasters(runs[4.0] / second, out / second, rtol=0.0, atol=0.0)
        assert result.equal, f"{second}:\n{result.report()}"
        for step in (1, 2):
            name = series_name("itp", step)
            assert not compare_rasters(runs[12.0] / name, out / name).equal, name

    @pytest.mark.unit
    def test_the_run_states_where_the_maximum_leaf_area_index_comes_from(self, tmp_path, caplog):
        constant = tmp_path / "constant"
        with caplog.at_level(logging.INFO, logger="rubem._dynamic_model"):
            run_model(str(constant))
        assert "Maximum leaf area index (LAI_max) constant 12.0 used" in caplog.text

        caplog.clear()
        tabled = tmp_path / "table"
        config = write_synthetic_dataset(str(tabled))
        table = write_lai_max_table(config)
        config["TABLES"]["lai_max"] = table
        config["CONSTANTS"]["lai_max_from_table"] = True
        with caplog.at_level(logging.INFO, logger="rubem._dynamic_model"):
            run_model(str(tabled), config=config)
        assert (
            f"Maximum leaf area index (LAI_max) read per land use class from '{table}'"
            in caplog.text
        )


class TestSampleMapRelease:
    """``sample_map`` is only read again by the time series writer when the
    writer cannot use the sample file path directly."""

    @pytest.mark.unit
    def test_the_sample_map_is_released_for_a_point_map_sample_file(self, tmp_path):
        """Point aggregation with a ``.map`` sample file hands the writer the
        file path directly; the full-grid field is not needed again."""
        config = write_synthetic_dataset(str(tmp_path))
        wrapper = DynamicFrameworkWrapper.load(ModelConfiguration(config, validate_input=False))
        model = wrapper.dynamic_model_concept

        wrapper.run()

        assert model.sample_vals is not None
        assert model.sample_map is None

    @pytest.mark.unit
    def test_the_sample_map_survives_subcatchment_aggregation(self, tmp_path):
        """Subcatchment aggregation builds the id map from the LDD; the writer
        reads it from the field, which must stay alive for the run."""
        config = write_synthetic_dataset(str(tmp_path))
        configuration = ModelConfiguration(config, validate_input=False)
        configuration.output_variables = configuration.output_variables.model_copy(
            update={"aggregation": "subcatchment"}
        )
        wrapper = DynamicFrameworkWrapper.load(configuration)
        model = wrapper.dynamic_model_concept

        wrapper.run()

        assert model.sample_map is not None


class TestRasterFileFormatAtRuntime:
    @pytest.mark.unit
    def test_disabling_the_pcraster_maps_writes_only_geotiffs(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        config["RASTER_FILE_FORMAT"] = {"map_raster_series": False, "tiff_raster_series": True}

        run_model(str(tmp_path), config=config)

        outputs = sorted(path.name for path in (tmp_path / "out").iterdir())
        assert not [name for name in outputs if name.endswith((".001", ".002"))], outputs
        assert [name for name in outputs if name.endswith(".tif")]
        assert [name for name in outputs if name.endswith(".csv")]

    @pytest.mark.unit
    def test_the_configured_no_data_value_reaches_the_geotiffs(self, tmp_path):
        """The GeoTIFF band declares the configured value and the cells the
        model leaves missing (the clone here has no missing cell, so a masked
        DEM cell is used to create one) carry it."""
        import numpy as np
        import pcraster as pcr

        from tests.helpers.compare import ensure_gdal_drivers
        from tests.helpers.synthetic import COLS, MISSING, ROWS

        config = write_synthetic_dataset(str(tmp_path))
        config["RASTER_FILE_FORMAT"] = {
            "map_raster_series": True,
            "tiff_raster_series": True,
            "no_data_value": -1,
        }
        ndvi_max_path = config["RASTERS"]["ndvi_max"]
        pcr.setclone(config["RASTERS"]["clone"])
        ndvi_max = pcr.pcr2numpy(pcr.readmap(ndvi_max_path), MISSING)
        ndvi_max[ROWS - 1, COLS - 1] = MISSING
        pcr.report(pcr.numpy2pcr(pcr.Scalar, ndvi_max, MISSING), ndvi_max_path)

        run_model(str(tmp_path), validate_input=False, config=config)

        ensure_gdal_drivers()
        from osgeo import gdal

        dataset = gdal.OpenEx(str(tmp_path / "out" / "itp0000001.tif"), gdal.GA_ReadOnly)
        try:
            band = dataset.GetRasterBand(1)
            assert band.GetNoDataValue() == -1
            array = band.ReadAsArray()
        finally:
            dataset = None
        assert array[ROWS - 1, COLS - 1] == -1
        assert np.count_nonzero(array == -1) == 1


class TestGeoreference:
    @pytest.mark.unit
    def test_the_georeference_crs_reaches_the_geotiff_outputs(self, tmp_path):
        from rubem.configuration.output_raster_base import read_raster_geometry
        from tests.helpers.compare import ensure_gdal_drivers

        config = write_synthetic_dataset(str(tmp_path))
        cols, rows, transformation, _ = read_raster_geometry(config["RASTERS"]["dem"])
        georeference = tmp_path / "maps" / "georeference.tif"
        ensure_gdal_drivers()
        from osgeo import gdal

        gdal.UseExceptions()
        dataset = gdal.GetDriverByName("GTiff").Create(
            str(georeference), cols, rows, 1, gdal.GDT_Float32
        )
        dataset.SetGeoTransform(transformation)
        dataset.SetProjection('LOCAL_CS["Engineering grid",UNIT["metre",1]]')
        dataset = None
        config["RASTERS"]["georeference"] = str(georeference)

        run_model(str(tmp_path), config=config)

        ensure_gdal_drivers()
        dataset = gdal.OpenEx(str(tmp_path / "out" / "itp0000001.tif"), gdal.GA_ReadOnly)
        try:
            assert "Engineering grid" in dataset.GetProjection()
            assert dataset.GetGeoTransform() == pytest.approx(transformation)
        finally:
            dataset = None

    @pytest.mark.unit
    def test_outputs_without_a_georeference_carry_no_crs(self, tmp_path):
        from tests.helpers.compare import ensure_gdal_drivers

        run_model(str(tmp_path))

        ensure_gdal_drivers()
        from osgeo import gdal

        dataset = gdal.OpenEx(str(tmp_path / "out" / "itp0000001.tif"), gdal.GA_ReadOnly)
        try:
            assert dataset.GetProjection() == ""
        finally:
            dataset = None


class TestDeprecatedAttributeNames:
    @pytest.mark.unit
    def test_the_old_wilting_point_spelling_warns_and_aliases_the_new_one(self, tmp_path):
        config = write_synthetic_dataset(str(tmp_path))
        wrapper = DynamicFrameworkWrapper.load(ModelConfiguration(config, validate_input=False))
        model = wrapper.dynamic_model_concept

        with pytest.warns(DeprecationWarning, match="soil_moistute_content_wilting_point"):
            model.soil_moistute_content_wilting_point = "sentinel"
        assert model.soil_moisture_content_wilting_point == "sentinel"

        model.soil_moisture_content_wilting_point = "updated"
        with pytest.warns(DeprecationWarning, match="soil_moistute_content_wilting_point"):
            assert model.soil_moistute_content_wilting_point == "updated"


def _set_rainy_days(config, value):
    """Rewrite the rainydays table of the synthetic dataset with ``value`` in every month."""
    with open(config["TABLES"]["rainydays"], "w", encoding="utf8") as handle:
        for month in range(1, 13):
            handle.write(f"{month}\t{value}\n")


def _run_daily(base_dir, timesteps=2):
    document = write_synthetic_daily_document(str(base_dir), timesteps=timesteps)
    DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()
    return document


class TestDailyInterception:
    @pytest.mark.unit
    def test_each_daily_step_is_one_event(self, tmp_path):
        """The daily interception is the monthly one with n_r = 1, step by step.

        The interception has no state: it depends only on P, the LAI (NDVI), alpha
        and a_v. A monthly run with a rainydays table of 1 in every month must
        therefore reproduce the daily interception at every step; the monthly run
        with the original table (10 to 12 days) must differ.
        """
        daily_dir = tmp_path / "daily"
        one_dir = tmp_path / "monthly_nr1"
        table_dir = tmp_path / "monthly_table"

        _run_daily(daily_dir)
        one_config = write_synthetic_dataset(str(one_dir))
        _set_rainy_days(one_config, 1)
        run_model(str(one_dir), config=one_config)
        run_model(str(table_dir))

        for step in (1, 2):
            name = series_name("itp", step)
            same = compare_rasters(daily_dir / "out" / name, one_dir / "out" / name)
            assert same.equal, f"{name}:\n{same.report()}"
            assert not compare_rasters(daily_dir / "out" / name, table_dir / "out" / name).equal

    @pytest.mark.unit
    def test_daily_rainy_days_table_does_not_change_the_interception(self, tmp_path):
        first_dir = tmp_path / "first"
        second_dir = tmp_path / "second"

        _run_daily(first_dir)
        document = write_synthetic_daily_document(str(second_dir))
        _set_rainy_days({"TABLES": {"rainydays": document["lookup_tables"]["rainy_days"]}}, 25)
        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        for step in (1, 2):
            name = series_name("itp", step)
            same = compare_rasters(first_dir / "out" / name, second_dir / "out" / name)
            assert same.equal, f"{name}:\n{same.report()}"


class TestDailySurfaceRunoff:
    @pytest.mark.unit
    def test_daily_p_md_is_the_rainfall_of_the_day(self, tmp_path):
        """The daily surface runoff is the monthly one with n_r = 1 at the first step.

        At the first step the states (soil moisture) start from the same initial
        conditions in both modes, so the monthly run with a rainydays table of 1
        must reproduce the daily surface runoff. From the second step on, the
        balance already differs through other components and the step by step
        comparison no longer holds.
        """
        daily_dir = tmp_path / "daily"
        one_dir = tmp_path / "monthly_nr1"
        table_dir = tmp_path / "monthly_table"

        _run_daily(daily_dir)
        one_config = write_synthetic_dataset(str(one_dir))
        _set_rainy_days(one_config, 1)
        run_model(str(one_dir), config=one_config)
        run_model(str(table_dir))

        name = series_name("srn", 1)
        same = compare_rasters(daily_dir / "out" / name, one_dir / "out" / name)
        assert same.equal, f"{name}:\n{same.report()}"
        assert not compare_rasters(daily_dir / "out" / name, table_dir / "out" / name).equal

    @pytest.mark.unit
    def test_daily_does_not_read_the_rainy_days_table(self, tmp_path):
        document = write_synthetic_daily_document(str(tmp_path))
        os.remove(document["lookup_tables"]["rainy_days"])

        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        assert (tmp_path / "out" / series_name("srn", 2)).is_file()

    @pytest.mark.unit
    def test_a_dry_day_has_no_runoff_and_no_missing_value(self, tmp_path):
        """P = 0 gives P_MD = 0, C_SR = 0 and SR = 0, without the 0/0 that n_r = 0 would cause."""
        import numpy as np
        import pcraster as pcr

        from tests.helpers.synthetic import CELL_SIZE, NORTH, WEST

        document = write_synthetic_daily_document(str(tmp_path))
        rain = document["raster_series"]["precipitation"]
        pcr.setclone(ROWS, COLS, CELL_SIZE, WEST, NORTH)
        pcr.report(
            pcr.numpy2pcr(pcr.Scalar, np.zeros((ROWS, COLS), dtype=np.float32), MISSING),
            os.path.join(rain["dir_path"], series_name("prec", 2)),
        )

        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        srn = pcr.pcr2numpy(pcr.readmap(str(tmp_path / "out" / series_name("srn", 2))), np.nan)
        itp = pcr.pcr2numpy(pcr.readmap(str(tmp_path / "out" / series_name("itp", 2))), np.nan)
        assert np.all(srn == 0.0)
        assert np.all(itp == 0.0)


class TestDryStepWithPotentialCoefficientOne:
    @pytest.mark.unit
    def test_a_dry_day_gives_no_missing_value_and_the_next_day_recovers(self, tmp_path):
        """C_wp = 0.99999... in float64 becomes 1.0 in float32.

        Manning 0.0175, theta_PM = 0.32 and weights (0.7875, 0.2125, 0) give
        C_per = 0.9 + 0.1 (theta_CC = 0.40, above theta_PM). On a dry day S5
        would be 0/0 and the missing value would enter the root zone moisture
        and stay there for every later step.
        """
        import numpy as np

        document = write_synthetic_daily_document(str(tmp_path), timesteps=3)
        tables = document["lookup_tables"]
        with open(tables["manning"], "w", encoding="utf8") as handle:
            handle.write("3 0.0175\n4 0.0175\n")
        with open(tables["t_wp"], "w", encoding="utf8") as handle:
            handle.write("1 0.32\n")
        # Field capacity above the wilting point, as in a real soil.
        with open(tables["t_fcap"], "w", encoding="utf8") as handle:
            handle.write("1 0.40\n")
        document["model_calibration_parameters"].update(w_1=0.7875, w_2=0.2125, w_3=0.0)
        document["model_initial_soil_conditions"]["t_ini"] = 0.6
        _write_uniform_series_member(document, "precipitation", "prec", 1, 0.0)

        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        for step in (1, 2, 3):
            for variable in ("srn", "smc", "rnf", "arn"):
                values = _read_output(tmp_path, variable, step)
                assert np.all(np.isfinite(values)), f"{variable} at step {step}"
        assert np.all(_read_output(tmp_path, "srn", 1) == 0.0)
        assert np.all(_read_output(tmp_path, "srn", 2) > 0.0)


def _write_uniform_series_member(document, series, prefix, step, value):
    """Overwrite the ``step`` raster of a series of the document with a uniform value."""
    import numpy as np
    import pcraster as pcr

    from tests.helpers.synthetic import CELL_SIZE, NORTH, WEST

    pcr.setclone(ROWS, COLS, CELL_SIZE, WEST, NORTH)
    pcr.report(
        pcr.numpy2pcr(pcr.Scalar, np.full((ROWS, COLS), value, dtype=np.float32), MISSING),
        os.path.join(document["raster_series"][series]["dir_path"], series_name(prefix, step)),
    )


def _read_output(directory, variable, step):
    import numpy as np
    import pcraster as pcr

    return pcr.pcr2numpy(pcr.readmap(str(directory / "out" / series_name(variable, step))), np.nan)


class TestDailyEvapotranspiration:
    @pytest.mark.unit
    def test_the_et_formula_is_the_same_in_both_modes(self, tmp_path):
        """At the first step the daily ET equals the monthly ET: the formula has no time step.

        The actual ET depends only on ETp, kc (NDVI), ks (initial soil moisture),
        kp, P and the area fractions, all equal at the first step of both modes.
        The rainy days table does not enter the ET.
        """
        daily_dir = tmp_path / "daily"
        monthly_dir = tmp_path / "monthly"

        _run_daily(daily_dir)
        run_model(str(monthly_dir))

        name = series_name("eta", 1)
        same = compare_rasters(daily_dir / "out" / name, monthly_dir / "out" / name)
        assert same.equal, f"{name}:\n{same.report()}"

    @staticmethod
    def _open_water_document(base_dir):
        """Daily document in which class 3 (step 1) is a cell fully covered by water."""
        document = write_synthetic_daily_document(str(base_dir))
        tables = document["lookup_tables"]
        for key, value in (("a_i", 0.0), ("a_o", 1.0), ("a_s", 0.0), ("a_v", 0.0)):
            with open(tables[key], "w", encoding="utf8") as handle:
                handle.write(f"3 {value}\n4 {value}\n")
        return document

    @pytest.mark.unit
    def test_a_water_cell_does_not_evaporate_on_a_dry_day(self, tmp_path):
        """RUBEM rule kept in daily mode: ET_ow = min(ETp/kp, P) with a_o = 1."""
        import numpy as np

        document = self._open_water_document(tmp_path)
        _write_uniform_series_member(document, "precipitation", "prec", 1, 0.0)

        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        assert np.all(_read_output(tmp_path, "eta", 1) == 0.0)
        assert np.all(_read_output(tmp_path, "srn", 1) == 0.0)

    @pytest.mark.unit
    def test_a_water_cell_evaporation_is_capped_at_the_daily_rainfall(self, tmp_path):
        import numpy as np

        document = self._open_water_document(tmp_path)
        # ETp/kp of step 1 is 85/0.8 = 106.25 mm; the rainfall of the day, 50 mm.
        _write_uniform_series_member(document, "precipitation", "prec", 1, 50.0)

        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        assert np.allclose(_read_output(tmp_path, "eta", 1), 50.0)
        assert np.allclose(_read_output(tmp_path, "srn", 1), 0.0)

    @pytest.mark.unit
    def test_the_impervious_area_evaporates_only_on_rainy_days(self, tmp_path):
        """ET_I = i_imp where P != 0 (S30): on a dry day the impervious part does not evaporate."""
        import numpy as np

        document = write_synthetic_daily_document(str(tmp_path))
        tables = document["lookup_tables"]
        # Class 3 (step 1) fully impervious.
        for key, value in (("a_i", 1.0), ("a_o", 0.0), ("a_s", 0.0), ("a_v", 0.0)):
            with open(tables[key], "w", encoding="utf8") as handle:
                handle.write(f"3 {value}\n4 {value}\n")
        _write_uniform_series_member(document, "precipitation", "prec", 2, 0.0)

        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        i_imp = document["model_constants"]["i_imp"]
        assert np.allclose(_read_output(tmp_path, "eta", 1), i_imp)
        assert np.all(_read_output(tmp_path, "eta", 2) == 0.0)


class TestDailyLateralFlow:
    @pytest.mark.unit
    def test_the_formula_is_the_same_in_both_modes(self, tmp_path):
        """At the first step the daily LF is the monthly one (same K_R, same moisture)."""
        daily_dir = tmp_path / "daily"
        monthly_dir = tmp_path / "monthly"

        _run_daily(daily_dir)
        run_model(str(monthly_dir))

        name = series_name("lfw", 1)
        same = compare_rasters(daily_dir / "out" / name, monthly_dir / "out" / name)
        assert same.equal, f"{name}:\n{same.report()}"

    @pytest.mark.unit
    def test_k_sat_is_read_as_a_depth_per_step(self, tmp_path):
        """In daily mode LF is proportional to the K_R of the table, with no calendar factor.

        Dividing the k_sat table by 30 (the rough mm/month to mm/day conversion,
        which belongs to the data) divides the LF of the first step by 30.
        """
        import numpy as np

        full_dir = tmp_path / "kr"
        scaled_dir = tmp_path / "kr_30"
        _run_daily(full_dir)
        document = write_synthetic_daily_document(str(scaled_dir))
        with open(document["lookup_tables"]["k_sat"], "w", encoding="utf8") as handle:
            handle.write(f"1 {38.29 / 30}\n")
        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        full = _read_output(full_dir, "lfw", 1)
        scaled = _read_output(scaled_dir, "lfw", 1)
        assert np.allclose(scaled * 30, full, rtol=1e-5)


class TestDailyRecharge:
    @pytest.mark.unit
    def test_the_formula_is_the_same_in_both_modes(self, tmp_path):
        """At the first step the daily REC is the monthly one (same K_R, same moisture)."""
        daily_dir = tmp_path / "daily"
        monthly_dir = tmp_path / "monthly"

        _run_daily(daily_dir)
        run_model(str(monthly_dir))

        name = series_name("rec", 1)
        same = compare_rasters(daily_dir / "out" / name, monthly_dir / "out" / name)
        assert same.equal, f"{name}:\n{same.report()}"

    @pytest.mark.unit
    def test_k_sat_is_read_as_a_depth_per_step(self, tmp_path):
        """In daily mode REC is proportional to the K_R of the table, with no calendar factor."""
        import numpy as np

        full_dir = tmp_path / "kr"
        scaled_dir = tmp_path / "kr_30"
        _run_daily(full_dir)
        document = write_synthetic_daily_document(str(scaled_dir))
        with open(document["lookup_tables"]["k_sat"], "w", encoding="utf8") as handle:
            handle.write(f"1 {38.29 / 30}\n")
        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        full = _read_output(full_dir, "rec", 1)
        scaled = _read_output(scaled_dir, "rec", 1)
        assert np.allclose(scaled * 30, full, rtol=1e-5)


class TestDailyBaseflow:
    @staticmethod
    def _recession_document(base_dir, timesteps=3):
        """Daily run without recharge (K_R = 0) and a saturated zone far above the threshold.

        The baseflow is then the pure recession of S33, BF_t = BF_0 * exp(-alpha_gw * t),
        counted in steps (days).
        """
        document = write_synthetic_daily_document(str(base_dir), timesteps=timesteps)
        with open(document["lookup_tables"]["k_sat"], "w", encoding="utf8") as handle:
            handle.write("1 0\n")
        document["model_initial_soil_conditions"].update(
            {"bfw_ini": 1.0, "bfw_lim": 1.0, "s_sat_ini": 1000.0}
        )
        return document

    @pytest.mark.unit
    def test_the_recession_is_exp_minus_alpha_gw_per_day(self, tmp_path):
        import math

        import numpy as np

        document = self._recession_document(tmp_path)
        alpha_gw = document["model_calibration_parameters"]["alpha_gw"]

        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        for step in (1, 2, 3):
            assert np.allclose(
                _read_output(tmp_path, "bfw", step), math.exp(-alpha_gw * step), rtol=1e-5
            )

    @pytest.mark.unit
    def test_the_formula_is_the_same_in_both_modes(self, tmp_path):
        """At the first step the daily BF is the monthly one (same alpha_gw, BF_0 and recharge)."""
        daily_dir = tmp_path / "daily"
        monthly_dir = tmp_path / "monthly"

        _run_daily(daily_dir)
        run_model(str(monthly_dir))

        name = series_name("bfw", 1)
        same = compare_rasters(daily_dir / "out" / name, monthly_dir / "out" / name)
        assert same.equal, f"{name}:\n{same.report()}"

    @pytest.mark.unit
    @pytest.mark.parametrize("alpha_gw", [0.027, 0.091, 0.178])
    def test_the_current_range_accepts_typical_daily_recessions(self, tmp_path, alpha_gw):
        """The range [0.01, 1.0] accepts daily recessions with memories of about 6 to 37 days."""
        document = write_synthetic_daily_document(str(tmp_path))
        document["model_calibration_parameters"]["alpha_gw"] = alpha_gw

        loaded = ModelConfiguration(document, validate_input=False)

        assert loaded.calibration_parameters.alpha_gw == alpha_gw

    @pytest.mark.unit
    def test_a_value_below_the_range_is_refused_in_daily_mode_too(self, tmp_path):
        """The range does not change with the time step: a value below 0.01 is refused."""
        document = write_synthetic_daily_document(str(tmp_path))
        document["model_calibration_parameters"]["alpha_gw"] = 0.006207

        with pytest.raises(ValueError, match="alpha_gw"):
            ModelConfiguration(document, validate_input=False)


class TestDailySoilMoisture:
    @pytest.mark.unit
    def test_the_root_zone_balance_closes_every_day(self, tmp_path):
        """S1/S2: TU_R,t = TU_R,t-1 + (P - I) - SR - LF - REC - ET_R, step by step.

        Starting at half saturation, with 5 mm/day of rainfall and 2 mm/day of ETp,
        the moisture stays inside (0, TU_sat), away from the bounds of S12, and the
        balance residual computed from the model outputs is zero (Float32).
        """
        import numpy as np

        document = write_synthetic_daily_document(str(tmp_path), timesteps=3)
        document["model_initial_soil_conditions"]["t_ini"] = 0.5
        for step in (1, 2, 3):
            _write_uniform_series_member(document, "precipitation", "prec", step, 5.0)
            _write_uniform_series_member(document, "etp", "etp", step, 2.0)

        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        # TU_sat = Tsat * dg * Zr * 10 of the synthetic dataset; TU_R,0 = t_ini * TU_sat.
        tu_sat = 0.46 * 1.54 * 150.39 * 10
        previous = np.full((ROWS, COLS), 0.5 * tu_sat)
        for step in (1, 2, 3):
            out = {v: _read_output(tmp_path, v, step) for v in ("smc", "itp", "srn", "lfw", "rec")}
            eta = _read_output(tmp_path, "eta", step)
            expected = previous + 5.0 - out["itp"] - out["srn"] - out["lfw"] - out["rec"] - eta
            assert np.all((out["smc"] > 0) & (out["smc"] < tu_sat))
            assert np.allclose(out["smc"], expected, atol=1e-3)
            previous = out["smc"]


class TestDailyDischarge:
    @pytest.mark.unit
    def test_the_daily_discharge_divides_the_depth_by_one_day(self, tmp_path):
        """S35: the same depth gives 31 times more discharge over a day than over January.

        At the first step the total cell depth (RNF = SR + LF + BF) of the daily run
        is that of the monthly run with a rainydays table of 1, and the previous
        discharge is zero in both modes. The daily discharge (ARN) must then be the
        January monthly one times 31 (86 400 s against 31 x 86 400 s).
        """
        import numpy as np

        daily_dir = tmp_path / "daily"
        one_dir = tmp_path / "monthly_nr1"

        _run_daily(daily_dir)
        one_config = write_synthetic_dataset(str(one_dir))
        _set_rainy_days(one_config, 1)
        run_model(str(one_dir), config=one_config)

        name = series_name("rnf", 1)
        same = compare_rasters(daily_dir / "out" / name, one_dir / "out" / name)
        assert same.equal, f"{name}:\n{same.report()}"
        daily = _read_output(daily_dir, "arn", 1)
        monthly = _read_output(one_dir, "arn", 1)
        assert np.allclose(daily, 31 * monthly, rtol=1e-5)

    @pytest.mark.unit
    def test_the_x_filter_acts_per_day(self, tmp_path):
        """S35: Q_t = x * Q_{t-1} + (1 - x) * accuflux(LDD, 0.001 * A * RNF_t / 86400), per day."""
        import numpy as np
        import pcraster as pcr

        from tests.helpers.synthetic import CELL_SIZE, NORTH, WEST

        document = _run_daily(tmp_path, timesteps=3)
        x = document["model_calibration_parameters"]["x"]
        pcr.setclone(ROWS, COLS, CELL_SIZE, WEST, NORTH)
        ldd = pcr.readmap(document["rasters"]["ldd"])

        previous = np.zeros((ROWS, COLS))
        for step in (1, 2, 3):
            rnf = pcr.readmap(str(tmp_path / "out" / series_name("rnf", step)))
            volume = rnf * (CELL_SIZE * CELL_SIZE) * 0.001 / 86400
            accumulated = pcr.pcr2numpy(pcr.accuflux(ldd, volume), np.nan)
            expected = x * previous + (1 - x) * accumulated
            arn = _read_output(tmp_path, "arn", step)
            assert np.allclose(arn, expected, rtol=1e-5)
            previous = arn


def _run_daily_routed(base_dir, timesteps=3, x=None, **channel):
    """Run the synthetic daily dataset with channel routing; return (document, model)."""
    from tests.helpers.synthetic import write_synthetic_channel

    document = write_synthetic_daily_document(str(base_dir), timesteps=timesteps)
    document["channel_routing"] = write_synthetic_channel(base_dir, **channel)
    if x is not None:
        document["model_calibration_parameters"]["x"] = x
    wrapper = DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False))
    wrapper.run()
    return document, wrapper.dynamic_model_concept


class TestChannelRouting:
    """Kinematic wave in the channel (top synthetic row), accuflux + x on the hillslope."""

    @pytest.mark.unit
    def test_the_generated_volume_leaves_at_the_outlet_or_stays_in_the_channel(self, tmp_path):
        """With x = 0, sum 0.001 A RNF = sum ARN_outlet 86 400 + final channel storage.

        The mean discharge of the step at the outlet times the length of the day
        is the volume that left; what did not leave is in the channel,
        A dx = alpha Q^beta dx per cell.
        """
        import numpy as np
        import pcraster as pcr

        from rubem._dynamic_model import KINEMATIC_BETA
        from tests.helpers.synthetic import CELL_SIZE

        days = 4
        _, model = _run_daily_routed(tmp_path, timesteps=days, x=0.0)

        generated = sum(
            np.nansum(_read_output(tmp_path, "rnf", step)) * CELL_SIZE**2 * 0.001
            for step in range(1, days + 1)
        )
        left = sum(_read_output(tmp_path, "arn", step)[0, 0] * 86400 for step in range(1, days + 1))
        storage = pcr.pcr2numpy(
            model.channel_alpha * model.channel_discharge**KINEMATIC_BETA * model.channel_length,
            np.nan,
        )
        stored = np.nansum(storage)

        assert stored > 0
        assert left + stored == pytest.approx(generated, rel=1e-4)

    @pytest.mark.unit
    def test_the_channel_holds_part_of_the_volume_of_the_day(self, tmp_path):
        """On the first day the outlet discharge is lower with the channel than without (x = 0)."""
        routed_dir = tmp_path / "channel"
        instant_dir = tmp_path / "accuflux"

        _run_daily_routed(routed_dir, timesteps=2, x=0.0, width=None)
        document = write_synthetic_daily_document(str(instant_dir), timesteps=2)
        document["model_calibration_parameters"]["x"] = 0.0
        DynamicFrameworkWrapper.load(ModelConfiguration(document, validate_input=False)).run()

        routed = _read_output(routed_dir, "arn", 1)[0, 0]
        instant = _read_output(instant_dir, "arn", 1)[0, 0]
        assert 0 < routed < instant

    @pytest.mark.unit
    def test_on_the_hillslope_the_x_filter_acts_on_the_accuflux_to_the_channel(self, tmp_path):
        """Outside the channel, ARN_t = x ARN_{t-1} + (1 - x) accuflux(hillslope LDD, q_t).

        On the synthetic grid the lower rows drain north: the middle row
        receives the bottom one, and both stop at the channel (top row).
        """
        import numpy as np

        from tests.helpers.synthetic import CELL_SIZE

        document, _ = _run_daily_routed(tmp_path, timesteps=3)
        x = document["model_calibration_parameters"]["x"]

        previous = np.zeros((2, COLS))
        for step in (1, 2, 3):
            q = _read_output(tmp_path, "rnf", step)[1:, :] * CELL_SIZE**2 * 0.001 / 86400
            accumulated = np.vstack([q[0] + q[1], q[1]])
            expected = x * previous + (1 - x) * accumulated
            arn = _read_output(tmp_path, "arn", step)[1:, :]
            assert np.allclose(arn, expected, rtol=1e-5)
            previous = arn

    @pytest.mark.unit
    def test_a_channel_that_leaves_the_network_before_the_outlet_is_refused(self, tmp_path):
        """Channel only at (0, 1) and (0, 2): (0, 1) drains to the outlet (0, 0), outside it."""
        import numpy as np

        width = np.full((ROWS, COLS), MISSING)
        width[0, 1:] = 5.0

        with pytest.raises(ValueError, match="drain into a cell outside the channel"):
            _run_daily_routed(tmp_path, timesteps=2, width=width)


class TestSeriesResolvers:
    @pytest.mark.unit
    def test_the_run_reads_the_rasters_the_resolvers_answer(self, tmp_path):
        """A monthly NDVI set pointing every month at the step-1 raster must
        reproduce the run whose step-2 NDVI is a copy of step 1."""
        from datetime import date

        from rubem.configuration.raster_series_resolver import MonthlySeriesResolver

        resolved_dir = tmp_path / "resolved"
        duplicate_dir = tmp_path / "duplicate"
        distinct_dir = tmp_path / "distinct"

        resolved_config = write_synthetic_dataset(str(resolved_dir))
        configuration = ModelConfiguration(resolved_config, validate_input=False)
        first_ndvi = os.path.join(resolved_config["DIRECTORIES"]["ndvi"], series_name("ndvi", 1))
        configuration.series_resolvers["ndvi"] = MonthlySeriesResolver(
            "ndvi", {month: first_ndvi for month in range(1, 13)}, date(2000, 1, 1)
        )
        DynamicFrameworkWrapper.load(configuration).run()

        duplicate_config = write_synthetic_dataset(str(duplicate_dir))
        maps = duplicate_dir / "maps" / "ndvi"
        shutil.copyfile(maps / series_name("ndvi", 1), maps / series_name("ndvi", 2))
        run_model(str(duplicate_dir), config=duplicate_config)

        run_model(str(distinct_dir))

        for name in expected_outputs():
            if not name.endswith(".002"):
                continue
            same = compare_rasters(resolved_dir / "out" / name, duplicate_dir / "out" / name)
            assert same.equal, f"{name}:\n{same.report()}"
        differs = compare_rasters(
            resolved_dir / "out" / "itp00000.002", distinct_dir / "out" / "itp00000.002"
        )
        assert not differs.equal

    @pytest.mark.unit
    def test_the_daily_step_advances_the_date_by_day(self, tmp_path, caplog):
        from datetime import date

        document = write_synthetic_daily_document(str(tmp_path), timesteps=3)
        configuration = ModelConfiguration(document, validate_input=False)

        with caplog.at_level(logging.INFO, logger="rubem._dynamic_model"):
            DynamicFrameworkWrapper.load(configuration).run()

        for step in (1, 2, 3):
            label = date(2000, 1, step).strftime("%d/%b/%Y")
            assert f"Cycle {step} of 3 ({label})" in caplog.text

    @pytest.mark.unit
    def test_the_monthly_step_still_advances_by_month(self, tmp_path, caplog):
        from datetime import date

        with caplog.at_level(logging.INFO, logger="rubem._dynamic_model"):
            run_model(str(tmp_path))

        for step, month in ((1, 1), (2, 2)):
            label = date(2000, month, 1).strftime("%b/%Y")
            assert f"Cycle {step} of 2 ({label})" in caplog.text

    @pytest.mark.unit
    def test_a_missing_strict_step_fails_with_the_series_and_step(self, tmp_path):
        from rubem.configuration.raster_series_resolver import DirectorySeriesResolver

        config = write_synthetic_dataset(str(tmp_path))
        configuration = ModelConfiguration(config, validate_input=False)
        configuration.series_resolvers["kp"] = DirectorySeriesResolver(
            "kp", str(tmp_path / "nowhere"), "kp"
        )

        with pytest.raises(RuntimeError, match="kp series has no raster for step 1"):
            DynamicFrameworkWrapper.load(configuration).run()
