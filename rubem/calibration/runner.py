"""The calibration itself: a differential evolution over the free parameters.

:func:`calibrate` loads and validates the configuration once, reads the observed
series, and hands SciPy's ``differential_evolution`` a process pool whose workers
run one model evaluation each and exit. The pool is the isolation layer: PCRaster
keeps its clone and its raster memory process-wide, so a worker that is reused
would accumulate the state of every run it made; ``spawn`` with
``max_tasks_per_child=1`` gives every evaluation a fresh interpreter.

The run directory receives, before the search, ``observed.csv``, the coverage
and the summary statistics of the observations over the compared steps,
and ``provenance.json``, the environment and resolved search settings.
Each completed generation replaces ``population.json`` with a new checkpoint.
The runner creates ``evaluations.csv`` before the search and updates it after
each generation and at the end of the search. It also writes ``stations.csv``, the
goodness of fit of the best candidate at every station, ``best_<variable>.csv``,
the observed and the simulated series of that candidate side by side,
``result.json``, the best candidate and the settings that found it, and
``<configuration>-calibrated.json``, the calibrated configuration in the format
the input was written in. The rows of the table of evaluations are ordered by the
candidate they evaluated and not by the moment they were written, so that the
order of the rows does not depend on the order in which the workers happened to
finish; the ``started_at`` column is what puts them back in the order they were
made in. It does not make the table itself reproducible: the ``id``, ``pid``,
``started_at`` and ``elapsed_seconds`` columns differ between two runs of one
seed, and from the
first generation on the selection reads the objective values, so two runs
evaluate the same candidates only when the simulation itself is reproducible
(on the real basins that requires a fixed ``RASTERS.ldd``, since ``lddcreate``
does not always derive the same directions twice; see the note on the LDD
raster in the user guide).

Number of evaluations
    The population of a ``sobol`` initialization is ``max(5, popsize * N)``,
    with ``N`` the number of free parameters, rounded up to the next power of
    two, since a Sobol' sequence is balanced only over a power-of-two sample:
    with the default ``popsize`` of 15 and the eight free parameters of a search
    without fixed ones that is 128 members, so a calibration costs one model run
    per member and per
    generation, ``128 * (maxiter + 1)`` runs at most. The number is logged when
    the calibration starts so that the budget can be checked before it runs.
    Members whose weights violate ``w_1 + w_2 <= 1`` are skipped by SciPy
    without a model run, so the real count is usually lower.

SciPy is an optional dependency, imported inside :func:`calibrate`; importing
this module without it works and raises nothing.
"""

import csv
import errno
import filecmp
import functools
import hashlib
import json
import logging
import math
import multiprocessing
import operator
import os
import secrets
import shutil
import sys
import tempfile
import time
from collections import deque
from collections.abc import Callable, Collection, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from .. import _deps
from .._formulation import FORMULATION
from .._paths import PathInput, as_path
from ..configuration._ranges import variable_range
from ..configuration.model_configuration_file_v1 import (
    VARIABLE_IDS,
    Aggregation,
    ModelConfigurationFileV1,
)
from ..configuration.modflow_configuration import ConductivityLookup, ModflowSettings
from ..validation.lookup_tables import LookupTableError
from . import Efficiency, InitMethod
from ._checkpoint import PopulationCheckpoint, file_digest
from ._provenance import PROVENANCE_LOCK, lock_provenance, write_provenance
from ._sensitivity import SensitivityResult, measure_sensitivity
from ._worker import (
    _INADMISSIBLE_ERROR,
    EvaluationContext,
    SensitivityEvaluation,
    evaluate,
    evaluate_sensitivity,
    simulate_best,
    write_reference_ldd,
)
from .modflow_parameters import MODFLOW_PREFIX, ModflowCatalog, catalog
from .objective import (
    INADMISSIBLE_OBJECTIVE,
    Series,
    StationMetrics,
    align_series,
    read_series,
    station_metrics,
    valid_mask,
)
from .parameters import (
    CALIBRATION_PARAMETERS,
    FREE_PARAMETERS,
    DecisionSpace,
    decision_space,
)

if TYPE_CHECKING:
    from ..configuration.model_configuration import ModelConfiguration

logger = logging.getLogger(__name__)

progress = logging.getLogger("rubem.progress")
"""The logger of what a person watching a calibration wants to see.

The budget, one line per generation and the closing summary go here; the module
logger keeps the diagnostics, the warnings and the refusals. The command line
routes this logger to standard output, as it does for a simulation, so that an
embedded calibration stays silent unless its host asks for the progress.
"""

EVALUATIONS_DIRNAME = "evaluations"
"""Name of the directory under the run directory that collects the JSON records."""

EVALUATIONS_CSV = "evaluations.csv"
PROVENANCE_JSON = "provenance.json"
RESULT_JSON = "result.json"
POPULATION_JSON = "population.json"
SENSITIVITY_JSON = "sensitivity.json"
OBSERVED_CSV = "observed.csv"
STATIONS_CSV = "stations.csv"

EVALUATION_COLUMNS = (
    "id",
    "pid",
    "started_at",
    *CALIBRATION_PARAMETERS,
    "nse",
    "objective",
    "elapsed_seconds",
    "error",
)
"""The columns of ``evaluations.csv``, one row per evaluation, when the run
calibrates no MODFLOW parameter; the MODFLOW parameters of a run follow ``x``."""

OBSERVED_COLUMNS = (
    "station",
    "in_selection",
    "pairs_in_window",
    "dropped",
    "mean",
    "std",
    "min",
    "max",
)
"""The columns of ``observed.csv``, one row per station of the observed series."""

STATION_COLUMNS = (
    "station",
    "in_selection",
    "ignored",
    "pairs",
    "mean_observed",
    "std_observed",
    "mean_simulated",
    "std_simulated",
    "r",
    "rmse",
    "nse",
    "kge",
    "kge_prime",
    "alpha",
    "beta",
    "gamma",
)
"""The columns of ``stations.csv``, one row per station the best candidate compared."""

STATION_SEPARATOR = ";"
"""The separator of the per-station tables, the one the model writes its own tables with."""


_STRATEGIES = tuple(
    mutation + crossover
    for mutation in ("best1", "best2", "rand1", "rand2", "randtobest1", "currenttobest1")
    for crossover in ("bin", "exp")
)
"""Named strategies supported by SciPy's differential evolution solver."""


class CalibrationError(RuntimeError):
    """A calibration that could not start or complete the requested search or rerun."""


class CalibrationWorkerError(CalibrationError):
    """A calibration worker exited before reporting its evaluation."""


@dataclass(frozen=True)
class CalibrationSettings:
    """How the differential evolution is run.

    The differential evolution defaults follow the method the calibration of the
    model was designed around; the remaining fields are the knobs the command
    line exposes.

    :param variable: Id of the output variable compared with the observations.
        ``arn``, the accumulated total runoff in m3/s, by default; ``rnf`` is
        the total runoff per cell in mm.
    :type variable: str

    :param spinup_steps: Number of initial time steps excluded from the
        efficiency.
    :type spinup_steps: int

    :param maxiter: Total generation target. Defaults to 100 for a fresh search
        and to the saved target on resume.
    :type maxiter: int | None

    :param popsize: Population multiplier; see the module docstring for the
        number of members it produces.
    :type popsize: int

    :param seed: Seed of the random generator of the search, for a reproducible
        calibration. ``None`` draws a 32-bit seed for a new search and reuses the
        saved seed on resume.
    :type seed: int | None

    :param workers: Number of worker processes. ``None``, the default, resolves
        at call time to one less than the number of CPUs, at least one, which
        leaves a core for the parent.
    :type workers: int | None

    :param temp_dir: Directory the per-evaluation output directories are
        created in. ``None`` uses the temporary directory of the system.
    :type temp_dir: str | None

    :param init: Initial population: the name of a SciPy initialization
        (``sobol`` by default) or an explicit ``(S, N)`` array with ``S > 4``
        members and one column per free parameter, which is one column fewer
        for every parameter :attr:`fixed` takes out of the decision vector.
    :type init: str | numpy.ndarray

    :param strategy: A SciPy strategy name or a callable that builds a trial vector.
    :type strategy: str | callable

    :param mutation: Mutation constant, a ``(min, max)`` pair for dithering.
    :type mutation: tuple[float, float]

    :param recombination: Crossover probability.
    :type recombination: float

    :param polish: Whether a local search refines the best candidate. ``False``:
        the local search would spend model runs on gradients the objective, a
        simulation read from a table, does not provide reliably. A KGE search
        of both weights cannot be polished; see :func:`calibrate`.
    :type polish: bool

    :param bounds: The ``(minimum, maximum)`` range to search a parameter in, by
        name; it narrows the range of the application settings, which is what a
        parameter left out of the mapping is searched in. ``None``, the default,
        searches every parameter in the range of the settings.
    :type bounds: dict[str, tuple[float, float]] | None

    :param fixed: The parameters that are not searched, by name, with the value
        every candidate carries. A fixed parameter leaves the decision vector,
        so the search loses one dimension, and keeps its value in the nine
        parameters of every run and of the result. ``None``, the default,
        searches every parameter.
    :type fixed: dict[str, float] | None

    :param stations: Ids of the stations whose efficiency the objective averages.
        ``None``, the default, uses every station the observed series and the
        run have in common.
    :type stations: tuple[str, ...] | None

    :param allow_blocking_problems: Whether the calibration loads, and searches
        on, a configuration whose inputs carry blocking problems. The checks
        still run and every problem is still reported; the search then starts
        instead of stopping. ``False``, the default, refuses such a
        configuration, as a run of the model does. The value is recorded in
        :file:`result.json`, since what the search fitted was measured on inputs
        the validation rejected.
    :type allow_blocking_problems: bool

    :param efficiency: Station efficiency to maximize (nse, kge or kge-prime).
    :param allow_undefined_stations: Allow the objective to omit selected stations whose observations cannot be scored.
    :param resume: Restart from the last completed generation in the run directory.
    :param tol: Relative tolerance of the population energies.
    :param atol: Absolute tolerance of the population energies.
    :param stall_generations: Window over which to measure efficiency gain. Zero disables the test.
    :param stall_min_delta_nse: Stop when the best efficiency gains less than this over the window.
    """

    variable: str = "arn"
    spinup_steps: int = 0
    maxiter: int | None = None
    popsize: int = 15
    seed: int | None = None
    workers: int | None = None
    temp_dir: str | None = None
    init: str | np.ndarray = "sobol"
    strategy: str | Callable[..., np.ndarray] = "best1exp"
    mutation: tuple[float, float] = (0.5, 1.0)
    recombination: float = 0.7
    polish: bool = False
    bounds: dict[str, tuple[float, float]] | None = None
    fixed: dict[str, float] | None = None
    stations: tuple[str, ...] | None = None
    allow_blocking_problems: bool = False
    tol: float = 0.01
    atol: float = 0.0
    stall_generations: int = 0
    stall_min_delta_nse: float = 0.001
    resume: bool = False
    efficiency: str = "nse"
    allow_undefined_stations: bool = False

    def __post_init__(self) -> None:
        if self.maxiter is None and not self.resume:
            object.__setattr__(self, "maxiter", 100)


@dataclass(frozen=True)
class CalibrationResult:
    """What a finished calibration found and where it wrote it.

    :param best_parameters: The nine calibration parameters of the best
        candidate, the derived ``w_3`` included, followed by the MODFLOW
        parameters the run searched or fixed.
    :type best_parameters: dict[str, float]

    :param best_nse: The mean Nash-Sutcliffe efficiency of the best candidate,
        ``None`` when no recorded evaluation reached one.
    :type best_nse: float | None

    :param best_efficiency: Mean selected efficiency of the best candidate.

    :param best_objective: The objective value of the best candidate.
    :type best_objective: float

    :param evaluations: Number of objective evaluations the search spent.
    :type evaluations: int

    :param generations: Number of generations the search ran.
    :type generations: int

    :param success: Whether SciPy reports the search as successful.
    :type success: bool

    :param message: The termination message of SciPy.
    :type message: str

    :param run_dir: The run directory the artifacts were written to.
    :type run_dir: pathlib.Path

    :param evaluations_csv: The table of every evaluation.
    :type evaluations_csv: pathlib.Path

    :param result_json: The summary of the calibration.
    :type result_json: pathlib.Path

    :param calibrated_config: The input configuration with the best parameters.
    :type calibrated_config: pathlib.Path

    :param best_series: The observed and the simulated series of the best
        candidate, side by side on the compared steps.
    :type best_series: pathlib.Path

    :param stations_csv: The goodness of fit of the best candidate at every
        station the two series share.
    :type stations_csv: pathlib.Path
    """

    best_parameters: dict[str, float]
    best_nse: float | None
    best_objective: float
    evaluations: int
    generations: int
    success: bool
    message: str
    run_dir: Path
    evaluations_csv: Path
    result_json: Path
    calibrated_config: Path
    best_series: Path
    stations_csv: Path
    best_efficiency: float | None = None

    @property
    def observed_csv(self) -> Path:
        """The summary of the observations used by this calibration."""
        return self.run_dir / OBSERVED_CSV


def _prepare_worker() -> None:
    """Silence a worker process before it evaluates its candidate.

    The pool starts every worker as a fresh interpreter with no logging
    configuration, so the warnings the loader emits for a configuration whose
    inputs are not validated again would reach the terminal through the last
    resort handler of :mod:`logging`, once per evaluation; the parent already
    reported them when it validated the inputs. The PCRaster framework also
    prints a newline when an interpreter exits, one per evaluation. A null
    handler on the root logger and a standard output pointed at the null device
    keep both out of the terminal: every failure of an evaluation is recorded in
    its JSON record and summarized by the parent instead.
    """
    logging.getLogger().addHandler(logging.NullHandler())
    sys.stdout = Path(os.devnull).open("w", encoding="utf-8")


def _failure_messages(records: list[dict[str, Any]]) -> list[str]:
    """Return the model errors in evaluation-table order."""
    return [
        record["error"]
        for record in records
        if record.get("error") not in (None, _INADMISSIBLE_ERROR)
    ]


def _report_failures(records: list[dict[str, Any]]) -> None:
    """Log one summary of the evaluations that failed, if any did."""
    failures = _failure_messages(records)
    if failures:
        logger.warning(
            "%d of %d evaluation(s) failed and were ranked behind every evaluated candidate; "
            "the first failure was: %s. Every failure is recorded in the evaluations table.",
            len(failures),
            len(records),
            failures[0],
        )


class _FailedPopulation(CalibrationError):
    """Every evaluation dispatched for a population reported a model error."""


def _best_efficiency(value: float, efficiency: str) -> float | None:
    """Invert the calibration objective, excluding failure and infeasibility penalties."""
    if not math.isfinite(value) or (efficiency == "nse" and value == INADMISSIBLE_OBJECTIVE):
        return None
    return 1.0 - math.sqrt(value / 10_000_000.0)


@dataclass
class _Progress:
    """Monitor the initial population and each completed DE generation."""

    evaluations_dir: Path
    evaluations_csv: Path
    stall_generations: int = 0
    stall_min_delta_nse: float = 0.001
    checkpoint_header: dict[str, Any] | None = None
    population_checkpoint: dict[str, Any] | None = None
    resumed_from: int = 0
    attempt: str | None = None
    batch_size: int | None = None
    generations: int = 0
    stalled: bool = False
    previous_line: float = field(default_factory=time.monotonic)
    records: dict[Path, dict[str, Any]] = field(default_factory=dict)
    seen: set[Path] = field(default_factory=set)
    record_digests: dict[str, str] = field(default_factory=dict)
    efficiency_history: deque[float] = field(default_factory=deque)
    late: set[str] = field(default_factory=set)
    efficiency: str = "nse"
    # The calibration passes the columns of its decision space, which hold its
    # MODFLOW parameters; the default is the table of a search without them.
    columns: tuple[str, ...] = EVALUATION_COLUMNS

    def _collect_records(self) -> set[Path]:
        """Cache readable records and return the paths first seen in this batch."""
        paths = _record_paths(self.evaluations_dir)
        batch = paths - self.seen
        for path in paths - self.records.keys():
            record = _read_record(path, self.record_digests)
            if record is not None:
                self.records[path] = record
                # A worker of an earlier attempt can outlive its parent and publish
                # now: keep its record in the table, but outside this attempt.
                if record.get("attempt") not in (None, self.attempt):
                    self.late.add(path.stem)
        self.seen = paths
        return {path for path in batch if path.stem not in self.late}

    def final_records(self) -> list[dict[str, Any]]:
        """Include records from polishing or an interrupted batch after workers exit."""
        self._collect_records()
        return sorted(self.records.values(), key=_record_order)

    def _batch_failures(self, expected: int | None) -> tuple[list[str], str | None]:
        batch = self._collect_records()
        new_records = sorted(
            (self.records[path] for path in batch if path in self.records), key=_record_order
        )
        errors = _failure_messages(new_records)
        first = errors[0] if errors and len(errors) == expected == len(batch) else None
        return errors, first

    def initial_population(self, values: list[float]) -> None:
        errors, first = self._batch_failures(len(values))
        # A resume evaluates its checkpoint population before the first generation.
        resumed = bool(self.resumed_from)
        if first is not None:
            scope = "the resumed population" if resumed else "the calibration"
            raise _FailedPopulation(
                f"Every evaluation of {scope} failed; the first failure was: {first.rstrip('.')}."
            )
        if values and not any(map(math.isfinite, values)):
            # SciPy takes a population of infinite energies for one it has not evaluated yet
            # and runs it again before every generation until a trial scores. Only a KGE
            # failure is infinite.
            cause = (
                f"the first failure was: {errors[0].rstrip('.')}"
                if errors
                else "no model error could be read from the evaluation records"
            )
            population = "resumed" if resumed else "first"
            raise _FailedPopulation(
                f"No candidate of the {population} population has a score; {cause}."
            )
        best = _best_efficiency(min(values, default=math.inf), self.efficiency)
        if self.stall_generations and not self.resumed_from and best is not None:
            self.efficiency_history.append(best)

    def __call__(self, intermediate_result) -> bool:
        """SciPy passes its best objective under exactly this keyword after each generation."""
        self.generations = self.resumed_from + int(intermediate_result.nit)
        errors, first = self._batch_failures(self.batch_size)
        _checkpoint_evaluations(
            self.evaluations_csv,
            sorted(self.records.values(), key=_record_order),
            self.columns,
            self.efficiency,
        )
        value = float(intermediate_result.fun)
        best = _best_efficiency(value, self.efficiency)
        now = time.monotonic()
        progress.info(
            "Generation %d: best objective %.6g, best %s %s, %d evaluation(s) recorded, "
            "%d failed this generation, %.2f s elapsed.",
            self.generations,
            value,
            self.efficiency.upper(),
            "n/a" if best is None else f"{best:.6f}",
            len(self.records),
            len(errors),
            now - self.previous_line,
        )
        self.previous_line = now
        # A generation whose every evaluation failed is no evidence of a stall.
        if self.stall_generations and best is not None and first is None:
            if len(self.efficiency_history) == self.stall_generations:
                previous = self.efficiency_history.popleft()
                gain = best - previous
                # Forming and inverting each objective rounds the distance from a perfect score.
                # Allow for both round trips at equality, but keep small gains distinct
                # when the requested threshold itself approaches machine precision.
                precision = 8 * math.ulp(max(1.0, 1.0 - previous, 1.0 - best))
                threshold = self.stall_min_delta_nse
                at_threshold = threshold - gain <= precision and math.isclose(gain, threshold)
                self.stalled = gain < threshold and not at_threshold
            self.efficiency_history.append(best)
            if self.stalled:
                progress.info(
                    "Stopping after the best %s gained less than %g over %d generation(s).",
                    self.efficiency.upper(),
                    self.stall_min_delta_nse,
                    self.stall_generations,
                )
        if self.checkpoint_header is not None and self.seen != self.records.keys():
            logger.warning(
                "Skipping the population checkpoint for generation %d: incomplete evaluation history.",
                self.generations,
            )
        elif self.checkpoint_header is not None:
            energies = intermediate_result.population_energies
            self.population_checkpoint = {
                **self.checkpoint_header,
                "generation": self.generations,
                "members": intermediate_result.population.tolist(),
                "energies": [float(value) if math.isfinite(value) else None for value in energies],
                f"{self.efficiency}_history": list(self.efficiency_history),
                "discarded_probes": sorted(
                    {*self.checkpoint_header.get("discarded_probes", ()), *self.late}
                ),
                "record_count": len(self.record_digests),
                "record_digests": self.record_digests,
            }
            _publish_population(
                self.evaluations_dir.parent / POPULATION_JSON, self.population_checkpoint
            )
        if first is not None:
            raise _FailedPopulation(
                f"Every evaluation of generation {self.generations} failed; "
                f"the first failure was: {first.rstrip('.')}."
            )
        return self.stalled


def calibrate(
    config_path: PathInput,
    observed_path: PathInput,
    run_dir: PathInput,
    settings: CalibrationSettings = CalibrationSettings(),
    *,
    argv: Sequence[str] = (),
) -> CalibrationResult:
    """Calibrate a configuration against an observed series and write the artifacts.

    :param config_path: The configuration file to calibrate, legacy or format 1.0.
    :type config_path: str | os.PathLike[str]

    :param observed_path: The observed series, in the CSV layout of the time
        series tables of the model or as a PCRaster TSS file.
    :type observed_path: str | os.PathLike[str]

    :param run_dir: Directory the artifacts of the calibration are written to.
        It is created when it does not exist.
        Set ``settings.resume`` to continue a checkpointed search in this directory.
    :type run_dir: str | os.PathLike[str]

    :param settings: How the search is run, defaults to :class:`CalibrationSettings`.
    :type settings: CalibrationSettings, optional

    :param argv: Original invocation recorded in the provenance, including the
        program name. A library call leaves this empty.

    :return: The best candidate and the artifacts of the run.
    :rtype: CalibrationResult

    :raises CalibrationError: If SciPy is not installed, if the configuration
        cannot be calibrated as asked, if the observed series shares no time
        step or no station with what the configuration will sample, if the
        station selection names none of those stations, if polishing is
        asked of a KGE search of both weights, if a conductivity lookup table
        of the MODFLOW section cannot be read, if the temporary or
        evaluation directory cannot be created, if a worker process
        died before finishing its evaluation, or if every evaluation of the initial
        population or a later generation failed. If the search raises, the runner
        also saves the best usable candidate from the evaluation records.
        A resume requires a compatible checkpoint and exclusive access to the run directory.
    :raises ValueError: If the search settings or initial population are invalid,
        the seed is negative, or the decision space is invalid (an unknown or
        derived parameter, a fixed value or an overridden bound outside the
        range of the application settings, every parameter fixed, a MODFLOW
        name the configuration does not offer or a MODFLOW bound outside the
        values of its parameter).
    :raises TypeError: If ``argv`` is a string, or if the seed or the generation
        target is not an integer.
    :raises ImportError: If PCRaster or GDAL are not installed.
    :raises FileNotFoundError: If the configuration or the observed series is
        not there.
    :raises ConfigurationError: If the configuration carries blocking problems.
    """
    with ExitStack() as resources:
        return _calibrate(config_path, observed_path, run_dir, settings, argv, resources)


def _calibrate(
    config_path: PathInput,
    observed_path: PathInput,
    run_dir: PathInput,
    settings: CalibrationSettings,
    argv: Sequence[str],
    resources: ExitStack,
) -> CalibrationResult:
    if isinstance(argv, str):
        raise TypeError("Pass argv as a sequence of arguments, not a command string.")
    differential_evolution = _require_scipy()

    prepared = _prepare_run(config_path, observed_path, settings, search=True)
    settings = prepared.settings
    configuration = prepared.configuration
    file_v1 = prepared.file_v1
    modflow = prepared.modflow
    space = prepared.space
    config_file = prepared.config_file
    observed_file = prepared.observed_file
    observed = prepared.observed
    input_digests = prepared.input_digests
    compared_steps = prepared.compared_steps
    ignored = prepared.ignored
    warning = prepared.warning
    temp_dir = prepared.temp_dir
    cpu_count = prepared.cpu_count
    workers = prepared.workers
    # A search with at most one free weight has no constraint to hand over: the
    # sum of the weights is then a bound of the decision space, and SciPy takes
    # a different code path for a constrained search, so the argument is left
    # out instead of being passed as ``None``.
    constraint = space.weights_constraint()

    run_directory = as_path(run_dir).absolute()
    evaluations_dir = run_directory / EVALUATIONS_DIRNAME
    previous = set() if settings.resume else _record_paths(evaluations_dir)
    if previous:
        raise CalibrationError(
            f"The run directory {run_directory} already holds {len(previous)} evaluation "
            "record(s) of an earlier calibration; consolidating both runs into one table "
            "would mix them. Choose an empty run directory."
        )
    population_json = run_directory / POPULATION_JSON
    if settings.resume and not population_json.is_file():
        raise CalibrationError(
            f"Cannot resume without the population checkpoint {population_json}."
        )
    if not settings.resume and population_json.exists():
        raise CalibrationError(f"{population_json} already exists. Choose an empty run directory.")
    if settings.seed is not None and operator.index(settings.seed) < 0:
        raise ValueError(f"The calibration seed must be non-negative, got {settings.seed}.")
    provenance_json = run_directory / PROVENANCE_JSON
    observed_csv = run_directory / OBSERVED_CSV
    evaluations_csv = run_directory / EVALUATIONS_CSV
    result_json = run_directory / RESULT_JSON
    calibrated_config = run_directory / f"{config_file.stem}-calibrated.json"
    calibrated_tables = _calibrated_tables(calibrated_config, space)
    stations_csv = run_directory / STATIONS_CSV
    best_series = run_directory / f"best_{settings.variable}.csv"

    for artifact in (
        population_json,
        run_directory / PROVENANCE_LOCK,
        evaluations_dir,
        provenance_json,
        observed_csv,
        evaluations_csv,
        result_json,
        calibrated_config,
        *calibrated_tables,
        stations_csv,
        best_series,
    ):
        if artifact.exists() and (
            artifact.samefile(config_file) or artifact.samefile(observed_file)
        ):
            raise CalibrationError(
                f"The calibration artifact {artifact} would overwrite an input file. "
                "Choose a different run directory."
            )
    if modflow is not None:
        _check_calibrated_tables(calibrated_config, configuration.modflow)
    occupied = (
        f"Cannot create {provenance_json}: the file already exists. Choose an empty run directory."
    )
    if not settings.resume and (provenance_json.exists() or provenance_json.is_symlink()):
        raise CalibrationError(occupied)
    scratch = temp_dir.resolve()
    for artifact in (
        population_json,
        run_directory / PROVENANCE_LOCK,
        provenance_json,
        observed_csv,
        evaluations_csv,
        result_json,
        calibrated_config,
        *calibrated_tables,
        stations_csv,
        best_series,
    ):
        if scratch.is_relative_to(artifact.resolve()) or artifact.is_dir():
            raise CalibrationError(f"The output file {artifact} cannot be used as a directory.")
    try:
        run_directory.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise CalibrationError(f"Cannot create directory {run_directory}: {error}") from error
    try:
        resources.enter_context(lock_provenance(provenance_json))
    except (OSError, ValueError) as error:
        raise CalibrationError(
            f"Cannot lock calibration directory {run_directory}: {error}"
        ) from error
    # A search that finished between the check above and the lock owns the directory.
    if not settings.resume and (provenance_json.exists() or provenance_json.is_symlink()):
        raise CalibrationError(occupied)
    checkpoint = None
    previous_records: dict[Path, dict[str, Any]] = {}
    previous_best = None
    digests: dict[str, str] = {}
    discarded_probes: set[str] = set()
    if settings.resume:
        try:
            checkpoint = PopulationCheckpoint.read(
                population_json,
                space,
                file_digest(provenance_json),
                legacy_ignored_stations=bool(ignored),
            )
        except (OSError, ValueError) as error:
            raise CalibrationError(f"Cannot resume calibration: {error}") from error
        previous = _record_paths(evaluations_dir)
        discarded_probes.update(checkpoint.discarded_probes)
        # The records carry the parameters of the search that wrote them; a
        # resume whose MODFLOW names differ is refused by the settings check.
        previous_records = _verified_records(
            previous, checkpoint, digests, _recorded_parameters(checkpoint.settings)
        )
        if settings.polish:
            # An interrupted polishing probe has no acceptance decision on disk.
            discarded_probes.update(digests.keys() - checkpoint.record_digests.keys())
        previous_best = _best_record(
            sorted(
                (r for r in previous_records.values() if r["id"] not in discarded_probes),
                key=_record_order,
            )
        )

    drawn = settings.seed is None and checkpoint is None
    attempt = secrets.token_hex(16)
    seed = settings.seed
    if seed is None:
        seed = secrets.randbits(32) if checkpoint is None else checkpoint.settings["seed"]
    target = settings.maxiter
    if target is None:
        assert checkpoint is not None  # Fresh settings resolve their default in __post_init__.
        target = checkpoint.settings["maxiter"]
    target = operator.index(target)
    settings = replace(settings, seed=operator.index(seed), maxiter=target)
    resolved_settings = _settings_document(settings, space, workers, temp_dir)
    inputs = {
        name: {"path": str(path.resolve()), "sha256": input_digests[name]}
        for name, path in (("configuration", config_file), ("observed", observed_file))
    }
    resumed_from = 0
    if checkpoint is not None:
        try:
            checkpoint.check_settings(resolved_settings, inputs)
        except ValueError as error:
            raise CalibrationError(str(error)) from error
        resumed_from = checkpoint.generation
    # Only the holder of the lock may add directories to the run directory, and
    # only once the search is known to start. ``scratch`` is the checked spelling:
    # creating ``run/population.json/../scratch`` would create population.json.
    for directory in (scratch, evaluations_dir):
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise CalibrationError(f"Cannot create directory {directory}: {error}") from error
    if checkpoint is None:
        try:
            write_provenance(
                provenance_json,
                configuration=config_file,
                observed=observed_file,
                cpu_count=cpu_count,
                settings=resolved_settings,
                argv=argv,
                ignored_stations=sorted(ignored),
            )
        except FileExistsError as error:
            raise CalibrationError(occupied) from error
    remaining = target - resumed_from
    columns = _evaluation_columns(space)
    if checkpoint is None:
        _write_evaluations_csv(evaluations_csv, [], columns, settings.efficiency)
    else:
        _checkpoint_evaluations(
            evaluations_csv,
            sorted(previous_records.values(), key=_record_order),
            columns,
            settings.efficiency,
        )
    if drawn:
        progress.info("Seed: %d (drawn, none was given)", seed)
    _write_observed_csv(observed_csv, observed, compared_steps, settings.stations)
    _report_observed_coverage(observed, compared_steps, settings.stations)
    context = prepared.context(temp_dir=scratch, evaluations_dir=evaluations_dir, attempt=attempt)

    planned_members = (
        len(checkpoint.members) if checkpoint else _population_size(settings, space.dimension)
    )
    progress.info(
        "Calibrating %d free parameter(s) with %d population member(s) per generation and "
        "at most %d generation(s): up to %d model run(s), on %d worker process(es).",
        space.dimension,
        planned_members,
        remaining,
        planned_members * (remaining + 1),
        workers,
    )
    _report_decision_space(space, context.stations)
    if warning:
        logger.warning(warning)

    callback = _Progress(
        evaluations_dir,
        evaluations_csv,
        settings.stall_generations,
        settings.stall_min_delta_nse,
        checkpoint_header={
            "free_parameters": list(space.free_names),
            "settings": resolved_settings,
            "inputs": inputs,
            "provenance_sha256": file_digest(provenance_json),
            "discarded_probes": sorted(discarded_probes),
        },
        resumed_from=resumed_from,
        attempt=attempt,
        generations=resumed_from,
        seen=previous,
        records=previous_records,
        record_digests=digests,
        efficiency=settings.efficiency,
        efficiency_history=deque(checkpoint.efficiency_history if checkpoint else ()),
        columns=columns,
    )
    if modflow is not None:
        # The extension launches mf2005 from PATH, and the spawned workers
        # inherit the environment of this process.
        _deps.ensure_mf2005_on_path()
    executor = _pool(workers)

    def population_map(function, candidates):
        values = list(executor.map(function, candidates))
        # The initial population has no callback. Subsequent generations do, whereas
        # the same map may also receive individual evaluations during polishing.
        if callback.batch_size is None:
            callback.initial_population(values)
        callback.batch_size = len(values)
        return values

    arguments: dict[str, Any] = {
        "strategy": settings.strategy,
        "maxiter": remaining,
        "tol": settings.tol,
        "atol": settings.atol,
        "popsize": settings.popsize,
        "mutation": settings.mutation,
        "recombination": settings.recombination,
        # With an ``init`` array SciPy draws nothing before the first generation, so
        # every resume from the seed alone would replay the same draws.
        "rng": [resumed_from, settings.seed] if checkpoint else settings.seed,
        "polish": settings.polish,
        "init": checkpoint.members if checkpoint else settings.init,
        "updating": "deferred",
        "workers": population_map,
        "callback": callback,
    }
    if checkpoint is None:
        arguments["x0"] = prepared.starting_point()
    if constraint is not None:
        arguments["constraints"] = constraint

    def save_candidate(
        best: dict[str, Any],
        parameters: dict[str, float],
        objective: float,
        *,
        table_complete: bool,
        termination: str,
        nfev: int,
        nit: int,
        success: bool,
        message: str,
        population_size: int,
    ) -> dict[str, Any]:
        """Publish everything that can be recovered without running the model."""
        _write_stations_csv(
            stations_csv, best.get("station_metrics") or {}, settings.stations, ignored
        )
        _write_calibrated_config(calibrated_config, configuration, file_v1, parameters, modflow)
        summary = {
            "ignored_stations": sorted(ignored),
            "best_parameters": parameters,
            "best_nse": best["nse"],
            "best_efficiency": best[settings.efficiency],
            "best_objective": objective,
            "termination": termination,
            "nfev": nfev,
            "nit": nit,
            "success": success,
            "message": message,
            "population_size": population_size,
            "settings": resolved_settings,
            "artifacts": {
                "observed_csv": str(observed_csv),
                "provenance_json": str(provenance_json),
                "stations_csv": str(stations_csv),
                "calibrated_config": str(calibrated_config),
            },
        }
        if population_json.is_file():
            summary["artifacts"]["population_json"] = str(population_json)
        if checkpoint is not None:
            summary["resumed_from"] = resumed_from
        if table_complete:
            summary["artifacts"]["evaluations_csv"] = str(evaluations_csv)
        else:
            summary["artifacts"]["evaluations_dir"] = str(evaluations_dir)
        _write_json(result_json, summary)
        return summary

    try:
        try:
            optimum = differential_evolution(
                functools.partial(evaluate, context=context),
                list(space.bounds),
                **arguments,
            )
        finally:
            executor.shutdown(wait=True)
    except BaseException as error:
        saved = ""
        try:
            could_be_polishing = callback.generations > resumed_from or (
                remaining == 0 and callback.batch_size is not None
            )
            if settings.polish and could_be_polishing:
                # Until SciPy returns, only evaluations seen before polishing are eligible.
                discarded_probes.update(
                    p.stem for p in _record_paths(evaluations_dir) - callback.seen
                )
            records = callback.final_records()
            discarded_probes.update(callback.late)
            if records:
                table_complete = (
                    _checkpoint_evaluations(evaluations_csv, records, columns, settings.efficiency)
                    is None
                )
                location = evaluations_csv if table_complete else evaluations_dir
                saved = f" The evaluations made so far are in {location}."
                best = _best_record([r for r in records if r.get("id") not in discarded_probes])
                if best is not None:
                    save_candidate(
                        best,
                        best["parameters"],
                        best["objective"],
                        table_complete=table_complete,
                        termination=_termination(error),
                        nfev=len(records),
                        nit=callback.generations,
                        success=False,
                        message=str(error) or type(error).__name__,
                        population_size=planned_members,
                    )
                    saved += f" The best candidate is in {result_json}."
        except Exception as write_error:
            logger.warning("Could not save the interrupted calibration: %s", write_error)
        if saved:
            logger.warning("The search ended early.%s", saved)
        if isinstance(error, _FailedPopulation):
            raise CalibrationError(f"{error}{saved}") from error
        if isinstance(error, BrokenProcessPool):
            raise CalibrationWorkerError(
                "A worker process died before finishing its evaluation, most often "
                "because the system killed it for lack of memory: every worker holds "
                "the rasters of one model run. Run the calibration again with fewer "
                f"workers.{saved}"
            ) from error
        raise

    before_polish = {path.stem for path in callback.seen}
    records = callback.final_records()
    discarded_probes.update(callback.late)
    table_error = _checkpoint_evaluations(evaluations_csv, records, columns, settings.efficiency)
    _report_failures(records)
    infeasible = getattr(optimum, "maxcv", 0) > 0
    winner = None if infeasible else (space.to_parameters(optimum.x), float(optimum.fun))
    if settings.polish:
        # The callback snapshots the records before polishing. Keep rejected
        # probes in the table, but exclude them from future winner selection.
        accepted_ids = {
            r.get("id") for r in records if (r.get("parameters"), r.get("objective")) == winner
        }
        discarded_probes.update(digests.keys() - before_polish - accepted_ids)
        if callback.population_checkpoint is not None:
            saved = callback.population_checkpoint
            saved.update(
                record_count=len(digests),
                record_digests=digests,
                discarded_probes=sorted(discarded_probes),
            )
            _publish_population(population_json, saved)
    usable_records = [r for r in records if r.get("id") not in discarded_probes]
    best = _best_record(usable_records, winner=winner)
    if previous_best is not None and (
        best is None or previous_best["objective"] < best["objective"]
    ):
        best = previous_best
    if best is None:
        location = evaluations_csv if table_error is None else evaluations_dir
        raise CalibrationError(
            "Every evaluation of the calibration failed; the first failure was: "
            f"{_first_error(records)}. See the evaluations in {location}."
        ) from table_error

    # The size of the population SciPy actually built, not the size this module
    # predicted for the budget: a named initialization resizes the population
    # (``sobol`` rounds it up to a power of two) and the summary must describe
    # the search that ran.
    population_size = int(np.shape(optimum.population)[0])
    if population_size != planned_members:
        logger.info(
            "The search used %d population member(s), %d were announced.",
            population_size,
            planned_members,
        )

    best_parameters = best["parameters"]
    best_objective = float(best["objective"])
    evaluations = len(records) if checkpoint is not None else int(optimum.nfev)
    generations = resumed_from + int(optimum.nit)
    if infeasible:
        termination = "error"
    elif callback.stalled:
        termination = "stalled"
    elif optimum.success:
        termination = "converged"
    elif generations >= target:
        termination = "maxiter"
    else:
        termination = "error"
    summary = save_candidate(
        best,
        best_parameters,
        best_objective,
        table_complete=table_error is None,
        termination=termination,
        nfev=evaluations,
        nit=generations,
        success=bool(optimum.success),
        message=str(optimum.message),
        population_size=population_size,
    )
    if table_error is not None:
        raise CalibrationError(
            f"Could not confirm the final checkpoint for {evaluations_csv}."
            f"{_open_file_hint(table_error)} "
            f"The evaluation records are in {evaluations_dir} and the best candidate is in {result_json}."
        ) from table_error
    _write_best_series(
        best_series,
        document=file_v1.to_dict(),
        base_dir=configuration.base_dir,
        parameters=best_parameters,
        modflow=modflow,
        variable=settings.variable,
        observed=observed,
        spinup_steps=settings.spinup_steps,
        temp_dir=scratch,
        workers=workers,
        evaluations_csv=evaluations_csv,
    )
    summary["artifacts"]["best_series"] = str(best_series)
    _write_json(result_json, summary)

    if warning:
        logger.warning(warning)
    progress.info(
        "Calibration finished after %d evaluation(s) in %d generation(s): best objective "
        "%.6g, best %s %s.",
        evaluations,
        generations,
        best_objective,
        settings.efficiency.upper(),
        "n/a" if best[settings.efficiency] is None else f"{best[settings.efficiency]:.6f}",
    )
    return CalibrationResult(
        best_parameters=best_parameters,
        best_nse=best["nse"],
        best_efficiency=best[settings.efficiency],
        best_objective=best_objective,
        evaluations=evaluations,
        generations=generations,
        success=bool(optimum.success),
        message=str(optimum.message),
        run_dir=run_directory,
        evaluations_csv=evaluations_csv,
        result_json=result_json,
        calibrated_config=calibrated_config,
        best_series=best_series,
        stations_csv=stations_csv,
    )


@dataclass(frozen=True)
class _PreparedRun:
    """The validated inputs a search and a sensitivity check share."""

    settings: CalibrationSettings
    configuration: "ModelConfiguration"
    file_v1: ModelConfigurationFileV1
    modflow: ModflowCatalog | None
    space: DecisionSpace
    config_file: Path
    observed_file: Path
    observed: Series
    input_digests: dict[str, str]
    compared_steps: list[int]
    selected: set[str]
    ignored: set[str]
    warning: str
    temp_dir: Path
    cpu_count: int | None
    workers: int

    def starting_point(self) -> np.ndarray:
        """Return the ``x0`` of the search, the point a sensitivity check screens."""
        return _starting_point(
            self.space,
            {
                **self.configuration.calibration_parameters.model_dump(),
                **(self.modflow.values if self.modflow is not None else {}),
            },
        )

    def context(
        self, *, temp_dir: Path, evaluations_dir: Path, attempt: str | None = None
    ) -> EvaluationContext:
        """Return what each simulation of the run is evaluated against."""
        return EvaluationContext(
            document=self.file_v1.to_dict(),
            base_dir=self.configuration.base_dir,
            variable=self.settings.variable,
            observed=self.observed,
            spinup_steps=self.settings.spinup_steps,
            temp_dir=str(temp_dir),
            evaluations_dir=str(evaluations_dir),
            validate_input=False,
            space=self.space,
            stations=(
                tuple(sorted(self.selected - self.ignored))
                if self.ignored
                else self.settings.stations
            ),
            efficiency=self.settings.efficiency,
            attempt=attempt,
            modflow=self.modflow,
        )


def _prepare_run(
    config_path: PathInput,
    observed_path: PathInput,
    settings: CalibrationSettings,
    *,
    search: bool,
) -> _PreparedRun:
    """Validate and read the inputs a search and a sensitivity check share.

    ``search`` adds the checks of the solver settings, which only the search
    uses: a sensitivity check runs no differential evolution.
    """
    from ..api import Model

    if settings.efficiency not in Efficiency:
        raise CalibrationError(
            f"Unknown efficiency {settings.efficiency!r}. Choose nse, kge or kge-prime."
        )
    if settings.variable not in VARIABLE_IDS:
        raise CalibrationError(
            f"'{settings.variable}' is not an output variable of the model; "
            f"calibrate against one of {', '.join(VARIABLE_IDS)}."
        )
    if settings.spinup_steps < 0:
        raise CalibrationError(
            f"The number of spin-up steps must not be negative, got {settings.spinup_steps}."
        )
    if settings.workers is not None and settings.workers < 1:
        raise CalibrationError(
            f"The calibration needs at least one worker process, got {settings.workers}."
        )
    if search:
        if operator.index(settings.stall_generations) < 0:
            raise CalibrationError("stall_generations must be non-negative.")
        if settings.stall_generations == 0:
            settings = replace(
                settings, stall_min_delta_nse=CalibrationSettings.stall_min_delta_nse
            )
        for name in ("tol", "atol", "stall_min_delta_nse"):
            value = getattr(settings, name)
            if not math.isfinite(value) or value < 0:
                raise CalibrationError(f"{name} must be finite and non-negative, got {value}.")
    _check_stations(settings.stations)
    # The MODFLOW names can only be resolved once the configuration says which
    # parameters its MODFLOW section offers; a search that names none is checked
    # before the configuration is loaded.
    names_modflow = any(
        name.startswith(MODFLOW_PREFIX)
        for name in (*(settings.fixed or {}), *(settings.bounds or {}))
    )
    space_of = _search_space if search else _screened_space
    space = None if names_modflow else space_of(settings, modflow=None)

    config_file = as_path(config_path).absolute()
    # A resume recognizes the inputs by these digests. Each file is hashed before
    # and after it is parsed, so a digest describes the bytes the search uses.
    digests_before_parsing = {"configuration": _input_digest(config_file)}
    # The only validation of a whole calibration: the workers never revalidate,
    # so this is where a blocking problem stops the search, and where
    # ``allow_blocking_problems`` lets it start anyway.
    configuration = Model.from_file(
        config_file,
        validate_input=True,
        allow_blocking_problems=settings.allow_blocking_problems,
    ).configuration
    file_v1 = _as_v1(configuration)
    modflow = _modflow_catalog(configuration)
    if space is None:
        space = space_of(settings, modflow)
    _check_sample_locations(configuration, file_v1)

    observed_file = as_path(observed_path).absolute()
    digests_before_parsing["observed"] = _input_digest(observed_file)
    observed = read_series(observed_file)
    input_digests = {}
    for name, path in (("configuration", config_file), ("observed", observed_file)):
        digest = _input_digest(path)
        if digest is None or digest != digests_before_parsing[name]:
            raise CalibrationError(
                f"The input file {path} changed while the calibration was reading it. "
                "Run the command again."
            )
        input_digests[name] = digest
    aggregation = file_v1.model_simulation_output.time_series_samples.aggregation
    if aggregation is Aggregation.ZONES:
        from .._dynamic_model import MISSING_VALUE_DEFAULT

        # The time-series columns enumerate non-background zones from one.
        zone_ids = _station_ids(configuration.raster_files.zones) - {str(MISSING_VALUE_DEFAULT)}
        sampled_ids = {str(column) for column in range(1, len(zone_ids) + 1)}
    else:
        sampled_ids = _station_ids(configuration.raster_files.sample_locations)
    compared_steps = _compared_steps(
        first_step=configuration.simulation_period.first_step,
        last_step=configuration.simulation_period.last_step,
        spinup_steps=settings.spinup_steps,
    )
    _check_observed_series(
        observed,
        first_step=configuration.simulation_period.first_step,
        last_step=configuration.simulation_period.last_step,
        spinup_steps=settings.spinup_steps,
        station_ids=sampled_ids,
    )
    selected = _check_station_selection(settings.stations, observed, sampled_ids)
    ignored, warning = _check_station_observations(observed, compared_steps, selected, settings)

    temp_dir = (
        as_path(settings.temp_dir).absolute()
        if settings.temp_dir is not None
        else Path(tempfile.gettempdir())
    )

    cpu_count = os.cpu_count()
    workers = settings.workers if settings.workers is not None else max(1, (cpu_count or 2) - 1)
    return _PreparedRun(
        settings=settings,
        configuration=configuration,
        file_v1=file_v1,
        modflow=modflow,
        space=space,
        config_file=config_file,
        observed_file=observed_file,
        observed=observed,
        input_digests=input_digests,
        compared_steps=compared_steps,
        selected=selected,
        ignored=ignored,
        warning=warning,
        temp_dir=temp_dir,
        cpu_count=cpu_count,
        workers=workers,
    )


def _screened_space(settings: CalibrationSettings, modflow: ModflowCatalog | None) -> DecisionSpace:
    """Return the decision space of the settings without the checks of the solver."""
    return decision_space(fixed=settings.fixed, bounds=settings.bounds, modflow=modflow)


def _prepare_worker_environment(context: EvaluationContext) -> None:
    Path(context.temp_dir).mkdir(parents=True, exist_ok=True)
    if context.modflow is not None:
        _deps.ensure_mf2005_on_path()


def _isolated_sensitivity(
    vector: np.ndarray, *, context: EvaluationContext
) -> SensitivityEvaluation:
    # A native crash breaks a ProcessPoolExecutor and invalidates every pending
    # future in it. Give each candidate its own child, with concurrency bounded
    # by the dispatching threads in the parent.
    try:
        with _pool(1) as executor:
            return executor.submit(evaluate_sensitivity, vector, context).result()
    except Exception as exc:
        return SensitivityEvaluation(None, {}, None, f"{type(exc).__name__}: {exc}")


def _prepare_sensitivity_drainage(prepared: _PreparedRun, context: EvaluationContext) -> None:
    rasters = prepared.configuration.raster_files
    aggregation = prepared.file_v1.model_simulation_output.time_series_samples.aggregation
    if rasters.ldd or (context.variable != "arn" and aggregation is not Aggregation.SUBCATCHMENT):
        return
    ldd = str(Path(context.temp_dir) / "ldd.map")
    with _pool(1) as pool:
        pool.submit(
            write_reference_ldd,
            rasters.clone,
            rasters.dem,
            prepared.configuration.reference_crs,
            ldd,
        ).result()
    context.document["rasters"]["ldd"] = ldd


def sensitivity_check(
    config_path: PathInput,
    observed_path: PathInput,
    run_dir: PathInput,
    settings: CalibrationSettings = CalibrationSettings(),
) -> SensitivityResult:
    """Screen each free parameter against the search starting point, writing sensitivity.json.

    Uses the search's validation, objective window and isolated workers.
    Individual simulation failures appear in the returned report. An invalid
    setup, including an inadmissible starting point or a request to resume,
    raises before simulation.
    """
    if settings.resume:
        raise CalibrationError(
            "A sensitivity check screens the starting point of a new search and cannot "
            "resume one; run it without resume."
        )
    directory = as_path(run_dir).absolute()
    path = directory / SENSITIVITY_JSON
    configuration = as_path(config_path).absolute()
    observed = as_path(observed_path).absolute()
    if path.resolve() in (configuration.resolve(), observed.resolve()):
        raise CalibrationError(f"The sensitivity report would overwrite an input file: {path}")
    prepared = _prepare_run(configuration, observed, settings, search=False)
    space = prepared.space
    starting_point = prepared.starting_point()
    if not space.is_admissible(starting_point):
        raise CalibrationError(
            "The sensitivity reference is inadmissible. Check the starting weights and bounds."
        )
    if prepared.warning:
        logger.warning(prepared.warning)
    context = prepared.context(
        temp_dir=prepared.temp_dir, evaluations_dir=directory / EVALUATIONS_DIRNAME
    )
    directory.mkdir(parents=True, exist_ok=True)
    # The parent owns the scratch tree so it can also remove the output of a
    # worker killed before its own cleanup runs.
    _prepare_worker_environment(context)
    with tempfile.TemporaryDirectory(prefix="sensitivity-", dir=context.temp_dir) as scratch:
        context = replace(context, temp_dir=scratch)
        preparation_error = None
        try:
            _prepare_sensitivity_drainage(prepared, context)
        except Exception as exc:
            preparation_error = f"Could not prepare the shared LDD: {type(exc).__name__}: {exc}"

        pool = ThreadPoolExecutor(max_workers=min(prepared.workers, space.dimension + 1))
        try:
            evaluate_one = functools.partial(_isolated_sensitivity, context=context)
            result = measure_sensitivity(
                pool, evaluate_one, space, starting_point, preparation_error
            )
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
    # Stage beside the destination so a failed or interrupted run leaves the
    # previous complete report readable, including when a caller retries.
    with tempfile.TemporaryDirectory(prefix=".sensitivity-", dir=directory) as staging:
        temporary = Path(staging) / path.name
        temporary.write_text(
            json.dumps(asdict(result), indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        temporary.replace(path)
    return result


def _require_scipy():
    """Return ``scipy.optimize.differential_evolution``, or explain how to install it.

    :raises CalibrationError: If SciPy is not installed.
    """
    from .. import _deps

    missing = _deps.missing_calibration_deps()
    if missing:
        raise CalibrationError(_deps.calibration_deps_message(missing))
    from scipy.optimize import differential_evolution

    return differential_evolution


def _search_space(settings: CalibrationSettings, modflow: ModflowCatalog | None) -> DecisionSpace:
    """Return the decision space of the settings, once the search is known to be possible.

    :raises ValueError: If the decision space or the solver settings are invalid.
    :raises CalibrationError: If polishing is asked of a KGE search of both weights.
    """
    space = decision_space(fixed=settings.fixed, bounds=settings.bounds, modflow=modflow)
    _check_search_settings(settings, space)
    if (
        settings.polish
        and settings.efficiency != Efficiency.nse
        and space.weights_constraint() is not None
    ):
        # SciPy polishes a constrained search with trust-constr, which raises on the
        # infinite cost of a failed or inadmissible KGE evaluation. A resume must keep
        # the free parameters of its checkpoint, so fixing a weight needs a new search.
        remedy = (
            "Resume without --polish; to polish, start a new search in an empty run "
            "directory with w_1 or w_2 fixed by --fix."
            if settings.resume
            else "Omit --polish, or fix w_1 or w_2 with --fix."
        )
        raise CalibrationError(
            f"A {settings.efficiency} search of both weights cannot be polished: "
            "trust-constr, the local search SciPy uses under their constraint, cannot "
            f"handle the infinite cost of a failed evaluation. {remedy}"
        )
    return space


def _check_search_settings(settings: CalibrationSettings, space: DecisionSpace) -> None:
    """Validate solver inputs before claiming the run directory."""
    if not callable(settings.strategy) and settings.strategy not in _STRATEGIES:
        raise ValueError(
            f"Unknown differential evolution strategy {settings.strategy!r}. "
            f"Choose one of {', '.join(_STRATEGIES)}."
        )
    if len(settings.mutation) != 2 or not all(0 <= value < 2 for value in settings.mutation):
        raise ValueError(f"Mutation constants must be a pair in [0, 2), got {settings.mutation!r}.")
    if isinstance(settings.init, str):
        if settings.init not in InitMethod:
            raise ValueError(
                f"Unknown initial population method {settings.init!r}. "
                f"Choose one of {', '.join(InitMethod)}."
            )
    else:
        shape = np.asarray(settings.init, dtype=np.float64).shape
        if len(shape) != 2 or shape[1] != space.dimension:
            raise ValueError(
                f"The initial population has the shape {shape} and the search has "
                f"{space.dimension} free parameter(s) ({', '.join(space.free_names)}); it must "
                f"be a two-dimensional array of {shape[0] if shape else 0} member(s) with one "
                "column per free parameter."
            )
        if shape[0] < 5:
            raise ValueError(f"The initial population needs at least five members, got {shape[0]}.")


def _check_stations(stations: tuple[str, ...] | None) -> None:
    """Refuse a station selection the objective could not be averaged over.

    :param stations: The ids the caller asked the objective to average, or
        ``None`` for every station the two series share.
    :type stations: tuple[str, ...] | None

    :raises CalibrationError: If the selection is not a non-empty sequence of
        non-empty station ids.
    """
    if stations is None:
        return
    if isinstance(stations, str) or not isinstance(stations, (tuple, list)):
        raise CalibrationError(
            "The stations of the objective must be given as a tuple of station ids, "
            f"got {type(stations).__name__}."
        )
    if not stations:
        raise CalibrationError(
            "The stations of the objective are an empty selection; name at least one station, "
            "or leave them unset to average every station the two series share."
        )
    wrong = [station for station in stations if not isinstance(station, str) or not station.strip()]
    if wrong:
        raise CalibrationError(
            f"The station id(s) {', '.join(repr(station) for station in wrong)} are not "
            "non-empty station ids; a station is named by the id it carries in the header of "
            "the time series table."
        )


def _pool(workers: int) -> ProcessPoolExecutor:
    """Return the process pool one evaluation at a time is run in.

    ``spawn`` with one task per worker is what isolates the runs from each
    other: PCRaster keeps its clone and its raster memory process-wide, so a
    worker reused for a second evaluation would carry the state of the first.
    """
    return ProcessPoolExecutor(
        max_workers=workers,
        mp_context=multiprocessing.get_context("spawn"),
        max_tasks_per_child=1,
        initializer=_prepare_worker,
    )


def _termination(error: BaseException) -> str:
    """Classify the exception that stopped the search."""
    if isinstance(error, KeyboardInterrupt):
        return "interrupted"
    if isinstance(error, BrokenProcessPool):
        return "worker_died"
    return "error"


def _compared_steps(*, first_step: int, last_step: int, spinup_steps: int) -> list[int]:
    """Return the simulated time steps the efficiency is computed on, in order."""
    return [step for step in range(first_step, last_step + 1) if step > spinup_steps]


def _check_station_selection(
    stations: tuple[str, ...] | None,
    observed: Series,
    sampled_ids: set[str],
) -> set[str]:
    """Return the comparable selection, refusing one that names none of the stations of the run.

    The selection is applied inside every evaluation, so a misspelt id would
    make every one of them fail and the whole budget would be spent finding
    out. The comparable stations are the ones the observed series and the run
    have in common.

    :param stations: The ids the objective averages, or ``None``.
    :type stations: tuple[str, ...] | None

    :param observed: The observed series, as the parent read it.
    :type observed: rubem.calibration.objective.Series

    :param sampled_ids: The station ids the run will sample.
    :type sampled_ids: set[str]

    :raises CalibrationError: If none of the selected ids is comparable.
    """
    comparable = sampled_ids.intersection(observed.stations)
    if stations is None:
        return comparable
    unknown = [station for station in stations if station not in comparable]
    if len(unknown) == len(stations):
        raise CalibrationError(
            f"The station(s) {', '.join(stations)} of the objective are none of the "
            f"station(s) {', '.join(sorted(comparable)) or 'none'} the observed series and "
            "the run have in common; every evaluation would fail."
        )
    if unknown:
        logger.warning(
            "The objective names %d station(s) the comparison does not have (%s); it is "
            "averaged over the remaining ones.",
            len(unknown),
            ", ".join(unknown),
        )
    return comparable.intersection(stations)


def _starting_point(space: DecisionSpace, parameters: dict[str, float]) -> np.ndarray:
    """Return the ``x0`` of the search: the configuration, inside the bounds of the run.

    The starting point is the parameter set of the configuration being
    calibrated. A bound narrowed for this run may exclude it, and SciPy refuses
    a starting point outside the bounds, so every coordinate that falls outside
    is moved onto the bound it crosses and the move is reported: the run then
    starts from the admissible point closest to the configuration instead of
    ending before its first evaluation.

    :param space: The decision vector of the run.
    :type space: rubem.calibration.parameters.DecisionSpace

    :param parameters: The calibration parameters of the configuration.
    :type parameters: dict[str, float]

    :return: The free values of the starting point, in the order of the space.
    :rtype: numpy.ndarray
    """
    x0 = space.from_parameters(parameters)
    for index, (name, (minimum, maximum)) in enumerate(
        zip(space.free_names, space.bounds, strict=True)
    ):
        value = float(x0[index])
        moved = min(max(value, minimum), maximum)
        if moved != value:
            x0[index] = moved
            logger.warning(
                "The configuration has %s = %g, outside the bound [%g, %g] of this "
                "calibration; the search starts from %g instead.",
                name,
                value,
                minimum,
                maximum,
                moved,
            )
    if not space.is_admissible(x0):
        logger.warning(
            "The parameters of the configuration are not an admissible candidate of this "
            "calibration; the search starts from the rest of the initial population."
        )
    return x0


def _report_decision_space(space: DecisionSpace, stations: tuple[str, ...] | None) -> None:
    """Log what this run searches: the fixed parameters, the narrowed bounds and the stations."""
    if space.fixed:
        logger.info(
            "Fixed, not searched: %s.",
            ", ".join(f"{name} = {value:g}" for name, value in space.fixed.items()),
        )
    # A MODFLOW parameter has no range in the application settings: its bound
    # is always the caller's.
    narrowed = [
        (name, bound)
        for name, bound in zip(space.free_names, space.bounds, strict=True)
        if name.startswith(MODFLOW_PREFIX) or bound != variable_range(name)
    ]
    if narrowed:
        logger.info(
            "Searched in a narrowed range: %s.",
            ", ".join(
                f"{name} in [{minimum:g}, {maximum:g}]" for name, (minimum, maximum) in narrowed
            ),
        )
    if stations is not None:
        logger.info("The objective averages the station(s) %s.", ", ".join(stations))


def _as_v1(configuration) -> ModelConfigurationFileV1:
    """Return the configuration as a format 1.0 model, converting a legacy one."""
    if configuration.file_v1 is not None:
        return configuration.file_v1
    return ModelConfigurationFileV1.from_legacy(configuration.file)


def _check_sample_locations(configuration, file_v1: ModelConfigurationFileV1) -> None:
    """Refuse a configuration whose time series would have nowhere to be sampled.

    :raises CalibrationError: If the raster the configured aggregation needs is
        not part of the configuration.
    """
    aggregation = file_v1.model_simulation_output.time_series_samples.aggregation
    if aggregation is Aggregation.ZONES:
        if not configuration.raster_files.zones:
            raise CalibrationError(
                "The configuration aggregates its time series over zones but names no "
                "zones raster; the calibration has no station to compare."
            )
        return
    if not configuration.raster_files.sample_locations:
        raise CalibrationError(
            "The configuration names no sample locations raster; the calibration has no "
            "station to compare the observed series with."
        )


def _station_ids(sample_locations: PathInput) -> set[str]:
    """Return the station ids of a sample locations raster.

    The raster is a nominal map, so its cells read as integers. Neither the
    no-data cells nor the zeroes are stations, which is what the validation of
    the inputs already asks of a sample raster: its ids are ``1..N`` and its
    background is missing or zero. Every remaining value becomes the string the
    model writes in the header of its time series table, ``str(int(value))``.

    :param sample_locations: The sample locations raster of the configuration.
    :type sample_locations: str | os.PathLike[str]

    :return: The distinct station ids, as strings.
    :rtype: set[str]
    """
    from osgeo import gdal

    gdal.UseExceptions()
    gdal.AllRegister()
    dataset = gdal.Open(str(as_path(sample_locations)))
    try:
        band = dataset.GetRasterBand(1)
        values = np.unique(np.asarray(band.ReadAsArray()))
        no_data = band.GetNoDataValue()
    finally:
        dataset = None

    if no_data is not None:
        values = values[values != no_data]
    return {str(int(value)) for value in values.tolist() if math.isfinite(value) and value != 0}


def _check_observed_series(
    observed: Series,
    *,
    first_step: int,
    last_step: int,
    spinup_steps: int,
    station_ids: set[str],
) -> None:
    """Refuse an observed series that cannot be compared with what the run samples.

    Every evaluation aligns the observed series with the table its own
    simulation wrote, so a series that shares no step or no station with that
    table makes every evaluation fail. The mismatch is the same for every
    candidate, so it is settled here, in the parent, before a single model run
    is spent on it.

    The compared steps are the simulated steps, ``first_step`` to ``last_step``,
    that survive the spin-up. The stations are the ids the ``point`` and the
    ``subcatchment`` aggregations sample, the values of the sample locations
    raster; the ``zones`` aggregation remaps the zone ids to ``1..N`` at run
    time (the mapping is written to ``zones_mapping.csv``), so the parent uses those column ids.

    :param observed: The observed series, as the parent read it.
    :type observed: rubem.calibration.objective.Series

    :param first_step: Number of the first simulated step.
    :type first_step: int

    :param last_step: Number of the last simulated step.
    :type last_step: int

    :param spinup_steps: Number of initial time steps excluded from the
        efficiency.
    :type spinup_steps: int

    :param station_ids: The ids the run will sample.
    :type station_ids: set[str]

    :raises CalibrationError: If no observed step is compared, or if no observed
        station id is one of the stations of the run.
    """
    compared_steps = {step for step in range(first_step, last_step + 1) if step > spinup_steps}
    observed_steps = {int(step) for step in np.asarray(observed.steps).tolist()}
    if not compared_steps & observed_steps:
        raise CalibrationError(
            f"The observed series covers the step(s) {min(observed_steps)} to "
            f"{max(observed_steps)}, and the configuration simulates the step(s) "
            f"{first_step} to {last_step}, of which the {spinup_steps} spin-up step(s) "
            "are excluded from the efficiency: the two series would have no time step "
            "in common and every evaluation would fail."
        )

    observed_ids = set(observed.stations)
    if not observed_ids & station_ids:
        raise CalibrationError(
            f"The observed series has the station(s) {', '.join(sorted(observed_ids)) or 'none'} "
            f"and the configuration samples the station(s) "
            f"{', '.join(sorted(station_ids)) or 'none'}: the two series would have no "
            "station in common and every evaluation would fail."
        )

    foreign = sorted(observed_ids - station_ids)
    if foreign:
        logger.warning(
            "The observed series has %d station(s) the configuration does not sample "
            "(%s); they are ignored by the calibration.",
            len(foreign),
            ", ".join(foreign),
        )


def _observed_window(observed: Series, compared_steps: list[int]) -> np.ndarray:
    """Return the rows of the observed series that fall on the compared steps.

    A repeated step contributes only its first row, and the rows come in step
    order: the rows and the order :func:`rubem.calibration.objective.align_series`
    compares.
    """
    steps = np.asarray(observed.steps, dtype=np.int64)
    _, first_rows = np.unique(steps, return_index=True)
    return first_rows[np.isin(steps[first_rows], np.asarray(compared_steps, dtype=np.int64))]


def _check_station_observations(
    observed: Series, compared_steps: list[int], selected: set[str], settings: CalibrationSettings
) -> tuple[set[str], str]:
    """Explain which selected gauges could not score even a perfect simulation."""
    window = _observed_window(observed, compared_steps)
    metric = Efficiency(settings.efficiency)
    ignored = {}
    for station in sorted(selected):
        values = observed.stations[station][window]
        kept = values[valid_mask(values)]
        if kept.size < 2:
            ignored[station] = f"{kept.size} valid observation(s) in the compared window"
        elif np.all(kept == kept[0]):
            ignored[station] = f"the observations do not vary (all {kept[0]:g})"
        elif metric != Efficiency.nse and np.mean(kept) == 0:
            ignored[station] = "the observed mean is zero"
        elif getattr(station_metrics(kept, kept), metric.name) is None:
            ignored[station] = "the observed variability is numerically indistinguishable from zero"
    if not ignored:
        return set(), ""
    details = "; ".join(f"station {station}: {reason}" for station, reason in ignored.items())
    if len(ignored) == len(selected):
        raise CalibrationError(
            f"The {metric} efficiency cannot be computed at any selected station ({details}). "
            "Change the station selection with --stations or correct the observed series."
        )
    omitted = (
        f"{len(ignored)} selected station(s) where the {metric} efficiency cannot be computed "
        f"({details})"
    )
    if not settings.allow_undefined_stations:
        raise CalibrationError(
            f"The calibration would ignore {omitted}. Proceed with --allow-undefined-stations, "
            "change the station selection with --stations, or correct the observed series."
        )
    return set(ignored), f"The calibration ignores {omitted}."


def _in_selection(station: str, stations: tuple[str, ...] | None) -> str:
    """Return whether a station enters the objective, as the tables spell it."""
    return "true" if stations is None or station in stations else "false"


def _write_observed_csv(
    path: Path,
    observed: Series,
    compared_steps: list[int],
    stations: tuple[str, ...] | None,
) -> None:
    """Write what the observations offer on the compared steps, one row per station.

    The row of a station carries how many of the compared steps it observes
    (``pairs_in_window``), how many values on those steps the mask of
    :func:`rubem.calibration.objective.valid_mask` rejected as gaps
    (``dropped``, the negative values among them) and the summary statistics of
    the values that were kept. It is written before the search: a station whose
    gauge is nearly empty over the simulated window explains a mean efficiency
    afterwards, and it is cheaper to read it first.
    """
    window = _observed_window(observed, compared_steps)
    with (
        _staged_output(path, keep_identical=True) as staged,
        staged.open("w", encoding="utf-8", newline="") as table,
    ):
        writer = csv.writer(table, delimiter=STATION_SEPARATOR)
        writer.writerow(OBSERVED_COLUMNS)
        for station in sorted(observed.stations):
            values = np.asarray(observed.stations[station], dtype=np.float64)[window]
            mask = valid_mask(values)
            kept = values[mask]
            writer.writerow(
                [
                    station,
                    _in_selection(station, stations),
                    int(kept.size),
                    int(values.size - kept.size),
                    _cell(float(np.mean(kept)) if kept.size else None),
                    _cell(float(np.std(kept, ddof=1)) if kept.size > 1 else None),
                    _cell(float(np.min(kept)) if kept.size else None),
                    _cell(float(np.max(kept)) if kept.size else None),
                ]
            )


def _report_observed_coverage(
    observed: Series,
    compared_steps: list[int],
    stations: tuple[str, ...] | None,
) -> None:
    """Log how much of the compared window the observations cover, per station."""
    window = _observed_window(observed, compared_steps)
    covered = np.asarray(observed.steps, dtype=np.int64)[window]
    if covered.size:
        span = f"the step(s) {int(covered.min())} to {int(covered.max())}"
    else:
        span = "no step of it"
    progress.info(
        "The calibration compares %d time step(s); the observed series covers %d of them, %s.",
        len(compared_steps),
        int(covered.size),
        span,
    )
    for station in sorted(observed.stations):
        values = np.asarray(observed.stations[station], dtype=np.float64)[window]
        kept = int(np.count_nonzero(valid_mask(values)))
        progress.info(
            "Station %s%s: %d observed value(s) on the compared steps, %d dropped as gaps.",
            station,
            "" if stations is None or station in stations else " (not in the objective)",
            kept,
            int(values.size) - kept,
        )


def _station_statistics(measured: dict[str, Any]) -> dict[str, Any]:
    """Recover KGE when a legacy station record carries its source statistics."""
    if "kge" not in measured and "mean_observed" in measured:
        return asdict(StationMetrics(**measured).with_kge())
    return measured


def _write_stations_csv(
    path: Path,
    station_metrics: dict[str, Any],
    stations: tuple[str, ...] | None,
    ignored: Collection[str] = (),
) -> None:
    """Write the goodness of fit of the best candidate, one row per station.

    The statistics are the ones its own evaluation recorded, not a
    recomputation: the table and the record of that evaluation therefore always
    agree. A station outside the selection is measured like any other and
    marked as such, which is what makes the stations left out of the objective a
    validation of the calibration.
    """
    with _staged_output(path) as staged, staged.open("w", encoding="utf-8", newline="") as table:
        writer = csv.writer(table, delimiter=STATION_SEPARATOR)
        writer.writerow(STATION_COLUMNS)
        for station in sorted(station_metrics):
            measured = _station_statistics(station_metrics[station] or {})
            writer.writerow(
                [
                    station,
                    _in_selection(station, stations),
                    "true" if station in ignored else "false",
                    int(measured.get("pairs") or 0),
                    # The remaining columns are the statistics, under the very
                    # names the record spells them with.
                    *(_cell(measured.get(name)) for name in STATION_COLUMNS[4:]),
                ]
            )


def _write_best_series(
    path: Path,
    *,
    document: dict,
    base_dir: str | None,
    parameters: dict[str, float],
    modflow: ModflowCatalog | None,
    variable: str,
    observed: Series,
    spinup_steps: int,
    temp_dir: Path,
    workers: int,
    evaluations_csv: Path,
) -> None:
    """Run the best candidate once more and write its series beside the observed one.

    The search keeps no output: every evaluation writes into a temporary
    directory that is removed when it ends, which is what keeps a calibration of
    thousands of runs from filling a disk. The candidate that won is therefore
    run one last time, in a worker of its own, so that the series behind the
    reported efficiency can be plotted against the observations. The steps and
    the stations of the table are the ones the objective compared, from the same
    alignment, and a value either series does not offer is left as an empty
    cell.

    :raises CalibrationError: If the run of the best candidate failed.
    """
    output_dir = Path(tempfile.mkdtemp(prefix="best-", dir=str(temp_dir)))
    executor = _pool(workers)
    try:
        table = executor.submit(
            simulate_best, document, base_dir, parameters, str(output_dir), variable, modflow
        ).result()
        simulated = read_series(table)
    except Exception as error:
        raise CalibrationError(
            "The best candidate of the search could not be run again to keep its series: "
            f"{type(error).__name__}: {error}. The calibration itself finished; its "
            f"evaluations are in {evaluations_csv} and its summary is in {path.with_name(RESULT_JSON)}."
        ) from error
    finally:
        executor.shutdown(wait=True)
        shutil.rmtree(output_dir, ignore_errors=True)

    alignment = align_series(simulated, observed, spinup_steps)
    columns = [
        column
        for station in alignment.stations
        for column in (f"observed_{station}", f"simulated_{station}")
    ]
    with _staged_output(path) as staged, staged.open("w", encoding="utf-8", newline="") as best:
        writer = csv.writer(best, delimiter=STATION_SEPARATOR)
        writer.writerow(["step", *columns])
        for row, step in enumerate(alignment.steps.tolist()):
            cells: list[str] = []
            for station in alignment.stations:
                cells.append(
                    _observation(observed.stations[station], alignment.observed_index[row])
                )
                cells.append(
                    _observation(simulated.stations[station], alignment.simulated_index[row])
                )
            writer.writerow([int(step), *cells])


def _observation(values: np.ndarray, row: int) -> str:
    """Return one value of a series, or an empty cell when the mask rejects it."""
    value = float(np.asarray(values, dtype=np.float64)[row])
    return _cell(value) if bool(valid_mask(np.asarray([value]))[0]) else ""


def _population_size(settings: CalibrationSettings, dimension: int = len(FREE_PARAMETERS)) -> int:
    """Return the number of population members the search will use.

    The arithmetic mirrors SciPy's: an explicit population is used as it is, a
    named initialization gives ``max(5, popsize * dimension)`` members, with
    ``dimension`` the number of free parameters, and ``sobol`` alone rounds that
    up to the next power of two.
    """
    if not isinstance(settings.init, str):
        return int(np.shape(settings.init)[0])
    members = max(5, settings.popsize * dimension)
    if settings.init == "sobol":
        return 1 << (members - 1).bit_length()
    return members


def _input_digest(path: Path) -> str | None:
    """Hash an input file, or return ``None`` and leave the error to its parser."""
    try:
        return file_digest(path)
    except OSError:
        return None


def _record_paths(evaluations_dir: Path) -> set[Path]:
    """Return the JSON records written so far, without the files still being staged."""
    return {
        path
        for path in evaluations_dir.glob("*.json")
        if not path.name.startswith(".") and path.is_file()
    }


def _read_record(path: Path, digests: dict[str, str]) -> dict[str, Any] | None:
    """Read one published worker record, logging any read or decoding failure."""
    try:
        payload = path.read_bytes()
        record = json.loads(payload)
        if not isinstance(record, dict):
            raise ValueError("Expected a JSON object")
        digests[path.stem] = hashlib.sha256(payload).hexdigest()
        return record
    except (OSError, ValueError) as error:
        logger.warning("Skipping the unreadable evaluation record %s: %s", path, error)
        return None


def _record_order(record: dict[str, Any]) -> tuple[tuple[float, ...], str]:
    """Return the sort key of a record: its parameters, then its identifier.

    The records are not ordered by the moment they were written: the workers run
    in parallel, so that order changes from run to run. Ordering them by the
    candidate they evaluated takes that scheduling order out of
    ``evaluations.csv``. It does not make the table reproducible on its own: the
    ``id``, ``pid`` and ``elapsed_seconds`` columns differ between two runs, and
    from the first generation on the selection reads the objective values, so
    two runs of one seed evaluate the same candidates only when the simulation
    itself is reproducible (on the real basins that requires a fixed
    ``RASTERS.ldd``, since ``lddcreate`` does not always derive the same
    directions twice; see the note on the LDD raster in the user guide). The
    identifier only separates two evaluations of the very same candidate.
    """
    parameters = record.get("parameters") or {}
    names = (
        *CALIBRATION_PARAMETERS,
        *sorted(name for name in parameters if name.startswith(MODFLOW_PREFIX)),
    )
    values = tuple(float(parameters.get(name, math.inf)) for name in names)
    return values, str(record.get("id", ""))


def _evaluation_columns(space: DecisionSpace) -> tuple[str, ...]:
    """Return the columns of ``evaluations.csv``: the MODFLOW parameters follow ``x``."""
    position = EVALUATION_COLUMNS.index(CALIBRATION_PARAMETERS[-1]) + 1
    return (
        *EVALUATION_COLUMNS[:position],
        *space.modflow_names,
        *EVALUATION_COLUMNS[position:],
    )


def _open_file_hint(error: OSError) -> str:
    """Suggest closing the table when Windows denies its replacement."""
    if (
        isinstance(error, PermissionError)
        and getattr(error, "winerror", None) is not None
        and error.filename2 is not None
    ):
        return " If the CSV is open in another program, close it so Windows can replace the table."
    return ""


def _checkpoint_evaluations(
    path: Path, records: list[dict[str, Any]], columns: tuple[str, ...], efficiency: str
) -> OSError | None:
    """Report a checkpoint error without interrupting the search or its recovery."""
    try:
        _write_evaluations_csv(path, records, columns, efficiency)
    except OSError as error:
        logger.warning(
            "Could not checkpoint %s: %s.%s Worker records are in evaluations/.",
            path,
            error,
            _open_file_hint(error),
        )
        return error
    return None


def _write_evaluations_csv(
    path: Path, records: list[dict[str, Any]], columns: tuple[str, ...], efficiency: str = "nse"
) -> None:
    """Write one row per evaluation, in ``columns``, which :func:`_evaluation_columns` gives.

    The columns are always given: a default of :data:`EVALUATION_COLUMNS` would
    silently drop the MODFLOW parameters of a run on a path that forgot them.
    """
    names = columns[columns.index(CALIBRATION_PARAMETERS[0]) : columns.index("nse")]
    with _staged_output(path) as staged, staged.open("w", encoding="utf-8", newline="") as table:
        writer = csv.writer(table)
        writer.writerow(efficiency if column == "nse" else column for column in columns)
        for record in records:
            parameters = record.get("parameters") or {}
            writer.writerow(
                [
                    record.get("id", ""),
                    record.get("pid", ""),
                    record.get("started_at", ""),
                    *(_cell(parameters.get(name)) for name in names),
                    _cell(record.get(efficiency)),
                    _cell(record.get("objective")),
                    _cell(record.get("elapsed_seconds")),
                    record.get("error") or "",
                ]
            )

        table.flush()
        os.fsync(table.fileno())
    # The file data and the directory entry published by replace are separate writes.
    if hasattr(os, "O_DIRECTORY"):
        try:
            directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError as error:
            # Some filesystems allow replacement but cannot open or sync a directory.
            if error.errno not in (
                errno.EACCES,
                errno.EPERM,
                errno.EBADF,
                errno.EINVAL,
                errno.ENOTSUP,
                errno.EOPNOTSUPP,
            ):
                raise
            logger.debug("Directory sync unavailable for %s: %s", path.parent, error)


def _cell(value) -> str:
    """Return a numeric cell with full precision, or an empty cell for a missing value."""
    return "" if value is None else repr(float(value))


def _best_record(
    records: list[dict[str, Any]], *, winner: tuple[dict[str, float], float] | None = None
) -> dict[str, Any] | None:
    """Use the optimizer's accepted evaluation or recover the best usable record."""
    best = None
    for record in records:
        value = record.get("objective")
        if record.get("error") or value is None:
            continue
        # Polishing can probe a better point without accepting it.
        if winner == (record.get("parameters"), value):
            return record
        if best is None or float(value) < float(best["objective"]):
            best = record
    return best


def _record_number(value: Any) -> bool:
    """Accept finite JSON numbers representable in the calibration tables."""
    return type(value) in (int, float) and -sys.float_info.max <= value <= sys.float_info.max


def _valid_resume_record(
    record: dict[str, Any], identifier: str, efficiency: str, parameter_names: Collection[str]
) -> bool:
    """Validate the fields consumed by the cumulative table and winner artifacts.

    A completed evaluation carries exactly ``parameter_names``: the nine
    calibration parameters and the MODFLOW parameters of the decision space.
    """
    failed_kge = efficiency != "nse" and record.get("error") and record.get("objective", 0) is None
    if record.get("id") != identifier or not (
        failed_kge or _record_number(record.get("objective"))
    ):
        return False
    parameters = record.get("parameters")
    if not isinstance(parameters, dict) or not all(map(_record_number, parameters.values())):
        return False
    if not record.get("error") and parameters.keys() != set(parameter_names):
        return False
    if (
        efficiency not in record
        or "nse" not in record
        or any(
            value is not None and not _record_number(value)
            for value in (record["nse"], record[efficiency], record.get("elapsed_seconds"))
        )
    ):
        return False
    metrics = record.get("station_metrics", {})
    if not isinstance(metrics, dict):
        return False
    for measured in metrics.values():
        if not isinstance(measured, dict) or not all(
            value is None or _record_number(value) for value in measured.values()
        ):
            return False
        try:
            _station_statistics(measured)
        except (TypeError, ValueError, OverflowError):
            return False
    return True


def _recorded_parameters(saved: dict[str, Any]) -> set[str]:
    """Return the parameters a completed record of a checkpointed search carries.

    They are the nine calibration parameters and the MODFLOW parameters the
    search bounded or fixed, read from the settings of its checkpoint.
    """
    names = set(CALIBRATION_PARAMETERS)
    for key in ("bounds", "fixed"):
        entries = saved.get(key)
        if isinstance(entries, dict):
            names.update(
                name
                for name in entries
                if isinstance(name, str) and name.startswith(MODFLOW_PREFIX)
            )
    return names


def _verified_records(
    paths: set[Path],
    checkpoint: PopulationCheckpoint,
    digests: dict[str, str],
    parameter_names: Collection[str],
) -> dict[Path, dict[str, Any]]:
    """Verify checkpoint-era records and include later work from a partial generation."""
    if checkpoint.record_digests.keys() - {p.stem for p in paths}:
        raise CalibrationError("Cannot resume: evaluation records are missing.")
    records = {}
    for path in paths:
        record = _read_record(path, digests)
        if record is None:
            raise CalibrationError("Cannot resume: unreadable evaluation record.")
        if (
            path.stem in checkpoint.record_digests
            and checkpoint.record_digests[path.stem] != digests[path.stem]
        ):
            raise CalibrationError("Cannot resume: altered evaluation record.")
        if not _valid_resume_record(
            record, path.stem, checkpoint.settings["efficiency"], parameter_names
        ):
            raise CalibrationError("Cannot resume: incomplete evaluation record.")
        records[path] = record
    return records


def _first_error(records: list[dict[str, Any]]) -> str:
    """Return the error of the first record that carries one."""
    return next((str(record["error"]) for record in records if record.get("error")), "unknown")


@contextmanager
def _staged_output(path: Path, *, keep_identical: bool = False) -> Iterator[Path]:
    """Publish a complete artifact by replacing its destination on the same filesystem."""
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=f".{path.name}-") as directory:
        staged = Path(directory) / path.name
        yield staged
        if keep_identical and path.is_file() and filecmp.cmp(staged, path, shallow=False):
            return
        staged.replace(path)


def _write_json(path: Path, document: dict[str, Any]) -> None:
    """Atomically replace a summary or generation checkpoint."""
    with _staged_output(path) as staged:
        staged.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def _strategy_name(strategy: str | Callable[..., np.ndarray]) -> str:
    """Identify the strategy in JSON without serializing user code or state."""
    if isinstance(strategy, str):
        return strategy
    if isinstance(strategy, functools.partial):
        return f"functools.partial({_strategy_name(strategy.func)})"
    if not getattr(strategy, "__qualname__", None):
        strategy = type(strategy)
    module = getattr(strategy, "__module__", None)
    return f"{module}.{strategy.__qualname__}" if module else strategy.__qualname__


def _publish_population(path: Path, document: dict[str, Any]) -> None:
    """Leave the last readable generation in place when replacement fails."""
    try:
        _write_json(path, document)
    except OSError as error:
        logger.warning("Could not checkpoint the population in %s: %s", path, error)


def _settings_document(
    settings: CalibrationSettings, space: DecisionSpace, workers: int, temp_dir: Path
) -> dict[str, Any]:
    """Return the settings as JSON-able data, resolved the way the run used them.

    The model formulation is recorded with the search settings because scores of
    two formulations cannot be compared. The number of workers, the temporary
    directory and the bounds are the values
    the run actually used, not the ``None`` the caller may have left them at, so
    that the summary describes a calibration that can be repeated: the bounds are
    the effective ones, one entry per searched parameter, the ranges of the
    application settings narrowed by whatever the caller asked for, and the
    caller's own bound for a MODFLOW parameter.
    """
    init = settings.init if isinstance(settings.init, str) else np.asarray(settings.init).tolist()
    return {
        "variable": settings.variable,
        "efficiency": settings.efficiency,
        "spinup_steps": settings.spinup_steps,
        "maxiter": settings.maxiter,
        "tol": settings.tol,
        "atol": settings.atol,
        "popsize": settings.popsize,
        "seed": settings.seed,
        "workers": workers,
        "temp_dir": str(temp_dir),
        "init": init,
        "stall_generations": settings.stall_generations,
        "stall_min_delta_nse": settings.stall_min_delta_nse,
        "strategy": _strategy_name(settings.strategy),
        "mutation": list(settings.mutation),
        "recombination": settings.recombination,
        "polish": settings.polish,
        "bounds": {
            name: [minimum, maximum]
            for name, (minimum, maximum) in zip(space.free_names, space.bounds, strict=True)
        },
        "fixed": dict(space.fixed),
        "stations": list(settings.stations) if settings.stations is not None else None,
        "allow_blocking_problems": settings.allow_blocking_problems,
        "allow_undefined_stations": settings.allow_undefined_stations,
        # A setting, not only a field of the checkpoint: a version of RUBEM that
        # predates it refuses a setting it does not know, so it cannot resume this
        # search with other equations either.
        "formulation": FORMULATION,
    }


def _write_calibrated_config(
    path: Path,
    configuration,
    file_v1: ModelConfigurationFileV1,
    best_parameters: dict[str, float],
    modflow: ModflowCatalog | None = None,
) -> None:
    """Write the calibrated configuration in the format the input was written in.

    The document goes through the configuration models, so what is written is a
    configuration the loader accepts. Its paths are the ones the loader resolved,
    which are absolute even when the input file wrote them relative to its own
    directory. The MODFLOW values of the best candidate replace the ones of its
    section, and a conductivity table with a calibrated class is written next
    to the configuration as ``<name>-kh<n>.tbl``, ``<name>`` being the name of
    the configuration without its extension.
    """
    calibrated = file_v1.model_copy(
        update={
            "model_calibration_parameters": type(file_v1.model_calibration_parameters)(
                alpha=best_parameters["alpha"],
                b=best_parameters["beta"],
                w_1=best_parameters["w_1"],
                w_2=best_parameters["w_2"],
                w_3=best_parameters["w_3"],
                rcd=best_parameters["rcd"],
                f=best_parameters["f"],
                alpha_gw=best_parameters["alpha_gw"],
                x=best_parameters["x"],
            )
        }
    )
    if modflow is not None:
        patched = calibrated.to_dict()
        # The tables are named as _calibrated_table names them.
        modflow.apply(patched, best_parameters, path.parent, table_prefix=f"{path.stem}-kh")
        calibrated = ModelConfigurationFileV1.model_validate(patched)
    document = (
        calibrated.to_dict()
        if configuration.file_v1 is not None
        else calibrated.to_legacy().to_dict()
    )
    _write_json(path, document)


def _calibrated_table(calibrated_config: Path, layer: int) -> Path:
    """Return where :func:`_write_calibrated_config` writes the conductivity table of a layer."""
    return calibrated_config.parent / f"{calibrated_config.stem}-kh{layer}.tbl"


def _calibrated_tables(calibrated_config: Path, space: DecisionSpace) -> list[Path]:
    """Return the conductivity tables the calibrated configuration of a search writes.

    A layer has one when the search bounds or fixes a class of its conductivity,
    a name of the form ``modflow.layers.<n>.kh.<class>``.
    """
    layers = sorted(
        {
            int(parts[2])
            for parts in (name.split(".") for name in space.modflow_names)
            if parts[1] == "layers" and parts[3] == "kh"
        }
    )
    return [_calibrated_table(calibrated_config, layer) for layer in layers]


def _check_calibrated_tables(calibrated_config: Path, settings: ModflowSettings) -> None:
    """Refuse a run whose calibrated conductivity tables would overwrite a configured one.

    The configured tables are inputs: a run directory that holds one under the
    name of a calibrated table would lose it when the search ends, so the run
    is refused before its first evaluation.

    :raises CalibrationError: If a configured conductivity table is a file the
        calibrated configuration would be written next to under that name.
    """
    for number, layer in enumerate(settings.layers, start=1):
        lookup = layer.horizontal_conductivity
        if not isinstance(lookup, ConductivityLookup):
            continue
        destination = _calibrated_table(calibrated_config, number)
        if destination.exists() and destination.samefile(lookup.table):
            raise CalibrationError(
                f"The conductivity table of MODFLOW layer {number}, {lookup.table}, is where "
                f"the calibration writes the calibrated table of that layer ({destination}); "
                "choose another run directory or move the table."
            )


def _modflow_catalog(configuration) -> ModflowCatalog | None:
    """Return the MODFLOW parameters of a configuration, ``None`` when it does not enable MODFLOW.

    :raises CalibrationError: If a conductivity lookup table cannot be read,
        which the validation reports as blocking and
        ``allow_blocking_problems`` may have let through.
    """
    if not configuration.modflow_enabled:
        return None
    try:
        return catalog(configuration.modflow)
    except (OSError, LookupTableError) as error:
        raise CalibrationError(
            f"The MODFLOW parameters of the configuration cannot be read: {error}"
        ) from error
