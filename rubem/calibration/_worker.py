"""Evaluation of one candidate, the entry point the calibration workers run.

The module lives at the top level of the package and keeps its entry point,
:func:`evaluate`, at module level, because the process pool of the calibration
starts its workers with the ``spawn`` method: the child imports this module by
name to find the function it has to call, so the function must be picklable by
reference and everything it needs must travel as plain data in an
:class:`EvaluationContext`.

One evaluation builds the configuration of the candidate from the document of
the calibrated configuration, runs the model in the current process, reads the
time series it wrote and compares it with the observed series. It never calls
:meth:`rubem.api.Model.run_isolated`: the worker is already the isolation layer,
and an isolated run inside it would nest one process pool in another.

:func:`evaluate` never raises: a candidate outside the admissible region is
rejected without a run, and any failure of the run or of the evaluation is
recorded and assigned the failure cost of the selected efficiency, so that one failing
candidate does not end the calibration. :func:`evaluate_sensitivity` is that
same run for a sensitivity check. It returns the efficiency, the station
statistics and the objective sample, and it writes no record, so a check does
not add a file or a series to the search. It never raises either.
:func:`simulate_best`, which the search calls once at the end to keep the
series of the candidate it chose, does raise: there is one named candidate and
nothing to rank a failure behind.
"""

import copy
import dataclasses
import json
import logging
import math
import os
import shutil
import tempfile
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from ..configuration.model_configuration_file_v1 import VARIABLE_IDS
from . import Efficiency
from .modflow_parameters import ModflowCatalog
from .objective import (
    INADMISSIBLE_OBJECTIVE,
    ObjectiveSample,
    Series,
    StationMetrics,
    evaluate_sensitivity_series,
    evaluate_series,
    mean_efficiency,
    objective,
    read_series,
)
from .parameters import DecisionSpace, decision_space

logger = logging.getLogger(__name__)

_INADMISSIBLE_ERROR = "inadmissible"
"""The error recorded for a candidate that was rejected without being run."""


@dataclass(frozen=True)
class EvaluationContext:
    """Everything an evaluation needs, as data that crosses to a worker process.

    :param document: The calibrated configuration as a format 1.0 document,
        with its paths already anchored.
    :type document: dict

    :param base_dir: Directory the relative paths of the document are anchored
        on, ``None`` when they are absolute already.
    :type base_dir: str | None

    :param variable: Id of the output variable the efficiency is computed on
        (``arn``, the accumulated total runoff, by default).
    :type variable: str

    :param observed: The observed series, read once by the parent.
    :type observed: rubem.calibration.objective.Series

    :param spinup_steps: Number of initial time steps excluded from the
        efficiency.
    :type spinup_steps: int

    :param temp_dir: Directory the per-evaluation output directories are
        created in and removed from.
    :type temp_dir: str

    :param evaluations_dir: Directory the JSON record of every evaluation is
        written to.
    :type evaluations_dir: str

    :param validate_input: Whether every evaluation revalidates the input files
        and their content. ``False`` by default: the parent validated them once
        before the calibration started, and they do not change during it.
    :type validate_input: bool

    :param space: The decision vector of the run, which turns a candidate into
        the nine parameters of the model. Defaults to the whole search, without
        fixed parameters and without narrowed bounds.
    :type space: rubem.calibration.parameters.DecisionSpace

    :param stations: Ids of the stations the objective averages. ``None``, the
        default, averages every station the two series share; the others are
        measured either way.
    :type stations: tuple[str, ...] | None

    :param modflow: The MODFLOW parameters of the configuration, which write the
        MODFLOW values of a candidate into its document. ``None``, the default,
        when the configuration does not enable MODFLOW.
    :type modflow: rubem.calibration.modflow_parameters.ModflowCatalog | None

    :param attempt: Identifies the calibration attempt that dispatched the
        evaluation, and is copied into its record. A resumed calibration uses
        it to recognize a record that a worker of an earlier attempt, still
        running after its parent died, publishes later. ``None`` by default.
    :type attempt: str | None

    :param efficiency: Efficiency used to rank the candidate.
    """

    document: dict
    base_dir: str | None
    variable: str
    observed: Series
    spinup_steps: int
    temp_dir: str
    evaluations_dir: str
    validate_input: bool = False
    space: DecisionSpace = field(default_factory=decision_space)
    stations: tuple[str, ...] | None = None
    modflow: ModflowCatalog | None = None
    attempt: str | None = None
    efficiency: str = "nse"

    @property
    def failure_cost(self) -> float:
        """Retain the NSE penalty. A KGE failure ranks behind every finite KGE cost."""
        return INADMISSIBLE_OBJECTIVE if self.efficiency == "nse" else math.inf


def evaluate(vector: Sequence[float] | np.ndarray, context: EvaluationContext) -> float:
    """Run one candidate and return the objective value of its simulation.

    A candidate outside the admissible region is rejected before any model run
    and recorded with the error ``inadmissible``. Otherwise the model is run in
    the current process, into a temporary output directory that is removed
    again, and the efficiency of the resulting time series is turned into the
    objective. Every evaluation, successful or not, leaves one JSON record in
    the evaluations directory of the context.

    :param vector: The candidate, the free values in the order of the
        :attr:`~rubem.calibration.parameters.DecisionSpace.free_names` of the
        decision space of the context.
    :type vector: collections.abc.Sequence[float] | numpy.ndarray

    :param context: What the evaluation runs against.
    :type context: EvaluationContext

    :return: The objective value, or
        the failure cost of the selected efficiency when the
        candidate was rejected or its evaluation failed.
    :rtype: float
    """
    started_at = datetime.now(UTC).isoformat()
    started = time.perf_counter()
    try:
        parameters = context.space.to_parameters(vector)
    except ValueError as error:
        _write_record(
            context, started_at, {}, None, {}, context.failure_cost, 0.0, _describe(error)
        )
        return context.failure_cost

    if not context.space.is_admissible(vector):
        logger.debug("Rejecting an inadmissible candidate without running the model.")
        _write_record(
            context,
            started_at,
            parameters,
            None,
            {},
            context.failure_cost,
            time.perf_counter() - started,
            _INADMISSIBLE_ERROR,
        )
        return context.failure_cost

    output_dir = tempfile.mkdtemp(prefix="evaluation-", dir=context.temp_dir)
    try:
        score, metrics = _run_and_evaluate(context, parameters, output_dir)
        value = objective(score)
        if not math.isfinite(value):
            raise ValueError(f"The {context.efficiency} score produced a non-finite objective.")
    except Exception as error:
        # One failing candidate must not end the calibration: it is recorded and
        # ranked behind every candidate that was actually evaluated.
        logger.warning("The evaluation of a candidate failed: %s", error)
        _write_record(
            context,
            started_at,
            parameters,
            None,
            {},
            context.failure_cost,
            time.perf_counter() - started,
            _describe(error),
        )
        return context.failure_cost
    finally:
        shutil.rmtree(output_dir, ignore_errors=True)

    _write_record(
        context,
        started_at,
        parameters,
        score,
        metrics,
        value,
        time.perf_counter() - started,
        None,
    )
    return value


@dataclass(frozen=True)
class SensitivityEvaluation:
    """One sensitivity simulation: its fit, its objective sample and its error.

    The class is frozen data so a worker process can return it. The statistics
    are plain dictionaries, the same ones an evaluation record stores under
    ``station_metrics``, so the sensitivity report can write them as JSON
    without a second conversion. The sample is absent when the simulation was
    not evaluated.

    :param nse: Mean Nash-Sutcliffe efficiency of the stations in the
        objective sample, whichever efficiency the objective averages.
        ``None`` when the simulation was not evaluated or none of those
        stations has one.
    :type nse: float | None

    :param station_metrics: Goodness of fit of every station the simulated and
        the observed series share. Empty when the simulation was not evaluated.
    :type station_metrics: dict[str, dict[str, float | int | None]]

    :param series: Simulated values on the pairs the objective averaged,
        ``None`` when the simulation was not evaluated.
    :type series: rubem.calibration.objective.ObjectiveSample | None

    :param error: Why the simulation was not evaluated, ``None`` when it was.
        ``inadmissible`` when the candidate was rejected without a run;
        otherwise the exception type and its message.
    :type error: str | None
    """

    nse: float | None
    station_metrics: dict[str, dict[str, float | int | None]]
    series: ObjectiveSample | None
    error: str | None


def evaluate_sensitivity(
    vector: Sequence[float] | np.ndarray, context: EvaluationContext
) -> SensitivityEvaluation:
    """Run one candidate and return the sample the objective compared.

    The run is the run :func:`evaluate` makes, including the MODFLOW catalog of
    the context: one simulation, into a temporary directory that is removed
    again. Nothing is written to the evaluations directory. A candidate outside
    the admissible region is rejected before the run, and a failure of the run
    or of the comparison with the observations is returned in
    :attr:`SensitivityEvaluation.error` instead of being raised.

    :param vector: The candidate, the free values in the order of the
        :attr:`~rubem.calibration.parameters.DecisionSpace.free_names` of the
        decision space of the context.
    :type vector: collections.abc.Sequence[float] | numpy.ndarray

    :param context: What the simulation runs against. Its evaluations directory
        is not used.
    :type context: EvaluationContext

    :return: The efficiency, the station statistics, the objective sample and
        the error. The error is ``None`` when the simulation was evaluated.
    :rtype: SensitivityEvaluation
    """
    try:
        parameters = context.space.to_parameters(vector)
    except ValueError as error:
        return _no_sensitivity(_describe(error))

    if not context.space.is_admissible(vector):
        logger.debug("Rejecting an inadmissible candidate without running the model.")
        return _no_sensitivity(_INADMISSIBLE_ERROR)

    try:
        with tempfile.TemporaryDirectory(prefix="candidate-", dir=context.temp_dir) as output_dir:
            simulated = _simulate(context, parameters, output_dir)
        score, metrics, sample = evaluate_sensitivity_series(
            simulated,
            context.observed,
            context.spinup_steps,
            context.stations,
            context.efficiency,
        )
        # The search ranks this run as a failure, so the check reports it as one.
        if not math.isfinite(objective(score)):
            raise ValueError(f"The {context.efficiency} score produced a non-finite objective.")
        nse = (
            score
            if context.efficiency == Efficiency.nse
            else mean_efficiency(metrics, tuple(sample.stations), Efficiency.nse)
        )
        station_metrics = _station_metrics_document(metrics)
        for statistics in station_metrics.values():
            for key, value in statistics.items():
                if value is not None and not math.isfinite(value):
                    statistics[key] = None
    except Exception as error:
        # One failing simulation must not end the check: the caller reports it
        # and compares the simulations that did run.
        logger.warning("The sensitivity simulation of a candidate failed: %s", error)
        return _no_sensitivity(_describe(error))
    return SensitivityEvaluation(nse, station_metrics, sample, None)


def _no_sensitivity(error: str) -> SensitivityEvaluation:
    """Return a sensitivity simulation that was not evaluated."""
    return SensitivityEvaluation(None, {}, None, error)


def write_reference_ldd(clone: str, dem: str, projection: str, destination: str) -> None:
    """Prepare one network for the entire screen in a fresh native process."""
    import pcraster as pcr

    from .._dynamic_model import drainage_from_dem
    from ..file._readers import FieldScale, read_field, set_clone

    set_clone(clone, projection)
    pcr.report(drainage_from_dem(read_field(dem, FieldScale.SCALAR)), destination)


def simulate_best(
    document: dict,
    base_dir: str | None,
    parameters: dict[str, float],
    output_dir: str,
    variable: str,
    modflow: ModflowCatalog | None = None,
) -> str:
    """Run one candidate and keep what it wrote.

    This is how the calibration obtains the series of the candidate it chose:
    the run is the very run an evaluation makes, from the same derived
    configuration, but the output directory is left in place so that the table
    can be read afterwards. It lives at module level and takes plain data for
    the same reason :func:`evaluate` does: the spawned workers import this
    module by name to find the function they have to call.

    Unlike :func:`evaluate` it raises: the caller asked for one named
    candidate's series and has nothing to rank a failure behind.

    :param document: The calibrated configuration as a format 1.0 document.
    :type document: dict

    :param base_dir: Directory the relative paths of the document are anchored
        on, ``None`` when they are absolute already.
    :type base_dir: str | None

    :param parameters: The nine calibration parameters of the candidate, and
        its MODFLOW parameters when the calibration has any.
    :type parameters: dict[str, float]

    :param output_dir: Directory the run writes into. It is not removed.
    :type output_dir: str

    :param variable: Id of the output variable the table is wanted for.
    :type variable: str

    :param modflow: The MODFLOW parameters of the configuration, ``None``, the
        default, when it does not enable MODFLOW.
    :type modflow: rubem.calibration.modflow_parameters.ModflowCatalog | None

    :return: The path of the CSV table the run wrote for ``variable``.
    :rtype: str

    :raises RuntimeError: If the run wrote no CSV table for the variable.
    """
    from ..api import Model

    derived = _document_for(document, variable, parameters, output_dir, modflow=modflow)
    result = Model.from_config(derived, validate_input=False, base_dir=base_dir).run()
    return str(_time_series_table(result, variable))


def _run_and_evaluate(
    context: EvaluationContext,
    parameters: dict[str, float],
    output_dir: str,
) -> tuple[float, dict[str, StationMetrics]]:
    """Run the candidate and return its mean efficiency and the statistics per station."""
    simulated = _simulate(context, parameters, output_dir)
    return evaluate_series(
        simulated,
        context.observed,
        context.spinup_steps,
        context.stations,
        efficiency=context.efficiency,
    )


def _simulate(
    context: EvaluationContext,
    parameters: dict[str, float],
    output_dir: str,
) -> Series:
    """Run the candidate once and return the series it wrote.

    The series is read before the caller removes ``output_dir``. The search
    drops it after the efficiency is computed; a sensitivity simulation keeps
    the objective sample taken from it.
    """
    from ..api import Model

    document = _derived_document(context, parameters, output_dir)
    result = Model.from_config(
        document, validate_input=context.validate_input, base_dir=context.base_dir
    ).run()
    return read_series(_time_series_table(result, context.variable))


def _time_series_table(result, variable: str) -> Path:
    """Return the CSV table the run wrote for ``variable``.

    :raises RuntimeError: If the run reports no table for the variable.
    """
    tables = result.time_series.get(variable, ())
    for path in tables:
        if path.suffix.lower() == ".csv":
            return path
    raise RuntimeError(
        f"The run wrote no CSV time series for the variable '{variable}'; it reports "
        f"{', '.join(str(path) for path in tables) or 'no table'}."
    )


def _derived_document(
    context: EvaluationContext,
    parameters: dict[str, float],
    output_dir: str,
) -> dict:
    """Return the configuration document of one candidate of an evaluation."""
    return _document_for(
        context.document, context.variable, parameters, output_dir, modflow=context.modflow
    )


def _document_for(
    base_document: dict,
    variable: str,
    parameters: dict[str, float],
    output_dir: str,
    *,
    modflow: ModflowCatalog | None = None,
) -> dict:
    """Return the configuration document of one candidate.

    The calibrated document is copied and four things are changed: the
    calibration parameters become the candidate's, the outputs go to the
    directory of the run, every raster series is disabled (an evaluation reads
    no raster, and writing them would dominate its cost) and the time series are
    reduced to the calibrated variable, as CSV. The aggregation the user
    configured is kept, since it decides which areas the observed stations
    correspond to. With a MODFLOW catalog, the MODFLOW values of the candidate
    replace the ones of its section, and the conductivity tables it rewrites
    are written into ``output_dir``, which is removed with the run.
    """
    document = copy.deepcopy(base_document)
    document["model_calibration_parameters"] = {
        "alpha": parameters["alpha"],
        "b": parameters["beta"],
        "w_1": parameters["w_1"],
        "w_2": parameters["w_2"],
        "w_3": parameters["w_3"],
        "rcd": parameters["rcd"],
        "f": parameters["f"],
        "alpha_gw": parameters["alpha_gw"],
        "x": parameters["x"],
    }
    output = document.setdefault("model_simulation_output", {})
    previous_rasters = output.get("raster_series", {})
    previous_samples = output.get("time_series_samples", {})
    output["dir_path"] = output_dir
    output["raster_series"] = {
        "no_data_value": previous_rasters.get("no_data_value", -9999),
        "formats": [],
    }
    output["time_series_samples"] = {
        **dict.fromkeys(VARIABLE_IDS, False),
        variable: True,
        "formats": ["CSV"],
        "aggregation": previous_samples.get("aggregation", "point"),
    }
    if modflow is not None:
        modflow.apply(document, parameters, output_dir)
    return document


def _station_metrics_document(
    metrics: dict[str, StationMetrics],
) -> dict[str, dict[str, float | int | None]]:
    """Return the station statistics as the dictionaries an evaluation record stores."""
    return {station: dataclasses.asdict(measured) for station, measured in metrics.items()}


def _describe(error: BaseException) -> str:
    """Return the recorded description of an exception: its type and its message."""
    return f"{type(error).__name__}: {error}"


def _write_record(
    context: EvaluationContext,
    started_at: str,
    parameters: dict[str, float],
    score: float | None,
    metrics: dict[str, StationMetrics],
    value: float,
    elapsed_seconds: float,
    error: str | None,
) -> None:
    """Write the JSON record of one evaluation, atomically.

    Every worker writes into the same directory while the parent may be reading
    it, so a record is written to a temporary file next to its destination and
    renamed onto it: a reader either does not see the record yet or sees it
    whole. The name is a fresh UUID, so two workers never collide.

    The record carries the goodness of fit of every station under
    ``station_metrics`` and, under ``station_nse``, the efficiencies alone,
    taken from the very same statistics so that the two can never disagree.
    ``started_at`` is the wall-clock moment the evaluation began, in UTC: the
    records are consolidated in the order of the candidates they evaluated, and
    this is what puts them back in the order they were made in.
    """
    station_metrics = _station_metrics_document(metrics)
    record = {
        "id": uuid.uuid4().hex,
        "attempt": context.attempt,
        "pid": os.getpid(),
        "started_at": started_at,
        "parameters": parameters,
        context.efficiency: score,
        "station_nse": {station: measured["nse"] for station, measured in station_metrics.items()},
        "station_metrics": station_metrics,
        "objective": value if math.isfinite(value) else None,
        "elapsed_seconds": elapsed_seconds,
        "error": error,
    }
    if context.efficiency != "nse":
        record["nse"] = mean_efficiency(metrics, context.stations, Efficiency.nse)
    directory = Path(context.evaluations_dir)
    target = directory / f"{record['id']}.json"
    handle, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(record, file)
        Path(temporary).replace(target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
