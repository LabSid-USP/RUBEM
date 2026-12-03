from pathlib import Path

import numpy as np
import pcraster as pcr
import pytest

from rubem.preprocessing._io import ValueScale, read_raster, write_geotiff, write_pcraster_map
from tests.helpers.compare import ensure_gdal_drivers


@pytest.mark.unit
@pytest.mark.parametrize("report_progress", [False, True])
def test_legacy_series_conversion_keeps_filenames_and_reports_on_request(
    tmp_path, capsys, report_progress
):
    from rubem.preprocessing.pcrtss2tif import pcrTss2Tif

    ensure_gdal_drivers()
    series = tmp_path / "series"
    transform = (0, 1, 0, 2, 0, -1)
    values = np.array([[1, 2], [3, 4]], np.float32)
    source = write_pcraster_map(series / "prec0000.001", values, ValueScale.SCALAR, transform)
    dem = write_geotiff(tmp_path / "dem.tif", values, transform)
    pcr.setclone(str(source))
    reported = []
    kwargs = {"on_file": reported.append} if report_progress else {}

    cwd = Path.cwd()
    assert pcrTss2Tif(str(series), str(dem), **kwargs) is None

    assert Path.cwd() == cwd
    assert capsys.readouterr().out == ""
    assert reported == ([str(source)] if report_progress else [])
    result = read_raster(series / "prec0000-1.tif")
    np.testing.assert_array_equal(result.array, values)
    assert result.nodata == -9999 and result.array.dtype == np.int32
