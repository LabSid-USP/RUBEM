import numpy as np
import pytest

from rubem.preprocessing._io import read_raster, write_geotiff
from tests.helpers.compare import ensure_gdal_drivers


@pytest.mark.unit
def test_legacy_minmax_keeps_raw_cell_values_and_returns_count(tmp_path, capsys):
    from rubem.preprocessing.minmax import write_minmax

    ensure_gdal_drivers()
    source = tmp_path / "inputs"
    transform = (0, 1, 0, 2, 0, -1)
    first = write_geotiff(
        source / "a.tif", np.array([[-999, 5]], np.float32), transform, nodata=-999
    )
    write_geotiff(source / "b.tif", np.array([[2, 3]], np.float32), transform, nodata=-999)
    minimum, maximum = tmp_path / "min.tif", tmp_path / "max.tif"

    assert write_minmax(source, str(first), minimum, maximum) == 2

    assert capsys.readouterr().out == ""
    low, high = read_raster(minimum), read_raster(maximum)
    assert low.array.tolist() == [[-999, 3]]
    assert high.array.tolist() == [[2, 5]]
    assert low.nodata == high.nodata == -999
    assert low.array.dtype == high.array.dtype == np.float64
