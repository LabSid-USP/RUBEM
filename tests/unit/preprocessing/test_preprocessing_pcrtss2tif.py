import numpy as np
import pcraster as pcr
import pytest

from rubem.preprocessing._io import read_raster, write_geotiff
from tests.helpers.compare import ensure_gdal_drivers


@pytest.mark.unit
class TestPCRasterTss2TiffPreprocessing:
    def test_logs_progress_and_writes_the_converted_map(self, tmp_path, caplog, capsys):
        from rubem.preprocessing.pcrtss2tif import pcrTss2Tif

        ensure_gdal_drivers()
        input_dir = tmp_path / "inputs"
        input_dir.mkdir()
        source = input_dir / "data.map"
        values = np.array([[1, 2], [3, 4]], dtype=np.float32)
        dem = write_geotiff(tmp_path / "dem.tif", values, (0, 1, 0, 2, 0, -1))
        pcr.setclone(2, 2, 1, 0, 2)
        pcr.report(pcr.numpy2pcr(pcr.Scalar, values, -999), str(source))

        with caplog.at_level("INFO", logger="rubem.preprocessing.pcrtss2tif"):
            pcrTss2Tif(input_dir, str(dem))

        assert capsys.readouterr().out == ""
        assert caplog.messages == [str(input_dir), str(source)]
        np.testing.assert_array_equal(read_raster(input_dir / "data-1.tif").array, values)
