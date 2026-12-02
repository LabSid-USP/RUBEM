from pathlib import Path

import numpy as np
import pcraster as pcr
import pytest
from pcraster.framework import DynamicFramework

from tests.helpers.compare import ensure_gdal_drivers


@pytest.mark.unit
class TestKrigingPreprocessing:
    def test_relative_csv_stays_relative_to_output_directory(self, tmp_path, monkeypatch):
        pytest.importorskip("pykrige")
        pytest.importorskip("skgstat")
        from rubem.preprocessing.kriging import Krige_Interpolation

        ensure_gdal_drivers()
        monkeypatch.chdir(tmp_path)
        output_dir = Path("output")
        output_dir.mkdir()
        (output_dir / "rain.csv").write_text("0;0;5\n1;1;5\n", encoding="utf-8")
        pcr.setclone(2, 2, 1, 0, 2)
        values = np.full((2, 2), 5, dtype=np.float32)
        pcr.report(pcr.numpy2pcr(pcr.Scalar, values, -999), "clone.map")

        model = Krige_Interpolation(output_dir, "clone.map", "rain.csv")
        framework = DynamicFramework(model, 1)
        framework.setQuiet()
        framework.run()

        assert Path.cwd() == tmp_path
        np.testing.assert_array_equal(
            pcr.pcr2numpy(pcr.readmap("output/prec0000.001"), -999), values
        )
