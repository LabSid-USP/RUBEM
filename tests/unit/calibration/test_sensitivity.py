"""The sensitivity simulation and the comparison of two objective samples."""

import json
import pickle

import numpy as np
import pytest

from rubem.api import Model
from rubem.calibration import objective as objective_module
from rubem.calibration._worker import (
    EvaluationContext,
    SensitivityEvaluation,
    evaluate_sensitivity,
)
from rubem.calibration.objective import (
    ObjectiveSample,
    Series,
    compare_sensitivity,
    evaluate_sensitivity_series,
    evaluate_series,
)
from rubem.calibration.parameters import FREE_PARAMETERS, decision_space
from tests.unit.calibration.test_worker import (
    KH,
    SPECIFIC_YIELD,
    Dataset,
    ModflowDocument,
)


def series(steps, **stations):
    """A :class:`Series` built from plain lists."""
    return Series(
        steps=np.asarray(steps, dtype=np.int64),
        stations={
            station: np.asarray(values, dtype=np.float64) for station, values in stations.items()
        },
    )


def sample(**stations):
    """An :class:`ObjectiveSample` from ``name=(steps, values)``."""
    return ObjectiveSample(
        stations={
            name: np.asarray(values, dtype=np.float64) for name, (_, values) in stations.items()
        },
        steps={name: np.asarray(steps, dtype=np.int64) for name, (steps, _) in stations.items()},
    )


class TestObjectiveSample:
    @pytest.mark.unit
    def test_the_sample_is_the_simulated_values_of_the_valid_pairs(self):
        # Step 1 is inside the spin-up. Step 4 is a gap in the simulation of A.
        # The compared pairs of A are steps 2 and 3, and the values are the
        # simulated ones, [0, 3], not the observations. B's observations do not
        # vary after the spin-up, so it has no efficiency and stays out.
        simulated = series([1, 2, 3, 4], A=[10.0, 0.0, 3.0, -1.0], B=[1.0, 2.0, 3.0, 4.0])
        observed = series([1, 2, 3, 4], A=[1.0, 0.0, 4.0, 8.0], B=[1.0, 2.0, 2.0, 2.0])

        _, _, taken = evaluate_sensitivity_series(
            simulated, observed, spinup_steps=1, stations=("A", "B")
        )

        assert list(taken.stations) == ["A"]
        assert taken.steps["A"].tolist() == [2, 3]
        assert taken.stations["A"].tolist() == [0.0, 3.0]
        mean, metrics = evaluate_series(simulated, observed, spinup_steps=1, stations=("A", "B"))
        assert taken.stations["A"].size == metrics["A"].pairs
        assert metrics["B"].nse is None
        assert mean == metrics["A"].nse

    @pytest.mark.unit
    def test_a_station_outside_the_selection_is_left_out(self):
        simulated = series([1, 2, 3], A=[1.0, 2.0, 3.0], B=[4.0, 5.0, 6.0])
        observed = series([1, 2, 3], A=[1.0, 2.0, 4.0], B=[4.0, 5.0, 7.0])

        _, _, taken = evaluate_sensitivity_series(simulated, observed, stations=("A",))

        assert list(taken.stations) == ["A"]

    @pytest.mark.unit
    def test_only_the_shared_steps_are_kept(self):
        simulated = series([1, 2, 5], A=[9.0, 1.0, 2.0])
        observed = series([2, 5, 9], A=[1.0, 3.0, 9.0])

        _, _, taken = evaluate_sensitivity_series(simulated, observed)

        assert taken.steps["A"].tolist() == [2, 5]
        assert taken.stations["A"].tolist() == [1.0, 2.0]

    @pytest.mark.unit
    def test_no_efficiency_is_the_refusal_of_the_objective(self):
        simulated = series([1, 2, 3], A=[1.0, 2.0, 3.0])
        observed = series([1, 2, 3], A=[5.0, 5.0, 5.0])

        with pytest.raises(ValueError, match="without variance"):
            evaluate_sensitivity_series(simulated, observed)


class TestCompareSensitivity:
    @pytest.mark.unit
    def test_the_maximum_absolute_change_relative_to_the_reference_magnitude(self):
        # The largest change is 3, and the largest reference value is 10,
        # so the relative change is 0.3. Station order does not matter.
        reference = sample(B=([1, 2], [10.0, 10.0]), A=([1, 2], [2.0, 4.0]))
        moved = sample(A=([1, 2], [2.0, 7.0]), B=([1, 2], [10.0, 10.0]))

        absolute, relative = compare_sensitivity(reference, moved)

        assert absolute == 3.0
        assert relative == pytest.approx(0.3)
        assert type(absolute) is float
        assert type(relative) is float

    @pytest.mark.unit
    def test_identical_samples_have_no_change(self):
        reference = sample(A=([1, 2], [0.0, 0.0]))

        assert compare_sensitivity(reference, reference) == (0.0, 0.0)

    @pytest.mark.unit
    def test_a_change_away_from_zero_keeps_the_absolute_difference(self):
        reference = sample(A=([1, 2], [0.0, 0.0]))
        moved = sample(A=([1, 2], [0.0, 4.0]))

        assert compare_sensitivity(reference, moved) == (4.0, None)

    @pytest.mark.unit
    def test_an_overflowing_ratio_keeps_the_absolute_difference(self):
        reference = sample(A=([1], [1e-308]))
        moved = sample(A=([1], [1e308]))

        absolute, relative = compare_sensitivity(reference, moved)

        assert absolute > 0.0
        assert relative is None

    @pytest.mark.unit
    def test_a_different_station_is_an_error(self):
        reference = sample(A=([1, 2], [1.0, 2.0]), B=([1, 2], [1.0, 3.0]))
        moved = sample(A=([1, 2], [1.0, 2.0]))

        with pytest.raises(ValueError, match="same stations") as failure:
            compare_sensitivity(reference, moved)

        message = str(failure.value)
        assert "A, B" in message and message.endswith("A.")

    @pytest.mark.unit
    def test_a_different_time_step_is_an_error(self):
        reference = sample(A=([1, 2, 3], [1.0, 2.0, 3.0]))
        moved = sample(A=([1, 3], [1.0, 3.0]))

        with pytest.raises(ValueError, match="same time steps") as failure:
            compare_sensitivity(reference, moved)

        assert "[1, 2, 3]" in str(failure.value) and "[1, 3]" in str(failure.value)

    @pytest.mark.unit
    def test_a_gap_in_one_simulation_is_a_different_coverage(self):
        observed = series([1, 2, 3], A=[1.0, 2.0, 4.0])
        _, _, reference = evaluate_sensitivity_series(
            series([1, 2, 3], A=[1.0, 2.0, 3.0]), observed
        )
        _, _, moved = evaluate_sensitivity_series(
            series([1, 2, 3], A=[1.0, -9999.0, 3.0]), observed
        )

        with pytest.raises(ValueError, match="station A"):
            compare_sensitivity(reference, moved)


class TestEvaluateSensitivity:
    @pytest.mark.unit
    def test_one_run_returns_the_objective_sample_and_writes_nothing(self, tmp_path, monkeypatch):
        dataset = Dataset(tmp_path)
        runs = []
        comparisons = []
        original_from_config = Model.from_config
        original_comparison = objective_module._comparison

        def from_config(*args, **kwargs):
            model = original_from_config(*args, **kwargs)
            run = model.run

            def counted():
                runs.append(1)
                return run()

            model.run = counted
            return model

        def comparison(*args, **kwargs):
            comparisons.append(1)
            return original_comparison(*args, **kwargs)

        monkeypatch.setattr(Model, "from_config", from_config)
        monkeypatch.setattr(objective_module, "_comparison", comparison)

        result = evaluate_sensitivity(dataset.vector, dataset.context())

        assert runs == [1]
        assert comparisons == [1]
        assert result.error is None
        assert result.nse == pytest.approx(1.0, abs=1e-12)
        assert sorted(result.station_metrics) == ["1", "2"]
        assert result.series.steps["1"].tolist() == [1, 2, 3]
        assert result.series.stations["1"] == pytest.approx(
            dataset.context().observed.stations["1"]
        )
        json.dumps(result.station_metrics, allow_nan=False)
        assert list(dataset.temp_dir.iterdir()) == []
        assert dataset.records() == []

    @pytest.mark.unit
    def test_spinup_and_the_station_selection_bound_the_sample(self, tmp_path):
        dataset = Dataset(tmp_path)

        result = evaluate_sensitivity(
            dataset.vector, dataset.context(spinup_steps=1, stations=("1",))
        )

        assert result.error is None
        assert list(result.series.stations) == ["1"]
        assert result.series.steps["1"].tolist() == [2, 3]
        assert sorted(result.station_metrics) == ["1", "2"]
        assert result.station_metrics["2"]["nse"] == pytest.approx(1.0, abs=1e-12)

    @pytest.mark.unit
    def test_an_inadmissible_candidate_is_not_run(self, tmp_path, monkeypatch):
        dataset = Dataset(tmp_path)
        monkeypatch.setattr(Model, "from_config", lambda *args, **kwargs: pytest.fail("ran"))
        vector = dataset.vector.copy()
        vector[FREE_PARAMETERS.index("w_1")] = 0.6
        vector[FREE_PARAMETERS.index("w_2")] = 0.6

        result = evaluate_sensitivity(vector, dataset.context())

        assert result == SensitivityEvaluation(None, {}, None, "inadmissible")
        assert list(dataset.temp_dir.iterdir()) == []
        assert dataset.records() == []

    @pytest.mark.unit
    def test_a_failed_run_is_returned_and_its_directory_is_removed(self, tmp_path, monkeypatch):
        dataset = Dataset(tmp_path)

        def from_config(*args, **kwargs):
            raise RuntimeError("candidate did not converge")

        monkeypatch.setattr(Model, "from_config", from_config)

        result = evaluate_sensitivity(dataset.vector, dataset.context())

        assert result.error == "RuntimeError: candidate did not converge"
        assert result.nse is None
        assert result.series is None
        assert result.station_metrics == {}
        assert list(dataset.temp_dir.iterdir()) == []
        assert dataset.records() == []

    @pytest.mark.unit
    def test_a_modflow_catalog_reaches_the_single_run(self, tmp_path, monkeypatch):
        dataset = Dataset(tmp_path)
        modflow = ModflowDocument(dataset, tmp_path)
        seen = []

        def from_config(document, **kwargs):
            output_dir = document["model_simulation_output"]["dir_path"]
            from pathlib import Path

            seen.append(
                (
                    document["modflow"]["layers"][0]["specific_yield"],
                    sorted(path.name for path in Path(output_dir).iterdir()),
                )
            )
            raise RuntimeError("stopped before the run")

        monkeypatch.setattr(Model, "from_config", from_config)
        space = decision_space(
            bounds={SPECIFIC_YIELD: (0.05, 0.3)},
            fixed={KH: 0.25},
            modflow=modflow.catalog,
        )
        context = EvaluationContext(
            document=modflow.document,
            base_dir=dataset.configuration.base_dir,
            variable="arn",
            observed=dataset.context().observed,
            spinup_steps=0,
            temp_dir=str(dataset.temp_dir),
            evaluations_dir=str(dataset.evaluations_dir),
            space=space,
            modflow=modflow.catalog,
        )

        result = evaluate_sensitivity([*dataset.vector.tolist(), 0.2], context)

        assert result.error == "RuntimeError: stopped before the run"
        assert seen == [(0.2, ["kh_layer1.tbl"])]
        assert list(dataset.temp_dir.iterdir()) == []
        assert dataset.records() == []

    @pytest.mark.unit
    def test_the_entry_point_and_its_result_travel_through_pickle(self):
        reference = sample(A=([1, 2], [1.0, 2.0]))
        result = SensitivityEvaluation(1.0, {"A": {"nse": 1.0, "pairs": 2}}, reference, None)

        assert pickle.loads(pickle.dumps(evaluate_sensitivity)) is evaluate_sensitivity
        restored = pickle.loads(pickle.dumps(result))
        assert restored.nse == 1.0
        assert restored.series.stations["A"].tolist() == [1.0, 2.0]
        assert restored.error is None


@pytest.mark.unit
def test_unrepresentable_nse_is_a_run_error(tmp_path):
    dataset = Dataset(tmp_path)
    observed = tmp_path / "tiny.csv"
    observed.write_text("0;1\n1;1e-155\n2;2e-155\n3;3e-155\n", encoding="utf-8")
    result = evaluate_sensitivity(dataset.vector, dataset.context(observed, variable="rnf"))
    assert result.nse is None
    assert "not finite" in result.error
