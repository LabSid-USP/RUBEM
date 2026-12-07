"""Conformity of a daily run with the independent reference of S1 to S35.

The reference (:mod:`tests.paper.reference`) evaluates one step of the
formulation in float64 without importing anything from the model. The daily
step is the reference step with two inputs changed:

* ``rainy_days = 1``: every day is a single rain event (S16) and
  ``P_MD = P`` (S5);
* ``days_in_month = 1``: the discharge divides the depth of the day by
  86 400 s (S35).

The other terms (K_R, alpha_gw, x, i_imp) are per time step and do not change.
The run starts from ``t_ini = 0.6``, below saturation, so the S4 product
``C_SR C_h (P - I)`` is evaluated from the first step on: a wrong ``P_MD``
(for example ``P/30``) or a zeroed ``C_SR`` changes the surface runoff and
fails the test. With ``t_ini = 1`` the first step takes the saturation rule
(``SR = P - I``), where ``C_SR`` does not enter.

The period runs from 2000-02-27 to 2000-03-03, across 29 February and a month
boundary: no daily term may depend on the calendar. The configuration is
loaded with the input validation on.
"""

from dataclasses import replace

import numpy as np
import pcraster as pcr
import pytest

from rubem.configuration.model_configuration import ModelConfiguration
from rubem.configuration.model_configuration_file import ModelConfigurationFile
from rubem.configuration.model_configuration_file_v1 import ModelConfigurationFileV1
from rubem.core import DynamicFrameworkWrapper
from tests.helpers.synthetic import write_synthetic_dataset
from tests.paper import reference
from tests.paper.test_reference_step import (
    ATOL,
    RTOL,
    _build_inputs,
    _build_parameters,
    _build_tables,
    _read_classes,
    _read_field,
    _read_lookup_table,
    _read_model_outputs,
)

DAYS = 6
START, FINISH = "2000-02-27", "2000-03-03"
T_INI = 0.6


@pytest.fixture(scope="module")
def daily_model_and_reference(tmp_path_factory):
    """Run the daily model and the reference recursion on the same data."""
    base_dir = str(tmp_path_factory.mktemp("reference_daily"))
    config = write_synthetic_dataset(base_dir, timesteps=DAYS)
    config["INITIAL_SOIL_CONDITIONS"]["t_ini"] = T_INI
    document = ModelConfigurationFileV1.from_legacy(
        ModelConfigurationFile.model_validate(config)
    ).to_dict()
    document["simulation_period"] = {"start": START, "finish": FINISH, "time_step": "daily"}
    loaded = ModelConfiguration(document)
    assert (loaded.simulation_period.first_step, loaded.simulation_period.last_step) == (1, DAYS)
    DynamicFrameworkWrapper.load(loaded).run()

    pcr.setclone(config["RASTERS"]["clone"])
    tables = _build_tables(config)
    params = _build_parameters(config)
    soil = _read_classes(config["RASTERS"]["soil"])
    static = {
        "ndvi_min": _read_field(config["RASTERS"]["ndvi_min"]),
        "ndvi_max": _read_field(config["RASTERS"]["ndvi_max"]),
        "soil": soil,
        "slope": pcr.pcr2numpy(pcr.slope(pcr.readmap(config["RASTERS"]["dem"])), np.nan).astype(
            np.float64
        ),
        "ldd": pcr.pcr2numpy(pcr.readmap(config["RASTERS"]["ldd"]), 0).astype(np.uint8),
        "rainy_days": _read_lookup_table(config["TABLES"]["rainydays"]),
    }
    initial = config["INITIAL_SOIL_CONDITIONS"]
    saturation = reference.saturation_mm(tables, soil)
    state = reference.State(
        tu_r=initial["t_ini"] * saturation,
        tu_s=np.full(saturation.shape, float(initial["s_sat_ini"])),
        bf=np.full(saturation.shape, float(initial["bfw_ini"])),
        q_prev=np.zeros(saturation.shape),
    )

    initial_state = state
    paired = {}
    for step in range(1, DAYS + 1):
        # The daily step of the reference: one event per day and 86 400 s per step.
        inputs = replace(_build_inputs(config, step, static), rainy_days=1.0, days_in_month=1.0)
        outputs, state = reference.step(inputs, tables, params, state)
        paired[step] = (_read_model_outputs(config, step), outputs, inputs)
    return {"steps": paired, "tables": tables, "params": params, "initial": initial_state}


class TestDailyReference:
    @pytest.mark.paper
    @pytest.mark.parametrize("step", range(1, DAYS + 1))
    @pytest.mark.parametrize("variable", reference.OUTPUT_VARIABLES)
    def test_every_daily_output_follows_the_reference(
        self, daily_model_and_reference, step, variable
    ):
        model, expected, _ = daily_model_and_reference["steps"][step]

        np.testing.assert_allclose(model[variable], expected[variable], rtol=RTOL, atol=ATOL)

    @pytest.mark.paper
    @pytest.mark.parametrize("step", range(1, DAYS + 1))
    def test_no_step_takes_the_saturation_rule(self, daily_model_and_reference, step):
        """S4 is evaluated in full (SR < P - I): the branch where C_SR and P_MD enter.

        On the saturated branch SR = P - I, and a wrong P_MD would go unnoticed.
        """
        _, expected, inputs = daily_model_and_reference["steps"][step]

        assert np.all(expected["srn"] < inputs.p - expected["itp"])

    @pytest.mark.paper
    def test_the_monthly_reading_of_p_md_gives_another_runoff(self, daily_model_and_reference):
        """With P_MD = P/30 (and d_P = 30) the reference differs from the model on day 1.

        This makes sure the comparison above tells the daily reading from the monthly one.
        """
        fixture = daily_model_and_reference
        model, _, inputs = fixture["steps"][1]
        monthly_reading, _ = reference.step(
            replace(inputs, rainy_days=30.0),
            fixture["tables"],
            fixture["params"],
            fixture["initial"],
        )

        assert not np.allclose(monthly_reading["srn"], model["srn"], rtol=RTOL, atol=ATOL)
