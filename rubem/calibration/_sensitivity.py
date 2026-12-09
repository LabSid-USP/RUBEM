"""Compare one-at-a-time perturbations with the reference simulation."""

import logging
from collections.abc import Callable
from concurrent.futures import Executor
from dataclasses import dataclass
from itertools import repeat

import numpy as np

from ._worker import SensitivityEvaluation
from .objective import compare_sensitivity
from .parameters import DecisionSpace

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


def measure_sensitivity(
    pool: Executor,
    evaluate: Callable[[np.ndarray], SensitivityEvaluation],
    space: DecisionSpace,
    starting_point: np.ndarray,
    preparation_error: str | None = None,
) -> SensitivityResult:
    """Submit all admissible runs before waiting for the reference."""
    moves = [space.sensitivity_move(starting_point, i) for i in range(space.dimension)]
    if preparation_error is None:
        vectors = [starting_point, *(move for move in moves if move is not None)]
        runs = pool.map(evaluate, vectors)
    else:
        runs = repeat(SensitivityEvaluation(None, {}, None, preparation_error))
    reference = next(runs)
    if reference.error:
        progress.warning("Sensitivity reference failed: %s", reference.error)

    entries = {}
    for i, name in enumerate(space.free_names):
        move = moves[i]
        moved = next(runs) if move is not None else None
        error = moved.error if moved else "No admissible single-parameter move."
        if not error and reference.error:
            error = f"Cannot compare with the failed reference: {reference.error}"
        absolute = relative = None
        if not error:
            assert reference.series is not None and moved is not None and moved.series is not None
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
