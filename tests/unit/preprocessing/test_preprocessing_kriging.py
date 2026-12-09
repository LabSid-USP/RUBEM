import os
import sys
from pathlib import Path

import numpy as np
import pytest
from pcraster.framework import DynamicFramework

from rubem.preprocessing._io import ValueScale, read_raster, write_pcraster_map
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
def test_legacy_kriging_rejects_an_output_path_that_is_not_a_directory(tmp_path, kind):
    pytest.importorskip("pykrige")
    pytest.importorskip("skgstat")
    from rubem.preprocessing.kriging import Krige_Interpolation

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
    model = Krige_Interpolation(str(directory), str(clone), "stations.csv")

    try:
        with pytest.raises(chdir_error(directory)):
            model.initial()
    finally:
        locked.chmod(0o700)
