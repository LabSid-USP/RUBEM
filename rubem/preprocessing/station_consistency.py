"""Regional rainfall indices and station-by-station double mass diagnostics."""

import csv
import logging
import math
from pathlib import Path

import numpy as np

from .._paths import PathInput, as_path
from ._io import AtomicOutput, PreprocessingError
from .kriging_series import (
    StationsFormat,
    _duplicate_station_coordinates,
    read_stations,
)

progress = logging.getLogger("rubem.progress")

VECTOR_RTOL = 1e-8


def _annual_totals(values, start_year, start_month, year_start_month, min_months):
    """Sum only observed months; label a water year by the year it starts."""
    labels = start_year + (np.arange(len(values)) + start_month - year_start_month) // 12
    if not len(labels) or labels[0] < 1 or labels[-1] > 9999:
        raise PreprocessingError("The station series must span reporting years within 1 to 9999.")
    years, starts = np.unique(labels, return_index=True)
    months = np.add.reduceat(np.isfinite(values).astype(int), starts, axis=0)
    totals = np.add.reduceat(np.nan_to_num(values), starts, axis=0)
    totals[months < min_months] = np.nan
    return years, months, totals


def _sample_mode(sample, label):
    """Hiez (1977), section 3.5.3, eq. 27; K2 and K3 are empirical cumulants."""
    sample = sample[np.isfinite(sample)]
    # Scale before taking moments; ratios on either axis can have arbitrary units.
    scale = sample.max()
    if scale == 0:
        return 0.0
    scaled = sample / scale
    mean = scaled.mean()
    deviation = scaled.std()
    if deviation <= np.finfo(float).eps * mean:
        return mean * scale
    skew = np.mean(((scaled - mean) / deviation) ** 3)
    square = skew**2
    correction = (
        -0.7419638
        * skew
        * math.sqrt((square + 4.2974046) / (square * (square + 11.3272386) + 9.4630567))
    )
    mode = (mean + deviation * correction) * scale
    if mode <= 0:
        raise PreprocessingError(
            f"Nonpositive modal rainfall estimate for {label}; review extreme values or the station grouping."
        )
    return mode


def _fit_support(totals):
    """Require overlap on both axes and a common identifiable rainfall scale."""
    support = np.isfinite(totals)
    positive = totals > 0
    while True:
        wet = support & positive
        cols = (support.sum(axis=0) >= 3) & wet.any(axis=0)
        rows = (support.sum(axis=1) >= 3) & wet.any(axis=1)
        keep = support & cols & rows[:, None]
        if np.array_equal(keep, support):
            break
        support = keep
    rows, cols = support.any(axis=1), support.any(axis=0)
    if cols.sum() < 4:
        raise PreprocessingError(
            "The regional vector needs at least four stations, with three observations per fitted station and year."
        )
    return rows, cols


def _initial_indices(annual):
    """Put staggered records on one scale using their overlapping positive years."""
    positive = annual > 0
    if positive.all():
        return np.ones(len(annual))
    # Start with the year linking the most gauges. Expand only along positive
    # observations: a common zero carries no information about relative scale.
    index = np.full(len(annual), np.nan)
    index[np.argmax(positive.sum(axis=1))] = 1
    while np.isnan(index).any():
        known = np.isfinite(index)
        cols = positive[known].any(axis=0)
        new = ~known & positive[:, cols].any(axis=1)
        if not new.any():
            raise PreprocessingError(
                "Station records form disconnected networks; check each network separately."
            )
        wet = np.where(positive[:, cols], annual[:, cols], np.nan)
        scales = np.nanmedian(wet[known] / index[known, None], axis=0)
        index[new] = np.nanmedian(wet[new] / scales, axis=1)
    return index


def _regional_vector(totals, years, station_ids):
    """Alternate station and year modal ratios in the observed year-by-station matrix."""
    rows, cols = _fit_support(totals)
    annual = totals[np.ix_(rows, cols)]
    station_labels = [f"station {s}" for s in np.asarray(station_ids)[cols]]
    year_labels = [f"year {y}" for y in years[rows]]
    index = _initial_indices(annual)
    previous = np.zeros(annual.shape[1])
    for _ in range(200):
        coefficient = np.array(
            [_sample_mode(column / index, label) for column, label in zip(annual.T, station_labels)]
        )
        updated = np.array(
            [_sample_mode(row / coefficient, label) for row, label in zip(annual, year_labels)]
        )
        scale = updated.mean()
        updated /= scale
        coefficient *= scale
        if np.allclose(updated, index, rtol=VECTOR_RTOL, atol=0) and np.allclose(
            coefficient, previous, rtol=VECTOR_RTOL, atol=0
        ):
            break
        index, previous = updated, coefficient
    else:
        raise PreprocessingError("Regional vector did not converge; review the station grouping.")
    indices = np.full(len(totals), np.nan)
    coefficients = np.full(totals.shape[1], np.nan)
    indices[rows], coefficients[cols] = updated, coefficient
    # A region-wide dry year has a known index but cannot estimate a station scale.
    observed = totals[:, cols]
    dry = (np.isfinite(observed).sum(axis=1) >= 3) & ~(observed > 0).any(axis=1)
    indices[dry] = 0
    # Hiez normalizes the regional indices to unit mode (p. 158).
    scale = _sample_mode(indices, "the regional vector")
    return indices / scale, coefficients * scale


def _varies(series, relative_resolution):
    return np.ptp(series) > relative_resolution * series.max()


def _write_report(path, ids, years, months, totals, indices, coefficients, ratio_min, ratio_max):
    flagged_count = 0
    compared_count = 0
    with AtomicOutput(path) as temp, temp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            (
                "station",
                "year",
                "months",
                "annual_total",
                "regional_index",
                "coefficient",
                "correlation",
                "ratio",
                "cumulative_observed",
                "cumulative_expected",
                "flagged",
            )
        )
        for col, station in enumerate(ids):
            annual = totals[:, col]
            coefficient = coefficients[col]
            paired = np.isfinite(annual) & np.isfinite(indices) & np.isfinite(coefficient)
            observed, regional = annual[paired], indices[paired]
            correlation = None
            # Iterative estimates carry convergence error in addition to roundoff.
            if (
                len(observed) >= 2
                and _varies(observed, 8 * np.finfo(float).eps)
                and _varies(regional, 10 * VECTOR_RTOL)
            ):
                correlation = np.corrcoef(observed / observed.max(), regional / regional.max())[
                    0, 1
                ]
            cumulative_observed = cumulative_expected = 0.0
            for row, year in enumerate(years):
                value, index = annual[row], indices[row]
                ratio = flagged = None
                if paired[row]:
                    expected = coefficient * index
                    cumulative_observed += value
                    cumulative_expected += expected
                    if expected > 0:
                        ratio = value / expected
                        flagged = (
                            ratio < ratio_min and not math.isclose(ratio, ratio_min, rel_tol=1e-12)
                        ) or (
                            ratio > ratio_max and not math.isclose(ratio, ratio_max, rel_tol=1e-12)
                        )
                        compared_count += 1
                        flagged_count += int(flagged)
                writer.writerow(
                    (
                        station,
                        year,
                        months[row, col],
                        value if np.isfinite(value) else None,
                        index if np.isfinite(index) else None,
                        coefficient if np.isfinite(coefficient) else None,
                        correlation,
                        ratio,
                        cumulative_observed if paired[row] else None,
                        cumulative_expected if paired[row] else None,
                        flagged,
                    )
                )
    progress.info(
        "%d stations, %d years: flagged %d of %d station-year ratios (%d unavailable).",
        len(ids),
        len(years),
        flagged_count,
        compared_count,
        len(ids) * len(years) - compared_count,
    )


def check_stations(
    stations: PathInput,
    output: PathInput,
    *,
    start_year: int,
    start_month: int = 1,
    year_start_month: int = 1,
    min_months: int = 12,
    stations_format: str = "matrix",
    delimiter: str = ";",
    ratio_min: float = 0.8,
    ratio_max: float = 1.2,
) -> Path:
    """Write a diagnostic CSV for monthly rainfall from a homogeneous region."""
    source, target = as_path(stations), as_path(output)
    if source.resolve() == target.resolve() or (target.exists() and source.samefile(target)):
        raise PreprocessingError("The report and station file must be different files.")
    if not (1 <= start_year <= 9999 and 1 <= start_month <= 12 and 1 <= year_start_month <= 12):
        raise PreprocessingError("Supply a valid start year and start months.")
    if not 1 <= min_months <= 12:
        raise PreprocessingError("min_months must be between 1 and 12.")
    if not (0 <= ratio_min <= ratio_max and math.isfinite(ratio_max)):
        raise PreprocessingError(
            "Ratio bounds must be finite, nonnegative and in increasing order."
        )
    if len(delimiter) != 1:
        raise PreprocessingError("The delimiter must be a single character.")
    data = read_stations(source, StationsFormat(stations_format), delimiter, allow_missing=True)
    duplicates = _duplicate_station_coordinates(data)
    if duplicates:
        raise PreprocessingError(duplicates)
    if (data.values < 0).any():
        raise PreprocessingError(
            "Monthly rainfall must be nonnegative. Use blanks for missing values."
        )
    try:
        with np.errstate(over="raise", divide="raise", invalid="raise"):
            years, months, totals = _annual_totals(
                data.values, start_year, start_month, year_start_month, min_months
            )
            indices, coefficients = _regional_vector(totals, years, data.ids)
            _write_report(
                target, data.ids, years, months, totals, indices, coefficients, ratio_min, ratio_max
            )
    except FloatingPointError as error:
        raise PreprocessingError(
            "Rainfall values exceed the numerical range of the analysis."
        ) from error
    return target
