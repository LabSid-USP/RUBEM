import numpy as np
import pytest

from rubem.preprocessing._io import read_raster, write_geotiff


@pytest.mark.unit
def test_legacy_extrema_use_all_inputs_and_reference_geometry(tmp_path):
    from rubem.preprocessing.minmax import write_extrema

    transform = (0, 1, 0, 1, 0, -1)
    first = write_geotiff(tmp_path / "a.tif", np.array([[1.0, 5.0]]), transform)
    second = write_geotiff(tmp_path / "b.tif", np.array([[2.0, 0.0]]), transform)
    minimum, maximum = tmp_path / "min.tif", tmp_path / "max.tif"

    write_extrema([str(first), str(second)], str(first), minimum, maximum)

    for path, expected in [(minimum, [[1.0, 0.0]]), (maximum, [[2.0, 5.0]])]:
        result = read_raster(path)
        np.testing.assert_array_equal(result.array, expected)
        assert result.geotransform == transform
        assert result.nodata == -999
