"""The calibration objective: an efficiency over the sample stations.

The module reads the observed and the simulated time series, masks the values
that stand for a missing observation, computes the goodness of fit of each
station and turns the mean of the selected efficiency into the objective the
optimizer minimizes. The selected efficiency is the Nash-Sutcliffe efficiency
unless the caller asks for the Kling-Gupta efficiency or its modified form.
That same sample is what a sensitivity check compares between two simulations.

Nothing here imports SciPy: the efficiency, the remaining statistics and the
objective are evaluated with NumPy alone.
"""

import csv
import logging
import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from .._paths import PathInput, as_path
from . import Efficiency

logger = logging.getLogger(__name__)

MISSING_VALUES = (-9999.0,)
"""Values written by the model and by the usual observation tables for a gap.

``-9999`` is the one the model writes, and it is negative, so the sign rule of
:func:`valid_mask` would drop it on its own; it is named here because a table
that writes it is saying "gap" and not "an implausible discharge".
"""

PCRASTER_MISSING = 1e31
"""The PCRaster missing value.

Written as ``Float32`` it does not round-trip exactly (``float(np.float32(1e31))``
is ``9.999999...e30``), so the mask rejects everything at or above ``1e30``
instead of comparing with this constant: no streamflow or runoff of a real
basin comes anywhere near that magnitude.
"""

_MISSING_THRESHOLD = 1e30

INADMISSIBLE_OBJECTIVE = 1.0e30
"""The objective of a candidate that is not run.

The worst objective a run can produce is bounded by the efficiencies it can
reach: an NSE of -100, already an absurd simulation, gives
``1000 * (100 * 101) ** 2``, about ``1.0e11``. ``1.0e30`` is far above any such
value, so an inadmissible or failed candidate is always ranked behind every
candidate that was actually evaluated. It is finite so that it sorts, is
written to JSON and lands in the table of evaluations like any other objective.
"""


def valid_mask(values: np.ndarray) -> np.ndarray:
    """Return the mask of the values that count as an observation.

    A value counts when it is finite, is not negative, is not one of
    :data:`MISSING_VALUES` and is below ``1e30``, which covers the PCRaster
    missing value in any of its round-trips.

    Every quantity the two series carry is a flux or a storage and cannot be
    negative, so a negative entry is not a measurement: the observation tables
    of the sample stations write the gaps of a gauge as ``-9999``, as ``-1`` or
    as another negative marker of their own, and the mask drops all of them
    alike. Zero is a value, not a gap: a station may well record no flow.

    :param values: Values of one station, in step order.
    :type values: numpy.ndarray

    :return: A boolean array of the shape of ``values``.
    :rtype: numpy.ndarray
    """
    array = np.asarray(values, dtype=np.float64)
    mask = np.isfinite(array) & (array < _MISSING_THRESHOLD) & (array >= 0.0)
    for missing in MISSING_VALUES:
        mask &= array != missing
    return mask


def _as_pair(simulated: np.ndarray, observed: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return the two series as ``float64`` arrays of one shape.

    :raises ValueError: If the two series do not have the same length.
    """
    simulated = np.asarray(simulated, dtype=np.float64)
    observed = np.asarray(observed, dtype=np.float64)
    if simulated.shape != observed.shape:
        raise ValueError(
            "The simulated and the observed series must have the same shape, got "
            f"{simulated.shape} and {observed.shape}."
        )
    return simulated, observed


def nash_sutcliffe(simulated: np.ndarray, observed: np.ndarray) -> float | None:
    """Return the Nash-Sutcliffe efficiency of one station, or ``None``.

    The efficiency is computed over the pairs whose two members are valid, from
    its definition::

        NSE = 1 - sum((simulated - observed) ** 2) / sum((observed - mean(observed)) ** 2)

    Both sums run over the same pairs, and the mean is the mean of the observed
    values of those pairs: a step dropped because the simulation has no value
    for it is dropped from the mean as well, so that the numerator and the
    denominator always describe the same sample.

    :param simulated: Simulated values, in step order.
    :type simulated: numpy.ndarray

    :param observed: Observed values, aligned with ``simulated``.
    :type observed: numpy.ndarray

    :return: The efficiency, or ``None`` when fewer than two pairs are valid or
        when the valid observed values are all equal, which leaves the
        denominator at zero and the efficiency undefined.
    :rtype: float | None

    :raises ValueError: If the two series do not have the same length.
    """
    simulated, observed = _as_pair(simulated, observed)
    mask = valid_mask(simulated) & valid_mask(observed)
    if int(np.count_nonzero(mask)) < 2:
        return None

    simulated_valid = simulated[mask]
    observed_valid = observed[mask]
    # The zero-variance guard: a station whose observations are all equal has no
    # variability for the efficiency to explain. Constancy is tested on the
    # values themselves, since the sum of the squared deviations of a constant
    # series is only approximately zero in floating point.
    if np.all(observed_valid == observed_valid[0]):
        return None

    residuals = float(np.sum((simulated_valid - observed_valid) ** 2))
    variability = float(np.sum((observed_valid - np.mean(observed_valid)) ** 2))
    # Equal observations are already refused above. A denominator that
    # underflows to zero is the same undefined efficiency, not an infinity.
    if variability == 0.0 or not np.isfinite(variability) or not np.isfinite(residuals):
        return None
    efficiency = 1.0 - residuals / variability
    if not np.isfinite(efficiency):
        return None
    return efficiency


@dataclass(frozen=True)
class StationMetrics:
    """The goodness of fit of one station over the pairs both series have.

    Every field but :attr:`pairs` is ``None`` where the statistic is not
    defined: a mean, a root mean squared error and :attr:`beta` need one pair,
    a standard deviation with ``ddof=1`` and an efficiency need two, and a
    correlation and an efficiency need the series they divide by to vary. A
    ratio is also ``None`` when its denominator is zero or its quotient is not
    finite.

    :param pairs: Number of time steps at which both series carry a value the
        mask of :func:`valid_mask` accepts.
    :type pairs: int

    :param mean_observed: Mean of the observed values of those pairs.
    :type mean_observed: float | None

    :param std_observed: Standard deviation of the observed values of those
        pairs, with one degree of freedom (``ddof=1``).
    :type std_observed: float | None

    :param mean_simulated: Mean of the simulated values of those pairs.
    :type mean_simulated: float | None

    :param std_simulated: Standard deviation of the simulated values of those
        pairs, with one degree of freedom (``ddof=1``).
    :type std_simulated: float | None

    :param r: Pearson correlation coefficient of the two series over those
        pairs, ``None`` when either of them is constant.
    :type r: float | None

    :param rmse: Root mean squared error over those pairs.
    :type rmse: float | None

    :param nse: Nash-Sutcliffe efficiency, as :func:`nash_sutcliffe` defines it.
    :type nse: float | None

    :param kge: Kling-Gupta efficiency, as :func:`kling_gupta` defines it with
        ``modified=False``.
    :type kge: float | None

    :param kge_prime: Modified Kling-Gupta efficiency, as :func:`kling_gupta`
        defines it with ``modified=True``.
    :type kge_prime: float | None

    :param alpha: Ratio of the sample standard deviations, ``std_simulated /
        std_observed``. ``None`` when the observations do not vary or the ratio
        is not finite.
    :type alpha: float | None

    :param beta: Ratio of the means, ``mean_simulated / mean_observed``.
        ``None`` when the observed mean is zero or the ratio is not finite.
    :type beta: float | None

    :param gamma: Ratio of the coefficients of variation,
        ``(std_simulated / mean_simulated) / (std_observed / mean_observed)``.
        ``None`` when a mean is zero, the observations do not vary, or the
        ratio is not finite.
    :type gamma: float | None
    """

    pairs: int
    mean_observed: float | None
    std_observed: float | None
    mean_simulated: float | None
    std_simulated: float | None
    r: float | None
    rmse: float | None
    nse: float | None
    kge: float | None = None
    kge_prime: float | None = None
    alpha: float | None = None
    beta: float | None = None
    gamma: float | None = None

    def with_kge(self) -> "StationMetrics":
        """Derive both KGE scores from the same paired statistics, including saved records."""
        beta = _ratio(self.mean_simulated, self.mean_observed)
        # A constant observation can have a tiny rounded SD. Its NSE is undefined.
        # Correlation still establishes variation if the NSE residual ratio overflowed.
        varying_observed = self.nse is not None or self.r is not None
        alpha = _ratio(self.std_simulated, self.std_observed) if varying_observed else None
        gamma = _ratio(alpha, beta)
        return replace(
            self,
            alpha=alpha,
            beta=beta,
            gamma=gamma,
            kge=_kge_score(self.r, alpha, beta),
            kge_prime=_kge_score(self.r, gamma, beta),
        )


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator == 0:
        return None
    value = numerator / denominator
    return value if math.isfinite(value) else None


def _kge_score(r: float | None, variability: float | None, bias: float | None) -> float | None:
    if r is None or variability is None or bias is None:
        return None
    value = 1.0 - math.hypot(r - 1.0, variability - 1.0, bias - 1.0)
    return value if math.isfinite(value) else None


def station_metrics(simulated: np.ndarray, observed: np.ndarray) -> StationMetrics:
    """Return the goodness of fit of one station.

    Every statistic is computed over the pairs whose two members pass
    :func:`valid_mask`, the same sample :func:`nash_sutcliffe` and
    :func:`kling_gupta` use, so the efficiencies and the statistics that
    explain them always describe one sample.

    :param simulated: Simulated values, in step order.
    :type simulated: numpy.ndarray

    :param observed: Observed values, aligned with ``simulated``.
    :type observed: numpy.ndarray

    :return: The statistics of the station.
    :rtype: StationMetrics

    :raises ValueError: If the two series do not have the same length.
    """
    simulated, observed = _as_pair(simulated, observed)
    mask = valid_mask(simulated) & valid_mask(observed)
    pairs = int(np.count_nonzero(mask))
    if pairs == 0:
        return StationMetrics(0, None, None, None, None, None, None, None)

    simulated_valid = simulated[mask]
    observed_valid = observed[mask]
    mean_simulated = float(np.mean(simulated_valid))
    mean_observed = float(np.mean(observed_valid))
    rmse = float(np.sqrt(np.mean((simulated_valid - observed_valid) ** 2)))
    if pairs < 2:
        return StationMetrics(
            pairs, mean_observed, None, mean_simulated, None, None, rmse, None
        ).with_kge()

    return StationMetrics(
        pairs=pairs,
        mean_observed=mean_observed,
        std_observed=float(np.std(observed_valid, ddof=1)),
        mean_simulated=mean_simulated,
        std_simulated=float(np.std(simulated_valid, ddof=1)),
        r=_correlation(simulated_valid, observed_valid),
        rmse=rmse,
        nse=nash_sutcliffe(simulated_valid, observed_valid),
    ).with_kge()


def _correlation(simulated: np.ndarray, observed: np.ndarray) -> float | None:
    """Return the Pearson correlation of two samples, or ``None``.

    The coefficient is undefined when either sample is constant, which leaves
    its own spread at zero and the quotient without a denominator. Constancy is
    tested on the values themselves, since the sum of the squared deviations of
    a constant sample is only approximately zero in floating point.
    """
    if np.all(simulated == simulated[0]) or np.all(observed == observed[0]):
        return None
    simulated_deviations = simulated - np.mean(simulated)
    observed_deviations = observed - np.mean(observed)
    # Correlation is scale invariant. Normalize before squaring so two small
    # but varying fluxes do not underflow when their sums of squares multiply.
    simulated_deviations /= np.max(np.abs(simulated_deviations))
    observed_deviations /= np.max(np.abs(observed_deviations))
    spread = math.sqrt(float(np.sum(simulated_deviations**2) * np.sum(observed_deviations**2)))
    return float(np.clip(np.sum(simulated_deviations * observed_deviations) / spread, -1.0, 1.0))


def kling_gupta(
    simulated: np.ndarray, observed: np.ndarray, modified: bool = False
) -> float | None:
    """Return the Kling-Gupta efficiency of one station, or ``None``.

    The efficiency is computed over the pairs whose two members are valid::

        KGE = 1 - sqrt((r - 1)^2 + (alpha - 1)^2 + (beta - 1)^2)

    with the Pearson ``r`` of those pairs, ``alpha = sd_sim / sd_obs`` and
    ``beta = mean_sim / mean_obs`` (Gupta et al., 2009). The standard deviations
    are the sample ones (``ddof=1``); their ratio does not depend on that
    choice. ``modified=True`` returns the form of Kling et al. (2012), which
    replaces ``alpha`` with the ratio of the coefficients of variation::

        gamma = (sd_sim / mean_sim) / (sd_obs / mean_obs)

    :param simulated: Simulated values, in step order.
    :type simulated: numpy.ndarray

    :param observed: Observed values, aligned with ``simulated``.
    :type observed: numpy.ndarray

    :param modified: Return KGE' instead of KGE, defaults to ``False``.
    :type modified: bool, optional

    :return: The efficiency, or ``None`` when fewer than two pairs are valid,
        when the valid observations do not vary, when their mean is zero, when
        the correlation is undefined, or when a ratio the form divides by is
        undefined. A constant simulation leaves the correlation undefined, so
        both forms are ``None`` there too.
    :rtype: float | None

    :raises ValueError: If the two series do not have the same length.
    """
    metrics = station_metrics(simulated, observed)
    return metrics.kge_prime if modified else metrics.kge


def objective(nse: float) -> float:
    """Return the objective value of an efficiency, ``1000 (100 (1 - E))^2``.

    The objective is zero for a perfect simulation and grows quadratically as
    the efficiency falls, which is what the differential evolution minimizes.
    NSE, KGE and KGE' all have their optimum at 1, so the same expression takes
    whichever of them the calibration selected.

    :param nse: The selected efficiency of the candidate, the mean over the
        selected stations.
    :type nse: float

    :return: The objective value.
    :rtype: float
    """
    return 1000.0 * (100.0 * (1.0 - nse)) ** 2


@dataclass(frozen=True)
class Series:
    """A time series table: the steps and the values of each station.

    :param steps: The time steps, one entry per row, as integers.
    :type steps: numpy.ndarray

    :param stations: Station id to the values of that station, as ``float64``
        arrays aligned with :attr:`steps`.
    :type stations: dict[str, numpy.ndarray]
    """

    steps: np.ndarray
    stations: dict[str, np.ndarray]


def _as_value(token: str) -> float:
    """Return ``token`` as a float, or ``NaN`` when it is empty or not a number.

    An entry a table leaves empty or writes in a form that is not a number is a
    gap; it becomes ``NaN`` and the mask drops it, as it drops the gaps written
    as ``-9999`` or as the PCRaster missing value.
    """
    try:
        return float(token)
    except ValueError:
        return float("nan")


def _as_step(token: str, path: Path, number: int) -> int:
    """Return the time step written in the first column of a row.

    :raises ValueError: If the token is not a number, naming the file and the
        row, since a table whose first column is a date or a label is a common
        mistake and the bare conversion error does not say where it came from.
    """
    try:
        return int(float(token))
    except ValueError:
        raise ValueError(
            f"Row {number} of the time series file {path} does not start with a time "
            f"step: {token!r} is not a number."
        ) from None


def _build(ids: list[str], steps: list[int], rows: list[list[str]], path: Path) -> Series:
    """Assemble a :class:`Series` from the parsed header, steps and value rows."""
    duplicated = sorted({station for station in ids if ids.count(station) > 1})
    if duplicated:
        raise ValueError(
            f"The time series file {path} has repeated station ids: {', '.join(duplicated)}."
        )
    if not ids:
        raise ValueError(f"The time series file {path} has no station column.")
    if not rows:
        raise ValueError(f"The time series file {path} has no data rows.")

    values = np.array(
        [[_as_value(token) for token in row] for row in rows],
        dtype=np.float64,
    )
    return Series(
        steps=np.asarray(steps, dtype=np.int64),
        stations={station: values[:, column] for column, station in enumerate(ids)},
    )


_ENCODING = "utf-8-sig"
"""The encoding both readers open a time series file with.

It is UTF-8 with the byte order mark removed when the file carries one. The
mark is invisible and belongs to no cell, but it is written at the start of the
first line: left in place it becomes part of the first header cell, where it
turns the time step of a header-less table into a word and hides the refusal
that :func:`_check_csv_header` owes the reader.
"""

_LAYOUTS = (
    "a time series file is either the table the model writes, whose first line is the "
    "header '0;<id>;<id>...' and whose every further line is one time step, or a PCRaster "
    "time series, whose header is a title line, the number of columns, and one line per "
    "column name starting with the time step column"
)
"""The two layouts a time series file is read in, named by every refusal of a header."""


def _read_csv(path: Path) -> Series:
    """Read the CSV layout of the model's time series tables.

    The separator is ``;``, the header is ``0;<id>;<id>...`` and every row
    carries the time step in the first column and one value per station.

    :raises ValueError: If the first record is a row of values instead of a
        header, which would otherwise read the first time step as the station
        ids and lose it from the series.
    """
    with path.open(encoding=_ENCODING, newline="") as table:
        records = [
            row for row in csv.reader(table, delimiter=";") if any(cell.strip() for cell in row)
        ]
    if not records:
        raise ValueError(f"The time series file {path} is empty.")

    header = [cell.strip() for cell in records[0]]
    _check_csv_header(header[0], path)
    ids = header[1:]
    steps: list[int] = []
    rows: list[list[str]] = []
    for number, record in enumerate(records[1:], 2):
        cells = [cell.strip() for cell in record]
        if len(cells) != len(header):
            raise ValueError(
                f"Row {number} of the time series file {path} has {len(cells)} column(s), "
                f"the header gives {len(header)}."
            )
        steps.append(_as_step(cells[0], path, number))
        rows.append(cells[1:])
    return _build(ids, steps, rows, path)


def _check_csv_header(label: str, path: Path) -> None:
    """Refuse a ``;``-separated table whose first record is already a time step.

    The first cell of the header is the label of the step column, ``0`` in the
    tables the model writes and any non-numeric word in a table written by
    hand. A first cell that is another number is a row of values: the file has
    no header, its first time step would be read as the station ids and the
    remaining columns would be labelled with that step's values.

    :raises ValueError: If the first cell is a number other than ``0``.
    """
    try:
        step = float(label)
    except ValueError:
        return
    if step == 0:
        return
    raise ValueError(
        f"The time series file {path} has no header: its first line, {label!r}, is "
        f"already a time step, and the station ids would be read from it. Add one: "
        f"{_LAYOUTS}."
    )


def _read_tss(path: Path) -> Series:
    """Read a PCRaster time series (``.tss``) file.

    The layout is a title line, a line with the number of columns, one line per
    column name starting with the time step column, and then one whitespace
    separated row per time step.

    :raises ValueError: If the header is not there. The columns of a time
        series carry the ids of the stations they were sampled at, and nothing
        in a header-less file says which station a column belongs to; numbering
        the columns instead would label them with a guess.
    """
    lines = [line for line in path.read_text(encoding=_ENCODING).splitlines() if line.strip()]
    if not lines:
        raise ValueError(f"The time series file {path} is empty.")

    columns = int(lines[1].strip()) if len(lines) > 1 and lines[1].strip().isdigit() else 0
    names = [line.strip() for line in lines[2 : 2 + columns]]
    if columns < 2 or len(names) != columns:
        raise ValueError(
            f"The time series file {path} has no header: PCRaster time series files carry "
            f"one, and its column names are the ids of the stations the columns were "
            f"sampled at. Add it: {_LAYOUTS}."
        )
    ids = names[1:]
    data_start = 2 + columns

    rows: list[list[str]] = []
    steps: list[int] = []
    for number, line in enumerate(lines[data_start:], data_start + 1):
        cells = line.split()
        if len(cells) != len(ids) + 1:
            raise ValueError(
                f"Row {number} of the time series file {path} has {len(cells)} column(s), "
                f"the column names give {len(ids) + 1}."
            )
        steps.append(_as_step(cells[0], path, number))
        rows.append(cells[1:])
    return _build(ids, steps, rows, path)


def read_series(path: PathInput) -> Series:
    """Read a time series table, in the model's CSV layout or as a PCRaster TSS.

    The layout is recognised from the content: a first line carrying the ``;``
    separator is the CSV table the model writes, anything else is read as a
    PCRaster time series. Both layouts name their stations in a header, and a
    file without one is refused rather than read with numbered columns: the
    columns of a time series are stations, and a numbering would compare the
    observations of one gauge with the simulation of another. A byte order mark
    at the start of the file is dropped with the encoding, so that it cannot
    become part of the first header cell. Missing entries are kept as they are
    written; the mask of :func:`valid_mask` is what decides whether a value
    counts.

    :param path: The file to read.
    :type path: str | os.PathLike[str]

    :return: The parsed series.
    :rtype: Series

    :raises FileNotFoundError: If the file does not exist.
    :raises ValueError: If the file is empty, carries no header, has no station
        column, repeats a station id or has a row that does not match its
        header.
    """
    file_path = as_path(path)
    text = file_path.read_text(encoding=_ENCODING)
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    if ";" in first_line:
        return _read_csv(file_path)
    return _read_tss(file_path)


@dataclass(frozen=True)
class Alignment:
    """The steps and the stations two series are compared on.

    :param stations: The station ids both series carry, sorted.
    :type stations: list[str]

    :param steps: The time steps both series carry after the spin-up, sorted.
    :type steps: numpy.ndarray

    :param simulated_index: Rows of the simulated series, one per shared step.
    :type simulated_index: numpy.ndarray

    :param observed_index: Rows of the observed series, one per shared step.
    :type observed_index: numpy.ndarray
    """

    stations: list[str]
    steps: np.ndarray
    simulated_index: np.ndarray
    observed_index: np.ndarray


def align_series(simulated: Series, observed: Series, spinup_steps: int = 0) -> Alignment:
    """Return the steps and the stations two series have in common.

    The two series are aligned on the steps they share, after the steps up to
    ``spinup_steps`` have been dropped from both, and on the station ids they
    share: a station or a step present on one side only is ignored. This is the
    one definition of the compared window, used both by the objective and by the
    table of the best candidate, so that the two always describe one comparison.

    A step repeated in a table is aligned on its first row, since that is the
    occurrence :func:`numpy.intersect1d` reports for a repeated value.

    :param simulated: The series the run wrote.
    :type simulated: Series

    :param observed: The observed series.
    :type observed: Series

    :param spinup_steps: Number of initial steps to exclude, defaults to ``0``.
    :type spinup_steps: int, optional

    :return: The shared stations, the shared steps and the rows they are at.
    :rtype: Alignment

    :raises ValueError: If the two series share no station id or no time step.
    """
    shared_ids = sorted(set(simulated.stations) & set(observed.stations))
    if not shared_ids:
        raise ValueError(
            "The simulated and the observed series have no station in common: the "
            f"simulation has {', '.join(sorted(simulated.stations)) or 'none'} and the "
            f"observations have {', '.join(sorted(observed.stations)) or 'none'}."
        )

    simulated_steps = np.asarray(simulated.steps, dtype=np.int64)
    observed_steps = np.asarray(observed.steps, dtype=np.int64)
    simulated_kept = simulated_steps > spinup_steps
    observed_kept = observed_steps > spinup_steps
    shared_steps, simulated_rows, observed_rows = np.intersect1d(
        simulated_steps[simulated_kept],
        observed_steps[observed_kept],
        return_indices=True,
    )
    if shared_steps.size == 0:
        raise ValueError(
            "The simulated and the observed series have no time step in common after "
            f"the {spinup_steps} spin-up step(s): the simulation has "
            f"{simulated_steps[simulated_kept].tolist()} and the observations have "
            f"{observed_steps[observed_kept].tolist()}."
        )

    return Alignment(
        stations=shared_ids,
        steps=shared_steps,
        simulated_index=np.flatnonzero(simulated_kept)[simulated_rows],
        observed_index=np.flatnonzero(observed_kept)[observed_rows],
    )


def mean_efficiency(
    metrics: dict[str, StationMetrics], stations: Sequence[str] | None, efficiency: Efficiency
) -> float | None:
    """Average the defined station scores within the selection."""
    selected = None if stations is None else set(stations)
    scores = [
        getattr(measured, efficiency.name)
        for station, measured in metrics.items()
        if selected is None or station in selected
    ]
    values = [score for score in scores if score is not None]
    if not values:
        return None
    with np.errstate(over="ignore"):
        mean = float(np.mean(values))
    if not math.isfinite(mean):
        # Station scores are finite, so their mean is too, though their sum can overflow.
        # The statistics module sums exact fractions, so only the final rounding remains.
        mean = float(statistics.mean(values))
    return mean


def _comparison(
    simulated: Series,
    observed: Series,
    spinup_steps: int,
    stations: Sequence[str] | None,
    efficiency: str,
) -> tuple[Alignment, dict[str, StationMetrics], list[str], float]:
    """Align two series, measure every shared station and average the selection.

    This is the body of :func:`evaluate_series`. The sensitivity sample is built
    from the same alignment, the same selection and the same efficiencies, so
    the two cannot describe different windows.
    """
    metric = Efficiency(efficiency)
    alignment = align_series(simulated, observed, spinup_steps)
    metrics = {
        station: station_metrics(
            simulated.stations[station][alignment.simulated_index],
            observed.stations[station][alignment.observed_index],
        )
        for station in alignment.stations
    }

    if stations is None:
        selected = list(alignment.stations)
    else:
        requested = set(stations)
        selected = [station for station in alignment.stations if station in requested]
        if not selected:
            raise ValueError(
                f"The station(s) {', '.join(stations) or 'none'} of the objective are "
                "none of the stations the two series share "
                f"({', '.join(alignment.stations)})."
            )

    score = mean_efficiency(metrics, selected, metric)
    if score is None:
        if metric is Efficiency.nse:
            raise ValueError(
                "No station has a Nash-Sutcliffe efficiency: every station of the objective "
                f"({', '.join(selected)}) has fewer than two valid pairs or observations "
                "without variance."
            )
        raise ValueError(
            f"No station has a defined {metric.value} efficiency among {', '.join(selected)}."
        )
    return alignment, metrics, selected, score


def evaluate_series(
    simulated: Series,
    observed: Series,
    spinup_steps: int = 0,
    stations: Sequence[str] | None = None,
    efficiency: str = "nse",
) -> tuple[float, dict[str, StationMetrics]]:
    """Return the mean efficiency of a run and the goodness of fit of each station.

    The two series are aligned by :func:`align_series`, and every station they
    share is measured, whether or not it enters the objective. ``stations``
    names the ones the mean efficiency is taken over, which is how a run
    calibrates on some of its gauges and reports the others as a validation;
    without it every shared station enters the mean. The mean is taken over the
    selected stations that have the selected efficiency, so that a station
    where that efficiency is undefined, reported as ``None``, does not drag
    the mean. ``efficiency`` chooses which one: ``nse`` (the default), ``kge``
    or ``kge-prime``.

    :param simulated: The series the run wrote.
    :type simulated: Series

    :param observed: The observed series.
    :type observed: Series

    :param spinup_steps: Number of initial steps to exclude, defaults to ``0``.
    :type spinup_steps: int, optional

    :param stations: Ids of the stations the mean is taken over. ``None``, the
        default, takes it over every shared station.
    :type stations: collections.abc.Sequence[str], optional

    :param efficiency: Which efficiency to average. One of ``nse``, ``kge`` or ``kge-prime``,
        defaults to ``nse``.
    :type efficiency: str, optional

    :return: The mean selected efficiency and the statistics of every shared station.
    :rtype: tuple[float, dict[str, StationMetrics]]

    :raises ValueError: If the efficiency is unknown, the two series share no
        station or step, or no selected station has a defined score.
    """
    _, metrics, _, score = _comparison(simulated, observed, spinup_steps, stations, efficiency)
    return score, metrics


@dataclass(frozen=True)
class ObjectiveSample:
    """The simulated values on the pairs the objective averaged.

    A station is here only when the objective averaged it: it was selected and
    it has a defined value of the selected efficiency. Its values are the simulated
    member of each valid pair, in step order, and its steps are the time steps
    of those pairs. A pair is valid when both the simulation and the observation
    pass :func:`valid_mask`, the sample :func:`nash_sutcliffe` and
    :func:`kling_gupta` use.

    :param stations: Station id to the simulated values of the valid pairs.
    :type stations: dict[str, numpy.ndarray]

    :param steps: Station id to the time steps of those values, one array per
        station, aligned with the values of :attr:`stations`.
    :type steps: dict[str, numpy.ndarray]
    """

    stations: dict[str, np.ndarray]
    steps: dict[str, np.ndarray]


def _measured_sample(
    simulated: Series,
    observed: Series,
    spinup_steps: int,
    stations: Sequence[str] | None,
    efficiency: str = "nse",
) -> tuple[float, dict[str, StationMetrics], "ObjectiveSample"]:
    """Return the mean efficiency, the station statistics and the objective sample.

    One call aligns the series once. The search does not use it: building the
    sample would keep values an ordinary evaluation only measures.
    """
    alignment, metrics, selected, mean = _comparison(
        simulated, observed, spinup_steps, stations, efficiency
    )
    metric = Efficiency(efficiency)
    values: dict[str, np.ndarray] = {}
    steps: dict[str, np.ndarray] = {}
    for station in selected:
        if getattr(metrics[station], metric.name) is None:
            continue
        simulated_values = simulated.stations[station][alignment.simulated_index]
        observed_values = observed.stations[station][alignment.observed_index]
        mask = valid_mask(simulated_values) & valid_mask(observed_values)
        values[station] = simulated_values[mask]
        steps[station] = alignment.steps[mask]
    return mean, metrics, ObjectiveSample(stations=values, steps=steps)


def objective_sample(
    simulated: Series,
    observed: Series,
    spinup_steps: int = 0,
    stations: Sequence[str] | None = None,
) -> ObjectiveSample:
    """Return the simulated values on the pairs :func:`evaluate_series` averaged.

    The alignment, the station selection and the efficiencies are those of
    :func:`evaluate_series`, so the sample is the window the mean efficiency
    describes and nothing outside it: steps during the spin-up, stations the
    selection leaves out, stations with no efficiency and pairs the mask drops
    are absent.

    :param simulated: The series the run wrote.
    :type simulated: Series

    :param observed: The observed series.
    :type observed: Series

    :param spinup_steps: Number of initial steps to exclude, defaults to ``0``.
    :type spinup_steps: int, optional

    :param stations: Ids of the stations the objective averages. ``None``, the
        default, averages every shared station.
    :type stations: collections.abc.Sequence[str], optional

    :return: The objective sample of the simulation.
    :rtype: ObjectiveSample

    :raises ValueError: If the two series share no station id, share no time
        step, if the selection names no shared station, or if no selected
        station has an efficiency. These are the refusals of
        :func:`evaluate_series`.
    """
    _, _, sample = _measured_sample(simulated, observed, spinup_steps, stations)
    return sample


def compare_sensitivity(
    reference_series: ObjectiveSample,
    moved_series: ObjectiveSample,
) -> tuple[float, float | None]:
    """Return how far a moved sample is from the reference sample.

    The two samples are the windows :func:`objective_sample` took, so the
    comparison is over the valid station-step pairs of the objective and over
    nothing else. The maximum absolute difference is the largest
    ``|moved - reference|`` on those pairs. The relative difference is that
    maximum divided by the largest absolute value of the reference sample.

    The pairs themselves have to be the same ones. A station or a time step
    present on one side only is not dropped and not filled in: the samples then
    cover different observations, and the difference would describe a different
    comparison for each parameter.

    :param reference_series: The objective sample of the reference simulation.
    :type reference_series: ObjectiveSample

    :param moved_series: The objective sample of the simulation with one
        parameter moved.
    :type moved_series: ObjectiveSample

    :return: The maximum absolute difference and the relative difference. Both
        are ``0.0`` when the samples are identical, including when both are zero
        everywhere. The relative difference is ``None`` when the reference
        sample is zero everywhere and the moved sample is not, and when the
        ratio does not fit in a finite float: the absolute change is kept.
    :rtype: tuple[float, float | None]

    :raises ValueError: If the samples do not cover the same stations or the
        same time steps.
    """
    reference_stations = set(reference_series.stations)
    moved_stations = set(moved_series.stations)
    if reference_stations != moved_stations:
        raise ValueError(
            "The two samples do not cover the same stations: the reference has "
            f"{', '.join(sorted(reference_stations)) or 'none'} and the moved sample has "
            f"{', '.join(sorted(moved_stations)) or 'none'}."
        )

    max_abs = 0.0
    scale = 0.0
    for station in sorted(reference_stations):
        reference_steps = reference_series.steps[station]
        moved_steps = moved_series.steps[station]
        if not np.array_equal(reference_steps, moved_steps):
            raise ValueError(
                f"The two samples do not cover the same time steps at station {station}: "
                f"the reference has {reference_steps.tolist()} and the moved sample has "
                f"{moved_steps.tolist()}."
            )
        reference_values = reference_series.stations[station]
        moved_values = moved_series.stations[station]
        max_abs = max(max_abs, float(np.max(np.abs(moved_values - reference_values))))
        scale = max(scale, float(np.max(np.abs(reference_values))))

    if max_abs == 0.0:
        return 0.0, 0.0
    if scale == 0.0:
        return max_abs, None
    relative = max_abs / scale
    if not np.isfinite(relative):
        return max_abs, None
    return max_abs, relative
