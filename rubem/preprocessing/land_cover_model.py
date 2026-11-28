"""USLE soil-loss projection and fuzzy land cover classification (Méllo Júnior et al., 2023)."""

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite

import numpy as np
from numpy.typing import ArrayLike, NDArray


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Triangle:
    """A land cover class and its left endpoint, peak and right endpoint in NDVI."""

    class_id: int
    a: float
    b: float
    c: float

    def __post_init__(self):
        if not (isfinite(self.a) and isfinite(self.c) and self.a <= self.b <= self.c):
            raise ValueError("Triangle parameters must be finite and ordered a <= b <= c.")

    def membership(self, ndvi: ArrayLike) -> NDArray[np.float64]:
        """Evaluate equation 7, giving full membership at the peak even for a singleton."""
        values = np.asarray(ndvi, dtype=np.float64)
        degrees = np.array(values == self.b, dtype=np.float64)
        if self.a < self.b:
            rising = (self.a < values) & (values < self.b)
            degrees[rising] = (values[rising] - self.a) / (self.b - self.a)
        if self.b < self.c:
            falling = (self.b < values) & (values < self.c)
            degrees[falling] = (self.c - values[falling]) / (self.c - self.b)
        return degrees


def classify(ndvi: ArrayLike, triangles: Iterable[Triangle]) -> NDArray[np.float64]:
    """Select the peak closest to the weighted score, breaking ties by lowest class ID.

    A nonfinite NDVI, a value outside [-1, 1] or zero total membership yields NaN.
    """
    values = np.asarray(ndvi, dtype=np.float64)
    classes = sorted(triangles, key=lambda triangle: triangle.class_id)
    if len({triangle.class_id for triangle in classes}) != len(classes):
        raise ValueError("Each class ID must have exactly one triangle.")
    total = np.zeros_like(values)
    sum_squares = np.zeros_like(values)
    for triangle in classes:
        membership = triangle.membership(values)
        total += membership
        sum_squares += membership * membership

    # Equations 10 and 11 reduce to sum(mu**2) / sum(mu).
    score = np.full_like(values, np.nan)
    valid = (total > 0) & (values >= -1) & (values <= 1)
    np.divide(sum_squares, total, out=score, where=valid)
    nearest = np.full_like(values, np.inf)
    result = np.full_like(values, np.nan)
    for triangle in classes:
        distance = np.abs(score - triangle.b)
        closer = distance < nearest
        result[closer] = triangle.class_id
        nearest[closer] = distance[closer]
    return result


def projected_ndvi(
    base_ndvi: ArrayLike | None,
    r_base: ArrayLike | None,
    r_projected: ArrayLike,
    k: ArrayLike,
    ls: ArrayLike,
    *,
    percent: float | None = None,
    absolute: float | None = None,
) -> NDArray[np.float64]:
    """Project NDVI using a percentage change in cell soil loss or an absolute basin tolerance.

    Supply one finite tolerance. The minimum percentage change is -100 and the
    minimum absolute tolerance is zero (t/ha/year). Only percentage changes depend on the base NDVI and erosivity. Negative base erosivity, nonpositive denominator factors, missing
    inputs and cover factors outside [0, 1] yield NaN.
    """
    if (percent is None) == (absolute is None):
        raise ValueError("Supply exactly one of percent or absolute.")
    tolerance = percent if percent is not None else absolute
    if np.ndim(tolerance) != 0 or not isfinite(tolerance):
        raise ValueError("The tolerance must be a finite scalar.")
    if percent is not None and percent < -100:
        raise ValueError("The percentage change must be at least -100.")
    if absolute is not None and absolute < 0:
        raise ValueError("The absolute tolerance must be nonnegative.")

    future_r, erodibility, slope = (
        np.asarray(array, dtype=np.float64) for array in (r_projected, k, ls)
    )
    valid = (
        np.isfinite(future_r)
        & (future_r > 0)
        & np.isfinite(erodibility)
        & (erodibility > 0)
        & np.isfinite(slope)
        & (slope > 0)
    )
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        if percent is not None:
            if base_ndvi is None or r_base is None:
                raise ValueError("--percent-change requires --base-ndvi and --base-erosivity.")
            base = np.asarray(base_ndvi, dtype=np.float64)
            base_r = np.asarray(r_base, dtype=np.float64)
            valid = valid & (base >= -1) & (base <= 1) & np.isfinite(base_r) & (base_r >= 0)
            # In T = W_base (1 + percent/100), K and LS cancel against the projected USLE.
            cover = ((1 - base) / 2) * (1 + percent / 100) * base_r / future_r
        else:
            cover = absolute / (future_r * erodibility * slope)
        in_range = (cover >= 0) & (cover <= 1)
        outside = int(np.count_nonzero(valid & ~in_range))
        if outside:
            logger.warning(
                "Projected cover factor outside [0, 1] in %d cell(s); writing missing NDVI.",
                outside,
            )
        return np.where(valid & in_range, 1 - 2 * cover, np.nan)
