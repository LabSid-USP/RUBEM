"""Rainfall station homogeneity against a regional vector that leaves the station out."""

import contextlib
import csv
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .._paths import PathInput, as_path
from ._io import AtomicOutput, PreprocessingError
from .stations import (
    StationsFormat,
    duplicate_station_coordinates,
    read_stations,
)

progress = logging.getLogger("rubem.progress")

VECTOR_RTOL = 1e-8
# A ratio series whose spread is below this fraction of its mean is constant:
# rescaling the convergence error of the vector would otherwise invent a statistic.
CONSTANT_RTOL = 1e-6
MIN_TEST_YEARS = 10
# The same minimum the regional vector applies to each fitted station.
MIN_SCALE_YEARS = 3

# Critical values of Q/sqrt(n) and R/sqrt(n) by significance level, for the
# sample sizes below and the asymptotic limit (last entry), from Buishand
# (1982, Table 1) as reproduced in open sources. Wijngaard et al. (2003,
# Table IV) confirm the R rows at 1% and 5%.
CRITICAL_SAMPLE_SIZES = (10, 20, 30, 40, 50, 100)
CRITICAL_VALUES = {
    0.1: (
        (1.05, 1.10, 1.12, 1.13, 1.14, 1.17, 1.22),
        (1.21, 1.34, 1.40, 1.42, 1.44, 1.50, 1.62),
    ),
    0.05: (
        (1.14, 1.22, 1.24, 1.26, 1.27, 1.29, 1.36),
        (1.28, 1.43, 1.50, 1.53, 1.55, 1.62, 1.75),
    ),
    0.01: (
        (1.29, 1.42, 1.46, 1.50, 1.52, 1.55, 1.63),
        (1.38, 1.60, 1.70, 1.74, 1.78, 1.86, 2.00),
    ),
}

SUMMARY_COLUMNS = (
    "station",
    "first_year",
    "last_year",
    "years",
    "coefficient",
    "correlation",
    "q",
    "q_critical",
    "r",
    "r_critical",
    "extreme_year",
    "shift",
    "flagged",
    "note",
)
SERIES_COLUMNS = (
    "station",
    "year",
    "months",
    "annual_total",
    "reference_index",
    "reference_stations",
    "expected",
    "ratio",
    "cumulative_observed",
    "cumulative_expected",
    "cumulative_deviation",
)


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
    # Hiez normalizes the regional indices to unit mode (p. 158). The zero of
    # a dry year carries no scale; leaving it out keeps a few such years from
    # driving the mode of a skewed vector to zero or below.
    scale = _sample_mode(indices[indices > 0], "the regional vector")
    return indices / scale, coefficients * scale


def _varies(series, relative_resolution):
    return np.ptp(series) > relative_resolution * series.max()


def critical_values(years: int, significance: float = 0.01) -> tuple[float, float] | None:
    """Return the critical values of ``Q/sqrt(n)`` and ``R/sqrt(n)`` for ``years`` test years.

    The table of Buishand (1982) is interpolated linearly in ``1/sqrt(n)``,
    with ``1/sqrt(n) = 0`` for the asymptotic row. Below ten years the table
    gives no value and this returns ``None``.
    """
    if significance not in CRITICAL_VALUES:
        raise PreprocessingError(
            f"The significance level must be one of {', '.join(map(str, CRITICAL_VALUES))}."
        )
    if years < MIN_TEST_YEARS:
        return None
    # The finite-sample departure from the asymptotic value shrinks roughly as
    # 1/sqrt(n); np.interp needs increasing abscissae, hence the reversed rows.
    knots = [0.0, *(1 / math.sqrt(size) for size in reversed(CRITICAL_SAMPLE_SIZES))]
    q_row, r_row = CRITICAL_VALUES[significance]
    return tuple(float(np.interp(1 / math.sqrt(years), knots, row[::-1])) for row in (q_row, r_row))


def cumulative_deviations(series: np.ndarray) -> np.ndarray | None:
    """Return the rescaled adjusted partial sums ``S**_k``, ``k = 1..n``, of a series.

    ``S**_k`` sums the deviations from the series mean up to ``k`` and divides
    by ``s * sqrt(n)``, where ``s`` is the standard deviation with denominator
    ``n`` (Leander and Buishand, 2004, p. 7), so ``S**_n`` is zero. An empty
    series, or one whose spread does not exceed ``CONSTANT_RTOL`` of its
    mean, has no resolvable deviation and returns ``None``.
    """
    series = np.asarray(series, dtype=float)
    if not len(series):
        return None
    centered = series - series.mean()
    spread = math.sqrt(np.mean(centered**2))
    if spread <= CONSTANT_RTOL * abs(series.mean()):
        return None
    deviations = np.cumsum(centered) / (spread * math.sqrt(len(series)))
    deviations[-1] = 0.0
    return deviations


@dataclass
class _StationTest:
    """One station compared with the regional vector fitted without it."""

    reference: np.ndarray
    reference_stations: np.ndarray
    expected: np.ndarray
    coefficient: float | None = None
    correlation: float | None = None
    tested: np.ndarray | None = None
    deviations: np.ndarray | None = None
    q: float | None = None
    r: float | None = None
    critical: tuple[float, float] | None = None
    extreme_year: int | None = None
    shift: float | None = None
    note: str = ""

    @property
    def flagged(self) -> bool | None:
        if self.critical is None:
            return None
        if self.q is None:
            return False
        return bool(self.q > self.critical[0] or self.r > self.critical[1])


def _correlation(observed, reference):
    paired = np.isfinite(observed) & np.isfinite(reference)
    observed, reference = observed[paired], reference[paired]
    # Iterative estimates carry convergence error in addition to roundoff.
    if (
        len(observed) >= 2
        and _varies(observed, 8 * np.finfo(float).eps)
        and _varies(reference, 10 * VECTOR_RTOL)
    ):
        return float(np.corrcoef(observed / observed.max(), reference / reference.max())[0, 1])
    return None


def _test_station(totals, years, ids, col, significance, excluded=()):
    """Test one station against the regional vector of the other stations.

    The reference never uses the tested station or the ``excluded`` columns.
    """
    others = totals.copy()
    others[:, [col, *excluded]] = np.nan
    observed = totals[:, col]
    blank = np.full(len(years), np.nan)
    try:
        reference, scales = _regional_vector(others, years, ids)
    except (PreprocessingError, FloatingPointError) as error:
        # A fit that diverges past the float range fails this station only.
        reason = (
            error
            if isinstance(error, PreprocessingError)
            else "Regional vector diverged; review the station grouping."
        )
        return _StationTest(
            blank,
            np.isfinite(others).sum(axis=1),
            blank,
            note=f"No reference without this station: {reason}",
        )
    # Count only the stations the fit kept: a record too short to enter it
    # leaves the reference unchanged.
    members = np.isfinite(others[:, np.isfinite(scales)]).sum(axis=1)
    result = _StationTest(reference, members, blank)
    result.tested = np.isfinite(observed) & np.isfinite(reference) & (reference > 0)
    result.correlation = _correlation(observed[result.tested], reference[result.tested])
    count = int(result.tested.sum())
    shortfall = (
        f"{count} years pair the station with a positive reference; the test needs {MIN_TEST_YEARS}"
    )
    if count < MIN_SCALE_YEARS:
        result.note = f"{shortfall} and the station scale {MIN_SCALE_YEARS}."
        return result
    ratios = observed[result.tested] / reference[result.tested]
    notes = []
    try:
        coefficient = _sample_mode(ratios, f"station {ids[col]}")
    except PreprocessingError as error:
        # A record with a large break can skew its ratios until the modal
        # scale is not positive; the statistics do not depend on that scale,
        # and the largest ratio keeps extreme depths within the float range.
        notes.append(str(error))
        ratios = ratios / ratios.max()
    else:
        if coefficient <= 0:
            result.note = "The station has no positive rainfall to scale against the reference."
            return result
        # A record too short for the test still gets its double mass curve.
        result.coefficient = coefficient
        result.expected = coefficient * reference
        ratios = ratios / coefficient
    if count < MIN_TEST_YEARS:
        result.note = " ".join([*notes, f"{shortfall}."])
        return result
    result.critical = critical_values(count, significance)
    result.deviations = cumulative_deviations(ratios)
    if result.deviations is None:
        notes.append("The ratio to the reference is constant; there is no break to test.")
        result.note = " ".join(notes)
        return result
    absolute = np.abs(result.deviations)
    result.q = float(absolute.max())
    result.r = float(result.deviations.max() - result.deviations.min())
    # In a single-shift model the extreme is the last year before the change.
    extreme = int(np.argmax(absolute))
    result.extreme_year = int(years[result.tested][extreme])
    before = ratios[: extreme + 1].mean()
    if before > 0:
        result.shift = float(ratios[extreme + 1 :].mean() / before - 1)
    else:
        notes.append(
            "The mean ratio up to the extreme year is zero, so the relative shift is undefined."
        )
    result.note = " ".join(notes)
    return result


def _optional(value):
    return value if value is not None and np.isfinite(value) else None


def _write_series(handle, ids, years, months, totals, tests):
    writer = csv.writer(handle)
    writer.writerow(SERIES_COLUMNS)
    for col, (station, test) in enumerate(zip(ids, tests)):
        observed = totals[:, col]
        paired = np.isfinite(observed) & np.isfinite(test.expected)
        deviations = np.full(len(years), np.nan)
        if test.deviations is not None:
            deviations[test.tested] = test.deviations
        cumulative_observed = np.where(paired, np.cumsum(np.where(paired, observed, 0)), np.nan)
        cumulative_expected = np.where(
            paired, np.cumsum(np.where(paired, test.expected, 0)), np.nan
        )
        for row, year in enumerate(years):
            expected = test.expected[row]
            ratio = observed[row] / expected if paired[row] and expected > 0 else None
            writer.writerow(
                (
                    station,
                    year,
                    months[row, col],
                    _optional(observed[row]),
                    _optional(test.reference[row]),
                    test.reference_stations[row],
                    _optional(expected),
                    ratio,
                    _optional(cumulative_observed[row]),
                    _optional(cumulative_expected[row]),
                    _optional(deviations[row]),
                )
            )


def _write_summary(handle, ids, years, tests):
    writer = csv.writer(handle)
    writer.writerow(SUMMARY_COLUMNS)
    for station, test in zip(ids, tests):
        tested_years = years[test.tested] if test.tested is not None else years[:0]
        writer.writerow(
            (
                station,
                tested_years.min() if len(tested_years) else None,
                tested_years.max() if len(tested_years) else None,
                len(tested_years),
                test.coefficient,
                test.correlation,
                test.q,
                test.critical[0] if test.critical else None,
                test.r,
                test.critical[1] if test.critical else None,
                test.extreme_year,
                test.shift,
                test.flagged,
                test.note or None,
            )
        )


def _report_path(path: PathInput) -> Path:
    """Return a report destination with its folder resolved, as it will be written.

    Writing creates the missing folders of the path as spelled, so a ``..``
    after a missing folder (``summary.csv/../series.csv``) would otherwise
    create that folder; the checks and the writer use this one spelling.
    """
    path = as_path(path)
    if path.name in ("", ".", ".."):
        raise PreprocessingError(f"A report needs a file name: {path}.")
    return path.parent.resolve() / path.name


def _nearest_existing(path: Path) -> Path | None:
    """Return the closest ancestor of an absolute ``path`` that exists, if any."""
    return next((parent for parent in path.parents if parent.exists()), None)


def _overlap(first: Path, second: Path) -> bool:
    """Whether two paths name the same file or one would have to contain the other."""
    first_resolved, second_resolved = first.resolve(), second.resolve()
    return (
        first_resolved == second_resolved
        or first_resolved in second_resolved.parents
        or second_resolved in first_resolved.parents
        or (first.exists() and second.exists() and first.samefile(second))
    )


def check_stations(
    stations: PathInput,
    output: PathInput,
    *,
    start_year: int,
    series: PathInput | None = None,
    start_month: int = 1,
    year_start_month: int = 1,
    min_months: int = 12,
    stations_format: str = "matrix",
    delimiter: str = ";",
    significance: float = 0.01,
    exclude_from_reference: str | Sequence[str] = (),
) -> Path:
    """Test the homogeneity of monthly rainfall stations from one homogeneous region.

    Each station is compared with the regional vector (Hiez, 1977) fitted on
    the other stations, and the cumulative deviations of its annual ratio to
    that reference give the statistics Q and R of Buishand (1982). The
    summary CSV ``output`` has one row per station. The optional ``series``
    CSV has one row per station and year with the double mass and cumulative
    deviation columns. Stations in ``exclude_from_reference``, one station ID
    or a sequence of them, are still tested but take no part in the reference
    of any station.

    :returns: The path of the summary CSV.
    :raises PreprocessingError: If the options or the station data are invalid,
        or if no station can be tested.
    """
    source = as_path(stations)
    reports = (
        [_report_path(output)] if series is None else [_report_path(output), _report_path(series)]
    )
    paths = [source, *reports]
    if any(_overlap(a, b) for i, a in enumerate(paths) for b in paths[i + 1 :]):
        raise PreprocessingError(
            "The summary, the series and the station file must be different files, "
            "and neither report may be inside another of them."
        )
    directories = [str(report) for report in reports if report.is_dir()]
    if directories:
        raise PreprocessingError(f"A report cannot replace a directory: {', '.join(directories)}.")
    # A drive that is not mounted has no existing ancestor; writing reports it.
    folders = [_nearest_existing(report) for report in reports]
    files = sorted(
        {str(folder) for folder in folders if folder is not None and not folder.is_dir()}
    )
    if files:
        raise PreprocessingError(f"A report cannot be written inside a file: {', '.join(files)}.")
    if not (1 <= start_year <= 9999 and 1 <= start_month <= 12 and 1 <= year_start_month <= 12):
        raise PreprocessingError("Supply a valid start year and start months.")
    if not 1 <= min_months <= 12:
        raise PreprocessingError("min_months must be between 1 and 12.")
    critical_values(MIN_TEST_YEARS, significance)
    if len(delimiter) != 1:
        raise PreprocessingError("The delimiter must be a single character.")
    data = read_stations(source, StationsFormat(stations_format), delimiter, allow_missing=True)
    duplicates = duplicate_station_coordinates(data)
    if duplicates:
        raise PreprocessingError(duplicates)
    if isinstance(exclude_from_reference, str):
        # A bare ID would otherwise be read as one station per character.
        exclude_from_reference = (exclude_from_reference,)
    unknown = sorted(set(exclude_from_reference) - set(data.ids))
    if unknown:
        raise PreprocessingError(
            f"Unknown stations to exclude from the reference: {', '.join(unknown)}."
        )
    excluded = [data.ids.index(station) for station in dict.fromkeys(exclude_from_reference)]
    if (data.values < 0).any():
        raise PreprocessingError(
            "Monthly rainfall must be nonnegative. Use blanks for missing values."
        )
    try:
        # The cumulative columns of the series are sums too, so writing stays
        # inside the numerical checks and an overflow replaces no report.
        with np.errstate(over="raise", divide="raise", invalid="raise"):
            years, months, totals = _annual_totals(
                data.values, start_year, start_month, year_start_month, min_months
            )
            tests = [
                _test_station(totals, years, data.ids, col, significance, excluded)
                for col in range(totals.shape[1])
            ]
            tested = [test for test in tests if test.critical is not None]
            if not tested:
                reasons = "; ".join(
                    f"{station}: {test.note}" for station, test in zip(data.ids, tests)
                )
                raise PreprocessingError(
                    "No station could be tested. Each test needs a regional vector fitted on at "
                    f"least four other stations and {MIN_TEST_YEARS} years with a positive "
                    f"reference ({reasons})"
                )
            with contextlib.ExitStack() as stack:
                # Both reports replace their destinations only after both are written.
                summary = stack.enter_context(AtomicOutput(reports[0]))
                if series is not None:
                    series_temp = stack.enter_context(AtomicOutput(reports[1]))
                    with series_temp.open("w", newline="", encoding="utf-8") as handle:
                        _write_series(handle, data.ids, years, months, totals, tests)
                with summary.open("w", newline="", encoding="utf-8") as handle:
                    _write_summary(handle, data.ids, years, tests)
    except FloatingPointError as error:
        raise PreprocessingError(
            "Rainfall values exceed the numerical range of the analysis."
        ) from error
    flagged = [
        f"{station} (extreme {test.extreme_year})"
        for station, test in zip(data.ids, tests)
        if test.flagged
    ]
    progress.info(
        "Tested %d of %d stations at the %g%% level per statistic; flagged %d%s.",
        len(tested),
        len(tests),
        100 * significance,
        len(flagged),
        f": {', '.join(flagged)}" if flagged else "",
    )
    return reports[0]
