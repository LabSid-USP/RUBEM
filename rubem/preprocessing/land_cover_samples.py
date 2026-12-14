"""Fit triangular fuzzy numbers from historical NDVI, reading one period at a time."""

from __future__ import annotations

import csv
import math
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path

import numpy as np

from ._io import PreprocessingError, RasterData, check_same_geometry, read_raster
from .land_cover_model import Triangle

_INT32_MAX = int(np.iinfo(np.int32).max)


def check_ndvi_range(values: np.ndarray, source: object) -> None:
    """Stop when an NDVI cell with data lies outside [-1, 1]; nothing is rescaled.

    :param values: NDVI of the clone cells, with NaN where the clone or the
        raster has no data.
    :param source: The raster the values were read from, named in the message.
    :raises PreprocessingError: If any finite value lies outside [-1, 1].
    """
    outside = int(np.count_nonzero(np.isfinite(values) & ((values < -1) | (values > 1))))
    if outside:
        raise PreprocessingError(
            f"{source}: {outside} cell(s) in the clone have NDVI outside [-1, 1]. "
            "Correct the raster before projecting the land cover."
        )


@dataclass
class _ClassStats:
    count: int = 0
    mean: float = 0.0
    squared_deviations: float = 0.0
    minimum: float = math.inf
    maximum: float = -math.inf

    def merge(self, count: int, mean: float, squared_deviations: float, low: float, high: float):
        """Pool this batch's mean and sum of squared deviations with previous periods."""
        total = self.count + count
        delta = mean - self.mean
        self.squared_deviations += squared_deviations + delta**2 * self.count * count / total
        self.mean += delta * (count / total)
        self.count = total
        self.minimum = min(self.minimum, low)
        self.maximum = max(self.maximum, high)

    def triangle(self, class_id: int) -> Triangle:
        if self.minimum == self.maximum:
            return Triangle(class_id, self.minimum, self.minimum, self.minimum)
        sigma = math.sqrt(self.squared_deviations / self.count)
        center = min(max(self.mean, self.minimum), self.maximum)
        return Triangle(class_id, self.minimum - sigma, center, min(1.0, self.maximum + sigma))


def _accumulate_table(path: Path, stats: dict[int, _ClassStats]) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"Sample table not found: {path}")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if header is None:
            raise PreprocessingError(f"{path}: sample table is empty.")
        if [field.strip() for field in header] != ["class_id", "ndvi"]:
            raise PreprocessingError(f"{path}: sample table must have columns class_id,ndvi.")
        for row in reader:
            if not row:
                continue
            location = f"{path}:{reader.line_num}"
            if len(row) != 2:
                raise PreprocessingError(f"{location}: expected class_id,ndvi.")
            try:
                class_id = Decimal(row[0])
                if not (
                    class_id.is_finite()
                    and 0 <= class_id <= _INT32_MAX
                    and class_id == class_id.to_integral_value()
                ):
                    raise ValueError
            except (InvalidOperation, ValueError) as exc:
                raise PreprocessingError(
                    f"{location}: class ID must be a nonnegative Int32."
                ) from exc
            try:
                value = float(row[1])
            except ValueError as exc:
                raise PreprocessingError(f"{location}: NDVI {row[1]!r} is not a number.") from exc
            if not -1 <= value <= 1:
                raise PreprocessingError(f"{location}: NDVI {value} is outside [-1, 1].")
            stats[int(class_id)].merge(1, value, 0.0, value, value)


def _accumulate_pair(
    clone: RasterData, ndvi: RasterData, cover: RasterData, stats: dict[int, _ClassStats]
) -> None:
    check_same_geometry(clone, ndvi, "historical NDVI")
    check_same_geometry(clone, cover, "historical land cover")
    check_same_geometry(ndvi, cover, "historical raster pair")
    if any(raster.array.dtype.kind not in "iuf" for raster in (cover, ndvi)):
        raise PreprocessingError("Historical NDVI and cover must be real-valued rasters.")
    check_ndvi_range(
        np.where(clone.mask() & ndvi.mask(), ndvi.array.astype(np.float64), np.nan), ndvi.source
    )
    # Promote before comparing: Float32 rounds the largest Int32 up to 2**31.
    ids = cover.array.astype(np.float64, copy=False)
    joint = (
        clone.mask()
        & ndvi.mask()
        & cover.mask()
        & (ndvi.array >= -1)
        & (ndvi.array <= 1)
        & (ids >= 0)
        & (ids <= _INT32_MAX)
        & (ids == np.trunc(ids))
    )
    if not joint.any():
        return
    ids = ids[joint].astype(np.int32)
    order = np.argsort(ids)
    values = ndvi.array[joint][order].astype(np.float64, copy=False)
    classes, starts = np.unique(ids[order], return_index=True)
    for class_id, (start, stop) in zip(classes, pairwise([*starts, len(values)]), strict=True):
        group = values[start:stop]
        mean = float(group.mean())
        stats[int(class_id)].merge(
            len(group),
            mean,
            float(np.sum((group - mean) ** 2)),
            float(group.min()),
            float(group.max()),
        )


def fit_triangles(
    clone: RasterData,
    samples: Path | None,
    history: Sequence[tuple[Path, Path]],
    fixed_classes: set[int],
    *,
    read: Callable[[Path], RasterData] = read_raster,
) -> list[Triangle]:
    """Fit eligible classes from one sample source using population standard deviations."""
    if any(not isinstance(i, (int, np.integer)) or not 0 <= i <= _INT32_MAX for i in fixed_classes):
        raise PreprocessingError("Fixed class IDs must be nonnegative Int32 values.")
    if (samples is None) == (not history):
        raise PreprocessingError(
            "Pass an NDVI sample table or historical raster pairs, but not both."
        )
    stats: defaultdict[int, _ClassStats] = defaultdict(_ClassStats)
    if samples is not None:
        _accumulate_table(samples, stats)
    else:
        for pair in history:
            if len(pair) != 2:
                raise PreprocessingError(
                    "Each history entry must be a pair of paths (NDVI, land cover)."
                )
            ndvi_path, cover_path = pair
            _accumulate_pair(clone, read(ndvi_path), read(cover_path), stats)
    if not stats:
        raise PreprocessingError("No land-cover class has NDVI samples to fit.")
    return [stats[class_id].triangle(class_id) for class_id in sorted(stats.keys() - fixed_classes)]
