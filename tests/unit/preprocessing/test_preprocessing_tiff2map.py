from pathlib import Path

import numpy as np
import pytest

from rubem.preprocessing._io import write_geotiff
from tests.helpers.compare import ensure_gdal_drivers


@pytest.mark.unit
@pytest.mark.parametrize("report_progress", [False, True])
def test_legacy_conversion_returns_map_and_reports_on_request(tmp_path, capsys, report_progress):
    from rubem.preprocessing.tif2map import tif2map

    ensure_gdal_drivers()
    values = np.array([[1, 2], [3, 4]], np.int32)
    write_geotiff(tmp_path / "ids.tif", values, (0, 1, 0, 2, 0, -1))
    reported = []
    kwargs = {"on_file": reported.append} if report_progress else {}

    cwd = Path.cwd()
    result = tif2map(str(tmp_path), **kwargs)

    assert Path.cwd() == cwd
    assert capsys.readouterr().out == ""
    assert reported == ([str(tmp_path / "ids.tif")] if report_progress else [])
    assert result.GetDescription() == str(tmp_path / "ids.map")
    np.testing.assert_array_equal(result.ReadAsArray(), values)


@pytest.mark.unit
def test_empty_directory_reports_missing_input(tmp_path):
    from rubem.preprocessing.tif2map import tif2map

    with pytest.raises(FileNotFoundError, match="No .tif files"):
        tif2map(str(tmp_path))


@pytest.mark.unit
def test_expected_directory_rejects_a_regular_file(tmp_path):
    from rubem.preprocessing.tif2map import tif2map

    regular_file = tmp_path / "file.txt"
    regular_file.touch()
    with pytest.raises(NotADirectoryError):
        tif2map(regular_file)


@pytest.mark.unit
def test_an_empty_or_missing_directory_name_is_not_the_working_directory(tmp_path, monkeypatch):
    from rubem.preprocessing.tif2map import tif2map

    ensure_gdal_drivers()
    write_geotiff(tmp_path / "ids.tif", np.array([[1]], np.int32), (0, 1, 0, 1, 0, -1))
    monkeypatch.chdir(tmp_path)

    with pytest.raises(FileNotFoundError):
        tif2map("")
    with pytest.raises(TypeError):
        tif2map(None)
    assert not (tmp_path / "ids.map").exists()
