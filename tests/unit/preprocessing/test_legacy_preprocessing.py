from pathlib import Path

import numpy as np
import pytest

TRANSFORM = (10, 2, 0, 20, 0, -2)
VALUES = np.array([[1, 2], [3, 4]], dtype=np.int32)


@pytest.fixture
def raster_workspace(tmp_path, monkeypatch):
    gdal = pytest.importorskip("osgeo.gdal")
    monkeypatch.chdir(tmp_path)
    Path("rasters").mkdir()
    dataset = gdal.GetDriverByName("GTiff").Create("rasters/source.tif", 2, 2, 1, gdal.GDT_Int32)
    dataset.SetGeoTransform(TRANSFORM)
    dataset.GetRasterBand(1).WriteArray(VALUES)
    dataset = None
    clone = gdal.Translate("clone.map", "rasters/source.tif", format="PCRaster")
    assert clone is not None
    del clone
    return gdal


def test_tif2map_keeps_caller_directory_and_is_quiet(raster_workspace, capfd):
    from rubem.preprocessing.tif2map import tif2map

    cwd = Path.cwd()
    result = tif2map("rasters")

    assert Path.cwd() == cwd
    assert capfd.readouterr().out == ""
    assert Path("rasters/source.map").is_file()
    assert result.GetGeoTransform() == TRANSFORM
    np.testing.assert_array_equal(result.ReadAsArray(), VALUES)


def test_pcr_tss_to_tif_keeps_caller_directory_and_is_quiet(raster_workspace, capfd):
    pcr = pytest.importorskip("pcraster")
    from rubem.preprocessing.pcrtss2tif import pcrTss2Tif

    pcr.setclone("clone.map")
    Path("series").mkdir()
    Path("clone.map").rename("series/prec0000.001")
    cwd = Path.cwd()
    pcrTss2Tif("series", "rasters/source.tif")

    assert Path.cwd() == cwd
    assert capfd.readouterr().out == ""
    result = raster_workspace.Open("series/prec0000-1.tif")
    assert result.GetGeoTransform() == TRANSFORM
    assert result.GetRasterBand(1).GetNoDataValue() == -9999
    np.testing.assert_array_equal(result.ReadAsArray(), VALUES)


@pytest.mark.parametrize("absolute_prefix", [False, True])
def test_tif_to_pcr_tss_uses_relative_input_directory(raster_workspace, capfd, absolute_prefix):
    framework = pytest.importorskip("pcraster.framework")
    from rubem.preprocessing.tif2pcrtss import Tif2pcrTss

    cwd = Path.cwd()
    series_dir = Path("rasters/output.maps")
    if absolute_prefix:
        series_dir = cwd / "output.maps"
    series_dir.mkdir()
    prefix = series_dir / "rain" if absolute_prefix else Path("output.maps/rain")
    model = Tif2pcrTss("rasters", str(prefix), "clone.map")
    runner = framework.DynamicFramework(model, 1)
    runner.setQuiet()
    runner.run()

    assert Path.cwd() == cwd
    assert capfd.readouterr().out == ""
    result = raster_workspace.Open(str(series_dir / "rain0000.001"))
    assert result.GetGeoTransform() == TRANSFORM
    np.testing.assert_array_equal(result.ReadAsArray(), VALUES)


def test_legacy_kriging_resolves_csv_from_output_directory(raster_workspace, capfd):
    framework = pytest.importorskip("pcraster.framework")
    pytest.importorskip("pykrige")
    pytest.importorskip("skgstat")
    from rubem.preprocessing.kriging import Krige_Interpolation

    cwd = Path.cwd()
    series_dir = Path("output.maps")
    series_dir.mkdir()
    (series_dir / "stations.csv").write_text("10;20;4;7\n12;18;4;7\n", encoding="utf-8")
    model = Krige_Interpolation(str(series_dir), "clone.map", "stations.csv")
    runner = framework.DynamicFramework(model, 2)
    runner.setQuiet()
    runner.run()

    assert Path.cwd() == cwd
    assert capfd.readouterr().out == ""
    for step, value in enumerate((4, 7), start=1):
        result = raster_workspace.Open(str(series_dir / f"prec0000.{step:03}"))
        assert result.GetGeoTransform() == TRANSFORM
        np.testing.assert_array_equal(result.ReadAsArray(), np.full(VALUES.shape, value))


def test_series_models_reject_a_file_as_their_working_directory(raster_workspace):
    pytest.importorskip("pcraster.framework")
    pytest.importorskip("pykrige")
    pytest.importorskip("skgstat")
    from rubem.preprocessing.kriging import Krige_Interpolation
    from rubem.preprocessing.tif2pcrtss import Tif2pcrTss

    cwd = Path.cwd()
    for model in (
        Tif2pcrTss("clone.map", "rain", "clone.map"),
        Krige_Interpolation("clone.map", "clone.map", "stations.csv"),
    ):
        with pytest.raises(NotADirectoryError):
            model.initial()
        assert Path.cwd() == cwd
