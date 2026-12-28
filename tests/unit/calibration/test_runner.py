"""The calibration runner: a small deterministic differential evolution and its artifacts."""

import csv
import dataclasses
import errno
import functools
import hashlib
import inspect
import json
import logging
import multiprocessing
import os
import platform
import shutil
import stat
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest

from rubem import _deps
from rubem._formulation import FORMULATION
from rubem.api import Model
from rubem.calibration import runner
from rubem.calibration._checkpoint import PopulationCheckpoint
from rubem.calibration._provenance import lock_provenance
from rubem.calibration._worker import _INADMISSIBLE_ERROR, _write_record
from rubem.calibration.objective import INADMISSIBLE_OBJECTIVE, Series, evaluate_series, objective
from rubem.calibration.parameters import (
    CALIBRATION_PARAMETERS,
    FREE_PARAMETERS,
    bounds,
    parameters_to_vector,
)
from rubem.calibration.runner import (
    EVALUATION_COLUMNS,
    OBSERVED_COLUMNS,
    STATION_COLUMNS,
    CalibrationError,
    CalibrationSettings,
    CalibrationWorkerError,
    _observed_window,
    _population_size,
    _Progress,
    _station_ids,
    calibrate,
)
from rubem.configuration.model_configuration import ModelConfiguration
from rubem.configuration.model_configuration_file import ModelConfigurationFile
from rubem.configuration.model_configuration_file_v1 import (
    ModelConfigurationFileV1,
)
from tests.helpers.config import REPO_ROOT
from tests.helpers.synthetic import (
    MODFLOW_HEAD,
    MODFLOW_KH_TABLE,
    write_grid_map,
    write_modflow_inputs,
    write_synthetic_dataset,
)

# SciPy is the optional ``rubem[calibration]`` extra, and an environment
# without it (the frozen one of the byte-exact job, for instance) still
# collects this file; the whole module is skipped there instead of failing to
# import.
scipy_optimize = pytest.importorskip("scipy.optimize")

TIMESTEPS = 3

# Five admissible members, the second one far from the configuration under
# calibration. SciPy replaces the first member with x0, so the configuration
# itself is always part of the initial population.
INIT = np.array(
    [
        [1.0, 0.20, 0.20, 0.20, 2.0, 0.20, 0.20, 0.20],
        [9.5, 0.90, 0.10, 0.80, 9.0, 0.90, 0.90, 0.90],
        [2.0, 0.30, 0.40, 0.40, 3.0, 0.30, 0.30, 0.30],
        [6.0, 0.70, 0.25, 0.25, 7.0, 0.70, 0.70, 0.70],
        [3.0, 0.40, 0.50, 0.30, 4.0, 0.40, 0.40, 0.40],
    ]
)

# ``x`` is fixed, so the decision vector drops its last column. The extra member
# violates ``w_1 + w_2 <= 1`` and stays infeasible: SciPy keeps its energy at
# infinity and the checkpoint stores that as null.
_FREE_WITHOUT_X = tuple(name for name in FREE_PARAMETERS if name != "x")
RESUMABLE_INIT = np.vstack(
    [
        INIT[:, [FREE_PARAMETERS.index(name) for name in _FREE_WITHOUT_X]],
        [1.0, 0.20, 0.85, 0.85, 2.0, 0.20, 0.20],
    ]
)


class Dataset:
    """The synthetic dataset, its configuration file and the series a plain run wrote."""

    def __init__(self, tmp_path):
        self.config = write_synthetic_dataset(str(tmp_path), timesteps=TIMESTEPS)
        self.config_file = tmp_path / "config.json"
        self.config_file.write_text(json.dumps(self.config), encoding="utf8")
        self.series = Model.from_config(self.config).run().time_series
        written = self.series["arn"][0]
        self.observed = tmp_path / "observed.csv"
        shutil.copyfile(written, self.observed)
        self.run_dir = tmp_path / "calibration"
        self.temp_dir = tmp_path / "temp"
        self.parameters = ModelConfiguration(
            self.config, validate_input=False
        ).calibration_parameters.model_dump()

    def settings(self, **overrides):
        """The deterministic small search of the tests."""
        defaults = {
            "variable": "arn",
            "maxiter": 1,
            "popsize": 5,
            "seed": 1,
            "workers": 2,
            "temp_dir": str(self.temp_dir),
            "init": INIT,
            "polish": False,
        }
        return CalibrationSettings(**{**defaults, **overrides})

    def calibrate(self, observed=None, **overrides):
        return calibrate(
            self.config_file,
            observed or self.observed,
            self.run_dir,
            self.settings(**overrides),
        )


def read_evaluations(path):
    with path.open(encoding="utf-8", newline="") as table:
        return list(csv.DictReader(table))


def interrupt_artifact_write(monkeypatch, filename):
    """Simulate a short write followed by an I/O error at the artifact's actual path."""
    open_path = Path.open

    def fail_write(path, mode="r", *args, **kwargs):
        if path.name == filename and "w" in mode:
            with open_path(path, mode, *args, **kwargs) as stream:
                stream.write("partial output")
            raise OSError("artifact write failed")
        return open_path(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_write)


def read_station_table(path):
    """Read one of the ``;``-separated per-station tables of a run directory."""
    with path.open(encoding="utf-8", newline="") as table:
        return list(csv.DictReader(table, delimiter=";"))


@pytest.fixture
def progress_log(caplog):
    """Capture the ``rubem.progress`` lines whatever the logging configuration is.

    The command line detaches that logger from the root one so that its lines
    are printed verbatim, and a test that ran the command line before this one
    may have left it detached; attaching the capture handler to the logger
    itself is what makes the capture independent of that.
    """
    captured = logging.getLogger("rubem.progress")
    handlers, level, propagate = captured.handlers[:], captured.level, captured.propagate
    captured.handlers = [caplog.handler]
    captured.setLevel(logging.INFO)
    captured.propagate = False
    caplog.set_level(logging.INFO)
    try:
        yield caplog
    finally:
        captured.handlers[:] = handlers
        captured.setLevel(level)
        captured.propagate = propagate


@pytest.fixture
def dataset(tmp_path):
    return Dataset(tmp_path)


@pytest.fixture(scope="class")
def calibrated(tmp_path_factory):
    """One calibration, shared by the assertions that inspect its artifacts."""
    data = Dataset(tmp_path_factory.mktemp("calibration"))
    return data, data.calibrate()


class TestCalibration:
    @pytest.mark.integration
    @pytest.mark.parametrize("efficiency", ["kge", "kge-prime"])
    def test_selected_efficiency_drives_the_search_and_its_artifacts(self, dataset, efficiency):
        # A scaled observation makes NSE and the two KGE formulations distinguishable.
        lines = dataset.observed.read_text().splitlines()
        with dataset.observed.open("w") as observed:
            print(lines[0], file=observed)
            for line in lines[1:]:
                step, *values = line.split(";")
                print(step, *(2 * float(value) for value in values), sep=";", file=observed)

        result = dataset.calibrate(efficiency=efficiency, stations=("1",))
        rows = read_evaluations(result.evaluations_csv)
        assert efficiency in rows[0] and "nse" not in rows[0]
        for row in rows:
            assert float(row["objective"]) == pytest.approx(objective(float(row[efficiency])))
        stations = read_station_table(result.stations_csv)
        selected, held_out = stations
        assert selected["in_selection"] == "true" and held_out["in_selection"] == "false"
        field = efficiency.replace("-", "_")
        assert held_out[field] != ""
        assert result.best_efficiency == pytest.approx(float(selected[field]))
        assert result.best_nse == pytest.approx(float(selected["nse"]))
        assert result.best_efficiency != pytest.approx(result.best_nse)
        assert result.best_efficiency == max(float(row[efficiency]) for row in rows)
        summary = json.loads(result.result_json.read_text())
        assert summary["best_efficiency"] == result.best_efficiency
        for artifact in ("result.json", "provenance.json", "population.json"):
            assert (
                json.loads((result.run_dir / artifact).read_text())["settings"]["efficiency"]
                == efficiency
            )
        with pytest.raises(CalibrationError, match="efficiency differs"):
            dataset.calibrate(resume=True, stations=("1",))

    @pytest.mark.integration
    @pytest.mark.parametrize("efficiency", ["kge", "kge-prime"])
    def test_a_failure_ranks_behind_a_finite_score_on_resume_and_fresh_searches(
        self, dataset, efficiency, monkeypatch
    ):
        # The observations vary so little that even a finite KGE cost exceeds the NSE penalty.
        steps = np.arange(1, 4)
        observed = Series(steps, {"1": np.array([1, 1 + 1e-13, 1 + 2e-13])})

        def run_and_evaluate(context, parameters, _directory):
            values = [1, 2, 3] if parameters["alpha"] >= 3 else [1, 1, 1]
            return evaluate_series(
                Series(steps, {"1": np.array(values)}), observed, efficiency=context.efficiency
            )

        monkeypatch.setattr("rubem.calibration._worker._run_and_evaluate", run_and_evaluate)
        monkeypatch.setattr(runner, "_pool", lambda _: ThreadPoolExecutor(max_workers=1))
        for resume in (False, True):
            result = dataset.calibrate(efficiency=efficiency, resume=resume, maxiter=1 + resume)
            assert result.generations == 1 + resume
            assert result.best_objective > INADMISSIBLE_OBJECTIVE
            rows = read_evaluations(result.evaluations_csv)
            failed = [row for row in rows if row["error"]]
            assert failed and all(row["objective"] == "" for row in failed)
            assert result.best_objective == min(
                float(row["objective"]) for row in rows if not row["error"]
            )

    @pytest.mark.unit
    def test_the_configuration_that_produced_the_observations_is_the_optimum(self, calibrated):
        data, result = calibrated

        # The observed series is what the configuration itself wrote, so the
        # global optimum of the search is the configuration, with NSE 1.
        assert result.best_objective == pytest.approx(0.0, abs=1e-9)
        assert result.best_nse == pytest.approx(1.0, abs=1e-12)
        assert result.best_parameters == pytest.approx(data.parameters, abs=1e-12)
        assert set(result.best_parameters) == set(CALIBRATION_PARAMETERS)

    @pytest.mark.unit
    def test_every_evaluation_is_a_row_of_the_table(self, calibrated):
        data, result = calibrated
        rows = read_evaluations(result.evaluations_csv)

        assert list(rows[0]) == list(EVALUATION_COLUMNS)
        assert len(rows) == result.evaluations
        assert result.best_objective == pytest.approx(min(float(row["objective"]) for row in rows))
        assert {row["id"] for row in rows} == {row["id"] for row in rows if row["id"]}
        assert len(rows) >= len(INIT)
        # The linear constraint keeps the candidates whose weights do not add up
        # away from the workers, so no evaluation is ever rejected as
        # inadmissible and none of them failed.
        assert [row["error"] for row in rows if row["error"]] == []

    @pytest.mark.unit
    def test_the_evaluations_ran_in_other_processes_and_none_lingers(self, calibrated):
        _, result = calibrated
        rows = read_evaluations(result.evaluations_csv)

        pids = [int(row["pid"]) for row in rows]

        assert pids, "at least one evaluation was recorded"
        assert os.getpid() not in pids
        # One task per child: PCRaster keeps its clone and its rasters for the
        # life of the process, so no two evaluations may share one.
        assert len(set(pids)) == len(pids)
        assert multiprocessing.active_children() == []

    @pytest.mark.unit
    def test_the_summary_carries_the_settings_and_the_population_size(self, calibrated):
        data, result = calibrated
        summary = json.loads(result.result_json.read_text(encoding="utf-8"))

        assert summary["termination"] == "maxiter"
        assert summary["success"] is result.success
        assert summary["message"] == result.message
        assert summary["nfev"] == result.evaluations
        assert summary["nit"] == result.generations
        assert summary["population_size"] == len(INIT)
        assert summary["best_objective"] == pytest.approx(result.best_objective)
        assert summary["best_nse"] == pytest.approx(result.best_nse)
        assert summary["best_parameters"] == pytest.approx(result.best_parameters)
        assert summary["settings"]["seed"] == 1
        assert summary["settings"]["workers"] == 2
        assert summary["settings"]["variable"] == "arn"
        assert summary["settings"]["maxiter"] == 1
        assert summary["settings"]["polish"] is False
        assert summary["settings"]["temp_dir"] == str(data.temp_dir)
        assert summary["settings"]["init"] == INIT.tolist()
        assert summary["settings"]["allow_blocking_problems"] is False
        assert summary["settings"]["allow_undefined_stations"] is False
        assert summary["ignored_stations"] == []

    @pytest.mark.unit
    def test_the_calibrated_configuration_loads_with_the_best_parameters(self, calibrated):
        data, result = calibrated

        assert result.calibrated_config.name == "config-calibrated.json"
        configuration = ModelConfiguration(result.calibrated_config, validate_input=False)
        assert configuration.calibration_parameters.model_dump() == pytest.approx(
            result.best_parameters, abs=1e-12
        )
        document = json.loads(result.calibrated_config.read_text(encoding="utf-8"))
        assert "CALIBRATION" in document, "a legacy configuration stays legacy"

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("other_objective", "maxcv", "interrupt"),
        [(1.0, 0, False), (0.25, 0, False), (0.25, 0.1, False), (0.25, 0, True)],
        ids=["tie", "discarded-polish-probe", "infeasible-return", "interrupted-polish"],
    )
    def test_station_metrics_follow_the_optimizer_winner(
        self, dataset, monkeypatch, other_objective, maxcv, interrupt
    ):
        def polished_search(function, search_bounds, **kwargs):
            context = function.keywords["context"]
            members = kwargs["init"]
            result = scipy_optimize.OptimizeResult(
                x=members[1],
                maxcv=maxcv,
                fun=1.0,
                nfev=2,
                nit=1,
                success=True,
                message="done",
                population=members,
                population_energies=np.ones(len(members)),
            )
            directory = Path(context.evaluations_dir)
            for index in (1, 0):
                identifier = f"{len(list(directory.glob('*.json')))}"
                record = {
                    "id": identifier,
                    "parameters": context.space.to_parameters(members[index]),
                    "objective": other_objective if index == 0 else 1.0,
                    "nse": 0.99,
                    "station_metrics": {"1": {"pairs": 3, "rmse": index + 1.0}},
                }
                (directory / f"{identifier}.json").write_text(json.dumps(record))
                if index == 1:
                    kwargs["callback"](intermediate_result=result)
            if interrupt and kwargs["maxiter"] == 1 and "x0" in kwargs:
                raise KeyboardInterrupt
            return result

        monkeypatch.setattr(scipy_optimize, "differential_evolution", polished_search)
        for attempt in (1, 2):
            if attempt == 1 and interrupt:
                with pytest.raises(KeyboardInterrupt):
                    dataset.calibrate(polish=True, maxiter=1)
                summary = json.loads((dataset.run_dir / "result.json").read_bytes())
                assert summary["best_objective"] == 1.0
                continue
            result = dataset.calibrate(polish=True, resume=attempt == 2, maxiter=attempt)
            assert result.best_objective == 1.0
            assert result.best_parameters["alpha"] == INIT[1, 0]
            assert float(read_station_table(result.stations_csv)[0]["rmse"]) == 2.0

    @pytest.mark.unit
    def test_the_best_row_of_the_table_is_what_was_written_back(self, calibrated):
        _, result = calibrated
        rows = read_evaluations(result.evaluations_csv)
        best = min(rows, key=lambda row: float(row["objective"]))
        parameters = {name: float(best[name]) for name in CALIBRATION_PARAMETERS}

        # The optimum SciPy reports and the best record of the run are one and
        # the same evaluation, down to the last bit, and it is that evaluation
        # the calibrated configuration carries.
        assert float(best["objective"]) == result.best_objective
        assert float(best["nse"]) == result.best_nse
        assert parameters == result.best_parameters
        configuration = ModelConfiguration(result.calibrated_config, validate_input=False)
        assert configuration.calibration_parameters.model_dump() == pytest.approx(
            parameters, abs=1e-12
        )

    @pytest.mark.unit
    def test_the_temporary_directory_is_left_empty(self, calibrated):
        data, _ = calibrated

        assert list(data.temp_dir.iterdir()) == []

    @pytest.mark.unit
    def test_the_run_directory_holds_every_artifact(self, calibrated):
        _, result = calibrated

        assert result.run_dir.is_dir()
        assert result.evaluations_csv.is_file()
        assert result.result_json.is_file()
        assert result.calibrated_config.is_file()
        assert result.stations_csv.is_file()
        assert result.best_series.is_file()
        assert (result.run_dir / "observed.csv").is_file()
        assert result.best_series.name == "best_arn.csv"
        assert (result.run_dir / "population.json").is_file()
        assert result.message
        assert result.generations == 1

    @pytest.mark.unit
    def test_the_summary_names_every_artifact_it_wrote(self, calibrated):
        _, result = calibrated
        artifacts = json.loads(result.result_json.read_text(encoding="utf-8"))["artifacts"]

        assert Path(artifacts["evaluations_csv"]) == result.evaluations_csv
        assert Path(artifacts["observed_csv"]) == result.run_dir / "observed.csv"
        assert Path(artifacts["stations_csv"]) == result.stations_csv
        assert Path(artifacts["best_series"]) == result.best_series
        assert Path(artifacts["calibrated_config"]) == result.calibrated_config
        assert Path(artifacts["population_json"]) == result.run_dir / "population.json"

    @pytest.mark.unit
    def test_the_observations_are_summarized_before_the_search(self, calibrated):
        _, result = calibrated
        rows = read_station_table(result.run_dir / "observed.csv")

        assert list(rows[0]) == list(OBSERVED_COLUMNS)
        assert [row["station"] for row in rows] == ["1", "2"]
        for row in rows:
            # The observed file is the table the configuration itself wrote:
            # every compared step is observed and nothing is a gap.
            assert row["in_selection"] == "true"
            assert row["pairs_in_window"] == str(TIMESTEPS)
            assert row["dropped"] == "0"
            assert float(row["min"]) <= float(row["mean"]) <= float(row["max"])
            assert float(row["std"]) >= 0.0

    @pytest.mark.unit
    def test_the_stations_of_the_best_candidate_are_a_table_of_their_own(self, calibrated):
        _, result = calibrated
        rows = read_station_table(result.stations_csv)

        assert list(rows[0]) == list(STATION_COLUMNS)
        assert [row["station"] for row in rows] == ["1", "2"]
        for row in rows:
            # The optimum reproduces the observations exactly.
            assert row["in_selection"] == "true"
            assert row["ignored"] == "false"
            assert int(row["pairs"]) == TIMESTEPS
            assert float(row["nse"]) == pytest.approx(1.0, abs=1e-12)
            for metric in ("kge", "kge_prime", "alpha", "beta", "gamma"):
                assert float(row[metric]) == pytest.approx(1.0)
            assert float(row["rmse"]) == pytest.approx(0.0, abs=1e-9)
            assert float(row["r"]) == pytest.approx(1.0, abs=1e-9)
            assert float(row["mean_observed"]) == pytest.approx(float(row["mean_simulated"]))
            assert float(row["std_observed"]) == pytest.approx(float(row["std_simulated"]))

    @pytest.mark.unit
    def test_the_series_of_the_best_candidate_is_kept_beside_the_observed_one(self, calibrated):
        _, result = calibrated
        rows = read_station_table(result.best_series)

        assert list(rows[0]) == [
            "step",
            "observed_1",
            "simulated_1",
            "observed_2",
            "simulated_2",
        ]
        assert [int(row["step"]) for row in rows] == list(range(1, TIMESTEPS + 1))
        for row in rows:
            for station in ("1", "2"):
                # The best candidate is the configuration that wrote the
                # observations, so the two columns of a station are one series.
                assert float(row[f"simulated_{station}"]) == pytest.approx(
                    float(row[f"observed_{station}"]), abs=1e-9
                )

    @pytest.mark.unit
    def test_the_table_of_the_best_candidate_is_read_back_by_the_reader(self, calibrated):
        from rubem.calibration.objective import read_series

        _, result = calibrated
        table = read_series(result.best_series)

        # It is written in the layout the readers accept, header included.
        assert table.steps.tolist() == list(range(1, TIMESTEPS + 1))
        assert sorted(table.stations) == ["observed_1", "observed_2", "simulated_1", "simulated_2"]

    @pytest.mark.unit
    def test_every_row_of_the_table_carries_the_moment_it_started(self, calibrated):
        import datetime

        _, result = calibrated
        rows = read_evaluations(result.evaluations_csv)

        assert "started_at" in EVALUATION_COLUMNS
        moments = [datetime.datetime.fromisoformat(row["started_at"]) for row in rows]
        assert all(moment.tzinfo is not None for moment in moments)
        # The rows are ordered by the candidate they evaluated; the moments are
        # what puts them back in the order the evaluations were made in.
        assert sorted(moments) != [] and len(moments) == len(rows)


class _RecordingExecutor(ProcessPoolExecutor):
    """A process pool that remembers how it was built and when it was closed."""

    built: list["_RecordingExecutor"] = []

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.built_with = kwargs
        self.shutdowns = 0
        _RecordingExecutor.built.append(self)

    def shutdown(self, *args, **kwargs):
        self.shutdowns += 1
        super().shutdown(*args, **kwargs)


@pytest.fixture
def broken_search(monkeypatch):
    """Record what the search is given, and let it fail without running a model."""
    call = {}

    def explode(function, search_bounds, **kwargs):
        call["function"] = function
        call["bounds"] = search_bounds
        call.update(kwargs)
        raise RuntimeError("the search broke")

    _RecordingExecutor.built.clear()
    monkeypatch.setattr(scipy_optimize, "differential_evolution", explode)
    monkeypatch.setattr(runner, "ProcessPoolExecutor", _RecordingExecutor)
    return call


class TestProcessTopology:
    @pytest.mark.unit
    def test_the_pool_is_a_spawned_one_and_is_closed_when_the_search_fails(
        self, dataset, broken_search
    ):
        with pytest.raises(RuntimeError, match="the search broke"):
            dataset.calibrate()

        (executor,) = _RecordingExecutor.built
        assert executor.built_with["max_workers"] == 2
        assert executor.built_with["max_tasks_per_child"] == 1
        assert executor.built_with["mp_context"].get_start_method() == "spawn"
        # The pool is also closed when the optimizer raises.
        assert executor.shutdowns == 1
        assert multiprocessing.active_children() == []

    @pytest.mark.unit
    def test_the_search_is_given_the_documented_arguments(self, dataset, broken_search):
        with pytest.raises(RuntimeError, match="the search broke"):
            dataset.calibrate(tol=0.03, atol=1.5)

        assert broken_search["tol"] == 0.03
        assert broken_search["atol"] == 1.5
        assert broken_search["bounds"] == bounds()
        assert broken_search["strategy"] == "best1exp"
        assert broken_search["maxiter"] == 1
        assert broken_search["popsize"] == 5
        assert broken_search["mutation"] == (0.5, 1.0)
        assert broken_search["recombination"] == 0.7
        assert broken_search["updating"] == "deferred"
        assert broken_search["polish"] is False
        assert broken_search["rng"] == 1
        assert broken_search["init"] is INIT
        # The configuration under calibration is the first member of the
        # population: SciPy puts x0 in place of the first row of init.
        assert broken_search["x0"] == pytest.approx(parameters_to_vector(dataset.parameters))

    @pytest.mark.unit
    def test_the_search_is_constrained_to_weights_that_add_up_to_at_most_one(
        self, dataset, broken_search
    ):
        with pytest.raises(RuntimeError, match="the search broke"):
            dataset.calibrate()

        constraint = broken_search["constraints"]
        coefficients = np.atleast_2d(constraint.A)
        expected = [
            [1.0 if name in ("w_1", "w_2") else 0.0 for name in FREE_PARAMETERS],
        ]

        assert coefficients.tolist() == expected
        assert np.atleast_1d(constraint.ub).tolist() == [1.0]
        assert np.all(np.isneginf(np.atleast_1d(constraint.lb)))


class TestProgress:
    @pytest.mark.unit
    def test_the_callback_takes_the_argument_scipy_passes_by_keyword(self):
        # SciPy reads the signature of the callback: only a callback whose one
        # parameter is called ``intermediate_result`` is given the result of the
        # generation, any other is called with the old ``(x, convergence)`` pair.
        assert set(
            inspect.signature(_Progress(Path("evaluations"), Path("evaluations.csv"))).parameters
        ) == {"intermediate_result"}

    @pytest.mark.unit
    def test_each_generation_checkpoints_all_evaluations_before_the_search_returns(
        self, dataset, monkeypatch
    ):
        table = dataset.run_dir / "evaluations.csv"

        def search(function, search_bounds, **kwargs):
            context = function.keywords["context"]
            directory = Path(context.evaluations_dir)
            callback = kwargs["callback"]

            def write_member(index):
                record = {
                    "id": f"candidate-{index}",
                    "parameters": context.space.to_parameters(INIT[index]),
                    "objective": float(index + 1),
                    "nse": 0.75,
                }
                (directory / f"{index}.json").write_text(json.dumps(record), encoding="utf8")

            write_member(1)
            callback.initial_population([2.0])
            for generation, index in enumerate([0, 2], start=1):
                write_member(index)
                callback.batch_size = 1
                assert not callback(
                    scipy_optimize.OptimizeResult(
                        nit=generation,
                        fun=1.0,
                        population=INIT,
                        population_energies=np.ones(len(INIT)),
                    )
                )
                rows = read_evaluations(table)
                indices = sorted(range(generation + 1), key=lambda i: INIT[i, 0])
                assert [row["id"] for row in rows] == [f"candidate-{i}" for i in indices]
                assert [float(row["alpha"]) for row in rows] == INIT[indices, 0].tolist()
            raise KeyboardInterrupt

        monkeypatch.setattr(scipy_optimize, "differential_evolution", search)
        with pytest.raises(KeyboardInterrupt):
            dataset.calibrate()

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("errors", "cause"),
        [
            (["model broke", _INADMISSIBLE_ERROR], "the first failure was: model broke"),
            ([_INADMISSIBLE_ERROR], "no model error could be read from the evaluation records"),
        ],
        ids=["failed-and-inadmissible", "inadmissible"],
    )
    def test_a_first_population_without_a_finite_cost_stops_the_search(
        self, tmp_path, errors, cause
    ):
        # SciPy would evaluate a population of infinite energies again at every generation.
        for index, error in enumerate(errors):
            record = {"id": f"candidate-{index}", "error": error}
            (tmp_path / f"{index}.json").write_text(json.dumps(record), encoding="utf-8")
        callback = _Progress(tmp_path, tmp_path / "evaluations.csv", efficiency="kge")

        with pytest.raises(
            runner._FailedPopulation, match=f"first population has a score; {cause}"
        ):
            callback.initial_population([float("inf")] * len(errors))

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("error", "message"),
        [
            ("model broke", "Every evaluation of the resumed population failed; the first"),
            (_INADMISSIBLE_ERROR, "No candidate of the resumed population has a score"),
        ],
        ids=["failed", "inadmissible"],
    )
    def test_a_resumed_population_without_a_finite_cost_is_named_as_resumed(
        self, tmp_path, error, message
    ):
        # A resume evaluates the checkpoint population before its first generation.
        (tmp_path / "0.json").write_text(json.dumps({"id": "member", "error": error}))
        callback = _Progress(
            tmp_path, tmp_path / "evaluations.csv", efficiency="kge", resumed_from=3
        )

        with pytest.raises(runner._FailedPopulation, match=message):
            callback.initial_population([float("inf")])

    @pytest.mark.unit
    def test_retrying_an_older_record_does_not_count_its_error_in_this_generation(
        self, tmp_path, progress_log
    ):
        table = tmp_path / "evaluations.csv"
        callback = _Progress(tmp_path, table)
        initial = tmp_path / "initial.json"
        initial.write_text("{")
        callback.initial_population([INADMISSIBLE_OBJECTIVE])

        initial.write_text(json.dumps({"id": "initial", "error": "initial failure"}))
        (tmp_path / "current.json").write_text(json.dumps({"id": "current", "error": None}))
        callback.batch_size = 1
        assert not callback(scipy_optimize.OptimizeResult(nit=1, fun=1.0))
        assert [row["id"] for row in read_evaluations(table)] == ["current", "initial"]
        assert "2 evaluation(s) recorded, 0 failed this generation" in progress_log.text

    @pytest.mark.unit
    def test_a_failed_evaluations_update_preserves_the_previous_checkpoint(
        self, tmp_path, monkeypatch
    ):
        table = tmp_path / "evaluations.csv"
        completed = {"id": "completed", "objective": 1.0}
        runner._write_evaluations_csv(table, [completed], EVALUATION_COLUMNS)
        previous = table.read_bytes()

        evaluations = tmp_path / "evaluations"
        evaluations.mkdir()
        for record in (completed, {"id": "pending", "objective": 2.0}):
            (evaluations / f"{record['id']}.json").write_text(json.dumps(record))
        callback = _Progress(evaluations, table)
        with monkeypatch.context() as locked:
            interrupt_artifact_write(locked, table.name)
            assert callback(scipy_optimize.OptimizeResult(fun=1.0, nit=2)) is False

        assert table.read_bytes() == previous
        assert not list(tmp_path.glob(".evaluations.csv-*"))
        callback(scipy_optimize.OptimizeResult(fun=1.0, nit=3))
        assert [row["id"] for row in read_evaluations(table)] == ["completed", "pending"]

    @pytest.mark.unit
    def test_open_file_hint_ignores_unrelated_checkpoint_errors(self):
        staging_denied = PermissionError(errno.EACCES, "Access denied", "staging")
        staging_denied.winerror = 5
        assert runner._open_file_hint(staging_denied) == ""

        posix_denied = PermissionError(errno.EACCES, "Access denied", "staged", None, "table")
        assert runner._open_file_hint(posix_denied) == ""
        assert runner._open_file_hint(OSError(errno.ENOSPC, "Disk full")) == ""

    @pytest.mark.unit
    @pytest.mark.skipif(not hasattr(os, "O_DIRECTORY"), reason="requires directory fsync")
    @pytest.mark.parametrize("directory_error", [errno.EINVAL, errno.EBADF, errno.EIO])
    def test_checkpoint_syncs_the_file_before_publication_and_the_directory_afterwards(
        self, tmp_path, monkeypatch, directory_error
    ):
        table = tmp_path / "evaluations.csv"
        synced = []

        def sync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                assert table.is_file()
                synced.append("directory")
                raise OSError(directory_error, "directory sync")
            assert not table.exists()
            assert os.fstat(fd).st_size > 0
            synced.append("file")

        monkeypatch.setattr(os, "fsync", sync)
        if directory_error != errno.EIO:
            runner._write_evaluations_csv(table, [], EVALUATION_COLUMNS)
        else:
            with pytest.raises(OSError) as caught:
                runner._write_evaluations_csv(table, [], EVALUATION_COLUMNS)
            assert caught.value.errno == directory_error
        assert synced == ["file", "directory"]

    @pytest.mark.unit
    @pytest.mark.skipif(not hasattr(os, "O_DIRECTORY"), reason="requires directory fsync")
    def test_table_is_published_when_directory_cannot_be_opened_for_sync(
        self, tmp_path, monkeypatch
    ):
        table = tmp_path / "evaluations.csv"
        original_open = os.open

        def open_fd(path, flags, *args, **kwargs):
            if path == tmp_path and flags & os.O_DIRECTORY:
                raise PermissionError(errno.EACCES, "directory cannot be opened for sync")
            return original_open(path, flags, *args, **kwargs)

        monkeypatch.setattr(os, "open", open_fd)
        runner._write_evaluations_csv(table, [{"id": "published"}], EVALUATION_COLUMNS)
        assert [row["id"] for row in read_evaluations(table)] == ["published"]

    @pytest.mark.unit
    def test_generation_lines_report_batch_failures_and_time_between_lines(
        self, tmp_path, progress_log, monkeypatch
    ):
        callback = _Progress(tmp_path, tmp_path / "evaluations.csv", previous_line=10.0)
        times = iter([12.0, 15.5])
        monkeypatch.setattr(runner.time, "monotonic", lambda: next(times))
        for name, error in [("a", "model failed"), ("b", "inadmissible"), ("c", None)]:
            (tmp_path / f"{name}.json").write_text(json.dumps({"error": error}))

        assert not callback(scipy_optimize.OptimizeResult(nit=1, fun=objective(0.75)))
        assert (
            "best NSE 0.750000, 3 evaluation(s) recorded, 1 failed this generation, 2.00 s"
            in progress_log.text
        )
        assert not callback(scipy_optimize.OptimizeResult(nit=2, fun=objective(0.75)))
        assert "3 evaluation(s) recorded, 0 failed this generation, 3.50 s" in progress_log.text

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("initial", "nse", "threshold", "expected_stop"),
        [
            (0.378, 0.503, 0.125, False),
            (-0.767, -0.718, 0.049, False),
            (0.378, 0.502999, 0.125, True),
            (0.5, 0.500000000000001, 2e-15, True),
            (0.378, 0.378, 1e-20, True),
        ],
    )
    def test_stall_threshold_at_floating_point_precision(
        self, tmp_path, initial, nse, threshold, expected_stop
    ):
        callback = _Progress(
            tmp_path,
            tmp_path / "evaluations.csv",
            stall_generations=1,
            stall_min_delta_nse=threshold,
        )
        callback.initial_population([objective(initial)])

        assert callback(scipy_optimize.OptimizeResult(nit=1, fun=objective(nse))) is expected_stop

    @pytest.mark.unit
    def test_gain_is_measured_over_the_whole_sliding_window(self, tmp_path):
        callback = _Progress(
            tmp_path, tmp_path / "evaluations.csv", stall_generations=2, stall_min_delta_nse=0.125
        )
        callback.initial_population([objective(0.5)])
        stops = [
            callback(scipy_optimize.OptimizeResult(nit=i, fun=objective(nse)))
            for i, nse in enumerate([0.5625, 0.625, 0.6875, 0.6875], start=1)
        ]
        assert stops == [False, False, False, True]

    @pytest.mark.unit
    def test_empty_and_inadmissible_batches_do_not_trigger_model_failure(
        self, tmp_path, progress_log
    ):
        callback = _Progress(tmp_path, tmp_path / "evaluations.csv", stall_generations=1)
        callback.initial_population([])
        (tmp_path / "rejected.json").write_text(json.dumps({"error": "inadmissible"}))
        callback.batch_size = 1
        assert not callback(scipy_optimize.OptimizeResult(nit=1, fun=INADMISSIBLE_OBJECTIVE))
        assert "best NSE n/a" in progress_log.text
        assert "0 failed this generation" in progress_log.text


class TestStopping:
    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("success", "nit", "maxcv", "expected"),
        [(False, 0, 0, "error"), (False, 1, 0.1, "error"), (True, 1, 0, "converged")],
    )
    def test_optimizer_status_at_and_before_the_limit(
        self, dataset, monkeypatch, success, nit, maxcv, expected
    ):
        def search(function, search_bounds, **kwargs):
            member = kwargs["x0"]
            value = function(member)
            winner = member.copy()
            if maxcv:
                winner[2:4] = (0.6, 0.5)
            return scipy_optimize.OptimizeResult(
                x=winner,
                fun=np.inf if maxcv else value,
                success=success,
                nit=nit,
                maxcv=maxcv,
                message="optimizer status",
                nfev=1,
                population=kwargs["init"],
            )

        monkeypatch.setattr(scipy_optimize, "differential_evolution", search)
        result = dataset.calibrate(maxiter=1)
        summary = json.loads(result.result_json.read_text())
        assert summary["termination"] == expected
        assert summary["success"] is success
        assert summary["message"] == "optimizer status"
        assert summary["best_parameters"] == pytest.approx(dataset.parameters)
        assert summary["best_objective"] == float(
            read_evaluations(result.evaluations_csv)[0]["objective"]
        )

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("window", "delta", "atol", "reason", "generations", "success"),
        [(2, 0.001, 0, "stalled", 2, False), (0, -1, 1e25, "converged", 1, True)],
    )
    def test_search_records_the_stopping_reason(
        self, dataset, window, delta, atol, reason, generations, success
    ):
        result = dataset.calibrate(
            init="sobol",
            fixed={"w_1": 0.2, "w_2": 0.2},
            popsize=1,
            maxiter=10,
            tol=0,
            atol=atol,
            stall_generations=window,
            stall_min_delta_nse=delta,
        )
        summary = json.loads(result.result_json.read_text())
        assert summary["termination"] == reason
        assert summary["success"] is result.success is success
        assert summary["nit"] == generations
        assert summary["settings"]["stall_generations"] == window
        assert summary["settings"]["stall_min_delta_nse"] == 0.001
        assert summary["settings"]["tol"] == 0
        assert summary["settings"]["atol"] == atol

    @pytest.mark.unit
    @pytest.mark.parametrize("polishing", [False, True], ids=["failed-generation", "failed-polish"])
    def test_failures_after_a_usable_initial_population(self, dataset, monkeypatch, polishing):
        count = 0

        def evaluate(vector, *, context):
            nonlocal count
            count += 1
            nse = count / 10 if count <= 8 else None
            value = objective(nse) if nse is not None else INADMISSIBLE_OBJECTIVE
            _write_record(
                context,
                "",
                context.space.to_parameters(vector),
                nse,
                {},
                value,
                0,
                None if nse is not None else "model failed",
            )
            return value

        # A single thread keeps the injected objective deterministic. SciPy still calls
        # the real map and callback, including its singleton map calls during polishing.
        monkeypatch.setattr(runner, "_pool", lambda _: ThreadPoolExecutor(max_workers=1))
        monkeypatch.setattr(runner, "evaluate", evaluate)
        settings = dict(init="sobol", fixed={"w_1": 0.2, "w_2": 0.2}, popsize=1)
        if polishing:
            dataset.calibrate(maxiter=0, polish=True, **settings)
        else:
            with pytest.raises(
                CalibrationError, match="Every evaluation of generation 1 failed.*model failed"
            ):
                dataset.calibrate(maxiter=5, **settings)

        summary = json.loads((dataset.run_dir / "result.json").read_text())
        assert summary["termination"] == ("maxiter" if polishing else "error")
        assert summary["best_nse"] == 0.8
        assert summary["nfev"] == count
        assert ("best_series" in summary["artifacts"]) is polishing
        if polishing:
            assert count > 8
        else:
            assert count == 16


class TestReproducibility:
    @pytest.mark.unit
    def test_two_runs_of_one_seed_write_the_same_table(self, dataset, capfd, progress_log):
        # No seed was given, so the first run draws one. The second run is that
        # integer passed back in, which is what repeating the calibration means.
        first = calibrate(
            dataset.config_file,
            dataset.observed,
            dataset.run_dir / "first",
            dataset.settings(seed=None),
        )
        summary = json.loads(first.result_json.read_text(encoding="utf-8"))
        provenance = json.loads((first.run_dir / "provenance.json").read_text(encoding="utf-8"))
        seed = summary["settings"]["seed"]

        assert isinstance(seed, int)
        assert 0 <= seed < 2**32
        assert provenance["settings"] == summary["settings"]
        assert summary["artifacts"]["provenance_json"] == str(first.run_dir / "provenance.json")
        assert provenance["argv"] == []
        assert f"Seed: {seed} (drawn, none was given)" in progress_log.text

        second = calibrate(
            dataset.config_file,
            dataset.observed,
            dataset.run_dir / "second",
            dataset.settings(seed=seed),
        )

        def candidates(result):
            return [
                tuple(row[name] for name in (*CALIBRATION_PARAMETERS, "nse", "objective", "error"))
                for row in read_evaluations(result.evaluations_csv)
            ]

        # Same seed, same initial population, same candidates, in the same
        # order: the synthetic dataset carries a fixed LDD, so the simulation
        # itself is reproducible and the two searches follow the same path. Only
        # the identifiers, the process ids and the elapsed times differ.
        assert candidates(first) == candidates(second)
        assert first.best_parameters == second.best_parameters
        assert first.best_objective == second.best_objective
        assert first.evaluations == second.evaluations
        replayed = json.loads(second.result_json.read_text(encoding="utf-8"))
        assert replayed["settings"]["seed"] == seed
        assert progress_log.text.count("drawn, none was given") == 1
        # The library logs, the command line prints, and the workers are silent:
        # the newline the PCRaster framework prints when a worker exits goes to
        # the null device, and the warnings of an unvalidated load, which the
        # parent already reported, meet a null handler instead of the last
        # resort handler of logging. Captured at file-descriptor level, so the
        # children are included.
        out, err = capfd.readouterr()
        assert out == ""
        assert "WARNING" not in err and "No handlers could be found" not in err


def _provenance(run_dir):
    return json.loads((Path(run_dir) / "provenance.json").read_text(encoding="utf-8"))


class TestProvenance:
    @pytest.mark.unit
    def test_names_for_wrapped_and_moduleless_strategies(self):
        class Strategy:
            def __call__(self, candidate, population, rng=None):
                return population[candidate]

        assert runner._strategy_name(Strategy()) == f"{Strategy.__module__}.{Strategy.__qualname__}"
        Strategy.__module__ = None
        assert runner._strategy_name(functools.partial(Strategy())) == (
            f"functools.partial({Strategy.__qualname__})"
        )

    @pytest.mark.unit
    def test_a_callable_strategy_runs_and_is_recorded_by_name(self, dataset):
        candidates = []

        def strategy(candidate, population, rng=None):
            candidates.append(candidate)
            return population[candidate]

        result = dataset.calibrate(strategy=strategy)

        assert candidates, "SciPy called the supplied strategy"
        name = f"{strategy.__module__}.{strategy.__qualname__}"
        assert _provenance(result.run_dir)["settings"]["strategy"] == name
        summary = json.loads(result.result_json.read_text(encoding="utf-8"))
        assert summary["settings"]["strategy"] == name

    @pytest.mark.unit
    def test_an_interrupted_search_already_has_provenance_with_the_resolved_settings(
        self, dataset, broken_search, progress_log
    ):
        # The stand-in raises on the first call, before any evaluation. The
        # provenance is written before that call, beside the observed summary,
        # and the summary of a finished search does not exist yet.
        with pytest.raises(RuntimeError, match="the search broke"):
            dataset.calibrate(seed=None)

        assert (dataset.run_dir / "observed.csv").is_file()
        assert (dataset.run_dir / "provenance.json").is_file()
        assert not (dataset.run_dir / "result.json").exists()

        import datetime

        import pcraster
        import scipy
        from osgeo import gdal

        import rubem

        document = _provenance(dataset.run_dir)
        seed = document["settings"]["seed"]
        started = datetime.datetime.fromisoformat(document["started_at"])

        assert isinstance(seed, int)
        assert 0 <= seed < 2**32
        assert broken_search["rng"] == seed
        assert f"Seed: {seed} (drawn, none was given)" in progress_log.text
        assert started.utcoffset() == datetime.timedelta(0)
        assert document["rubem"] == rubem.__version__
        assert document["settings"]["formulation"] == FORMULATION
        assert document["python"] == platform.python_version()
        assert document["scipy"] == scipy.__version__
        assert document["numpy"] == np.__version__
        assert document["pcraster"] == pcraster.__version__
        assert document["gdal"] == gdal.VersionInfo("RELEASE_NAME")
        assert document["platform"] == platform.platform()
        assert document["cpu_count"] == os.cpu_count()
        assert document["workers"] == 2
        assert document["argv"] == []
        assert document["configuration"] == str(dataset.config_file.absolute())
        assert document["observed"] == str(dataset.observed.absolute())
        assert document["run_dir"] == str(dataset.run_dir.absolute())
        assert document["settings"]["workers"] == document["workers"]
        assert document["settings"]["init"] == INIT.tolist()

    @pytest.mark.unit
    def test_provenance_omits_the_source_when_git_is_not_on_path(
        self, dataset, broken_search, monkeypatch
    ):
        # ``git`` is invoked by name, so an empty PATH is an installation with
        # no checkout. The file is still written, without a source object.
        monkeypatch.setenv("PATH", "")
        with pytest.raises(RuntimeError, match="the search broke"):
            dataset.calibrate(seed=1)

        assert "source" not in _provenance(dataset.run_dir)


class TestResumeIntegrity:
    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("damage", "message"),
        [
            ("provenance", "provenance mismatch"),
            ("truncated", "unreadable"),
            ("replaced", "missing"),
            ("valid_json", "altered"),
        ],
    )
    def test_damaged_history_is_refused_before_new_evaluations(
        self, calibrated, tmp_path, no_pool, damage, message
    ):
        data, result = calibrated
        directory = tmp_path / "copy"
        shutil.copytree(result.run_dir, directory)
        summary = directory / "result.json"
        original = summary.read_bytes()
        if damage == "provenance":
            (directory / "provenance.json").write_text('{"argv": []}')
        else:
            record = next((directory / "evaluations").glob("*.json"))
            if damage == "replaced":
                record.rename(record.with_name("later-evaluation.json"))
            else:
                record.write_text("{" if damage == "truncated" else "{}")
        with pytest.raises(CalibrationError, match=message):
            calibrate(data.config_file, data.observed, directory, data.settings(resume=True))
        assert summary.read_bytes() == original
        assert no_pool == []

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("formulation", "found"),
        [(None, "no model formulation"), (FORMULATION - 1, f"model formulation {FORMULATION - 1}")],
        ids=["unversioned", "other"],
    )
    def test_a_checkpoint_of_another_model_formulation_is_refused(
        self, calibrated, tmp_path, no_pool, formulation, found
    ):
        # Scores computed by another formulation of the model cannot be compared
        # with new ones: neither the best record nor the stall history may carry over.
        data, result = calibrated
        directory = tmp_path / "copy"
        shutil.copytree(result.run_dir, directory)
        population = directory / "population.json"
        document = json.loads(population.read_text(encoding="utf-8"))
        assert document["settings"]["formulation"] == FORMULATION
        if formulation is None:
            del document["settings"]["formulation"]
        else:
            document["settings"]["formulation"] = formulation
        population.write_text(json.dumps(document), encoding="utf-8")
        before = {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}

        with pytest.raises(CalibrationError) as failure:
            calibrate(data.config_file, data.observed, directory, data.settings(resume=True))

        assert found in str(failure.value)
        assert f"simulates with model formulation {FORMULATION}" in str(failure.value)
        assert "Start a new calibration in another run directory" in str(failure.value)
        assert {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()} == before
        assert no_pool == []

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("settings", "formulation", "message"),
        [
            (None, None, "invalid settings"),
            ([], None, "invalid settings"),
            ({}, True, "invalid model formulation"),
            ({}, 1.0, "invalid model formulation"),
        ],
        ids=["null", "list", "boolean", "float"],
    )
    def test_malformed_checkpoint_settings_are_refused_before_the_workers(
        self, calibrated, tmp_path, no_pool, settings, formulation, message
    ):
        # JSON true and 1.0 compare equal to the integer version 1, and settings
        # that are not an object have no keys to read: both are malformed.
        data, result = calibrated
        directory = tmp_path / "copy"
        shutil.copytree(result.run_dir, directory)
        population = directory / "population.json"
        document = json.loads(population.read_text(encoding="utf-8"))
        if settings is None or isinstance(settings, list):
            document["settings"] = settings
        else:
            document["settings"]["formulation"] = formulation
        population.write_text(json.dumps(document), encoding="utf-8")
        before = {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}

        with pytest.raises(CalibrationError, match="Cannot resume") as failure:
            calibrate(data.config_file, data.observed, directory, data.settings(resume=True))

        assert message in str(failure.value)
        assert {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()} == before
        assert no_pool == []


class TestFailures:
    @pytest.mark.unit
    def test_an_invalid_strategy_leaves_the_run_directory_available_for_retry(self, dataset):
        with pytest.raises(ValueError) as failure:
            dataset.calibrate(strategy="best1expp")

        assert not (dataset.run_dir / "provenance.json").exists()
        assert "best1expp" in str(failure.value)
        result = dataset.calibrate(maxiter=0)
        assert result.result_json.is_file()

    @pytest.mark.unit
    @pytest.mark.parametrize("blocked_directory", ["temp", "evaluations"])
    def test_a_directory_creation_failure_leaves_the_run_directory_available_for_retry(
        self, dataset, blocked_directory
    ):
        blocked = (
            dataset.temp_dir if blocked_directory == "temp" else dataset.run_dir / "evaluations"
        )
        blocked.parent.mkdir(exist_ok=True)
        blocked.touch()

        with pytest.raises(CalibrationError) as failure:
            dataset.calibrate()

        assert str(blocked) in str(failure.value)
        assert not (dataset.run_dir / "provenance.json").exists()
        blocked.unlink()
        result = dataset.calibrate(maxiter=0)
        assert result.result_json.is_file()

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("settings", "message"),
        [
            ({"mutation": (3, 3)}, "Mutation constants"),
            ({"init": "foo"}, "initial population method"),
            ({"init": INIT[:4]}, "at least five members"),
        ],
    )
    def test_invalid_solver_settings_are_rejected_before_creating_artifacts(
        self, dataset, settings, message
    ):
        with pytest.raises(ValueError, match=message):
            dataset.calibrate(**settings)

        assert not dataset.run_dir.exists()

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "filename",
        [
            "provenance.json",
            "observed.csv",
            "result.json",
            "population.json",
            ".provenance.json.lock",
        ],
    )
    def test_the_temp_directory_cannot_claim_an_output_file(self, dataset, filename):
        with pytest.raises(CalibrationError, match=filename):
            dataset.calibrate(temp_dir=str(dataset.run_dir / filename / "scratch"))

        assert not dataset.run_dir.exists()

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "scratch",
        [("population.json", "..", "scratch"), ("evaluations", "scratch.json")],
        ids=["through-population", "named-like-a-record"],
    )
    def test_a_temp_directory_in_the_run_directory_keeps_the_checkpoint(
        self, dataset, monkeypatch, scratch
    ):
        _install_cheap_evaluations(monkeypatch)

        dataset.calibrate(
            **_checkpoint_overrides(maxiter=1, temp_dir=str(dataset.run_dir.joinpath(*scratch)))
        )

        assert (dataset.run_dir / "population.json").is_file()

    @pytest.mark.unit
    def test_a_search_finished_while_waiting_for_the_lock_keeps_its_directory(
        self, dataset, monkeypatch
    ):
        lock = runner.lock_provenance

        @contextmanager
        def lock_after_another_search(path):
            # Another calibration claims the directory and releases the lock first.
            path.write_text("{}", encoding="utf-8")
            with lock(path):
                yield

        monkeypatch.setattr(runner, "lock_provenance", lock_after_another_search)
        with pytest.raises(CalibrationError, match="the file already exists"):
            dataset.calibrate()

        assert not dataset.temp_dir.exists()
        assert not (dataset.run_dir / "evaluations").exists()

    @pytest.mark.unit
    @pytest.mark.parametrize("input_attribute", ["config_file", "observed"])
    def test_provenance_cannot_overwrite_an_input(self, dataset, progress_log, input_attribute):
        dataset.run_dir.mkdir()
        path = dataset.run_dir / "provenance.json"
        original = getattr(dataset, input_attribute).read_bytes()
        path.write_bytes(original)
        setattr(dataset, input_attribute, path)

        with pytest.raises(CalibrationError, match="would overwrite an input file"):
            dataset.calibrate(seed=None)

        assert path.read_bytes() == original
        assert list(dataset.run_dir.iterdir()) == [path]
        assert not dataset.temp_dir.exists()
        assert "drawn, none was given" not in progress_log.text

    @pytest.mark.unit
    def test_negative_seed_is_refused_before_creating_artifacts(self, dataset):
        with pytest.raises(ValueError, match="seed must be non-negative"):
            dataset.calibrate(seed=-1)
        assert not dataset.run_dir.exists()

    @pytest.mark.unit
    def test_a_retry_preserves_the_provenance_of_an_interrupted_run(self, dataset, broken_search):
        with pytest.raises(RuntimeError, match="the search broke"):
            dataset.calibrate(seed=0)
        provenance = dataset.run_dir / "provenance.json"
        original = provenance.read_bytes()

        with pytest.raises(CalibrationError, match="Choose an empty run directory"):
            dataset.calibrate(seed=1)

        assert provenance.read_bytes() == original

    @pytest.mark.unit
    def test_a_run_whose_evaluations_all_fail_is_reported_with_its_first_error(
        self, dataset, monkeypatch
    ):
        def fail_evaluation(_context, _parameters, _directory):
            raise ValueError("first worker failure")

        monkeypatch.setattr("rubem.calibration._worker._run_and_evaluate", fail_evaluation)
        monkeypatch.setattr(runner, "_pool", lambda _: ThreadPoolExecutor(max_workers=1))

        with pytest.raises(CalibrationError, match="Every evaluation.*first worker failure"):
            dataset.calibrate()

        rows = read_evaluations(dataset.run_dir / "evaluations.csv")
        assert len(rows) == len(INIT), "a whole failed initial population stops before generation 1"
        assert not (dataset.run_dir / "result.json").exists()
        assert all(row["error"] for row in rows)
        assert all(row["nse"] == "" for row in rows)

    @pytest.mark.unit
    def test_a_variable_the_model_does_not_write_is_refused(self, dataset):
        with pytest.raises(CalibrationError, match="not an output variable"):
            dataset.calibrate(variable="flow")

    @pytest.mark.unit
    def test_a_run_directory_of_an_earlier_calibration_is_refused(self, dataset):
        evaluations = dataset.run_dir / "evaluations"
        evaluations.mkdir(parents=True)
        (evaluations / "deadbeef.json").write_text("{}", encoding="utf8")

        with pytest.raises(CalibrationError, match="already holds 1 evaluation"):
            dataset.calibrate()

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "input_name",
        ["result.json", "stations.csv", "observed.csv", "evaluations", ".provenance.json.lock"],
    )
    def test_a_run_artifact_cannot_overwrite_an_input(self, dataset, input_name):
        dataset.run_dir.mkdir()
        source = dataset.run_dir / input_name
        if input_name == "result.json":
            source.write_bytes(dataset.config_file.read_bytes())
            dataset.config_file = source
        else:
            source.write_bytes(dataset.observed.read_bytes())
            dataset.observed = source
        original = source.read_bytes()

        with pytest.raises(CalibrationError, match="would overwrite an input file"):
            dataset.calibrate()

        assert source.read_bytes() == original
        assert list(dataset.run_dir.iterdir()) == [source]

    @pytest.mark.unit
    def test_unknown_efficiency_is_refused_before_search(self, dataset, no_pool):
        with pytest.raises(CalibrationError, match="Unknown efficiency"):
            dataset.calibrate(efficiency="rmse")
        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    def test_a_negative_spin_up_is_refused(self, dataset):
        with pytest.raises(CalibrationError, match="must not be negative"):
            dataset.calibrate(spinup_steps=-1)

    @pytest.mark.unit
    def test_a_search_without_a_worker_is_refused(self, dataset):
        with pytest.raises(CalibrationError, match="at least one worker"):
            dataset.calibrate(workers=0)

    @pytest.mark.unit
    def test_without_scipy_the_optional_extra_is_named(self, dataset, monkeypatch):
        monkeypatch.setattr(_deps, "missing_calibration_deps", lambda: ["scipy"])

        with pytest.raises(CalibrationError, match=r"rubem\[calibration\]"):
            dataset.calibrate()

        assert not dataset.run_dir.exists(), "nothing is written when the search cannot start"


@pytest.fixture
def no_pool(monkeypatch):
    """Let a test prove that no worker process was ever started."""
    _RecordingExecutor.built.clear()
    monkeypatch.setattr(runner, "ProcessPoolExecutor", _RecordingExecutor)
    return _RecordingExecutor.built


class TestObservedSeries:
    @pytest.mark.unit
    @pytest.mark.parametrize("allow_undefined_stations", [False, True])
    def test_an_observed_series_of_foreign_stations_is_refused_before_the_search(
        self, dataset, tmp_path, no_pool, allow_undefined_stations
    ):
        foreign = tmp_path / "foreign.csv"
        foreign.write_text("0;A;B\n1;1.0;2.0\n2;2.0;3.0\n3;3.0;4.0\n", encoding="utf8")

        with pytest.raises(CalibrationError, match="no station in common") as failure:
            dataset.calibrate(observed=foreign, allow_undefined_stations=allow_undefined_stations)

        # Both sets are named, and the refusal comes before anything is written
        # or any worker is started: a wrong observed file costs no model run.
        assert "A, B" in str(failure.value)
        assert "1, 2" in str(failure.value)
        assert not dataset.run_dir.exists()
        assert no_pool == []
        assert multiprocessing.active_children() == []

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("steps", "overrides"),
        [
            ([TIMESTEPS + 1, TIMESTEPS + 2], {}),
            ([-1, 0], {}),
            ([1, TIMESTEPS], {"spinup_steps": TIMESTEPS}),
        ],
        ids=["after the window", "before the window", "inside the spin-up"],
    )
    def test_an_observed_series_outside_the_compared_steps_is_refused(
        self, dataset, tmp_path, no_pool, steps, overrides
    ):
        elsewhere = tmp_path / "elsewhere.csv"
        elsewhere.write_text(
            "0;1;2\n" + "".join(f"{step};1.0;2.0\n" for step in steps), encoding="utf8"
        )

        with pytest.raises(CalibrationError, match="no time step in common") as failure:
            dataset.calibrate(observed=elsewhere, **overrides)

        message = str(failure.value)
        assert f"{min(steps)} to {max(steps)}" in message
        assert f"1 to {TIMESTEPS}" in message
        assert f"{overrides.get('spinup_steps', 0)} spin-up" in message
        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    def test_an_observed_station_the_run_does_not_sample_is_warned_about_and_ignored(
        self, dataset, caplog
    ):
        rows = dataset.observed.read_text(encoding="utf8").splitlines()
        extra = dataset.observed.with_name("extra.csv")
        extra.write_text(
            "".join(f"{row};{'3' if number == 0 else '1.0'}\n" for number, row in enumerate(rows)),
            encoding="utf8",
        )

        exact = calibrate(
            dataset.config_file, dataset.observed, dataset.run_dir / "exact", dataset.settings()
        )
        with caplog.at_level(logging.WARNING, logger="rubem.calibration.runner"):
            with_extra = calibrate(
                dataset.config_file, extra, dataset.run_dir / "extra", dataset.settings()
            )

        # The foreign column is named once and then ignored by the alignment, so
        # the calibration is the one the exact file produces.
        assert "does not sample (3)" in caplog.text
        assert with_extra.best_parameters == exact.best_parameters
        assert with_extra.best_objective == exact.best_objective
        assert with_extra.best_nse == exact.best_nse
        assert with_extra.evaluations == exact.evaluations

    @pytest.mark.unit
    def test_a_negative_observation_is_counted_as_a_gap_before_the_search(
        self, dataset, broken_search, progress_log
    ):
        rows = dataset.observed.read_text(encoding="utf8").splitlines()
        first = rows[1].split(";")
        # The gauge of station 1 has no reading at the first step, written as
        # the negative marker an observation table marks a gap with.
        first[1] = "-1.5"
        gapped = dataset.observed.with_name("gapped.csv")
        gapped.write_text("\n".join([rows[0], ";".join(first), *rows[2:]]) + "\n", encoding="utf8")

        with pytest.raises(RuntimeError, match="the search broke"):
            dataset.calibrate(observed=gapped)

        summarized = {
            row["station"]: row for row in read_station_table(dataset.run_dir / "observed.csv")
        }
        # The negative value never reaches the statistics, and both the table
        # and the line the run prints count it as a gap of that station alone.
        assert summarized["1"]["dropped"] == "1"
        assert summarized["1"]["pairs_in_window"] == str(TIMESTEPS - 1)
        assert float(summarized["1"]["min"]) > 0.0
        assert summarized["2"]["dropped"] == "0"
        assert summarized["2"]["pairs_in_window"] == str(TIMESTEPS)
        assert (
            f"Station 1: {TIMESTEPS - 1} observed value(s) on the compared steps, "
            "1 dropped as gaps." in progress_log.text
        )

    @pytest.mark.unit
    def test_the_stations_are_the_values_of_the_sample_locations_raster(self, dataset):
        samples = ModelConfiguration(
            dataset.config, validate_input=False
        ).raster_files.sample_locations

        # The no-data cells of the nominal map are not stations, and the ids are
        # the strings the model writes in the header of its table.
        assert _station_ids(samples) == {"1", "2"}

    @pytest.mark.unit
    def test_a_background_of_zeroes_is_not_a_station(self, tmp_path):
        from osgeo import gdal

        gdal.UseExceptions()
        gdal.AllRegister()
        raster = tmp_path / "samples-with-zeroes.tif"
        handle = gdal.GetDriverByName("GTiff").Create(str(raster), 3, 3, 1, gdal.GDT_Int32)
        try:
            values = np.zeros((3, 3), dtype=np.int32)
            values[0, 0], values[2, 2] = 1, 2
            handle.GetRasterBand(1).WriteArray(values)
            handle.FlushCache()
        finally:
            handle = None

        # A raster may mark its background with zeroes and declare no no-data
        # value at all; the validation of the inputs counts neither the zeroes
        # nor the missing cells as a sample, and neither does this.
        assert _station_ids(raster) == {"1", "2"}

    @pytest.mark.unit
    def test_zone_preflight_checks_remapped_columns_and_excludes_unsampled_gauges(self, dataset):
        from tests.unit.core.test_aggregation import write_zones

        document = ModelConfigurationFileV1.from_legacy(
            ModelConfigurationFile.model_validate(dataset.config)
        ).to_dict()
        document["rasters"]["zones"] = write_zones(document, [7, 7, 7, 20, 20, 20, 0, 0, 0])
        document["model_simulation_output"]["time_series_samples"]["aggregation"] = "zones"
        dataset.config_file.write_text(json.dumps(document))
        dataset.observed.write_text("Timestep;1;2;20\n1;1;0;0\n2;2;0;0\n3;3;0;0\n")
        with pytest.raises(CalibrationError) as caught:
            dataset.calibrate()
        assert "station 2:" in str(caught.value)
        assert "station 20:" not in str(caught.value)
        assert not dataset.run_dir.exists()


class TestSettings:
    @pytest.mark.unit
    def test_named_strategies_match_the_installed_scipy_solver(self):
        # SciPy keeps its strategy tables private. Check them here so upgrades
        # flag changes without coupling calibration startup to solver internals.
        from scipy.optimize._differentialevolution import DifferentialEvolutionSolver

        assert set(runner._STRATEGIES) == (
            DifferentialEvolutionSolver._binomial.keys()
            | DifferentialEvolutionSolver._exponential.keys()
        )

    @pytest.mark.unit
    def test_the_default_decision_vector_is_the_configuration_under_calibration(self, dataset):
        vector = parameters_to_vector(dataset.parameters)

        assert vector == pytest.approx([4.5, 0.5, 0.333, 0.333, 5.0, 0.5, 0.5, 0.5])

    @pytest.mark.unit
    def test_the_defaults_are_the_documented_ones(self):
        settings = CalibrationSettings()

        assert (settings.variable, settings.spinup_steps) == ("arn", 0)
        assert (settings.maxiter, settings.popsize) == (100, 15)
        assert settings.init == "sobol"
        assert settings.strategy == "best1exp"
        assert settings.mutation == (0.5, 1.0)
        assert settings.recombination == 0.7
        assert settings.polish is False
        assert settings.workers is None
        assert settings.allow_blocking_problems is False
        assert settings.resume is False

    @pytest.mark.unit
    @pytest.mark.parametrize("allowed", [False, True])
    def test_allow_blocking_problems_reaches_the_configuration_loader(
        self, dataset, monkeypatch, allowed
    ):
        """The single load of a calibration carries the option to ``Model.from_file``.

        The workers never revalidate, so this call is the only place the option
        can have an effect, and the search itself is irrelevant to the question.
        """
        seen = {}
        original = Model.from_file

        def recording_from_file(path, **keywords):
            seen.update(keywords)
            return original(path, **keywords)

        def stop(*_args, **_keywords):
            raise RuntimeError("the load is all this test exercises")

        monkeypatch.setattr(Model, "from_file", staticmethod(recording_from_file))
        # The search that follows the load is irrelevant here, so the next step
        # of the calibration ends it.
        monkeypatch.setattr(runner, "read_series", stop)

        with pytest.raises(RuntimeError, match="the load is all this test exercises"):
            runner.calibrate(
                dataset.config_file,
                dataset.observed,
                dataset.run_dir / "allowed",
                CalibrationSettings(allow_blocking_problems=allowed),
            )

        assert seen["allow_blocking_problems"] is allowed
        assert seen["validate_input"] is True

    @pytest.mark.unit
    @pytest.mark.parametrize("efficiency", ["kge", "kge-prime"])
    @pytest.mark.parametrize(
        ("resume", "remedy"),
        [
            (False, "Omit --polish, or fix w_1 or w_2 with --fix"),
            (True, "Resume without --polish; to polish, start a new search in an empty run"),
        ],
        ids=["fresh", "resume"],
    )
    def test_a_kge_search_of_both_weights_is_not_polished(
        self, dataset, monkeypatch, efficiency, resume, remedy
    ):
        # SciPy polishes a constrained search with trust-constr, which raises on the
        # infinite cost of a failed KGE evaluation once the whole search has run.
        def unreachable(*_args, **_keywords):
            raise AssertionError("the configuration was loaded")

        monkeypatch.setattr(Model, "from_file", staticmethod(unreachable))

        with pytest.raises(CalibrationError, match=f"cannot be polished: .*{remedy}"):
            dataset.calibrate(efficiency=efficiency, polish=True, resume=resume)
        assert not dataset.run_dir.exists()

    @pytest.mark.unit
    def test_a_kge_search_with_a_fixed_weight_polishes_past_failed_probes(
        self, dataset, monkeypatch
    ):
        # Without the weight constraint SciPy polishes with L-BFGS-B, which backs off
        # from an infinite cost instead of raising.
        alphas = []

        def run_and_evaluate(_context, parameters, _output_dir):
            alphas.append(parameters["alpha"])
            if parameters["alpha"] > 5.0:
                raise RuntimeError("model failed")
            return 1.0 - abs(parameters["alpha"] - 5.0) / 10.0, {}

        monkeypatch.setattr(runner, "_pool", lambda _: ThreadPoolExecutor(max_workers=1))
        monkeypatch.setattr("rubem.calibration._worker._run_and_evaluate", run_and_evaluate)
        settings = dict(efficiency="kge", init="sobol", popsize=1, fixed={"w_1": 0.3})
        result = dataset.calibrate(maxiter=0, polish=True, **settings)

        summary = json.loads((dataset.run_dir / "result.json").read_text())
        population = _population_size(dataset.settings(**settings), len(FREE_PARAMETERS) - 1)
        assert any(alpha > 5.0 for alpha in alphas[population:])
        assert summary["termination"] == "maxiter"
        assert "best_series" in summary["artifacts"]
        assert 4.5 <= result.best_parameters["alpha"] <= 5.0


@pytest.fixture(scope="class")
def calibrated_v1(tmp_path_factory):
    """One calibration of the same dataset written as a format 1.0 configuration."""
    tmp_path = tmp_path_factory.mktemp("calibration-v1")
    data = Dataset(tmp_path)
    legacy = ModelConfigurationFile.model_validate(data.config)
    data.config_file = tmp_path / "basin.json"
    data.config_file.write_text(
        json.dumps(ModelConfigurationFileV1.from_legacy(legacy).to_dict()), encoding="utf8"
    )
    return data, data.calibrate()


class TestFormatV1Configuration:
    @pytest.mark.unit
    def test_a_format_1_0_configuration_is_calibrated_and_written_back_in_its_format(
        self, calibrated_v1
    ):
        data, result = calibrated_v1

        assert result.best_objective == pytest.approx(0.0, abs=1e-9)
        assert result.best_parameters == pytest.approx(data.parameters, abs=1e-12)
        assert result.calibrated_config.name == "basin-calibrated.json"
        document = json.loads(result.calibrated_config.read_text(encoding="utf-8"))
        assert document["version"] == "1.0"
        assert document["model_calibration_parameters"]["b"] == pytest.approx(
            result.best_parameters["beta"], abs=1e-12
        )
        configuration = ModelConfiguration(result.calibrated_config, validate_input=False)
        assert configuration.calibration_parameters.model_dump() == pytest.approx(
            result.best_parameters, abs=1e-12
        )


class TestEvaluationBudget:
    @pytest.mark.unit
    def test_a_sobol_population_is_rounded_up_to_a_power_of_two(self):
        # The documented arithmetic: max(5, popsize * 8) members, rounded up to
        # the next power of two, because a Sobol' sequence is balanced only over
        # a power-of-two sample.
        assert _population_size(CalibrationSettings()) == 128
        assert _population_size(CalibrationSettings(popsize=1)) == 8
        assert _population_size(CalibrationSettings(popsize=16)) == 128

    @pytest.mark.unit
    def test_another_initialization_uses_the_members_it_asks_for(self):
        assert _population_size(CalibrationSettings(init="latinhypercube", popsize=3)) == 24
        assert _population_size(CalibrationSettings(init="random", popsize=15)) == 120
        assert _population_size(CalibrationSettings(init=INIT)) == len(INIT)

    @pytest.mark.unit
    def test_a_smaller_decision_space_needs_fewer_members(self):
        # One fixed parameter takes a dimension out of the search, and the
        # number of members follows it.
        assert _population_size(CalibrationSettings(popsize=15), 7) == 128
        assert _population_size(CalibrationSettings(popsize=15, init="latinhypercube"), 7) == 105
        assert _population_size(CalibrationSettings(popsize=1, init="random"), 1) == 5

    @pytest.mark.unit
    @pytest.mark.parametrize("popsize", [1, 5, 15, 16])
    @pytest.mark.parametrize("init", ["sobol", "halton", "latinhypercube", "random"])
    @pytest.mark.parametrize("dimension", [7, 8])
    def test_the_announced_population_is_the_one_scipy_builds(self, popsize, init, dimension):
        # The announced number is what the command line reports as the budget,
        # so it has to be SciPy's own arithmetic and not an approximation of it:
        # only ``sobol`` rounds the population up to a power of two, and the
        # number of free parameters is a factor of it.
        optimum = scipy_optimize.differential_evolution(
            lambda vector: float(np.sum(vector)),
            bounds()[:dimension],
            init=init,
            popsize=popsize,
            maxiter=0,
            polish=False,
            rng=0,
        )

        assert len(optimum.population) == _population_size(
            CalibrationSettings(popsize=popsize, init=init), dimension
        )

    @pytest.mark.unit
    def test_the_summary_reports_the_population_the_search_really_built(self, dataset, monkeypatch):
        # A named initialization resizes the population, so the summary must
        # report the population of the result and not the number this module
        # announced for the budget.
        def stub(function, search_bounds, **kwargs):
            population = np.asarray(kwargs["init"], dtype=np.float64)
            energies = np.asarray([function(member) for member in population[:2]])
            enlarged = np.repeat(population, 2, axis=0)
            return scipy_optimize.OptimizeResult(
                x=population[0],
                fun=float(energies[0]),
                nfev=len(energies),
                nit=1,
                success=True,
                message="stub",
                population=enlarged,
                population_energies=np.full(len(enlarged), np.inf),
            )

        monkeypatch.setattr(scipy_optimize, "differential_evolution", stub)

        result = dataset.calibrate()
        summary = json.loads(result.result_json.read_text(encoding="utf-8"))

        assert summary["population_size"] == 2 * len(INIT)
        assert _population_size(dataset.settings()) == len(INIT)


class TestOptionalDependency:
    @pytest.mark.unit
    def test_importing_the_package_does_not_import_scipy(self, tmp_path):
        # An installation without the rubem[calibration] extra must still be
        # able to import the package, so SciPy is imported inside the functions
        # that need it. A fresh interpreter is the only honest probe: the test
        # session has SciPy loaded already.
        probe = tmp_path / "probe.py"
        probe.write_text(
            "import sys\n"
            "import rubem.calibration.runner\n"
            "import rubem.calibration._worker\n"
            "import rubem.calibration.parameters\n"
            "print('scipy' in sys.modules)\n",
            encoding="utf8",
        )

        environment = {**os.environ, "PYTHONPATH": REPO_ROOT}
        completed = subprocess.run(
            [sys.executable, str(probe)],
            capture_output=True,
            text=True,
            check=True,
            cwd=REPO_ROOT,
            env=environment,
        )

        assert completed.stdout.strip() == "False"


@pytest.fixture(scope="class")
def calibrated_with_a_fixed_parameter(tmp_path_factory):
    """One calibration in which ``x`` is pinned and only seven parameters are searched."""
    data = Dataset(tmp_path_factory.mktemp("calibration-fixed"))
    free = np.delete(INIT, FREE_PARAMETERS.index("x"), axis=1)
    return data, data.calibrate(fixed={"x": 0.0}, init=free, stations=("1", "2"))


class TestFixedParameters:
    @pytest.mark.unit
    def test_the_fixed_parameter_is_not_searched_and_is_in_every_candidate(
        self, calibrated_with_a_fixed_parameter
    ):
        _, result = calibrated_with_a_fixed_parameter
        rows = read_evaluations(result.evaluations_csv)

        assert set(result.best_parameters) == set(CALIBRATION_PARAMETERS)
        assert result.best_parameters["x"] == 0.0
        assert rows, "the search ran"
        assert [row["error"] for row in rows if row["error"]] == []
        # Every candidate the search proposed carries the pinned value, and the
        # column is still in the table: the parameter left the decision vector,
        # not the model.
        assert {row["x"] for row in rows} == {"0.0"}

    @pytest.mark.unit
    def test_the_summary_records_the_fixed_value_the_bounds_and_the_stations(
        self, calibrated_with_a_fixed_parameter
    ):
        _, result = calibrated_with_a_fixed_parameter
        settings = json.loads(result.result_json.read_text(encoding="utf-8"))["settings"]

        assert settings["fixed"] == {"x": 0.0}
        assert settings["stations"] == ["1", "2"]
        assert list(settings["bounds"]) == [name for name in FREE_PARAMETERS if name != "x"]
        assert settings["bounds"]["rcd"] == [1.0, 10.0]

    @pytest.mark.unit
    def test_the_calibrated_configuration_carries_the_fixed_value(
        self, calibrated_with_a_fixed_parameter
    ):
        _, result = calibrated_with_a_fixed_parameter
        configuration = ModelConfiguration(result.calibrated_config, validate_input=False)

        assert configuration.calibration_parameters.model_dump()["x"] == 0.0

    @pytest.mark.unit
    def test_a_fixed_weight_replaces_the_constraint_with_a_narrowed_bound(
        self, dataset, broken_search
    ):
        free = np.delete(INIT, FREE_PARAMETERS.index("w_1"), axis=1)

        with pytest.raises(RuntimeError, match="the search broke"):
            dataset.calibrate(fixed={"w_1": 0.7}, init=free)

        searched = [name for name in FREE_PARAMETERS if name != "w_1"]
        # One free weight is a bound, not a constraint: the argument is left out
        # instead of being handed over as ``None``.
        assert "constraints" not in broken_search
        assert len(broken_search["bounds"]) == len(searched) == 7
        assert broken_search["bounds"][searched.index("w_2")] == (0.0, pytest.approx(0.3))
        assert len(broken_search["x0"]) == 7

    @pytest.mark.unit
    def test_a_decision_space_the_settings_cannot_describe_is_refused(self, dataset, no_pool):
        with pytest.raises(ValueError, match="cannot be fixed"):
            dataset.calibrate(fixed={"x": 5.0})

        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    def test_an_initial_population_of_the_wrong_width_is_refused(self, dataset, no_pool):
        # ``INIT`` has one column per parameter of the whole search, and the
        # fixed one has left the decision vector.
        with pytest.raises(ValueError, match="one column per free parameter") as failure:
            dataset.calibrate(fixed={"x": 0.0})

        assert "(5, 8)" in str(failure.value)
        assert "7 free parameter(s)" in str(failure.value)
        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    def test_an_initial_population_that_is_not_a_table_of_members_is_refused(
        self, dataset, no_pool
    ):
        with pytest.raises(ValueError, match="two-dimensional array"):
            dataset.calibrate(init=INIT[0])

        assert not dataset.run_dir.exists()
        assert no_pool == []


class TestNarrowedBounds:
    @pytest.mark.unit
    def test_the_search_is_given_the_narrowed_bounds(self, dataset, broken_search):
        with pytest.raises(RuntimeError, match="the search broke"):
            dataset.calibrate(bounds={"rcd": (2.0, 5.0)})

        expected = bounds()
        expected[FREE_PARAMETERS.index("rcd")] = (2.0, 5.0)
        assert broken_search["bounds"] == expected

    @pytest.mark.unit
    def test_a_starting_point_outside_a_narrowed_bound_is_moved_onto_it(
        self, dataset, broken_search, caplog
    ):
        with caplog.at_level(logging.WARNING, logger="rubem.calibration.runner"):
            with pytest.raises(RuntimeError, match="the search broke"):
                dataset.calibrate(bounds={"alpha": (5.0, 8.0)})

        # The configuration has alpha = 4.5, which this run does not search;
        # SciPy refuses a starting point outside the bounds, so it is moved onto
        # the bound and the move is reported instead of ending the run.
        assert broken_search["x0"][FREE_PARAMETERS.index("alpha")] == 5.0
        assert "alpha" in caplog.text
        assert "4.5" in caplog.text

    @pytest.mark.unit
    def test_a_bound_that_does_not_narrow_the_settings_range_is_refused(self, dataset, no_pool):
        with pytest.raises(ValueError, match="not a narrower range"):
            dataset.calibrate(bounds={"rcd": (0.5, 12.0)})

        assert not dataset.run_dir.exists()
        assert no_pool == []


class TestStationSelection:
    @pytest.mark.unit
    @pytest.mark.parametrize(
        "stations",
        [(), ("1", ""), ("1", 2), "12"],
        ids=["empty", "a blank id", "not a string", "a bare string"],
    )
    def test_a_selection_that_names_no_station_is_refused(self, dataset, no_pool, stations):
        with pytest.raises(CalibrationError):
            dataset.calibrate(stations=stations)

        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    def test_the_selected_stations_are_logged_before_the_search(
        self, dataset, broken_search, caplog
    ):
        with caplog.at_level(logging.INFO, logger="rubem.calibration.runner"):
            with pytest.raises(RuntimeError, match="the search broke"):
                dataset.calibrate(stations=("1",))

        assert "the station(s) 1" in caplog.text


def _record_then_raise(error, *, generation=0, failed_only=False, modflow=None):
    """Simulate a search failure after workers have published their records.

    ``modflow`` holds the values of the MODFLOW parameters the search bounds, in
    the order of the decision vector, which follow the eight of :data:`INIT`.
    """

    def stub(function, search_bounds, **kwargs):
        context = function.keywords["context"]
        directory = Path(context.evaluations_dir)
        record = {
            "id": "deadbeef",
            "pid": 4321,
            "started_at": "2000-01-01T00:00:00+00:00",
            "parameters": context.space.to_parameters([*INIT[1], *(modflow or {}).values()]),
            "nse": 0.25,
            "station_nse": {"1": 0.25},
            "station_metrics": {"1": {"pairs": 3, "nse": 0.25}},
            "objective": 5625000.0,
            "elapsed_seconds": 1.5,
            "error": None,
        }
        if not failed_only:
            other = {
                **record,
                "id": "initial",
                "parameters": context.space.to_parameters(kwargs["x0"]),
                "nse": 0.0,
                "objective": 10000000.0,
                "station_metrics": {},
            }
            (directory / "initial.json").write_text(json.dumps(other), encoding="utf8")
            (directory / "deadbeef.json").write_text(json.dumps(record), encoding="utf8")
        if generation:
            # SciPy's callback contract: the population already scaled to parameter
            # values, with ``x0`` written over the first member, and one energy per
            # member. An infinite energy is an infeasible member.
            population = np.array(kwargs["init"], dtype=np.float64, copy=True)
            if "x0" in kwargs:
                population[0] = np.asarray(kwargs["x0"], dtype=np.float64)
            energies = np.full(len(population), 1.0e7, dtype=np.float64)
            energies[0] = float(record["objective"])
            energies[-1] = np.inf
            kwargs["callback"](
                intermediate_result=scipy_optimize.OptimizeResult(
                    nit=generation,
                    fun=float(energies[0]),
                    population=population,
                    population_energies=energies,
                )
            )
        # This record belongs to the incomplete generation after the last checkpoint.
        failed = {**record, "id": "failed", "nse": None, "error": "simulation failed"}
        (directory / "failed.json").write_text(json.dumps(failed), encoding="utf8")
        raise error

    return stub


class TestInterruptedSearch:
    @pytest.mark.unit
    def test_zero_generation_search_recovers_initial_evaluations_before_polishing(
        self, dataset, monkeypatch
    ):
        monkeypatch.setattr(
            scipy_optimize, "differential_evolution", _record_then_raise(KeyboardInterrupt())
        )
        with pytest.raises(KeyboardInterrupt):
            dataset.calibrate(maxiter=0, polish=True)
        summary = json.loads((dataset.run_dir / "result.json").read_bytes())
        assert summary["nit"] == 0
        assert summary["best_objective"] == 5625000.0

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("error", "termination", "expected", "generation"),
        [
            (KeyboardInterrupt(), "interrupted", KeyboardInterrupt, 0),
            (
                BrokenProcessPool("a worker was terminated"),
                "worker_died",
                CalibrationWorkerError,
                1,
            ),
            (RuntimeError("boom"), "error", RuntimeError, 2),
        ],
    )
    def test_an_early_end_saves_the_best_record_without_a_rerun(
        self, dataset, monkeypatch, caplog, error, termination, expected, generation
    ):
        monkeypatch.setattr(
            scipy_optimize,
            "differential_evolution",
            _record_then_raise(error, generation=generation),
        )

        def unexpected_rerun(*args, **kwargs):
            pytest.fail("An early exit must not rerun the model")

        monkeypatch.setattr(runner, "_write_best_series", unexpected_rerun)

        with pytest.raises(expected) as failure:
            dataset.calibrate()

        if isinstance(error, BrokenProcessPool):
            assert failure.value.__cause__ is error
            for advice in (
                "died before finishing",
                "memory",
                "fewer workers",
                "evaluations.csv",
                "result.json",
            ):
                assert advice in str(failure.value)
            # The library names no command-line option; the CLI adds the hint.
            assert "--workers" not in str(failure.value)
        else:
            assert failure.value is error

        directory = dataset.run_dir
        rows = read_evaluations(directory / "evaluations.csv")
        assert [r["id"] for r in rows] == ["initial", "deadbeef", "failed"]
        best_row = rows[1]
        assert best_row["started_at"] == "2000-01-01T00:00:00+00:00"
        summary = json.loads((directory / "result.json").read_text())
        assert summary["termination"] == termination
        assert summary["success"] is False
        assert summary["nfev"] == len(rows)
        assert summary["nit"] == generation
        assert summary["message"] and str(error) in summary["message"]
        assert summary["best_parameters"] == {
            name: float(best_row[name]) for name in CALIBRATION_PARAMETERS
        }
        assert summary["best_objective"] == float(best_row["objective"])
        assert summary["best_nse"] == float(best_row["nse"]) == 0.25
        artifacts = summary["artifacts"]
        expected_artifacts = {
            "evaluations_csv",
            "observed_csv",
            "provenance_json",
            "stations_csv",
            "calibrated_config",
        }
        # A generation that completed wrote population.json before the search raised,
        # so the summary names it. An interrupt before the first callback has no checkpoint.
        if generation:
            expected_artifacts.add("population_json")
        assert set(artifacts) == expected_artifacts
        assert all(Path(path).is_file() for path in artifacts.values())
        if generation:
            checkpoint = json.loads((directory / "population.json").read_text(encoding="utf-8"))
            assert checkpoint["generation"] == generation
            assert None in checkpoint["energies"]
            assert Path(artifacts["population_json"]) == directory / "population.json"
        else:
            assert not (directory / "population.json").exists()
        assert not (directory / "best_arn.csv").exists()
        assert "result.json" in caplog.text and "evaluations.csv" in caplog.text
        config = ModelConfiguration(artifacts["calibrated_config"], validate_input=False)
        assert config.calibration_parameters.model_dump() == summary["best_parameters"]
        (station,) = read_station_table(Path(artifacts["stations_csv"]))
        assert (station["station"], station["pairs"], station["nse"]) == ("1", "3", "0.25")

    @pytest.mark.unit
    def test_the_evaluations_header_is_available_before_the_search_records_anything(
        self, dataset, monkeypatch
    ):
        table = dataset.run_dir / "evaluations.csv"

        def search(function, search_bounds, **kwargs):
            with table.open(encoding="utf8", newline="") as stream:
                assert list(csv.reader(stream)) == [list(EVALUATION_COLUMNS)]
            raise RuntimeError("the search broke")

        monkeypatch.setattr(scipy_optimize, "differential_evolution", search)
        with pytest.raises(RuntimeError, match="the search broke"):
            dataset.calibrate()

        assert read_evaluations(table) == []
        assert not (dataset.run_dir / "result.json").exists()
        assert (dataset.run_dir / "provenance.json").is_file()

    @pytest.mark.unit
    @pytest.mark.parametrize("interrupted", [True, False], ids=["interrupted", "finished"])
    def test_a_locked_table_at_exit_still_leaves_the_best_candidate(
        self, dataset, monkeypatch, caplog, interrupted
    ):
        table = dataset.run_dir / "evaluations.csv"
        replace = Path.replace

        def lock_existing_table(path, target):
            if target == table and table.exists():
                if os.name == "nt":
                    with table.open("rb"):
                        return replace(path, target)
                # Reproduce the Windows replacement error on other CI platforms.
                error = PermissionError(errno.EACCES, "Access denied", path, None, target)
                error.winerror = 5
                raise error
            return replace(path, target)

        monkeypatch.setattr(Path, "replace", lock_existing_table)
        if interrupted:
            monkeypatch.setattr(
                scipy_optimize, "differential_evolution", _record_then_raise(KeyboardInterrupt())
            )
            with pytest.raises(KeyboardInterrupt):
                dataset.calibrate()
        else:
            with pytest.raises(CalibrationError, match="best candidate") as caught:
                dataset.calibrate(maxiter=0)
            assert isinstance(caught.value.__cause__, PermissionError)
            assert "close it so Windows can replace the table" in str(caught.value)

        assert any(
            "Could not checkpoint" in record.getMessage()
            and "close it so Windows can replace the table" in record.getMessage()
            for record in caplog.records
        )
        assert read_evaluations(table) == []
        summary = json.loads((dataset.run_dir / "result.json").read_text())
        assert "evaluations_csv" not in summary["artifacts"]
        assert Path(summary["artifacts"]["evaluations_dir"]) == dataset.run_dir / "evaluations"
        if interrupted:
            assert (
                f"The evaluations made so far are in {dataset.run_dir / 'evaluations'}."
                in caplog.text
            )
        assert summary["termination"] == ("interrupted" if interrupted else "maxiter")
        assert summary["nfev"] == len(list((dataset.run_dir / "evaluations").glob("*.json")))
        assert Path(summary["artifacts"]["stations_csv"]).is_file()
        assert Path(summary["artifacts"]["calibrated_config"]).is_file()
        assert "best_series" not in summary["artifacts"]

    @pytest.mark.unit
    @pytest.mark.parametrize("artifact", ["stations.csv", "config-calibrated.json"])
    def test_a_failed_candidate_write_does_not_publish_a_partial_artifact(
        self, dataset, monkeypatch, artifact, caplog
    ):
        interruption = KeyboardInterrupt()
        monkeypatch.setattr(
            scipy_optimize, "differential_evolution", _record_then_raise(interruption)
        )
        interrupt_artifact_write(monkeypatch, artifact)
        with pytest.raises(KeyboardInterrupt) as failure:
            dataset.calibrate()

        assert failure.value is interruption
        assert "artifact write failed" in caplog.text
        assert not (dataset.run_dir / artifact).exists()
        assert not (dataset.run_dir / "result.json").exists()
        assert not list(dataset.run_dir.glob(f".{artifact}*"))
        assert len(read_evaluations(dataset.run_dir / "evaluations.csv")) == 3

    @pytest.mark.unit
    def test_an_interruption_with_only_failed_records_still_writes_the_table(
        self, dataset, monkeypatch
    ):
        monkeypatch.setattr(
            scipy_optimize,
            "differential_evolution",
            _record_then_raise(KeyboardInterrupt(), failed_only=True),
        )
        with pytest.raises(KeyboardInterrupt):
            dataset.calibrate()
        (row,) = read_evaluations(dataset.run_dir / "evaluations.csv")
        assert row["error"] == "simulation failed"
        assert not (dataset.run_dir / "result.json").exists()

    @pytest.mark.unit
    def test_a_failed_rerun_preserves_the_finished_summary(self, dataset, monkeypatch):
        result = dataset.run_dir / "result.json"

        def fail_rerun(*args, **kwargs):
            assert result.is_file()
            raise CalibrationError("best candidate failed")

        monkeypatch.setattr(runner, "_write_best_series", fail_rerun)
        with pytest.raises(CalibrationError, match="best candidate failed"):
            dataset.calibrate()

        summary = json.loads(result.read_text())
        assert summary["termination"] == "maxiter"
        assert "best_series" not in summary["artifacts"]
        assert all(Path(path).is_file() for path in summary["artifacts"].values())
        assert not (dataset.run_dir / "best_arn.csv").exists()

    @pytest.mark.unit
    @pytest.mark.parametrize("function", ["_checkpoint_evaluations", "_write_evaluations_csv"])
    def test_the_columns_of_the_table_are_always_given(self, function):
        # A default would silently fall back to the nine parameters and drop the
        # MODFLOW columns of the one path that forgot to pass them.
        parameter = inspect.signature(getattr(runner, function)).parameters["columns"]
        assert parameter.default is inspect.Parameter.empty


class TestProgressReporting:
    @pytest.mark.unit
    def test_the_budget_the_coverage_the_generations_and_the_summary_are_reported(
        self, dataset, progress_log
    ):
        result = dataset.calibrate()

        text = progress_log.text
        # The budget, before anything is spent on it.
        assert "8 free parameter(s)" in text
        assert f"{len(INIT)} population member(s)" in text
        assert "2 worker process(es)" in text
        # The coverage of the compared window, per station.
        assert f"compares {TIMESTEPS} time step(s)" in text
        assert f"covers {TIMESTEPS} of them" in text
        assert f"Station 1: {TIMESTEPS} observed value(s)" in text
        assert "0 dropped as gaps" in text
        # One line per generation, and the closing summary.
        assert "Generation 1:" in text
        assert "best NSE" in text
        assert "Calibration finished after" in text
        assert f"{result.evaluations} evaluation(s)" in text

    @pytest.mark.unit
    def test_the_progress_is_logged_and_never_printed(self, dataset, progress_log, capfd):
        dataset.calibrate()

        assert "Generation 1:" in progress_log.text
        out, _ = capfd.readouterr()
        assert out == "", "the library logs, the command line prints"


class TestStationsOfTheObjective:
    @pytest.mark.unit
    def test_a_station_left_out_of_the_objective_is_measured_and_marked(self, dataset):
        result = dataset.calibrate(stations=("1",))

        observed = {
            row["station"]: row for row in read_station_table(result.run_dir / "observed.csv")
        }
        stations = {row["station"]: row for row in read_station_table(result.stations_csv)}

        assert observed["1"]["in_selection"] == "true"
        assert observed["2"]["in_selection"] == "false"
        # The station outside the objective is measured all the same: that is
        # the validation half of a calibration/validation split.
        assert stations["1"]["in_selection"] == "true"
        assert stations["2"]["in_selection"] == "false"
        assert stations["2"]["ignored"] == "false"
        assert float(stations["2"]["nse"]) == pytest.approx(1.0, abs=1e-12)
        assert int(stations["2"]["pairs"]) == TIMESTEPS
        assert json.loads(result.result_json.read_text(encoding="utf-8"))["settings"][
            "stations"
        ] == ["1"]

    @pytest.mark.unit
    @pytest.mark.parametrize("allow_undefined_stations", [False, True])
    def test_a_selection_of_stations_the_run_does_not_have_is_refused_before_the_search(
        self, dataset, no_pool, allow_undefined_stations
    ):
        with pytest.raises(CalibrationError, match="none of the station") as failure:
            dataset.calibrate(
                stations=("7", "8"), allow_undefined_stations=allow_undefined_stations
            )

        # A misspelt id would otherwise fail every evaluation of the run and
        # spend the whole budget finding out.
        assert "7, 8" in str(failure.value)
        assert "1, 2" in str(failure.value)
        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    def test_a_selection_that_names_one_unknown_station_warns_and_keeps_the_rest(
        self, dataset, broken_search, caplog
    ):
        with caplog.at_level(logging.WARNING, logger="rubem.calibration.runner"):
            with pytest.raises(RuntimeError, match="the search broke"):
                dataset.calibrate(stations=("1", "7"))

        assert "does not have (7)" in caplog.text


SPECIFIC_YIELD = "modflow.layers.1.specific_yield"
KH = "modflow.layers.1.kh.2"

needs_mf2005 = pytest.mark.skipif(
    _deps.resolve_mf2005() is None, reason="the MODFLOW-2005 executable is not installed"
)


class ModflowDataset(Dataset):
    """The synthetic dataset coupled to MODFLOW, and a series another candidate wrote.

    The configuration under calibration has the specific yield 0.15 and the
    class 2 conductivity 0.1 of :func:`write_modflow_inputs`; the observed
    series is what the same configuration writes with ``truth`` instead, so a
    search that finds the observations has to move the MODFLOW values.

    The river stage lies below the initial head, so the aquifer drains into the
    river and the baseflow, hence ``arn``, depends on the specific yield (with
    the stage of :func:`write_modflow_inputs` above the heads the river only
    loses water and the baseflow is zero whatever the MODFLOW values). The
    default time discretization is one time step per stress period; ``dis``
    can exercise a calibration with several substeps per period.

    :param dis: The ``dis`` object of the section, when not the default.
    """

    def __init__(self, tmp_path, truth=None, dis=None):
        self.config = write_synthetic_dataset(str(tmp_path), timesteps=TIMESTEPS)
        section = write_modflow_inputs(self.config)
        if dis is not None:
            section["dis"] = dis
        river = section["river"]["entries"][0]
        directory = Path(section["top"]).parent
        river["stage"] = write_grid_map(directory / "drained_stage.map", MODFLOW_HEAD - 5.0)
        river["bottom"] = write_grid_map(directory / "drained_bottom.map", MODFLOW_HEAD - 8.0)
        self.config["MODFLOW"] = section
        self.config_file = tmp_path / "config.json"
        self.config_file.write_text(json.dumps(self.config), encoding="utf8")
        self.truth = truth or {}
        observed_config = json.loads(json.dumps(self.config))
        layer = observed_config["MODFLOW"]["layers"][0]
        if SPECIFIC_YIELD in self.truth:
            layer["specific_yield"] = self.truth[SPECIFIC_YIELD]
        if KH in self.truth:
            table = tmp_path / "kh_truth.tbl"
            table.write_text(f"1 {MODFLOW_KH_TABLE[1]}\n2 {self.truth[KH]}\n", encoding="utf8")
            layer["horizontal_conductivity"]["table"] = str(table)
        written = Model.from_config(observed_config).run().time_series["arn"][0]
        self.observed = tmp_path / "observed.csv"
        shutil.copyfile(written, self.observed)
        self.run_dir = tmp_path / "calibration"
        self.temp_dir = tmp_path / "temp"
        self.parameters = ModelConfiguration(
            self.config, validate_input=False
        ).calibration_parameters.model_dump()

    def tmp_run_dir(self, name):
        """A fresh run directory, for the tests that share one dataset."""
        return self.run_dir.parent / f"calibration-{name}"

    def init(self, columns):
        """``INIT`` widened by one column per MODFLOW name, with one member at the truth.

        The second member is the configuration's own eight free parameters with
        the MODFLOW values of the observations, so the global optimum is in the
        initial population and the search is deterministic.

        :param columns: The five values of each MODFLOW name, in the order of
            the decision vector.
        """
        rows = [
            [*row, *(values[member] for values in columns.values())]
            for member, row in enumerate(INIT.tolist())
        ]
        rows[1] = [
            *parameters_to_vector(self.parameters).tolist(),
            *(self.truth.get(name, values[1]) for name, values in columns.items()),
        ]
        return np.asarray(rows, dtype=np.float64)


@pytest.fixture(scope="class")
def calibrated_modflow(tmp_path_factory):
    """One search of the specific yield of layer 1, with one class conductivity pinned.

    The conductivity of a class barely moves ``arn`` on this grid (the sixth
    significant digit), so it is fixed at the value of the observations rather
    than searched; the fixed value still goes through every evaluation and into
    the calibrated configuration.
    """
    data = ModflowDataset(
        tmp_path_factory.mktemp("calibration-modflow"), truth={SPECIFIC_YIELD: 0.25, KH: 0.2}
    )
    result = data.calibrate(
        bounds={SPECIFIC_YIELD: (0.05, 0.3)},
        fixed={KH: 0.2},
        init=data.init({SPECIFIC_YIELD: (0.1, 0.25, 0.2, 0.3, 0.05)}),
    )
    return data, result


@needs_mf2005
class TestModflowCalibration:
    @pytest.mark.unit
    def test_the_modflow_values_of_the_observations_are_found(self, calibrated_modflow):
        data, result = calibrated_modflow

        assert result.best_nse == pytest.approx(1.0, abs=1e-9)
        assert result.best_parameters == pytest.approx(
            {**data.parameters, SPECIFIC_YIELD: 0.25, KH: 0.2}, abs=1e-12
        )
        assert list(result.best_parameters) == [*CALIBRATION_PARAMETERS, SPECIFIC_YIELD, KH]

    @pytest.mark.unit
    def test_the_modflow_names_are_columns_of_the_table(self, calibrated_modflow):
        _, result = calibrated_modflow
        rows = read_evaluations(result.evaluations_csv)
        columns = list(EVALUATION_COLUMNS)
        columns[columns.index("x") + 1 : columns.index("x") + 1] = [SPECIFIC_YIELD, KH]

        assert list(rows[0]) == columns
        assert [row["error"] for row in rows if row["error"]] == []
        assert all(row[SPECIFIC_YIELD] for row in rows)
        assert len({row[SPECIFIC_YIELD] for row in rows}) > 1
        assert {row[KH] for row in rows} == {"0.2"}

    @pytest.mark.unit
    def test_the_series_of_the_best_candidate_is_the_one_of_its_modflow_values(
        self, calibrated_modflow
    ):
        _, result = calibrated_modflow

        # The best candidate reproduces the observations only when it is run
        # again with its own MODFLOW values, not the ones of the configuration.
        rows = read_station_table(result.best_series)
        assert rows
        for row in rows:
            for station in ("1", "2"):
                assert float(row[f"simulated_{station}"]) == pytest.approx(
                    float(row[f"observed_{station}"]), rel=1e-9, abs=1e-12
                )

    @pytest.mark.unit
    def test_the_summary_lists_the_modflow_parameters(self, calibrated_modflow):
        _, result = calibrated_modflow
        summary = json.loads(result.result_json.read_text(encoding="utf-8"))

        assert summary["best_parameters"][SPECIFIC_YIELD] == pytest.approx(0.25)
        assert summary["best_parameters"][KH] == pytest.approx(0.2)
        assert summary["settings"]["bounds"][SPECIFIC_YIELD] == [0.05, 0.3]
        assert summary["settings"]["fixed"] == {KH: 0.2}

    @pytest.mark.unit
    def test_the_calibrated_configuration_carries_the_modflow_values(self, calibrated_modflow):
        data, result = calibrated_modflow
        table = result.run_dir / "config-calibrated-kh1.tbl"

        document = json.loads(result.calibrated_config.read_text(encoding="utf-8"))
        layer = document["MODFLOW"]["layers"][0]

        assert layer["specific_yield"] == pytest.approx(0.25)
        assert Path(layer["horizontal_conductivity"]["table"]) == table
        assert table.read_text(encoding="utf8").split() == ["1", "0.5", "2", "0.2"]
        # The configured table is left as it was.
        configured = Path(data.config["MODFLOW"]["layers"][0]["horizontal_conductivity"]["table"])
        assert configured.read_text(encoding="utf8").split() == ["1", "0.5", "2", "0.1"]
        configuration = ModelConfiguration(result.calibrated_config, validate_input=False)
        assert configuration.modflow.layers[0].specific_yield == pytest.approx(0.25)

    @pytest.mark.unit
    def test_no_modflow_directory_or_table_is_left_in_the_temporary_directory(
        self, calibrated_modflow
    ):
        data, _ = calibrated_modflow

        assert list(data.temp_dir.iterdir()) == []


@pytest.fixture(scope="class")
def calibrated_modflow_without_names(tmp_path_factory):
    """A coupled configuration calibrated on the nine parameters only."""
    data = ModflowDataset(tmp_path_factory.mktemp("calibration-modflow-nine"))
    return data, data.calibrate()


@needs_mf2005
class TestModflowConfigurationWithoutModflowNames:
    @pytest.mark.unit
    def test_the_table_has_the_columns_of_today(self, calibrated_modflow_without_names):
        _, result = calibrated_modflow_without_names
        rows = read_evaluations(result.evaluations_csv)

        assert list(rows[0]) == list(EVALUATION_COLUMNS)
        assert [row["error"] for row in rows if row["error"]] == []

    @pytest.mark.unit
    def test_every_evaluation_runs_the_coupled_model(self, calibrated_modflow_without_names):
        data, result = calibrated_modflow_without_names

        # The observations are the coupled run of the configuration, so only a
        # coupled evaluation of the configuration reproduces them.
        assert result.best_nse == pytest.approx(1.0, abs=1e-9)
        assert list(result.best_parameters) == list(CALIBRATION_PARAMETERS)
        document = json.loads(result.calibrated_config.read_text(encoding="utf-8"))
        assert document["MODFLOW"] == json.loads(
            json.dumps(ModelConfiguration(data.config_file).modflow.model_dump(mode="json"))
        )
        assert not list(result.run_dir.glob("*.tbl"))


@pytest.fixture(scope="class")
def modflow_dataset(tmp_path_factory):
    """A coupled dataset for the refusals, which never start a search."""
    return ModflowDataset(tmp_path_factory.mktemp("modflow-refusals"))


@needs_mf2005
class TestModflowRefusals:
    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("bound", "match"),
        [
            ({KH: (0.0, 0.5)}, "not a range inside"),
            ({"modflow.layers.1.specific_storage": (1e-6, 1e-4)}, "calibratable MODFLOW"),
            ({"modflow.layers.1.kh.9": (0.1, 0.2)}, "modflow.layers.1.kh.1"),
        ],
    )
    def test_a_modflow_bound_the_configuration_cannot_take_is_refused_before_the_search(
        self, modflow_dataset, no_pool, bound, match
    ):
        with pytest.raises(ValueError, match=match):
            calibrate(
                modflow_dataset.config_file,
                modflow_dataset.observed,
                modflow_dataset.run_dir,
                modflow_dataset.settings(bounds=bound),
            )

        assert not modflow_dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    @pytest.mark.parametrize("efficiency", ["kge", "kge-prime"])
    def test_a_kge_search_of_both_weights_and_a_modflow_parameter_is_not_polished(
        self, modflow_dataset, no_pool, efficiency
    ):
        # The MODFLOW names defer the check until the configuration is loaded,
        # where it must still refuse the polish before claiming the run directory.
        run_dir = modflow_dataset.tmp_run_dir(f"polish-{efficiency}")
        with pytest.raises(CalibrationError, match="cannot be polished"):
            calibrate(
                modflow_dataset.config_file,
                modflow_dataset.observed,
                run_dir,
                modflow_dataset.settings(
                    efficiency=efficiency,
                    polish=True,
                    bounds={SPECIFIC_YIELD: (0.05, 0.3)},
                    init=modflow_dataset.init({SPECIFIC_YIELD: (0.1, 0.25, 0.2, 0.3, 0.05)}),
                ),
            )

        assert not run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    def test_a_directory_where_a_calibrated_table_goes_is_refused_before_the_search(
        self, modflow_dataset, no_pool
    ):
        run_dir = modflow_dataset.tmp_run_dir("table-directory")
        (run_dir / "config-calibrated-kh1.tbl").mkdir(parents=True)

        with pytest.raises(CalibrationError, match="cannot be used as a directory"):
            calibrate(
                modflow_dataset.config_file,
                modflow_dataset.observed,
                run_dir,
                modflow_dataset.settings(fixed={KH: 0.2}),
            )

        assert not (run_dir / "provenance.json").exists()
        assert no_pool == []

    @pytest.mark.unit
    def test_the_search_starts_from_the_modflow_values_of_the_configuration(
        self, modflow_dataset, broken_search
    ):
        init = modflow_dataset.init({KH: (0.1, 0.2, 0.3, 0.4, 0.5)})
        with pytest.raises(RuntimeError, match="the search broke"):
            calibrate(
                modflow_dataset.config_file,
                modflow_dataset.observed,
                modflow_dataset.tmp_run_dir("start"),
                modflow_dataset.settings(bounds={KH: (0.05, 0.5)}, init=init),
            )

        assert broken_search["bounds"][-1] == (0.05, 0.5)
        assert len(broken_search["bounds"]) == 9
        assert broken_search["x0"][-1] == pytest.approx(MODFLOW_KH_TABLE[2])

    @pytest.mark.unit
    def test_the_workers_find_mf2005_on_the_path_they_inherit(
        self, modflow_dataset, broken_search, monkeypatch
    ):
        order = []
        monkeypatch.setattr(_deps, "ensure_mf2005_on_path", lambda: order.append("path"))
        built = runner._pool

        def pool(workers):
            order.append("pool")
            return built(workers)

        monkeypatch.setattr(runner, "_pool", pool)

        with pytest.raises(RuntimeError, match="the search broke"):
            calibrate(
                modflow_dataset.config_file,
                modflow_dataset.observed,
                modflow_dataset.tmp_run_dir("path"),
                modflow_dataset.settings(),
            )

        assert order == ["path", "pool"]

    @pytest.mark.unit
    def test_a_conductivity_table_where_the_calibrated_one_goes_is_refused_before_the_search(
        self, modflow_dataset, tmp_path, no_pool
    ):
        run_dir = tmp_path / "calibration"
        run_dir.mkdir()
        config = json.loads(json.dumps(modflow_dataset.config))
        lookup = config["MODFLOW"]["layers"][0]["horizontal_conductivity"]
        table = run_dir / "config-calibrated-kh1.tbl"
        shutil.copyfile(lookup["table"], table)
        lookup["table"] = str(table)
        config_file = tmp_path / "config.json"
        config_file.write_text(json.dumps(config), encoding="utf8")
        before = table.read_bytes()
        init = modflow_dataset.init({KH: (0.1, 0.2, 0.3, 0.4, 0.5)})

        with pytest.raises(CalibrationError, match="layer 1.*config-calibrated-kh1.tbl"):
            calibrate(
                config_file,
                modflow_dataset.observed,
                run_dir,
                modflow_dataset.settings(bounds={KH: (0.05, 0.5)}, init=init),
            )

        assert table.read_bytes() == before
        assert [path.name for path in run_dir.iterdir()] == ["config-calibrated-kh1.tbl"]
        assert no_pool == []

    @pytest.mark.unit
    def test_an_unreadable_conductivity_table_stops_the_calibration(
        self, tmp_path, no_pool, caplog
    ):
        data = ModflowDataset(tmp_path)
        table = Path(data.config["MODFLOW"]["layers"][0]["horizontal_conductivity"]["table"])
        table.write_text("1 0.5\n2 fast\n", encoding="utf8")

        with caplog.at_level(logging.CRITICAL):
            with pytest.raises(CalibrationError, match="kh1.tbl"):
                data.calibrate(allow_blocking_problems=True)

        assert no_pool == []

    @pytest.mark.unit
    def test_a_dead_worker_of_a_coupled_run_keeps_the_resource_advice(
        self, modflow_dataset, monkeypatch
    ):
        monkeypatch.setattr(
            scipy_optimize,
            "differential_evolution",
            _record_then_raise(BrokenProcessPool("A process in the process pool was terminated")),
        )

        with pytest.raises(CalibrationWorkerError, match="memory") as failure:
            calibrate(
                modflow_dataset.config_file,
                modflow_dataset.observed,
                modflow_dataset.tmp_run_dir("dead"),
                modflow_dataset.settings(),
            )

        assert "fewer workers" in str(failure.value)
        assert "--workers" not in str(failure.value)
        assert "dis.nstp" not in str(failure.value)

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("error", "raised"),
        [
            (BrokenProcessPool("A process in the process pool was terminated"), CalibrationError),
            (KeyboardInterrupt(), KeyboardInterrupt),
        ],
        ids=["dead-worker", "interrupted"],
    )
    def test_the_table_of_an_ended_search_keeps_the_modflow_columns(
        self, modflow_dataset, monkeypatch, error, raised
    ):
        monkeypatch.setattr(
            scipy_optimize,
            "differential_evolution",
            _record_then_raise(error, modflow={SPECIFIC_YIELD: 0.2}),
        )
        run_dir = modflow_dataset.tmp_run_dir(f"ended-{type(error).__name__}")

        with pytest.raises(raised):
            calibrate(
                modflow_dataset.config_file,
                modflow_dataset.observed,
                run_dir,
                modflow_dataset.settings(
                    bounds={SPECIFIC_YIELD: (0.05, 0.3)},
                    init=modflow_dataset.init({SPECIFIC_YIELD: (0.1, 0.25, 0.2, 0.3, 0.05)}),
                ),
            )

        # The table the message points to carries what the evaluations searched.
        with (run_dir / "evaluations.csv").open(encoding="utf-8", newline="") as table:
            header = next(csv.reader(table))
        position = EVALUATION_COLUMNS.index("x") + 1
        assert header == [
            *EVALUATION_COLUMNS[:position],
            SPECIFIC_YIELD,
            *EVALUATION_COLUMNS[position:],
        ]
        rows = {row["id"]: row for row in read_evaluations(run_dir / "evaluations.csv")}
        assert rows["deadbeef"][SPECIFIC_YIELD] == repr(0.2)
        assert all(row[SPECIFIC_YIELD] for row in rows.values())


@needs_mf2005
class TestModflowTimeSteps:
    @pytest.mark.unit
    @pytest.mark.parametrize("nstp", [1, 5])
    def test_time_steps_per_period_do_not_require_a_worker_death_warning(
        self, tmp_path, broken_search, caplog, nstp
    ):
        data = ModflowDataset(tmp_path, dis={"nstp": nstp})

        with caplog.at_level(logging.WARNING, logger="rubem.calibration.runner"):
            with pytest.raises(RuntimeError, match="the search broke"):
                data.calibrate()

        assert not [record for record in caplog.records if "dis.nstp" in record.getMessage()]

    @pytest.mark.unit
    def test_non_convergent_substeps_are_recorded_for_every_candidate(self, tmp_path):
        data = ModflowDataset(tmp_path, dis={"nstp": 5})
        data.config["MODFLOW"]["solver"] = {
            "mxiter": 1,
            "iter1": 1,
            "hclose": 1e-12,
            "rclose": 1e-12,
        }
        data.config_file.write_text(json.dumps(data.config), encoding="utf8")

        with pytest.raises(CalibrationError, match="Every evaluation of the calibration failed"):
            data.calibrate(maxiter=0, workers=1)

        rows = read_evaluations(data.run_dir / "evaluations.csv")
        assert len(rows) == len(INIT)
        assert all("MODFLOW did not converge" in row["error"] for row in rows)
        assert all(row["nse"] == "" for row in rows)


class TestModflowNamesWithoutModflow:
    @pytest.mark.unit
    def test_a_modflow_name_is_refused_when_the_configuration_does_not_enable_it(
        self, dataset, no_pool
    ):
        with pytest.raises(ValueError, match="does not enable MODFLOW"):
            dataset.calibrate(bounds={SPECIFIC_YIELD: (0.05, 0.3)})

        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    def test_a_run_without_modflow_leaves_the_path_alone(self, dataset, broken_search, monkeypatch):
        calls = []
        monkeypatch.setattr(_deps, "ensure_mf2005_on_path", lambda: calls.append("path"))

        with pytest.raises(RuntimeError, match="the search broke"):
            dataset.calibrate()

        assert calls == []

    @pytest.mark.unit
    def test_the_message_of_a_dead_worker_is_the_one_of_today(self, dataset, monkeypatch):
        monkeypatch.setattr(
            scipy_optimize,
            "differential_evolution",
            _record_then_raise(BrokenProcessPool("A process in the process pool was terminated")),
        )

        with pytest.raises(CalibrationError) as failure:
            dataset.calibrate()

        assert "dis.nstp" not in str(failure.value)


class TestRecordOrder:
    @pytest.mark.unit
    def test_the_modflow_values_order_candidates_that_share_the_nine_parameters(self):
        nine = dict.fromkeys(CALIBRATION_PARAMETERS, 0.5)
        records = [
            {"id": "a", "parameters": {**nine, SPECIFIC_YIELD: 0.3}},
            {"id": "b", "parameters": {**nine, SPECIFIC_YIELD: 0.1}},
        ]

        ordered = sorted(records, key=runner._record_order)

        assert [record["id"] for record in ordered] == ["b", "a"]


class TestUndefinedStations:
    @pytest.mark.unit
    def test_the_window_holds_the_first_row_of_each_step_in_step_order(self):
        # The order of the rows decides how the statistics of the check round.
        observed = Series(
            steps=np.asarray([1, 3, 2, 1, 4], dtype=np.int64),
            stations={"1": np.asarray([1.0, 3.0, 2.0, 9.0, 4.0])},
        )

        assert _observed_window(observed, [1, 2, 3]).tolist() == [0, 2, 1]

    @pytest.mark.unit
    @pytest.mark.parametrize("efficiency", ["nse", "kge", "kge-prime"])
    def test_a_selected_constant_is_refused_before_searching(self, dataset, no_pool, efficiency):
        dataset.observed.write_text("0;1;2\n1;1;0\n2;2;0\n3;3;0\n", encoding="utf-8")

        with pytest.raises(CalibrationError) as failure:
            dataset.calibrate(efficiency=efficiency)

        message = str(failure.value).lower()
        assert efficiency in message
        assert "station 2" in message and "vary" in message
        assert "would ignore" in message
        assert "--allow-undefined-stations" in message
        assert "--stations" in message
        assert "correct the observed series" in message
        assert not dataset.run_dir.exists()
        assert not dataset.temp_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("observations", "valid_count"),
        [("1;1;-9999\n2;2;nan\n3;3;1e31\n", 0), ("1;1;-1\n2;2;0\n3;3;inf\n", 1)],
    )
    def test_valid_observations_use_the_same_mask_as_the_objective(
        self, dataset, no_pool, observations, valid_count
    ):
        dataset.observed.write_text(f"0;1;2\n{observations}", encoding="utf-8")

        with pytest.raises(CalibrationError, match=rf"station 2.*{valid_count} valid observation"):
            dataset.calibrate(efficiency="kge")

        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("observations", "efficiency", "cause"),
        [
            ([0, "5e-324", 0], "kge", "observed mean is zero"),
            (["1e-200", "2e-200", "3e-200"], "nse", "variability.*zero"),
        ],
        ids=["mean-underflows", "variance-underflows"],
    )
    def test_preflight_explains_when_nonconstant_observations_cannot_be_scored(
        self, dataset, no_pool, observations, efficiency, cause
    ):
        rows = "".join(f"{step};{step};{value}\n" for step, value in enumerate(observations, 1))
        dataset.observed.write_text(f"0;1;2\n{rows}", encoding="utf-8")

        with pytest.raises(CalibrationError, match=rf"station 2.*{cause}"):
            dataset.calibrate(efficiency=efficiency)

        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("observations", "spinup_steps", "cause"),
        [
            ("1;1;2\n2;2;0\n3;3;0\n", 1, "vary"),
            ("0;1;2\n1;2;0\n2;3;0\n3;4;0\n4;5;3\n", 0, "vary"),
            ("1;1;-1\n3;3;0\n4;4;2\n", 0, "1 valid observation"),
            # The objective compares the first row of a repeated step.
            ("1;1;0\n1;2;10\n2;3;0\n3;4;0\n", 0, "vary"),
        ],
        ids=["spin-up", "outside-simulation", "sparse-steps", "repeated-step"],
    )
    def test_only_observations_on_compared_steps_count(
        self, dataset, no_pool, observations, spinup_steps, cause
    ):
        dataset.observed.write_text(f"0;1;2\n{observations}", encoding="utf-8")

        with pytest.raises(CalibrationError, match=rf"station 2.*{cause}"):
            dataset.calibrate(spinup_steps=spinup_steps)

        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.unit
    def test_no_usable_selected_station_is_refused_even_with_opt_in(self, dataset, no_pool):
        dataset.observed.write_text("0;1;2\n1;1;-1\n2;2;-1\n3;3;-1\n", encoding="utf-8")

        with pytest.raises(CalibrationError) as failure:
            dataset.calibrate(stations=("2",), allow_undefined_stations=True)

        message = str(failure.value).lower()
        assert "any selected station" in message
        assert "station 2" in message and "0 valid observation" in message
        assert "--stations" in message
        assert "correct the observed series" in message
        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.integration
    def test_opt_in_warns_before_and_after_search_and_marks_the_artifacts(
        self, dataset, progress_log
    ):
        import pcraster as pcr

        samples = ModelConfiguration(
            dataset.config, validate_input=False
        ).raster_files.sample_locations
        sample_ids = pcr.pcr2numpy(pcr.readmap(samples), -9999)
        sample_ids.flat[1] = 3
        pcr.report(pcr.numpy2pcr(pcr.Nominal, sample_ids, -9999), samples)
        dataset.observed.write_text("0;3;2;1\n1;-1;0;0\n2;-1;0;2\n3;-1;0;3\n", encoding="utf-8")

        result = dataset.calibrate(
            efficiency="kge", stations=("3", "2", "1"), allow_undefined_stations=True
        )

        messages = [record.getMessage() for record in progress_log.records]
        warnings = [
            index
            for index, record in enumerate(progress_log.records)
            if record.levelno == logging.WARNING
            and "station 2" in messages[index].lower()
            and "ignor" in messages[index].lower()
        ]
        assert len(warnings) == 2
        first, last = warnings
        generation = next(
            i for i, message in enumerate(messages) if message.startswith("Generation 1")
        )
        assert first < generation < last
        for index in warnings:
            assert "kge" in messages[index].lower()
            assert "vary" in messages[index].lower()
            assert "station 3" in messages[index].lower()
            assert "0 valid observation" in messages[index].lower()

        for artifact in (result.result_json, dataset.run_dir / "provenance.json"):
            document = json.loads(artifact.read_text(encoding="utf-8"))
            assert document["ignored_stations"] == ["2", "3"]
            assert document["settings"]["allow_undefined_stations"] is True

        scored, ignored, empty = read_station_table(result.stations_csv)
        assert scored["station"] == "1"
        assert scored["in_selection"] == "true" and scored["ignored"] == "false"
        assert result.best_efficiency == pytest.approx(float(scored["kge"]))
        assert ignored["station"] == "2"
        assert ignored["in_selection"] == "true" and ignored["ignored"] == "true"
        assert ignored["kge"] == ""
        assert int(ignored["pairs"]) == TIMESTEPS
        assert float(ignored["rmse"]) > 0
        assert empty["station"] == "3"
        assert empty["in_selection"] == "true" and empty["ignored"] == "true"
        assert empty["pairs"] == "0" and empty["kge"] == "" and empty["rmse"] == ""

    @pytest.mark.integration
    def test_an_undefined_held_out_station_keeps_its_statistics(self, dataset, caplog):
        dataset.observed.write_text("0;1;2\n1;0;0\n2;2;0\n3;3;0\n", encoding="utf-8")

        result = dataset.calibrate(efficiency="kge-prime", stations=("1",))

        assert "station 2" not in caplog.text.lower()
        document = json.loads(result.result_json.read_text(encoding="utf-8"))
        assert document["ignored_stations"] == []
        _, held_out = read_station_table(result.stations_csv)
        assert held_out["station"] == "2"
        assert held_out["in_selection"] == "false" and held_out["ignored"] == "false"
        assert held_out["kge_prime"] == ""
        assert int(held_out["pairs"]) == TIMESTEPS
        assert float(held_out["rmse"]) > 0


def _checkpoint_overrides(**overrides):
    """The small search the resume tests interrupt and continue."""
    settings = {
        "maxiter": 3,
        "tol": 0,
        "atol": 0,
        "workers": 1,
        "init": RESUMABLE_INIT,
        "fixed": {"x": 0.5},
        "seed": 1,
    }
    settings.update(overrides)
    return settings


def _evaluation_ids(run_dir):
    directory = Path(run_dir) / "evaluations"
    if not directory.is_dir():
        return set()
    return {path.stem for path in directory.glob("*.json") if not path.name.startswith(".")}


def _install_cheap_evaluations(monkeypatch):
    """Replace the model with a deterministic objective so a search stays in-process."""

    def evaluate(vector, *, context):
        vector = np.asarray(vector, dtype=float)
        nse = -float(np.sum(np.abs(vector)))
        value = objective(nse)
        _write_record(
            context,
            "2000-01-01T00:00:00+00:00",
            context.space.to_parameters(vector),
            nse,
            {},
            value,
            0.0,
            None,
        )
        return value

    monkeypatch.setattr(runner, "evaluate", evaluate)
    monkeypatch.setattr(runner, "_pool", lambda _workers: ThreadPoolExecutor(max_workers=1))


def _install_interrupting_search(monkeypatch, *, stop_at=1):
    """Run real SciPy, and stop the first search once generation ``stop_at`` is on disk."""
    real = scipy_optimize.differential_evolution
    calls = []
    results = []
    state = {"n": 0}

    def wrapped(function, bounds, **kwargs):
        state["n"] += 1
        search_number = state["n"]
        callback = kwargs["callback"]

        def stop(intermediate_result):
            outcome = callback(intermediate_result)
            if search_number == 1 and int(intermediate_result.nit) >= stop_at:
                raise KeyboardInterrupt()
            return outcome

        kwargs["callback"] = stop
        calls.append(kwargs)
        outcome = real(function, bounds, **kwargs)
        results.append(outcome)
        return outcome

    monkeypatch.setattr(scipy_optimize, "differential_evolution", wrapped)
    return calls, results


def _forbid_search(*_args, **_kwargs):
    raise AssertionError("the resume was not refused before a new search")


@pytest.fixture
def interrupted_run(dataset, monkeypatch):
    """One generation of a real SciPy search, saved as ``population.json``."""
    _install_cheap_evaluations(monkeypatch)
    calls, results = _install_interrupting_search(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        dataset.calibrate(**_checkpoint_overrides())
    return dataset, calls, results


class TestPopulationCheckpoint:
    @pytest.mark.unit
    def test_the_formulation_is_a_setting_that_a_version_without_it_refuses(self, interrupted_run):
        dataset, _, _ = interrupted_run
        saved = json.loads((dataset.run_dir / "population.json").read_text())
        assert saved["settings"]["formulation"] == FORMULATION
        assert "formulation" not in saved
        checkpoint = PopulationCheckpoint(
            saved["generation"],
            np.asarray(saved["members"]),
            saved["settings"],
            saved["inputs"],
            [],
            saved["record_digests"],
            [],
        )
        # A version of RUBEM that predates the formulation resolves the same settings
        # without it, and its check_settings, the same as this one, refuses a setting
        # only the checkpoint holds: it cannot add scores of its own equations.
        older = {name: value for name, value in saved["settings"].items() if name != "formulation"}

        with pytest.raises(ValueError) as failure:
            checkpoint.check_settings(older, saved["inputs"])

        assert str(failure.value) == (
            "Cannot resume: formulation differs from the population checkpoint."
        )

    @pytest.mark.unit
    def test_a_search_resumes_with_the_same_formulation(self, interrupted_run):
        dataset, _, _ = interrupted_run

        result = dataset.calibrate(**_checkpoint_overrides(resume=True))

        summary = json.loads(result.result_json.read_bytes())
        assert summary["resumed_from"] == 1
        assert summary["settings"]["formulation"] == FORMULATION
        saved = json.loads((dataset.run_dir / "population.json").read_bytes())
        assert saved["settings"]["formulation"] == FORMULATION

    @pytest.mark.unit
    def test_resuming_kge_restores_its_stall_window(self, dataset, monkeypatch, progress_log):
        _install_cheap_evaluations(monkeypatch)
        _install_interrupting_search(monkeypatch)
        settings = _checkpoint_overrides(
            efficiency="kge", stall_generations=2, stall_min_delta_nse=100
        )
        with pytest.raises(KeyboardInterrupt):
            dataset.calibrate(**settings)
        saved = json.loads((dataset.run_dir / "population.json").read_text())
        assert len(saved["kge_history"]) == 2

        result = dataset.calibrate(resume=True, **settings)
        assert result.generations == 2
        assert json.loads(result.result_json.read_text())["termination"] == "stalled"
        assert "Stopping after the best KGE gained" in progress_log.text

    @pytest.mark.unit
    def test_stations_csv_recovers_kge_for_a_winner_from_a_legacy_checkpoint(self, tmp_path):
        # #404 stored the sufficient statistics, including sample SD and Pearson r.
        legacy = {
            "pairs": 3,
            "nse": -6.0,
            "rmse": (14 / 3) ** 0.5,
            "r": 1.0,
            "mean_observed": 2.0,
            "mean_simulated": 4.0,
            "std_observed": 1.0,
            "std_simulated": 2.0,
        }
        path = tmp_path / "stations.csv"
        runner._write_stations_csv(path, {"1": legacy}, None)
        (row,) = read_station_table(path)
        assert float(row["kge"]) == pytest.approx(1 - 2**0.5)
        assert float(row["kge_prime"]) == pytest.approx(0.0)
        assert [float(row[name]) for name in ("alpha", "beta", "gamma")] == [2.0, 2.0, 1.0]

    @pytest.mark.unit
    def test_legacy_checkpoint_resumes_as_nse_without_allowing_undefined_stations(
        self, interrupted_run
    ):
        dataset, _, _ = interrupted_run
        path = dataset.run_dir / "population.json"
        checkpoint = json.loads(path.read_text())
        del checkpoint["settings"]["efficiency"]
        del checkpoint["settings"]["allow_undefined_stations"]
        path.write_text(json.dumps(checkpoint))

        with pytest.raises(CalibrationError, match="efficiency differs"):
            dataset.calibrate(**_checkpoint_overrides(resume=True, efficiency="kge"))
        with pytest.raises(CalibrationError, match="allow_undefined_stations differs"):
            dataset.calibrate(**_checkpoint_overrides(resume=True, allow_undefined_stations=True))
        result = dataset.calibrate(**_checkpoint_overrides(resume=True))
        assert result.best_efficiency == result.best_nse
        assert (
            json.loads(result.result_json.read_bytes())["settings"]["allow_undefined_stations"]
            is False
        )

    @pytest.mark.integration
    def test_resuming_an_older_search_that_omitted_a_constant_gauge_requires_consent(self, dataset):
        dataset.observed.write_text("0;1;2\n1;0;0\n2;2;0\n3;3;0\n")
        dataset.calibrate(maxiter=1, allow_undefined_stations=True)
        path = dataset.run_dir / "population.json"
        checkpoint = json.loads(path.read_bytes())
        del checkpoint["settings"]["allow_undefined_stations"]
        del checkpoint["settings"]["efficiency"]
        path.write_text(json.dumps(checkpoint))
        previous = path.read_bytes()
        with pytest.raises(CalibrationError, match="would ignore"):
            dataset.calibrate(resume=True, maxiter=2)
        assert path.read_bytes() == previous

        result = dataset.calibrate(resume=True, maxiter=2, allow_undefined_stations=True)
        assert result.generations == 2
        assert json.loads(result.result_json.read_bytes())["ignored_stations"] == ["2"]
        assert json.loads(path.read_bytes())["settings"]["allow_undefined_stations"] is True

    @pytest.mark.unit
    def test_each_generation_atomically_replaces_the_checkpoint_with_scipys_members(
        self, dataset, monkeypatch
    ):
        _install_cheap_evaluations(monkeypatch)
        published = []
        seen = []
        real_replace = os.replace

        def spy_replace(src, dst, *args, **kwargs):
            source, destination = Path(src), Path(dst)
            if destination.name == "population.json":
                # The replace publishes a finished document; the previous one, if any, is whole.
                document = json.loads(source.read_text(encoding="utf-8"))
                assert source.resolve() != destination.resolve()
                assert source.parent.name.startswith(".population.json-")
                if destination.is_file():
                    json.loads(destination.read_text(encoding="utf-8"))
                published.append(document)
            return real_replace(src, dst, *args, **kwargs)

        monkeypatch.setattr(os, "replace", spy_replace)
        real = scipy_optimize.differential_evolution

        def wrapped(function, bounds, **kwargs):
            callback = kwargs["callback"]

            def record(intermediate_result):
                outcome = callback(intermediate_result)
                seen.append((intermediate_result, len(_evaluation_ids(dataset.run_dir))))
                return outcome

            kwargs["callback"] = record
            return real(function, bounds, **kwargs)

        monkeypatch.setattr(scipy_optimize, "differential_evolution", wrapped)

        result = dataset.calibrate(**_checkpoint_overrides(maxiter=2))

        assert [document["generation"] for document in published] == [1, 2]
        assert len(seen) == 2
        summary = json.loads(result.result_json.read_text(encoding="utf-8"))
        final = json.loads((dataset.run_dir / "population.json").read_text(encoding="utf-8"))
        assert final == published[-1]
        assert final["settings"] == summary["settings"]
        assert "resumed_from" not in summary
        assert summary["nit"] == result.generations == 2
        assert Path(summary["artifacts"]["population_json"]) == dataset.run_dir / "population.json"
        assert not any(
            path.name.startswith(".population.json-") for path in dataset.run_dir.iterdir()
        )
        with (dataset.run_dir / "provenance.json").open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()

        configuration = str(dataset.config_file.resolve())
        observed = str(dataset.observed.resolve())
        required = {
            "generation",
            "free_parameters",
            "members",
            "energies",
            "settings",
            "record_digests",
            "discarded_probes",
        }
        for document, (intermediate, record_count) in zip(published, seen, strict=True):
            # Later checkpoint fields may be added; these are the ones a resume reads.
            assert required <= set(document)
            assert document["generation"] == int(intermediate.nit)
            assert isinstance(document["record_digests"], dict)
            assert document["discarded_probes"] == []
            assert len(document["record_digests"]) == document["record_count"] == record_count
            assert document["free_parameters"] == list(_FREE_WITHOUT_X)
            assert set(document["settings"]["bounds"]) == set(document["free_parameters"])
            assert document["settings"]["fixed"] == {"x": 0.5}
            assert document["settings"]["bounds"] == summary["settings"]["bounds"]
            assert document["nse_history"] == []
            assert document["provenance_sha256"] == digest
            assert document["inputs"]["configuration"]["path"] == configuration
            assert document["inputs"]["observed"]["path"] == observed
            members = np.asarray(document["members"], dtype=float)
            energies = np.asarray(intermediate.population_energies, dtype=float)
            assert members.shape == np.shape(intermediate.population)
            assert len(document["energies"]) == len(energies)
            np.testing.assert_allclose(members, intermediate.population)
            for stored, held in zip(document["energies"], energies, strict=True):
                if np.isfinite(held):
                    assert stored == pytest.approx(held)
                else:
                    assert stored is None
        assert any(energy is None for energy in published[0]["energies"])

    @pytest.mark.integration
    def test_an_interrupted_search_resumes_with_both_parts_in_one_table(self, interrupted_run):
        dataset, calls, results = interrupted_run
        directory = dataset.run_dir
        provenance = (directory / "provenance.json").read_bytes()
        before = _evaluation_ids(directory)
        checkpoint = json.loads((directory / "population.json").read_text(encoding="utf-8"))
        assert checkpoint["generation"] == 1
        assert before

        result = dataset.calibrate(
            **_checkpoint_overrides(maxiter=None, seed=None, workers=4, resume=True)
        )

        assert "x0" in calls[0]
        assert calls[0]["maxiter"] == 3
        assert "x0" not in calls[1]
        assert calls[1]["maxiter"] == 2
        # Resuming the same generation repeats its draws; another one draws anew.
        assert calls[1]["rng"] == [1, 1]
        np.testing.assert_allclose(
            np.asarray(calls[1]["init"], dtype=float),
            np.asarray(checkpoint["members"], dtype=float),
        )
        assert (directory / "provenance.json").read_bytes() == provenance
        rows = read_evaluations(result.evaluations_csv)
        after = {row["id"] for row in rows}
        assert after == _evaluation_ids(directory)
        assert before < after
        finite = sum(energy is not None for energy in checkpoint["energies"])
        assert len(after - before) > finite
        summary = json.loads(result.result_json.read_text(encoding="utf-8"))
        assert summary["resumed_from"] == 1
        assert summary["nit"] == result.generations == 1 + int(results[0].nit) == 3
        assert summary["nfev"] == result.evaluations == len(rows)
        assert summary["settings"]["maxiter"] == 3
        assert summary["settings"]["workers"] == 4
        renewed = json.loads((directory / "population.json").read_text(encoding="utf-8"))
        assert renewed["generation"] == summary["nit"]
        assert Path(summary["artifacts"]["population_json"]) == directory / "population.json"
        assert "population_json" in summary["artifacts"]

    @pytest.mark.integration
    def test_identical_inputs_and_run_history_can_move(self, interrupted_run, tmp_path):
        dataset, _, _ = interrupted_run
        moved = tmp_path / "moved"
        moved.mkdir()
        run_dir = dataset.run_dir.rename(moved / "calibration")
        config = dataset.config_file.rename(moved / "config.json")
        observed = dataset.observed.rename(moved / "flow.csv")
        provenance = (run_dir / "provenance.json").read_bytes()
        result = calibrate(
            config,
            observed,
            run_dir,
            dataset.settings(**_checkpoint_overrides(resume=True, temp_dir=str(moved / "temp"))),
        )
        assert result.generations == 3
        assert (run_dir / "provenance.json").read_bytes() == provenance

    @pytest.mark.unit
    @pytest.mark.parametrize("input_name", ["config_file", "observed"])
    def test_changed_input_bytes_refuse_resume(self, interrupted_run, input_name, no_pool):
        dataset, _, _ = interrupted_run
        path = getattr(dataset, input_name)
        with path.open("ab") as stream:
            stream.write(b"\n")
        with pytest.raises(CalibrationError, match="configuration or observed series differs"):
            dataset.calibrate(**_checkpoint_overrides(resume=True))
        assert no_pool == []

    @pytest.mark.unit
    @pytest.mark.parametrize("input_name", ["config_file", "observed"])
    def test_an_input_rewritten_after_it_is_parsed_is_refused(
        self, dataset, input_name, monkeypatch, no_pool
    ):
        # Another process rewrites the file once the runner has parsed both inputs:
        # the checkpoint would otherwise store the digest of bytes the search never used.
        path = getattr(dataset, input_name)
        read_series = runner.read_series

        def read_then_rewrite(observed_path):
            series = read_series(observed_path)
            with path.open("ab") as stream:
                stream.write(b"\n")
            return series

        monkeypatch.setattr(runner, "read_series", read_then_rewrite)
        with pytest.raises(CalibrationError, match="changed while the calibration was reading"):
            dataset.calibrate(**_checkpoint_overrides())
        assert not dataset.run_dir.exists()
        assert no_pool == []

    @pytest.mark.integration
    def test_the_remaining_budget_uses_the_integer_target(self, interrupted_run):
        dataset, calls, _results = interrupted_run

        class Target:
            def __index__(self):
                return 3

        result = dataset.calibrate(**_checkpoint_overrides(maxiter=Target(), resume=True))

        assert result.generations == 3
        assert type(calls[1]["maxiter"]) is int
        assert calls[1]["maxiter"] == 2

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("target", "error", "message"),
        [
            (None, CalibrationError, "increase.*maxiter"),
            (1, CalibrationError, "increase.*maxiter"),
            (1.5, TypeError, "integer"),
        ],
    )
    def test_an_exhausted_or_fractional_budget_preserves_artifacts(
        self, dataset, monkeypatch, target, error, message
    ):
        _install_cheap_evaluations(monkeypatch)
        dataset.calibrate(**_checkpoint_overrides(maxiter=1))
        monkeypatch.setattr(runner, "_pool", _forbid_search)

        def artifacts():
            return {p: p.read_bytes() for p in dataset.run_dir.rglob("*") if p.is_file()}

        before = artifacts()
        with pytest.raises(error, match=message):
            dataset.calibrate(**_checkpoint_overrides(resume=True, maxiter=target))
        assert artifacts() == before

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "failed_write", [1, 2, 3], ids=["first", "last-generation", "post-polish"]
    )
    def test_population_write_failure_preserves_the_finished_result(
        self, dataset, monkeypatch, caplog, failed_write
    ):
        _install_cheap_evaluations(monkeypatch)
        original = runner._write_json
        writes = []

        def write(path, document):
            if path.name == "population.json":
                writes.append(document["generation"])
                if len(writes) == failed_write:
                    raise PermissionError("population is open")
            return original(path, document)

        monkeypatch.setattr(runner, "_write_json", write)
        result = dataset.calibrate(**_checkpoint_overrides(maxiter=2, polish=True))
        assert writes == [1, 2, 2]
        assert "Could not checkpoint the population" in caplog.text
        assert result.best_series.is_file()
        assert result.calibrated_config.is_file()
        assert result.stations_csv.is_file()
        summary = json.loads(result.result_json.read_bytes())
        assert summary["best_objective"] == result.best_objective
        checkpoint = json.loads((dataset.run_dir / "population.json").read_bytes())
        assert checkpoint["generation"] == 2

    @pytest.mark.unit
    def test_a_resume_refused_by_the_lock_creates_no_directory(self, interrupted_run):
        dataset, _, _ = interrupted_run
        scratch = dataset.run_dir / "evaluations" / "scratch.json"
        with lock_provenance(dataset.run_dir / "provenance.json"):
            with pytest.raises(CalibrationError, match="Cannot lock"):
                dataset.calibrate(**_checkpoint_overrides(resume=True, temp_dir=str(scratch)))

        assert not scratch.exists()

    @pytest.mark.unit
    def test_a_refused_resume_creates_no_directory_before_a_valid_retry(self, interrupted_run):
        dataset, _, _ = interrupted_run
        scratch = dataset.run_dir / "evaluations" / "scratch.json"
        with pytest.raises(CalibrationError, match="increase maxiter above saved generation 1"):
            dataset.calibrate(
                **_checkpoint_overrides(resume=True, maxiter=1, temp_dir=str(scratch))
            )

        assert not scratch.exists()
        result = dataset.calibrate(**_checkpoint_overrides(resume=True, maxiter=2))
        assert json.loads(result.result_json.read_bytes())["resumed_from"] == 1

    @pytest.mark.unit
    def test_a_directory_named_like_a_record_does_not_block_a_resume(self, interrupted_run):
        dataset, _, _ = interrupted_run
        (dataset.run_dir / "evaluations" / "model-output.json").mkdir()

        result = dataset.calibrate(**_checkpoint_overrides(resume=True))

        assert json.loads(result.result_json.read_bytes())["resumed_from"] == 1

    @pytest.mark.unit
    def test_a_late_record_of_the_killed_attempt_is_not_recovered_as_best(
        self, interrupted_run, monkeypatch
    ):
        dataset, _, _ = interrupted_run
        cheap = runner.evaluate
        published = []

        def evaluate(vector, *, context):
            if not published:
                # A worker of the killed attempt finishes after the resume started.
                killed = dataclasses.replace(context, attempt="killed")
                parameters = context.space.to_parameters(np.asarray(vector, dtype=float))
                _write_record(
                    killed,
                    "2000-01-01T00:00:00+00:00",
                    parameters,
                    0.99,
                    {},
                    objective(0.99),
                    0.0,
                    None,
                )
                published.append(True)
            return cheap(vector, context=context)

        monkeypatch.setattr(runner, "evaluate", evaluate)
        _install_interrupting_search(monkeypatch)
        with pytest.raises(KeyboardInterrupt):
            dataset.calibrate(**_checkpoint_overrides(resume=True))

        directory = dataset.run_dir
        late = {
            path.stem
            for path in (directory / "evaluations").glob("*.json")
            if json.loads(path.read_bytes())["attempt"] == "killed"
        }
        assert len(late) == 1
        summary = json.loads((directory / "result.json").read_bytes())
        assert summary["best_nse"] < 0
        checkpoint = json.loads((directory / "population.json").read_bytes())
        assert checkpoint["generation"] == 2
        assert late <= set(checkpoint["discarded_probes"])
        with (directory / "evaluations.csv").open(newline="", encoding="utf-8") as table:
            assert late <= {row["id"] for row in csv.DictReader(table)}

    @pytest.mark.unit
    def test_resume_retries_a_locked_evaluation_table(self, interrupted_run, monkeypatch):
        dataset, _, _ = interrupted_run
        original_replace = Path.replace
        attempts = []

        def replace(source, target):
            if target == dataset.run_dir / "evaluations.csv":
                attempts.append(target)
                if len(attempts) == 1:
                    raise PermissionError("table is open")
            if target == dataset.run_dir / "observed.csv":
                raise PermissionError("unchanged observations are open")
            return original_replace(source, target)

        monkeypatch.setattr(Path, "replace", replace)
        result = dataset.calibrate(**_checkpoint_overrides(resume=True))
        assert len(attempts) > 1
        assert len(read_evaluations(result.evaluations_csv)) == result.evaluations

    @pytest.mark.unit
    def test_unreadable_record_preserves_last_resumable_population(self, tmp_path):
        directory = tmp_path / "evaluations"
        directory.mkdir()
        progress = _Progress(directory, tmp_path / "evaluations.csv", checkpoint_header={})

        def generation(nit):
            progress(
                scipy_optimize.OptimizeResult(
                    nit=nit, fun=1, population=INIT, population_energies=np.ones(len(INIT))
                )
            )

        generation(1)
        population = tmp_path / "population.json"
        first = population.read_bytes()
        record = directory / "late.json"
        record.write_text("{")
        generation(2)
        assert population.read_bytes() == first
        record.write_text('{"id":"late"}')
        generation(3)
        checkpoint = json.loads(population.read_bytes())
        assert checkpoint["generation"] == 3
        assert checkpoint["record_count"] == 1
        assert checkpoint["record_digests"] == {
            "late": hashlib.sha256(record.read_bytes()).hexdigest()
        }

    @pytest.mark.unit
    def test_a_wholly_failed_generation_is_checkpointed_outside_the_stall_window(
        self, tmp_path, progress_log
    ):
        directory = tmp_path / "evaluations"
        directory.mkdir()
        progress = _Progress(
            directory,
            tmp_path / "evaluations.csv",
            stall_generations=2,
            checkpoint_header={},
            batch_size=1,
        )
        progress.initial_population([objective(0.5)])

        def generation(nit, name, error):
            (directory / f"{name}.json").write_text(json.dumps({"id": name, "error": error}))
            return progress(
                scipy_optimize.OptimizeResult(
                    nit=nit,
                    fun=objective(0.5004),
                    population=INIT,
                    population_energies=np.ones(len(INIT)),
                )
            )

        assert not generation(1, "usable", None)
        # The best NSE cannot move when every evaluation fails, and a generation
        # without a successful model run is no evidence of a stall.
        with pytest.raises(CalibrationError, match="Every evaluation of generation 2 failed"):
            generation(2, "failed", "model failed")
        assert "Stopping after" not in progress_log.text
        checkpoint = json.loads((tmp_path / "population.json").read_bytes())
        assert checkpoint["generation"] == 2
        assert checkpoint["nse_history"] == pytest.approx([0.5, 0.5004])

    @pytest.mark.unit
    def test_a_late_record_of_an_earlier_attempt_cannot_mask_a_failed_population(self, tmp_path):
        directory = tmp_path / "evaluations"
        directory.mkdir()
        progress = _Progress(directory, tmp_path / "evaluations.csv", attempt="resumed")
        # A worker of the killed attempt publishes its success during the re-evaluation.
        for name, attempt, error in (("late", "killed", None), ("own", "resumed", "failed")):
            record = {"id": name, "attempt": attempt, "error": error}
            (directory / f"{name}.json").write_text(json.dumps(record))

        with pytest.raises(CalibrationError, match="Every evaluation of the calibration failed"):
            progress.initial_population([INADMISSIBLE_OBJECTIVE])

        assert progress.late == {"late"}

    @pytest.mark.unit
    def test_a_late_record_of_an_earlier_attempt_is_checkpointed_as_ineligible(self, tmp_path):
        directory = tmp_path / "evaluations"
        directory.mkdir()
        progress = _Progress(
            directory,
            tmp_path / "evaluations.csv",
            attempt="resumed",
            checkpoint_header={"discarded_probes": ["probe"]},
            batch_size=1,
        )
        progress.initial_population([objective(0.5)])
        for name, attempt in (("late", "killed"), ("own", "resumed")):
            record = {"id": name, "attempt": attempt, "error": None}
            (directory / f"{name}.json").write_text(json.dumps(record))

        progress(
            scipy_optimize.OptimizeResult(
                nit=1,
                fun=objective(0.5),
                population=INIT,
                population_energies=np.ones(len(INIT)),
            )
        )

        checkpoint = json.loads((tmp_path / "population.json").read_bytes())
        assert checkpoint["discarded_probes"] == ["late", "probe"]

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "changes",
        [{"parameters": {"alpha": "bad"}}, {"station_metrics": {"1": {"mean_observed": 1}}}],
    )
    def test_malformed_later_record_is_refused_before_dispatch(
        self, interrupted_run, no_pool, changes
    ):
        dataset, _, _ = interrupted_run
        directory = dataset.run_dir / "evaluations"
        record = json.loads(next(directory.glob("*.json")).read_bytes())
        record["id"] = "partial"
        record.update(changes)
        (directory / "partial.json").write_text(json.dumps(record))
        with pytest.raises(CalibrationError, match="incomplete evaluation record"):
            dataset.calibrate(**_checkpoint_overrides(resume=True))
        assert no_pool == []

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "case",
        [
            "missing",
            "seed",
            "bounds",
            "setting",
            "energies",
            "records",
            "maxiter",
            "occupied",
            "checkpoint",
        ],
    )
    def test_a_resume_is_refused_when_the_checkpoint_is_missing_or_does_not_match(
        self, interrupted_run, tmp_path, monkeypatch, case
    ):
        dataset, _calls, _results = interrupted_run
        directory = tmp_path / case
        shutil.copytree(dataset.run_dir, directory)
        provenance = (directory / "provenance.json").read_bytes()
        records = _evaluation_ids(directory)
        monkeypatch.setattr(scipy_optimize, "differential_evolution", _forbid_search)
        population = directory / "population.json"
        message = "Cannot resume"
        overrides = {"resume": True}
        if case == "missing":
            population.unlink()
            message = "Cannot resume without the population checkpoint"
        elif case == "seed":
            overrides["seed"] = 2
            message = "seed differs"
        elif case == "bounds":
            overrides["bounds"] = {"rcd": (2.0, 5.0)}
            message = "bounds differs"
        elif case == "setting":
            # A search option this version does not know cannot be reproduced.
            document = json.loads(population.read_text(encoding="utf-8"))
            document["settings"]["future_option"] = True
            population.write_text(json.dumps(document), encoding="utf-8")
            message = "future_option differs"
        elif case == "energies":
            document = json.loads(population.read_text(encoding="utf-8"))
            document["energies"].pop()
            population.write_text(json.dumps(document), encoding="utf-8")
            message = "invalid population energies"
        elif case == "records":
            for path in (directory / "evaluations").glob("*.json"):
                path.unlink()
            message = "evaluation records are missing"
        elif case == "maxiter":
            overrides["maxiter"] = 0
            message = "increase maxiter above saved generation"
        elif case == "occupied":
            overrides = {}
            message = "already holds"
        else:
            shutil.rmtree(directory / "evaluations")
            overrides = {}
            message = "population.json already exists"

        with pytest.raises(CalibrationError, match=message):
            calibrate(
                dataset.config_file,
                dataset.observed,
                directory,
                dataset.settings(**_checkpoint_overrides(**overrides)),
            )

        assert (directory / "provenance.json").read_bytes() == provenance
        if case not in ("records", "checkpoint"):
            assert _evaluation_ids(directory) == records


def _interrupted_modflow_search(tmp_path, monkeypatch):
    """One generation of a search of the specific yield, saved as ``population.json``.

    The model is replaced by the cheap objective of the resume tests; the
    header of ``evaluations.csv`` is recorded before every evaluation, so that
    each checkpoint of the table the search wrote can be checked.
    """
    data = ModflowDataset(tmp_path)
    _install_cheap_evaluations(monkeypatch)
    cheap = runner.evaluate
    headers = []

    def evaluate(vector, *, context):
        table = Path(context.evaluations_dir).parent / "evaluations.csv"
        with table.open(encoding="utf-8", newline="") as stream:
            headers.append(next(csv.reader(stream)))
        return cheap(vector, context=context)

    monkeypatch.setattr(runner, "evaluate", evaluate)
    calls, _ = _install_interrupting_search(monkeypatch)
    specific_yield = np.asarray([0.1, 0.25, 0.2, 0.3, 0.05, 0.15])
    settings = _checkpoint_overrides(
        init=np.column_stack([RESUMABLE_INIT, specific_yield]),
        bounds={SPECIFIC_YIELD: (0.05, 0.3)},
        fixed={"x": 0.5, KH: 0.2},
    )
    with pytest.raises(KeyboardInterrupt):
        data.calibrate(**settings)
    return data, settings, calls, headers


@needs_mf2005
class TestModflowResume:
    @pytest.mark.unit
    def test_an_interrupted_search_of_a_modflow_parameter_resumes(self, tmp_path, monkeypatch):
        data, settings, calls, headers = _interrupted_modflow_search(tmp_path, monkeypatch)
        checkpoint = json.loads((data.run_dir / "population.json").read_text(encoding="utf-8"))
        assert checkpoint["free_parameters"][-1] == SPECIFIC_YIELD

        # Every record of the first attempt carries the MODFLOW names, which the
        # resume must accept as the parameters of its decision space.
        result = data.calibrate(**{**settings, "resume": True})

        assert "x0" not in calls[1]
        assert calls[1]["maxiter"] == 2
        assert result.generations == 3
        assert list(result.best_parameters) == [*CALIBRATION_PARAMETERS, SPECIFIC_YIELD, KH]
        rows = read_evaluations(result.evaluations_csv)
        assert {row["id"] for row in rows} == _evaluation_ids(data.run_dir)
        position = EVALUATION_COLUMNS.index("x") + 1
        columns = [
            *EVALUATION_COLUMNS[:position],
            SPECIFIC_YIELD,
            KH,
            *EVALUATION_COLUMNS[position:],
        ]
        # The table each generation checkpoints keeps the MODFLOW columns too.
        assert len(headers) > len(checkpoint["members"])
        assert all(header == columns for header in headers)
        assert list(rows[0]) == columns
        assert all(row[SPECIFIC_YIELD] for row in rows)
        assert {row[KH] for row in rows} == {repr(0.2)}
        table = result.run_dir / "config-calibrated-kh1.tbl"
        document = json.loads(result.calibrated_config.read_text(encoding="utf-8"))
        layer = document["MODFLOW"]["layers"][0]
        assert layer["specific_yield"] == pytest.approx(result.best_parameters[SPECIFIC_YIELD])
        assert Path(layer["horizontal_conductivity"]["table"]) == table
        assert table.read_text(encoding="utf8").split() == ["1", "0.5", "2", "0.2"]

    @pytest.mark.unit
    def test_a_resume_that_drops_a_modflow_fix_names_the_changed_setting(
        self, tmp_path, monkeypatch
    ):
        data, settings, _, _ = _interrupted_modflow_search(tmp_path, monkeypatch)

        with pytest.raises(CalibrationError, match="fixed differs from the population checkpoint"):
            data.calibrate(**{**settings, "fixed": {"x": 0.5}, "resume": True})

    @pytest.mark.unit
    @pytest.mark.parametrize("damage", ["missing_fixed_kh", "unexpected_river"])
    def test_a_late_record_of_other_modflow_parameters_is_refused(
        self, tmp_path, monkeypatch, damage
    ):
        data, settings, calls, _ = _interrupted_modflow_search(tmp_path, monkeypatch)
        records = data.run_dir / "evaluations"
        late = json.loads(next(records.glob("*.json")).read_bytes())
        assert late["error"] is None
        late["id"] = "late"
        # A successful record carries exactly the parameters the search recorded.
        if damage == "missing_fixed_kh":
            del late["parameters"][KH]
        else:
            late["parameters"]["modflow.river.1.conductance"] = 0.3
        (records / "late.json").write_text(json.dumps(late), encoding="utf-8")

        with pytest.raises(CalibrationError, match="incomplete evaluation record"):
            data.calibrate(**{**settings, "resume": True})
        assert len(calls) == 1


class TestRecordedParameters:
    @pytest.mark.unit
    def test_the_modflow_parameters_a_search_bounded_or_fixed_are_recorded(self):
        saved = {"bounds": {SPECIFIC_YIELD: [0.05, 0.3], "rcd": [1, 5]}, "fixed": {KH: 0.2}}

        assert runner._recorded_parameters(saved) == {
            *CALIBRATION_PARAMETERS,
            SPECIFIC_YIELD,
            KH,
        }

    @pytest.mark.unit
    @pytest.mark.parametrize("saved", [{}, {"bounds": None, "fixed": [KH]}])
    def test_a_checkpoint_without_modflow_settings_records_the_nine_parameters(self, saved):
        assert runner._recorded_parameters(saved) == set(CALIBRATION_PARAMETERS)


@pytest.mark.unit
@pytest.mark.parametrize("variable", ["rnf", "arn"])
def test_sensitivity_cli_measures_the_effect_of_x(dataset, variable):
    fixed = {name: dataset.parameters[name] for name in FREE_PARAMETERS if name != "x"}
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "rubem",
            "calibrate",
            "-c",
            str(dataset.config_file),
            "--observed",
            str(dataset.series[variable][0]),
            "-o",
            str(dataset.run_dir),
            "--sensitivity-check",
            "--variable",
            variable,
            "--workers",
            "2",
            "--temp-dir",
            str(dataset.temp_dir),
            *(arg for name, value in fixed.items() for arg in ("--fix", f"{name}={value}")),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    (report,) = dataset.run_dir.iterdir()
    assert report.name == "sensitivity.json"
    assert not list(dataset.temp_dir.iterdir())
    result = json.loads(report.read_text(encoding="utf-8"))
    assert result["failed"] == []
    assert list(result["parameters"]) == ["x"]
    x = result["parameters"]["x"]
    assert x["moved_value"] != x["reference_value"]
    assert result["reference"]["nse"] == pytest.approx(1.0)
    assert result["reference"]["station_metrics"]
    if variable == "rnf":
        assert result["without_effect"] == ["x"]
        assert x["max_abs_difference"] == x["relative_difference"] == 0
        assert x["nse"] == result["reference"]["nse"]
        assert "--fix x=" in completed.stderr + completed.stdout
    else:
        assert result["without_effect"] == []
        assert x["max_abs_difference"] > 0
        assert x["relative_difference"] > 0


@needs_mf2005
@pytest.mark.unit
def test_coupled_sensitivity_checks_alpha_gw_and_a_bounded_modflow_parameter(tmp_path):
    data = ModflowDataset(tmp_path)
    result = runner.sensitivity_check(
        data.config_file,
        data.observed,
        data.run_dir,
        data.settings(
            bounds={SPECIFIC_YIELD: (0.05, 0.3)},
            fixed={name: data.parameters[name] for name in FREE_PARAMETERS if name != "alpha_gw"},
        ),
    )
    assert result.reference.nse == pytest.approx(1.0)
    assert result.failed == []
    assert result.without_effect == ["alpha_gw"]
    assert result.parameters[SPECIFIC_YIELD].max_abs_difference > 0


@pytest.mark.unit
def test_sensitivity_refuses_observations_no_simulation_could_score(dataset, no_pool):
    dataset.observed.write_text("step;1\n1;3\n2;3\n3;3\n", encoding="utf-8")
    with pytest.raises(CalibrationError, match="cannot be computed at any selected station"):
        runner.sensitivity_check(
            dataset.config_file,
            dataset.observed,
            dataset.run_dir,
            dataset.settings(fixed={n: dataset.parameters[n] for n in FREE_PARAMETERS if n != "x"}),
        )
    assert no_pool == []
    assert not (dataset.run_dir / runner.SENSITIVITY_JSON).exists()


@pytest.mark.unit
def test_sensitivity_refuses_to_resume_a_search(dataset, no_pool):
    with pytest.raises(CalibrationError, match="cannot resume"):
        runner.sensitivity_check(
            dataset.config_file,
            dataset.observed,
            dataset.run_dir,
            dataset.settings(resume=True),
        )
    assert no_pool == []
    assert not (dataset.run_dir / runner.SENSITIVITY_JSON).exists()


@pytest.mark.unit
@pytest.mark.parametrize("allow_undefined_stations", [False, True])
def test_sensitivity_applies_the_undefined_station_rule_of_the_search(
    dataset, no_pool, monkeypatch, caplog, allow_undefined_stations
):
    header, *rows = dataset.observed.read_text(encoding="utf-8").splitlines()
    column = header.split(";").index("2")
    with dataset.observed.open("w", encoding="utf-8") as observed:
        print(header, file=observed)
        for row in rows:
            values = row.split(";")
            values[column] = "-1"
            print(*values, sep=";", file=observed)
    monkeypatch.setattr(runner, "_pool", lambda _: ThreadPoolExecutor(max_workers=1))
    settings = dataset.settings(
        workers=1,
        allow_undefined_stations=allow_undefined_stations,
        fixed={n: dataset.parameters[n] for n in FREE_PARAMETERS if n != "x"},
    )

    if not allow_undefined_stations:
        with pytest.raises(CalibrationError, match="station 2"):
            runner.sensitivity_check(
                dataset.config_file, dataset.observed, dataset.run_dir, settings
            )
        assert not (dataset.run_dir / runner.SENSITIVITY_JSON).exists()
        return

    with caplog.at_level(logging.WARNING, logger="rubem.calibration.runner"):
        result = runner.sensitivity_check(
            dataset.config_file, dataset.observed, dataset.run_dir, settings
        )
    assert "station 2" in caplog.text.lower() and "ignor" in caplog.text.lower()
    assert result.failed == []
    assert result.reference.nse == pytest.approx(1.0)
    assert no_pool == []


@pytest.mark.unit
def test_sensitivity_skips_the_solver_checks_of_the_search_and_needs_no_scipy(dataset, monkeypatch):
    # A KGE search that polishes both free weights is refused, and building its
    # weights constraint imports SciPy. The check runs no search and does neither.
    for name in ("scipy", "scipy.optimize"):
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.setattr(runner, "_pool", lambda _: ThreadPoolExecutor(max_workers=1))
    result = runner.sensitivity_check(
        dataset.config_file,
        dataset.observed,
        dataset.run_dir,
        dataset.settings(
            workers=1,
            efficiency="kge",
            polish=True,
            fixed={n: dataset.parameters[n] for n in FREE_PARAMETERS if n not in ("w_1", "w_2")},
        ),
    )
    assert result.reference.error is None
    assert list(result.parameters) == ["w_1", "w_2"]
    assert (dataset.run_dir / runner.SENSITIVITY_JSON).exists()


@pytest.mark.unit
def test_sensitivity_preserves_the_error_when_the_reference_and_move_fail(dataset, monkeypatch):
    from rubem.calibration import _worker

    def fail_every_run(context, parameters, output_dir):
        raise RuntimeError("the model diverged")

    # Observations no simulation could score are refused before any run, so
    # the failure is injected into the runs, made serially in this interpreter.
    monkeypatch.setattr(_worker, "_derived_document", fail_every_run)
    monkeypatch.setattr(runner, "_pool", lambda _: ThreadPoolExecutor(max_workers=1))
    result = runner.sensitivity_check(
        dataset.config_file,
        dataset.observed,
        dataset.run_dir,
        dataset.settings(
            workers=1,
            fixed={n: dataset.parameters[n] for n in FREE_PARAMETERS if n != "x"},
        ),
    )
    assert result.reference.error == "RuntimeError: the model diverged"
    assert result.parameters["x"].error == "RuntimeError: the model diverged"
    assert result.parameters["x"].nse is None
    assert result.failed == ["x"]
    assert result.without_effect == []


@pytest.mark.unit
def test_sensitivity_records_one_failed_move_and_compares_the_others(dataset, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from rubem.calibration import _worker

    original = _worker._derived_document
    calls = []

    def fail_changed_alpha(context, parameters, output_dir):
        calls.append(parameters)
        if parameters["alpha"] != dataset.parameters["alpha"]:
            raise RuntimeError("candidate did not converge")
        return original(context, parameters, output_dir)

    # Run workers serially in this interpreter so the injected model failure
    # reaches just one candidate. The CLI tests exercise the real spawn pool.
    monkeypatch.setattr(_worker, "_derived_document", fail_changed_alpha)
    monkeypatch.setattr(runner, "_pool", lambda _: ThreadPoolExecutor(max_workers=1))
    result = runner.sensitivity_check(
        dataset.config_file,
        dataset.observed,
        dataset.run_dir,
        dataset.settings(
            workers=1,
            fixed={n: dataset.parameters[n] for n in FREE_PARAMETERS if n not in ("alpha", "x")},
        ),
    )
    assert len(calls) == 3
    assert result.failed == ["alpha"]
    assert result.parameters["alpha"].error == "RuntimeError: candidate did not converge"
    assert result.parameters["alpha"].max_abs_difference is None
    assert result.parameters["x"].max_abs_difference > 0
    assert result.without_effect == []
    assert not list(dataset.temp_dir.iterdir())


@pytest.mark.unit
def test_sensitivity_refuses_to_replace_an_input(tmp_path):
    config = tmp_path / "sensitivity.json"
    original = '{"version": "1.0"}'
    config.write_text(original, encoding="utf-8")
    with pytest.raises(CalibrationError, match="overwrite an input"):
        runner.sensitivity_check(config, tmp_path / "observed.csv", tmp_path)
    assert config.read_text(encoding="utf-8") == original


def _crash_changed_alpha(vector, context):
    """A native process exit bypasses the candidate's exception and cleanup handlers."""
    from rubem.calibration._worker import evaluate_sensitivity

    if context.space.to_parameters(vector)["alpha"] != 4.5:
        (Path(context.temp_dir) / "unfinished-output").touch()
        os._exit(70)
    return evaluate_sensitivity(vector, context)


@pytest.mark.unit
def test_a_native_crash_leaves_the_next_move_runnable(dataset, monkeypatch):
    monkeypatch.setattr(runner, "evaluate_sensitivity", _crash_changed_alpha)
    result = runner.sensitivity_check(
        dataset.config_file,
        dataset.observed,
        dataset.run_dir,
        dataset.settings(
            workers=1,
            fixed={n: dataset.parameters[n] for n in FREE_PARAMETERS if n not in ("alpha", "x")},
        ),
    )
    assert result.failed == ["alpha"]
    assert "BrokenProcessPool" in result.parameters["alpha"].error
    assert result.parameters["x"].max_abs_difference > 0
    assert not list(dataset.temp_dir.iterdir())


@pytest.mark.unit
def test_routed_check_reuses_one_generated_network(dataset, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    del dataset.config["RASTERS"]["ldd"]
    dataset.config_file.write_text(json.dumps(dataset.config), encoding="utf-8")
    paths = []
    evaluate = runner.evaluate_sensitivity

    def record_network(vector, context):
        ldd = Path(context.document["rasters"]["ldd"])
        assert ldd.is_file()
        paths.append(ldd)
        return evaluate(vector, context)

    monkeypatch.setattr(runner, "evaluate_sensitivity", record_network)
    monkeypatch.setattr(runner, "_pool", lambda _: ThreadPoolExecutor(max_workers=1))
    result = runner.sensitivity_check(
        dataset.config_file,
        dataset.observed,
        dataset.run_dir,
        dataset.settings(
            workers=1, fixed={n: dataset.parameters[n] for n in FREE_PARAMETERS if n != "x"}
        ),
    )
    assert result.failed == []
    assert len(paths) == 2 and paths[0] == paths[1]
    assert not paths[0].exists()


@pytest.mark.unit
def test_shared_drainage_failure_is_recorded_without_running_candidates(dataset, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    def broken_drainage(*_):
        raise BrokenProcessPool("drainage worker exited")

    del dataset.config["RASTERS"]["ldd"]
    dataset.config_file.write_text(json.dumps(dataset.config), encoding="utf-8")
    monkeypatch.setattr(runner, "write_reference_ldd", broken_drainage)
    monkeypatch.setattr(runner, "_pool", lambda _: ThreadPoolExecutor(max_workers=1))
    monkeypatch.setattr(runner, "evaluate_sensitivity", lambda *_: pytest.fail("unexpected run"))
    result = runner.sensitivity_check(
        dataset.config_file, dataset.observed, dataset.run_dir, dataset.settings()
    )
    assert "drainage worker exited" in result.reference.error
    assert result.failed == list(FREE_PARAMETERS)
    assert result.without_effect == []
    assert json.loads((dataset.run_dir / "sensitivity.json").read_text())["failed"] == result.failed
