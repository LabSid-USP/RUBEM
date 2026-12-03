from pathlib import Path

import numpy as np
import pytest
from pcraster.framework import DynamicFramework

from rubem.preprocessing._io import ValueScale, read_raster, write_pcraster_map
from tests.helpers.compare import ensure_gdal_drivers


@pytest.mark.unit
@pytest.mark.parametrize("script", [False, True])
def test_legacy_kriging_resolves_relative_station_file_in_output_directory(
    tmp_path, capsys, script
):
    pytest.importorskip("pykrige")
    pytest.importorskip("skgstat")
    from rubem.preprocessing.kriging import Krige_Interpolation, main

    ensure_gdal_drivers()
    clone = write_pcraster_map(
        tmp_path / "clone.map", np.ones((2, 2)), ValueScale.SCALAR, (0, 1, 0, 2, 0, -1)
    )
    (tmp_path / "stations.csv").write_text("0;0;2;7\n0;1;2;7\n1;0;2;7\n", encoding="utf-8")
    cwd = Path.cwd()
    if script:
        main(str(tmp_path), str(clone), "stations.csv", 2)
        assert "Elapsed time:" in capsys.readouterr().out
    else:
        model = Krige_Interpolation(str(tmp_path), str(clone), "stations.csv")
        framework = DynamicFramework(model, 2)
        framework.setQuiet()
        framework.run()
        assert "Elapsed time:" not in capsys.readouterr().out

    assert Path.cwd() == cwd
    np.testing.assert_array_equal(read_raster(tmp_path / "prec0000.001").array, 2)
    np.testing.assert_array_equal(read_raster(tmp_path / "prec0000.002").array, 7)


@pytest.mark.unit
@pytest.mark.parametrize(
    "kind, error", [("file", NotADirectoryError), ("missing", FileNotFoundError)]
)
def test_legacy_kriging_rejects_an_output_path_that_is_not_a_directory(tmp_path, kind, error):
    pytest.importorskip("pykrige")
    pytest.importorskip("skgstat")
    from rubem.preprocessing.kriging import Krige_Interpolation

    ensure_gdal_drivers()
    clone = write_pcraster_map(
        tmp_path / "clone.map", np.ones((2, 2)), ValueScale.SCALAR, (0, 1, 0, 2, 0, -1)
    )
    directory = clone if kind == "file" else tmp_path / "missing"
    model = Krige_Interpolation(str(directory), str(clone), "stations.csv")

    with pytest.raises(error):
        model.initial()
