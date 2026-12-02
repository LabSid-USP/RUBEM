"""Observed monthly NDVI statistics and fill decisions by land cover class."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from statistics import fmean

import numpy as np

from ._io import PreprocessingError, RasterData


@dataclass(frozen=True)
class MonthStatistics:
    """Observed class means and positive gap counts within the land cover domain."""

    means: dict[int, float]
    gaps: dict[int, int]


def month_statistics(ndvi: RasterData, cover: RasterData) -> MonthStatistics:
    """Summarize one aligned raster pair using the no-data mask of each raster."""
    if ndvi.array.dtype.kind not in "iuf":
        raise PreprocessingError(f"{ndvi.source or 'NDVI'} must have real values.")
    if not np.isfinite(ndvi.scale) or ndvi.scale == 0 or not np.isfinite(ndvi.offset):
        raise PreprocessingError(f"{ndvi.source or 'NDVI'} has an invalid band scale or offset.")
    domain = cover.mask()
    classes, class_indices, cell_counts = np.unique(
        cover.array[domain], return_inverse=True, return_counts=True
    )
    if classes.dtype.kind not in "biuf" or (
        classes.dtype.kind == "f" and np.any(classes != np.trunc(classes))
    ):
        raise PreprocessingError(f"{cover.source or 'Land cover'} must have integer class IDs.")

    observed = ndvi.mask() & domain
    observed_indices = class_indices[observed[domain]]
    observed_counts = np.bincount(observed_indices, minlength=classes.size)
    sums = np.bincount(
        observed_indices,
        weights=ndvi.array[observed].astype(np.float64, copy=False),
        minlength=classes.size,
    )
    means = {}
    gaps = {}
    for class_id, cells, count, total in zip(classes, cell_counts, observed_counts, sums):
        if count:
            # Work in physical NDVI units when months use different band encodings.
            means[int(class_id)] = float(total / count) * ndvi.scale + ndvi.offset
        if cells > count:
            gaps[int(class_id)] = int(cells - count)
    return MonthStatistics(means, gaps)


def fill_plan(
    months: list[MonthStatistics], years: list[int]
) -> list[dict[int, tuple[int, float]]]:
    """Choose a criterion and observed-mean fill value for each gap class and step.

    The input is in series order with one calendar year per month. A gap class
    needs an observation in its own year before any criterion can apply.
    """
    by_year: dict[tuple[int, int], list[float]] = defaultdict(list)
    for year, month in zip(years, months, strict=True):
        for class_id, mean in month.means.items():
            by_year[year, class_id].append(mean)
    annual_means = {key: fmean(observations) for key, observations in by_year.items()}

    plan = []
    for index, (year, month) in enumerate(zip(years, months, strict=True)):
        neighbors = months[max(0, index - 1) : index] + months[index + 1 : index + 2]
        fills = {}
        for class_id in month.gaps:
            annual_mean = annual_means.get((year, class_id))
            if annual_mean is None:
                raise PreprocessingError(
                    f"Land cover class {class_id} has no valid NDVI observations in {year}."
                )
            if class_id in month.means:
                fills[class_id] = (1, month.means[class_id])
                continue
            adjacent_means = [
                neighbor.means[class_id] for neighbor in neighbors if class_id in neighbor.means
            ]
            if adjacent_means and len(adjacent_means) == len(neighbors):
                fills[class_id] = (2, fmean(adjacent_means))
            else:
                fills[class_id] = (3, annual_mean)
        plan.append(fills)
    return plan
