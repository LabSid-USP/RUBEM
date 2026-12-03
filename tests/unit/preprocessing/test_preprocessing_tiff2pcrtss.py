from pathlib import Path

import numpy as np
import pytest
from pcraster.framework import DynamicFramework

from rubem.preprocessing._io import ValueScale, read_raster, write_geotiff, write_pcraster_map
from tests.helpers.compare import ensure_gdal_drivers


@pytest.mark.unit
def test_legacy_tif_series_runs_from_a_relative_input_directory(tmp_path, monkeypatch):
    from rubem.preprocessing.tif2pcrtss import Tif2pcrTss

    ensure_gdal_drivers()
    transform = (0, 1, 0, 2, 0, -1)
    values = np.array([[1, 2], [3, 4]], np.float32)
    clone = write_pcraster_map(tmp_path / "clone.map", values, ValueScale.SCALAR, transform)
    directory = tmp_path / "inputs"
    write_geotiff(directory / "one.tif", values, transform)
    monkeypatch.chdir(tmp_path)
    model = Tif2pcrTss(directory.name, "etp", str(clone))
    framework = DynamicFramework(model, 1)
    framework.setQuiet()
    framework.run()

    assert Path.cwd() == tmp_path
    np.testing.assert_array_equal(read_raster(directory / "etp00000.001").array, values)


@pytest.mark.unit
@pytest.mark.parametrize(
    "kind, error", [("file", NotADirectoryError), ("missing", FileNotFoundError)]
)
def test_legacy_tif_series_rejects_an_input_path_that_is_not_a_directory(tmp_path, kind, error):
    from rubem.preprocessing.tif2pcrtss import Tif2pcrTss

    ensure_gdal_drivers()
    clone = write_pcraster_map(
        tmp_path / "clone.map", np.ones((2, 2)), ValueScale.SCALAR, (0, 1, 0, 2, 0, -1)
    )
    directory = clone if kind == "file" else tmp_path / "missing"
    model = Tif2pcrTss(str(directory), "etp", str(clone))

    with pytest.raises(error):
        model.initial()
