from pathlib import Path

import numpy as np
import pytest

from rubem.preprocessing._io import write_geotiff
from tests.helpers.compare import ensure_gdal_drivers


@pytest.mark.unit
class TestTiff2PCRasterMapPreprocessing:
    def test_legacy_tif2map_logs_progress_without_changing_cwd(
        self, tmp_path, monkeypatch, caplog, capsys
    ):
        from rubem.preprocessing.tif2map import tif2map

        ensure_gdal_drivers()
        monkeypatch.chdir(tmp_path)
        raster_dir = Path("rasters")
        raster_dir.mkdir()
        values = np.array([[1, 2], [3, 4]], dtype=np.int32)
        write_geotiff(raster_dir / "data.tif", values, (0, 1, 0, 2, 0, -1))

        with caplog.at_level("INFO", logger="rubem.preprocessing.tif2map"):
            output = tif2map(raster_dir)

        assert Path.cwd() == tmp_path
        assert capsys.readouterr().out == ""
        assert caplog.messages == ["0"]
        assert Path(output.GetDescription()) == tmp_path / raster_dir / "data.map"
        np.testing.assert_array_equal(output.ReadAsArray(), values)
