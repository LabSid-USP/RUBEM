"""Triangular fuzzy numbers of land-cover classes from historical NDVI.

Méllo Júnior et al. (2023) give each class a triangle on the NDVI of that
class: ``a = min − σ``, ``b = mean`` and ``c = max + σ``, with ``c`` capped
at 1. ``σ`` is the population standard deviation, the same definition as
``numpy.std(..., ddof=0)``: the square root of the mean squared deviation
from the sample mean. A class whose samples do not vary is the singleton
``a = b = c``.

Pass exactly one sample source. ``samples`` is a CSV with columns
``class_id,ndvi``. ``history`` is a sequence of ``(ndvi, cover)`` raster
pairs read one pair at a time. A historical cell counts only on the joint
valid mask: the clone has data, the raw NDVI is finite and inside ``[-1, 1]``,
and the land-cover id is a nonnegative Int32 value. That id range leaves out
the PCRaster nominal missing value and the ``-9999`` sentinel. Classes listed
in ``fixed_classes`` are left out of the fit. Running totals keep one record
per class, so the series stays proportional to one time step plus the number
of classes.
"""

from __future__ import annotations

import csv
import math
from collections.abc import Sequence

import numpy as np

from .._paths import PathInput, as_path
from ._io import PreprocessingError, RasterData, check_same_geometry, read_raster
from .land_cover_model import Triangle

_INT32_MAX = int(np.iinfo(np.int32).max)
_COLUMNS = ["class_id", "ndvi"]


class _ClassStats:
    """Pooled count, mean, population second moment and extremes of one class."""

    __slots__ = ("count", "mean", "moment", "low", "high")

    def __init__(self) -> None:
        self.count = 0
        self.mean = 0.0
        self.moment = 0.0
        self.low = math.inf
        self.high = -math.inf

    def add(self, value: float) -> None:
        """Fold one NDVI sample (Welford)."""
        self.count += 1
        delta = value - self.mean
        self.mean += delta / self.count
        self.moment += delta * (value - self.mean)
        self.low = min(self.low, value)
        self.high = max(self.high, value)

    def merge(self, count: int, mean: float, moment: float, low: float, high: float) -> None:
        """Fold a step whose population second moment is already reduced."""
        if count == 0:
            return
        if self.count == 0:
            self.count = count
            self.mean = mean
            self.moment = moment
            self.low = low
            self.high = high
            return
        delta = mean - self.mean
        total = self.count + count
        self.mean += delta * count / total
        self.moment += moment + delta * delta * self.count * count / total
        self.count = total
        self.low = min(self.low, low)
        self.high = max(self.high, high)

    def triangle(self, class_id: int) -> Triangle:
        variance = self.moment / self.count
        if variance < 0.0:
            variance = 0.0
        sigma = math.sqrt(variance)
        low = self.low
        high = self.high
        # The mean of values inside [-1, 1] stays inside the extremes except for
        # a rounding error; the cap can bind only at the right endpoint.
        center = min(max(self.mean, low), high)
        return Triangle(class_id, low - sigma, center, min(high + sigma, 1.0))


def fit_triangles(
    clone: RasterData,
    samples: PathInput | None,
    history: Sequence[tuple[PathInput, PathInput]],
    fixed_classes: set[int],
) -> list[Triangle]:
    """Fit one triangle per sampled class, ordered by class id.

    :param clone: Grid whose data mask limits every historical raster pair.
    :param samples: CSV of ``class_id,ndvi`` rows, or ``None`` when ``history`` is used.
    :param history: ``(ndvi, cover)`` paths for each historical step, or an empty sequence.
    :param fixed_classes: Class ids left out of the fit.
    :raises PreprocessingError: If the source is missing, ambiguous or empty, a
        table row is not a raw NDVI sample, a raster pair disagrees with the
        clone, or no class remains.
    :raises FileNotFoundError: If a sample table or a historical raster is missing.
    """
    if not isinstance(clone, RasterData):
        raise PreprocessingError("The clone must be a raster grid.")
    fixed = _fixed_ids(fixed_classes)
    has_table = samples is not None
    has_history = len(history) > 0
    if has_table == has_history:
        raise PreprocessingError(
            "Pass an NDVI sample table or historical raster pairs, but not both."
            if has_table
            else "Pass an NDVI sample table or historical raster pairs."
        )
    stats: dict[int, _ClassStats] = {}
    if has_table:
        _accumulate_table(as_path(samples), fixed, stats)
    else:
        for entry in history:
            ndvi_path, cover_path = _history_pair(entry)
            _accumulate_pair(clone, ndvi_path, cover_path, fixed, stats)
    if not stats:
        raise PreprocessingError("No land-cover class has NDVI samples to fit.")
    return [stats[class_id].triangle(class_id) for class_id in sorted(stats)]


def _fixed_ids(fixed_classes: set[int]) -> set[int]:
    if isinstance(fixed_classes, (str, bytes)):
        raise PreprocessingError("Fixed class IDs must be nonnegative Int32 values.")
    try:
        values = list(fixed_classes)
    except TypeError as exc:
        raise PreprocessingError("Fixed class IDs must be nonnegative Int32 values.") from exc
    fixed: set[int] = set()
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
            raise PreprocessingError("Fixed class IDs must be nonnegative Int32 values.")
        class_id = int(value)
        if class_id < 0 or class_id > _INT32_MAX:
            raise PreprocessingError("Fixed class IDs must be nonnegative Int32 values.")
        fixed.add(class_id)
    return fixed


def _history_pair(entry: tuple[PathInput, PathInput]) -> tuple[PathInput, PathInput]:
    if not isinstance(entry, (tuple, list)) or len(entry) != 2:
        raise PreprocessingError("Each history entry must be a pair of paths (NDVI, land cover).")
    return entry[0], entry[1]


def _slot(stats: dict[int, _ClassStats], class_id: int) -> _ClassStats:
    slot = stats.get(class_id)
    if slot is None:
        slot = _ClassStats()
        stats[class_id] = slot
    return slot


def _accumulate_table(path: PathInput, fixed: set[int], stats: dict[int, _ClassStats]) -> None:
    file = as_path(path)
    if not file.is_file():
        raise FileNotFoundError(f"Sample table not found: {file}")
    with file.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise PreprocessingError(f"{file}: sample table is empty.") from exc
        if [cell.strip() for cell in header] != _COLUMNS:
            raise PreprocessingError(f"{file}: sample table must have columns class_id,ndvi.")
        for line_number, row in enumerate(reader, start=2):
            if not row or all(not cell.strip() for cell in row):
                continue
            if len(row) != 2:
                raise PreprocessingError(f"{file}:{line_number}: expected class_id,ndvi.")
            class_id = _parse_class_id(file, line_number, row[0].strip())
            value = _parse_ndvi(file, line_number, row[1].strip())
            if class_id in fixed:
                continue
            _slot(stats, class_id).add(value)


def _parse_class_id(path: PathInput, line_number: int, text: str) -> int:
    try:
        if text.lstrip("+-").isdigit():
            class_id = int(text, 10)
        else:
            number = float(text)
            if not math.isfinite(number) or not number.is_integer():
                raise ValueError
            class_id = int(number)
    except ValueError:
        raise PreprocessingError(
            f"{path}:{line_number}: class id {text!r} is not a nonnegative Int32 value."
        ) from None
    if class_id < 0 or class_id > _INT32_MAX:
        raise PreprocessingError(
            f"{path}:{line_number}: class id {text} is not a nonnegative Int32 value."
        )
    return class_id


def _parse_ndvi(path: PathInput, line_number: int, text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise PreprocessingError(f"{path}:{line_number}: NDVI {text!r} is not a number.") from None
    if not math.isfinite(value) or value < -1.0 or value > 1.0:
        raise PreprocessingError(f"{path}:{line_number}: NDVI {text} is outside [-1, 1].")
    return value


def _accumulate_pair(
    clone: RasterData,
    ndvi_path: PathInput,
    cover_path: PathInput,
    fixed: set[int],
    stats: dict[int, _ClassStats],
) -> None:
    ndvi = read_raster(ndvi_path)
    cover = read_raster(cover_path)
    check_same_geometry(clone, ndvi, "historical NDVI")
    check_same_geometry(clone, cover, "historical land cover")
    joint = clone.mask() & _ndvi_mask(ndvi) & _class_mask(cover)
    if fixed and joint.any():
        joint &= ~np.isin(cover.array, np.fromiter(fixed, dtype=np.int64, count=len(fixed)))
    if not joint.any():
        return
    values = np.asarray(ndvi.array[joint], dtype=np.float64)
    class_ids = np.asarray(np.rint(cover.array[joint]), dtype=np.int64)
    _update(stats, class_ids, values)


def _ndvi_mask(raster: RasterData) -> np.ndarray:
    values = _numeric(raster, "historical NDVI")
    # Missing cells are already out. The range also drops a finite sentinel
    # such as -9999 when the band declares no no-data value.
    return raster.mask() & (values >= -1.0) & (values <= 1.0)


def _class_mask(raster: RasterData) -> np.ndarray:
    """Nonnegative Int32 class ids, excluding the band's own no-data value."""
    values = _numeric(raster, "historical land cover")
    valid = raster.mask()
    if values.dtype.kind == "f":
        valid &= np.isfinite(values) & (values == np.trunc(values))
    return valid & (values >= 0) & (values <= _INT32_MAX)


def _numeric(raster: RasterData, label: str) -> np.ndarray:
    if raster.array.dtype.kind not in "iuf":
        raise PreprocessingError(f"{label}: {raster.source or 'raster'} is not a numeric raster.")
    return raster.array


def _update(stats: dict[int, _ClassStats], class_ids: np.ndarray, values: np.ndarray) -> None:
    """Reduce one time step onto the per-class totals.

    ``np.bincount`` is applied to the inverse of ``np.unique``, whose codes
    are ``0 .. n_classes - 1``. Binning the class ids themselves would
    allocate ``max(class_id) + 1`` entries.
    """
    if class_ids.size == 0:
        return
    classes, inverse = np.unique(class_ids, return_inverse=True)
    counts = np.bincount(inverse)
    totals = np.bincount(inverse, weights=values)
    means = totals / counts
    centered = values - means[inverse]
    moments = np.bincount(inverse, weights=centered * centered)
    lows = np.full(classes.size, np.inf)
    highs = np.full(classes.size, -np.inf)
    np.minimum.at(lows, inverse, values)
    np.maximum.at(highs, inverse, values)
    for class_id, count, mean, moment, low, high in zip(
        classes.tolist(),
        counts.tolist(),
        means.tolist(),
        moments.tolist(),
        lows.tolist(),
        highs.tolist(),
        strict=True,
    ):
        _slot(stats, int(class_id)).merge(
            int(count), float(mean), float(moment), float(low), float(high)
        )
