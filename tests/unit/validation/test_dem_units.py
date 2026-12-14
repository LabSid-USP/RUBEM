import pytest
from osgeo import osr

from rubem.validation.dem_units import check_dem_units, dem_horizontal_units

pytestmark = pytest.mark.unit

DEGREE_GRID = (-49.6871, 1 / 216, 0.0, -25.2259, 0.0, -1 / 216)
UTM_GRID = (650000.0, 500.0, 0.0, 7200000.0, 0.0, -500.0)


def _wkt(epsg=None, *, local_unit=None):
    reference = osr.SpatialReference()
    if epsg is not None:
        reference.ImportFromEPSG(epsg)
    else:
        reference.SetLocalCS("Engineering grid")
        reference.SetLinearUnits(*local_unit)
    return reference.ExportToWkt()


class TestHorizontalUnits:
    def test_a_geographic_system_is_in_degrees(self):
        units = dem_horizontal_units(_wkt(4326), DEGREE_GRID, 158, 133)

        assert (units.degrees, units.basis, units.degrees_per_unit) == (True, "crs", 1.0)
        assert "in degrees (geographic coordinate reference system)" in units.message
        assert "converted to metres" in units.message

    def test_a_geographic_system_in_grads_is_converted_to_degrees(self):
        units = dem_horizontal_units(_wkt(4807), DEGREE_GRID, 158, 133)

        assert (units.degrees, units.unit) == (True, "grad")
        assert units.degrees_per_unit == pytest.approx(0.9, rel=1e-12)
        assert "in grad (geographic coordinate reference system), 0.9 degree each" in (
            units.message
        )

    def test_a_projected_system_in_metres_is_not_converted(self):
        units = dem_horizontal_units(_wkt(31983), UTM_GRID, 10, 10)

        assert (units.degrees, units.metres_per_unit, units.basis) == (False, 1.0, "crs")
        assert units.message == "The DEM grid is in metres; the slope is not converted."

    def test_a_projected_system_in_feet_is_converted_by_its_factor(self):
        units = dem_horizontal_units(_wkt(2227), UTM_GRID, 10, 10)

        assert not units.degrees
        assert units.metres_per_unit == pytest.approx(0.3048006096)
        assert "converted to metres by that factor" in units.message

    def test_a_local_system_in_metres_is_not_converted(self):
        units = dem_horizontal_units(_wkt(local_unit=("metre", 1.0)), UTM_GRID, 10, 10)

        assert (units.degrees, units.metres_per_unit, units.local) == (False, 1.0, True)
        assert units.message == (
            "The DEM grid has a local coordinate reference system in metre; "
            "the slope is not converted."
        )

    def test_without_a_system_degrees_are_the_default(self):
        units = dem_horizontal_units("", DEGREE_GRID, 158, 133)

        assert (units.degrees, units.basis) == (True, "assumed")
        assert "no coordinate reference system and is assumed to be in degrees" in units.message

    @pytest.mark.parametrize(
        "grid",
        [UTM_GRID, (0.0, 500.0, 0.0, 1500.0, 0.0, -500.0)],
        ids=["utm", "synthetic"],
    )
    def test_without_a_system_coordinates_that_cannot_be_degrees_are_metres(self, grid):
        units = dem_horizontal_units(None, grid, 3, 3)

        assert (units.degrees, units.metres_per_unit, units.basis) == (False, 1.0, "coordinates")
        assert "coordinates cannot be degrees" in units.message

    def test_an_unreadable_system_counts_as_none(self):
        assert dem_horizontal_units("not a WKT", DEGREE_GRID, 158, 133).basis == "assumed"


class TestWarning:
    def test_metres_identified_by_a_projected_system_are_only_logged(self):
        units = dem_horizontal_units(_wkt(31983), UTM_GRID, 10, 10)

        assert check_dem_units(units, "dem.tif") is None

    @pytest.mark.parametrize(
        ("wkt", "grid"),
        [
            (_wkt(4326), DEGREE_GRID),
            ("", DEGREE_GRID),
            ("", UTM_GRID),
            (_wkt(2227), UTM_GRID),
        ],
        ids=["geographic", "assumed-degrees", "coordinates-metres", "feet"],
    )
    def test_every_other_case_warns_without_blocking(self, wkt, grid):
        units = dem_horizontal_units(wkt, grid, 10, 10)

        problem = check_dem_units(units, "dem.map")

        assert problem is not None
        assert not problem.blocking
        assert problem.reason == units.message
        assert problem.file == "dem.map"

    @pytest.mark.parametrize(
        ("wkt", "grid"),
        [
            (_wkt(4326), DEGREE_GRID),
            (_wkt(4807), DEGREE_GRID),
            (_wkt(2227), UTM_GRID),
            (_wkt(local_unit=("metre", 1.0)), UTM_GRID),
        ],
        ids=["degrees", "grads", "feet", "local-metres"],
    )
    def test_a_known_system_is_told_to_use_a_projected_system_in_metres(self, wkt, grid):
        problem = check_dem_units(dem_horizontal_units(wkt, grid, 10, 10), "dem.tif")

        assert problem is not None
        assert not problem.blocking
        assert problem.implication.endswith(
            "The recommended input is a DEM in a projected coordinate reference system in metres."
        )
        assert "Supply the coordinate reference system" not in problem.implication

    @pytest.mark.parametrize("grid", [DEGREE_GRID, UTM_GRID], ids=["degrees", "metres"])
    def test_a_unit_inferred_without_a_system_asks_for_the_system(self, grid):
        problem = check_dem_units(dem_horizontal_units("", grid, 10, 10), "dem.map")

        assert problem is not None
        assert "Supply the coordinate reference system of the DEM" in problem.implication
        assert "recommended input" not in problem.implication


class TestConfiguration:
    def test_the_regression_dataset_is_assumed_in_degrees_and_reported(self, tmp_path):
        from rubem.configuration.model_configuration import ModelConfiguration
        from tests.helpers.config import base_model_config

        configuration = ModelConfiguration(base_model_config(str(tmp_path)))

        assert (configuration.dem_units.degrees, configuration.dem_units.basis) == (
            True,
            "assumed",
        )
        warnings = [
            p for p in configuration.problems if p.description.startswith("Horizontal unit")
        ]
        assert [p.blocking for p in warnings] == [False]

    def test_without_validation_the_unit_is_identified_but_not_reported(self, tmp_path):
        from rubem.configuration.model_configuration import ModelConfiguration
        from tests.helpers.config import base_model_config

        configuration = ModelConfiguration(base_model_config(str(tmp_path)), validate_input=False)

        assert configuration.dem_units.degrees
        assert not [p for p in configuration.problems if p.description.startswith("Horizontal")]
