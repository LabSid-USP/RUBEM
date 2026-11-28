from pathlib import Path

import numpy as np
import pcraster as pcr
import pytest
from pcraster.framework import DynamicFramework

from rubem.preprocessing._io import write_geotiff
from tests.helpers.compare import ensure_gdal_drivers


@pytest.mark.unit
class TestTff2PCRasterTssPreprocessing:
    def test_relative_raster_directory_does_not_change_cwd(self, tmp_path, monkeypatch):
        from rubem.preprocessing.tif2pcrtss import Tif2pcrTss

        ensure_gdal_drivers()
        monkeypatch.chdir(tmp_path)
        raster_dir = Path("rasters")
        raster_dir.mkdir()
        values = np.array([[1, 2], [3, 4]], dtype=np.float32)
        write_geotiff(raster_dir / "data.tif", values, (0, 1, 0, 2, 0, -1))
        pcr.setclone(2, 2, 1, 0, 2)
        pcr.report(pcr.numpy2pcr(pcr.Scalar, values, -999), "clone.map")

        model = Tif2pcrTss(raster_dir, "data", "clone.map")
        framework = DynamicFramework(model, 1)
        framework.setQuiet()
        framework.run()

        assert Path.cwd() == tmp_path
        np.testing.assert_array_equal(
            pcr.pcr2numpy(pcr.readmap("rasters/data0000.001"), -999), values
        )
