"""Project one land-cover scenario onto the clone grid."""

from __future__ import annotations

import csv
import json
import logging
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from ..validation.lookup_tables import missing_lookup_keys, read_lookup_table
from ._io import (
    MANIFEST_NAME,
    AtomicOutput,
    PreprocessingError,
    RasterData,
    ValueScale,
    check_same_geometry,
    read_raster,
    remove_stale_manifest,
    write_manifest,
    write_pcraster_map,
)
from .land_cover_model import classify, projected_ndvi
from .land_cover_samples import check_ndvi_range, fit_triangles

logger = logging.getLogger(__name__)


def _aligned_values(clone: RasterData, raster: RasterData) -> np.ndarray:
    check_same_geometry(clone, raster, raster.source)
    if raster.array.dtype.kind not in "iuf":
        raise PreprocessingError(f"{raster.source}: expected a real-valued raster.")
    return np.where(clone.mask() & raster.mask(), raster.array.astype(np.float64), np.nan)


def project_land_cover(
    *,
    clone: Path,
    base_ndvi: Path | None = None,
    base_erosivity: Path | None = None,
    projected_erosivity: Path,
    erodibility: Path,
    ls: Path,
    base_cover: Path,
    output_dir: Path,
    lookup_tables: Sequence[Path],
    samples: Path | None = None,
    history: Sequence[tuple[Path, Path]] = (),
    percent_change: float | None = None,
    absolute_tolerance: float | None = None,
    fixed_classes: Sequence[int] = (),
    protected_mask: Path | None = None,
) -> Path:
    """Write a scalar NDVI, nominal land cover, fitted triangles and provenance."""
    inputs = {
        "clone": clone,
        "base_cover": base_cover,
        "projected_erosivity": projected_erosivity,
        "erodibility": erodibility,
        "ls": ls,
    }
    if base_ndvi is not None:
        inputs["base_ndvi"] = base_ndvi
    if base_erosivity is not None:
        inputs["base_erosivity"] = base_erosivity
    if samples is not None:
        inputs["samples"] = samples
    if protected_mask is not None:
        inputs["protected_mask"] = protected_mask
    sources = [*inputs.values(), *lookup_tables, *(p for pair in history for p in pair)]
    ndvi_map = output_dir / "ndvi_cp.map"
    cover_map = output_dir / "projected_cover.map"
    triangle_table = output_dir / "triangles.csv"
    provenance_file = output_dir / "provenance.json"
    targets = {
        path.resolve()
        for path in (
            ndvi_map,
            cover_map,
            triangle_table,
            provenance_file,
            output_dir / MANIFEST_NAME,
        )
    }
    for path in sources:
        if path.resolve() in targets:
            raise PreprocessingError(f"Input {path} would be overwritten in {output_dir}.")
    if not lookup_tables:
        raise PreprocessingError("Supply at least one land use lookup table.")
    fixed = set(fixed_classes)

    existing_targets = {path for path in targets if path.exists()}

    def read_input(path: Path) -> RasterData:
        if existing_targets:
            # A rerun must also preserve files behind nested VRTs and their masks.
            from .alignment import _backing_files

            conflicts = existing_targets & _backing_files(path)
            if conflicts:
                raise PreprocessingError(
                    f"Input {path} depends on {min(conflicts)}, which would be overwritten."
                )
        return read_raster(path)

    grid = read_input(clone)

    def values(path: Path) -> np.ndarray:
        return _aligned_values(grid, read_input(path))

    base = values(base_cover)
    ids = np.unique(base[np.isfinite(base)])
    if np.any((ids != np.trunc(ids)) | (ids < 0) | (ids > np.iinfo(np.int32).max)):
        raise PreprocessingError(f"{base_cover}: land cover IDs must be nonnegative Int32 values.")

    base_ndvi_values = None
    if base_ndvi is not None:
        base_ndvi_values = values(base_ndvi)
        check_ndvi_range(base_ndvi_values, base_ndvi)
    triangles = fit_triangles(grid, samples, history, fixed, read=read_input)
    ndvi = projected_ndvi(
        base_ndvi_values,
        values(base_erosivity) if base_erosivity is not None else None,
        values(projected_erosivity),
        values(erodibility),
        values(ls),
        percent=percent_change,
        absolute=absolute_tolerance,
    )
    cover = classify(ndvi, triangles)
    keep = np.isin(base, list(fixed))
    if protected_mask is not None:
        protected = values(protected_mask)
        if np.any(np.isfinite(protected) & (protected != 0) & (protected != 1)):
            raise PreprocessingError(f"{protected_mask}: protected mask must contain 0 or 1.")
        cover[~np.isfinite(protected)] = np.nan
        keep |= protected == 1
    cover[keep] = base[keep]
    if fixed:
        # At a base-cover gap we cannot tell whether a fixed class occupied the cell.
        cover[~np.isfinite(base)] = np.nan

    classes = {int(value) for value in np.unique(cover[np.isfinite(cover)])}
    missing = {}
    for table in lookup_tables:
        keys = (key for (key,), _ in read_lookup_table(table))
        absent = missing_lookup_keys(keys, classes)
        if absent:
            logger.warning("Land cover class IDs missing from %s: %s", table, absent)
            missing[str(table.resolve())] = absent

    provenance = {
        "inputs": {name: str(path.resolve()) for name, path in inputs.items()},
        "history": [
            {"ndvi": str(ndvi_path.resolve()), "cover": str(cover_path.resolve())}
            for ndvi_path, cover_path in history
        ],
        "lookup_tables": [str(path.resolve()) for path in lookup_tables],
        "fixed_classes": sorted(fixed),
        "tolerance": {"percent_change": percent_change, "absolute_t_ha_yr": absolute_tolerance},
        "missing_lookup_classes": missing,
        "missing_ndvi_cells_in_clone": int(np.count_nonzero(grid.mask() & ~np.isfinite(ndvi))),
    }
    remove_stale_manifest(output_dir)
    write_pcraster_map(ndvi_map, ndvi, ValueScale.SCALAR, grid.geotransform)
    write_pcraster_map(
        cover_map,
        np.where(np.isfinite(cover), cover, -9999),
        ValueScale.NOMINAL,
        grid.geotransform,
        nodata=-9999,
    )
    with AtomicOutput(triangle_table) as temporary:
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["class_id", "a", "b", "c"])
            writer.writerows((t.class_id, t.a, t.b, t.c) for t in triangles)
    with AtomicOutput(provenance_file) as temporary:
        temporary.write_text(
            json.dumps(provenance, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
    sample_sources = [samples] if samples is not None else [path for path, _ in history]
    return write_manifest(
        output_dir,
        [
            (str(projected_erosivity), ndvi_map.name),
            (str(base_cover), cover_map.name),
            *((str(path), triangle_table.name) for path in sample_sources),
            (str(clone), provenance_file.name),
        ],
    )
