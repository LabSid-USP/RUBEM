import logging

import numpy as np
import pytest


class TestPCRasterTss2TiffPreprocessing:
    @pytest.mark.unit
    def test_paths_are_logged_and_the_series_names_stay_the_same(
        self, tmp_path, monkeypatch, capsys, caplog
    ):
        pytest.importorskip("pcraster")
        from rubem.preprocessing.pcrtss2tif import pcrTss2Tif

        series = tmp_path / "rain.001"
        series.write_bytes(b"")
        seen = {}
        written = []

        def readmap(path):
            seen["map"] = path
            return "raster"

        def pcr2numpy(data, missing):
            seen["data"] = data
            seen["missing"] = missing
            return np.ones((2, 2))

        def numpy2tif(source, outpath, array):
            written.append((source, outpath, array))

        monkeypatch.setattr("rubem.preprocessing.pcrtss2tif.pcr.readmap", readmap)
        monkeypatch.setattr("rubem.preprocessing.pcrtss2tif.pcr.pcr2numpy", pcr2numpy)
        monkeypatch.setattr("rubem.preprocessing.pcrtss2tif.numpy2tif", numpy2tif)
        dem = str(tmp_path / "dem.tif")

        with caplog.at_level(logging.INFO, logger="rubem.preprocessing.pcrtss2tif"):
            pcrTss2Tif(str(tmp_path), dem)

        assert capsys.readouterr().out == ""
        assert [record.message for record in caplog.records] == [str(tmp_path), str(series)]
        assert seen == {"map": str(series), "data": "raster", "missing": -9999}
        assert written[0][0] == dem
        assert written[0][1] == str(series)[:-4] + "-1.tif"
        np.testing.assert_array_equal(written[0][2], np.ones((2, 2)))
