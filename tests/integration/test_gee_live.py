"""Opt-in download of a small SRTM tile over São Paulo."""

import os

import numpy as np
import pytest
from osgeo import osr

from rubem.preprocessing._io import check_same_geometry, read_raster, write_geotiff


@pytest.mark.gee_live
@pytest.mark.integration
def test_live_srtm_on_clone(tmp_path):
    project = os.environ.get("RUBEM_GEE_PROJECT")
    if not project:
        pytest.skip("Set RUBEM_GEE_PROJECT to use a registered Earth Engine project.")
    from rubem.preprocessing.gee import download

    osr.UseExceptions()
    crs = osr.SpatialReference()
    crs.ImportFromEPSG(4326)
    clone = write_geotiff(
        tmp_path / "clone.tif",
        np.ones((3, 4)),
        (-46.7, 0.001, 0, -23.5, 0, -0.001),
        crs.ExportToWkt(),
    )
    (path,) = download("dem", project=project, clone=clone, output_dir=tmp_path / "out")
    result = read_raster(path)
    check_same_geometry(read_raster(clone), result, "SRTM")
    assert result.mask().all()
    assert np.all((result.array > 500) & (result.array < 1500))
