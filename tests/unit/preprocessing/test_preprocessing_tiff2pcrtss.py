import os
import sys
from pathlib import Path

import numpy as np
import pytest
from pcraster.framework import DynamicFramework

from rubem.preprocessing._io import ValueScale, read_raster, write_geotiff, write_pcraster_map
from tests.helpers.compare import ensure_gdal_drivers


def chdir_error(path):
    """Return the error type ``os.chdir()``, which the legacy model called, raises for ``path``."""
    cwd = os.getcwd()
    try:
        with pytest.raises(OSError) as error:
            os.chdir(path)
    finally:
        os.chdir(cwd)
    return type(error.value)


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
    "kind",
    [
        "file",
        "missing",
        pytest.param(
            "below a file",
            marks=pytest.mark.skipif(
                sys.platform == "win32", reason="POSIX reports ENOTDIR below a file"
            ),
        ),
        pytest.param(
            "unsearchable",
            marks=pytest.mark.skipif(
                sys.platform == "win32" or os.geteuid() == 0,
                reason="needs POSIX permissions that apply to the current user",
            ),
        ),
    ],
)
def test_legacy_tif_series_rejects_an_input_path_that_is_not_a_directory(tmp_path, kind):
    from rubem.preprocessing.tif2pcrtss import Tif2pcrTss

    ensure_gdal_drivers()
    clone = write_pcraster_map(
        tmp_path / "clone.map", np.ones((2, 2)), ValueScale.SCALAR, (0, 1, 0, 2, 0, -1)
    )
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o600)
    directory = {
        "file": clone,
        "missing": tmp_path / "missing",
        "below a file": clone / "sub",
        "unsearchable": locked,
    }[kind]
    model = Tif2pcrTss(str(directory), "etp", str(clone))

    try:
        with pytest.raises(chdir_error(directory)):
            model.initial()
    finally:
        locked.chmod(0o700)


@pytest.mark.unit
def test_legacy_tif_series_keeps_its_directory_when_the_caller_moves(tmp_path, monkeypatch):
    from rubem.preprocessing.tif2pcrtss import Tif2pcrTss

    ensure_gdal_drivers()
    transform = (0, 1, 0, 2, 0, -1)
    values = np.array([[1, 2], [3, 4]], np.float32)
    clone = write_pcraster_map(tmp_path / "clone.map", values, ValueScale.SCALAR, transform)
    write_geotiff(tmp_path / "inputs" / "one.tif", values, transform)
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path)
    model = Tif2pcrTss("inputs", "etp", str(clone))
    initial = model.initial

    def initial_then_move():
        initial()
        monkeypatch.chdir(tmp_path / "elsewhere")

    model.initial = initial_then_move
    framework = DynamicFramework(model, 1)
    framework.setQuiet()
    framework.run()

    np.testing.assert_array_equal(read_raster(tmp_path / "inputs" / "etp00000.001").array, values)


@pytest.mark.unit
def test_legacy_tif_series_reads_a_directory_whose_name_looks_like_a_pattern(tmp_path):
    from rubem.preprocessing.tif2pcrtss import Tif2pcrTss

    ensure_gdal_drivers()
    transform = (0, 1, 0, 2, 0, -1)
    values = np.array([[1, 2], [3, 4]], np.float32)
    clone = write_pcraster_map(tmp_path / "clone.map", values, ValueScale.SCALAR, transform)
    write_geotiff(tmp_path / "basin[1]" / "one.tif", values, transform)
    write_geotiff(tmp_path / "basin1" / "other.tif", values, transform)
    model = Tif2pcrTss(str(tmp_path / "basin[1]"), "etp", str(clone))

    model.initial()

    assert [os.path.basename(path) for path in model.Raster_files] == ["one.tif"]
