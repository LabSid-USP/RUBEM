"""Compare one-at-a-time perturbations with the reference simulation."""

import logging
from concurrent.futures import Executor, Future
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass

import numpy as np

from ._worker import EvaluationContext, SensitivityEvaluation, evaluate_sensitivity
from .objective import compare_sensitivity

progress = logging.getLogger("rubem.progress")


@dataclass(frozen=True)
class Reference:
    """The configuration at the search starting point and its measured fit."""

    parameters: dict[str, float]
    nse: float | None
    station_metrics: dict
    error: str | None


@dataclass(frozen=True)
class ParameterSensitivity:
    """One move, its fit, and its difference from the reference series."""

    reference_value: float
    moved_value: float | None
    max_abs_difference: float | None
    relative_difference: float | None
    nse: float | None
    error: str | None


@dataclass(frozen=True)
class SensitivityResult:
    """The contents of sensitivity.json, in decision-vector order."""

    reference: Reference
    parameters: dict[str, ParameterSensitivity]
    without_effect: list[str]
    failed: list[str]


def _submit(
    pool: Executor, context: EvaluationContext, vector: np.ndarray
) -> Future[SensitivityEvaluation]:
    try:
        return pool.submit(evaluate_sensitivity, vector, context)
    except BrokenProcessPool as exc:
        # A native crash can break the pool while the parent is still submitting.
        future = Future()
        future.set_exception(exc)
        return future


def _result(future: Future[SensitivityEvaluation]) -> SensitivityEvaluation:
    try:
        return future.result()
    except Exception as exc:
        # Includes a process killed before it could return its own error.
        return SensitivityEvaluation(None, {}, None, f"{type(exc).__name__}: {exc}")


def measure_sensitivity(
    pool: Executor, context: EvaluationContext, starting_point: np.ndarray
) -> SensitivityResult:
    """Submit all admissible runs before waiting for the reference."""
    space = context.space
    baseline = _submit(pool, context, starting_point)
    moves = [space.sensitivity_move(starting_point, i) for i in range(space.dimension)]
    futures = {i: _submit(pool, context, move) for i, move in enumerate(moves) if move is not None}
    reference = _result(baseline)
    if reference.error:
        progress.warning("Sensitivity reference failed: %s", reference.error)

    entries = {}
    for i, name in enumerate(space.free_names):
        move, future = moves[i], futures.pop(i, None)
        moved = _result(future) if future is not None else None
        error = moved.error if moved else "No admissible single-parameter move."
        if not error and reference.error:
            error = f"Cannot compare with the failed reference: {reference.error}"
        absolute = relative = None
        if not error:
            try:
                absolute, relative = compare_sensitivity(reference.series, moved.series)
            except ValueError as exc:
                error = str(exc)
        entry = ParameterSensitivity(
            reference_value=float(starting_point[i]),
            moved_value=float(move[i]) if move is not None else None,
            max_abs_difference=absolute,
            relative_difference=relative,
            nse=moved.nse if moved else None,
            error=error,
        )
        entries[name] = entry
        nse = "n/a" if entry.nse is None else f"{entry.nse:g}"
        progress.info(
            "%s (%g -> %s): %s",
            name,
            entry.reference_value,
            entry.moved_value,
            error or f"max absolute difference {absolute:g}, NSE {nse}",
        )

    return SensitivityResult(
        Reference(
            space.to_parameters(starting_point),
            reference.nse,
            reference.station_metrics,
            reference.error,
        ),
        entries,
        [name for name, entry in entries.items() if entry.max_abs_difference == 0],
        [name for name, entry in entries.items() if entry.error],
    )
