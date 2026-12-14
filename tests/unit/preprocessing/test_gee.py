import csv
import json
import logging
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import numpy as np
import pytest
from osgeo import gdal, osr

from rubem.cli import main
from rubem.preprocessing import gee, rainy_days_grid
from rubem.preprocessing._io import (
    PreprocessingError,
    ValueScale,
    read_raster,
    write_geotiff,
    write_pcraster_map,
)

pytestmark = pytest.mark.unit
TRANSFORM = (-46.7, 0.01, 0, -23.5, 0, -0.01)


@pytest.fixture
def clone(tmp_path):
    osr.UseExceptions()
    crs = osr.SpatialReference()
    crs.ImportFromEPSG(4326)
    return write_geotiff(tmp_path / "clone.tif", np.ones((2, 2)), TRANSFORM, crs.ExportToWkt())


def catchment_downloads(*arrays):
    """Stand in for ``download_grid``, which writes cells outside ``inside`` as missing."""
    queue = list(arrays)

    def download(image, clone, crs, inside):
        return np.where(inside, queue.pop(0) if len(queue) > 1 else queue[0], gee.MISSING)

    return Mock(side_effect=download)


@pytest.fixture
def client(monkeypatch):
    ee = SimpleNamespace(Initialize=Mock(), EEException=RuntimeError)
    monkeypatch.setitem(sys.modules, "ee", ee)
    monkeypatch.setattr(gee, "study_region", Mock())
    monkeypatch.setattr(gee, "build_image", MagicMock())
    return ee


def test_cli_publishes_monthly_counts_on_clone(
    clone, tmp_path, client, monkeypatch, restore_logging
):
    destination = tmp_path / "result"
    arrays = [np.array([[a, -9999], [b, 0]], dtype=np.float32) for a, b in [(12, 18), (4, 2)]]
    monkeypatch.setattr(gee, "download_grid", Mock(side_effect=arrays))
    main(
        [
            "preprocess",
            "gee",
            "--project",
            "example",
            "--clone",
            str(clone),
            "-o",
            str(destination),
            "--start",
            "2023-12-01",
            "--end",
            "2024-02-01",
            "--first-step",
            "9",
            "rainy-days",
        ]
    )
    client.Initialize.assert_called_once_with(project="example")
    assert [call.args[-2:] for call in gee.build_image.call_args_list] == [
        ("2023-12-01", "2024-01-01"),
        ("2024-01-01", "2024-02-01"),
    ]
    record = json.loads((destination / "provenance.json").read_text())
    assert record["recipe"]["collection"] == "UCSB-CHG/CHIRPS/DAILY"
    assert record["recipe"]["threshold_mm"] == 0.1
    assert record["nodata"] == -9999
    assert record["end_exclusive"] == "2024-02-01"
    assert record["downloaded_utc"].endswith("+00:00")
    for data, name in zip(arrays, ["wetdays009.tif", "wetdays010.tif"], strict=True):
        raster = read_raster(destination / name)
        np.testing.assert_equal(raster.array, data)
        assert raster.geotransform == TRANSFORM
        assert raster.nodata == -9999
    with (destination / "manifest.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert rows[0]["target"] == str(destination / "wetdays009.tif")
    assert (destination / "rainy_days.txt").read_text().splitlines() == ["1 2", "12 10"]


def test_rainy_days_averages_across_years_per_cell_first(tmp_path):
    for year, values in [(2001, [[0, 20]]), (2002, [[10, -9999]])]:
        write_geotiff(
            tmp_path / f"{year}.tif", np.array(values, dtype=np.float32), TRANSFORM, nodata=-9999
        )
    members = [("2001-02-01", "2001.tif"), ("2002-02-01", "2002.tif")]
    gee._rainy_days_table(tmp_path, members, np.ones((1, 2), bool))
    assert (tmp_path / "rainy_days.txt").read_text().strip() == "2 12.5"


def test_rainy_days_table_averages_only_catchment_cells(tmp_path):
    write_geotiff(
        tmp_path / "2001.tif", np.array([[3, 9], [5, 7]], dtype=np.float32), TRANSFORM, nodata=-9999
    )
    gee._rainy_days_table(tmp_path, [("2001-04-01", "2001.tif")], np.array([[1, 0], [1, 0]], bool))
    assert (tmp_path / "rainy_days.txt").read_text().strip() == "4 4"


def test_rainy_days_table_refuses_a_month_without_clone_cells(tmp_path):
    write_geotiff(
        tmp_path / "2001.tif", np.array([[3, -9999]], dtype=np.float32), TRANSFORM, nodata=-9999
    )
    with pytest.raises(PreprocessingError, match="month 4: no catchment cell has a count"):
        gee._rainy_days_table(tmp_path, [("2001-04-01", "2001.tif")], np.array([[0, 1]], bool))
    assert not (tmp_path / "rainy_days.txt").exists()


@pytest.mark.parametrize("outside", [-9999, 0])
def test_cells_outside_the_catchment_are_missing_and_stay_out_of_the_table(
    outside, clone, tmp_path, client, monkeypatch
):
    warning = Mock()
    monkeypatch.setattr(logging.getLogger(rainy_days_grid.__name__), "warning", warning)
    basin = np.array([[1, 1], [1, outside]], dtype=np.float32)
    crs = read_raster(clone).projection
    clone = write_geotiff(tmp_path / "basin.tif", basin, TRANSFORM, crs, -9999)
    counts = [np.array([[12, 30], [18, 31]], dtype=np.float32), np.full((2, 2), 4, np.float32)]
    monkeypatch.setattr(gee, "download_grid", catchment_downloads(*counts))
    destination = tmp_path / "result"
    gee.download(
        "rainy-days",
        project="example",
        clone=clone,
        output_dir=destination,
        start="2023-12-01",
        end="2024-02-01",
    )
    # December averages 12, 30 and 18; the 31 outside the catchment is written as missing.
    assert (destination / "rainy_days.txt").read_text().splitlines() == ["1 4", "12 20"]
    december = read_raster(destination / "wetdays001.tif")
    np.testing.assert_array_equal(december.array, [[12, 30], [18, -9999]])
    warning.assert_not_called()


@pytest.mark.parametrize("variable", ["dem", "ndvi", "precipitation", "soil", "wind"])
def test_every_product_downloads_only_the_catchment(variable, clone, tmp_path, client, monkeypatch):
    basin = np.array([[1, 0], [-9999, 1]], dtype=np.float32)
    crs = read_raster(clone).projection
    clone = write_geotiff(tmp_path / "basin.tif", basin, TRANSFORM, crs, -9999)
    monkeypatch.setattr(gee, "download_grid", catchment_downloads(np.full((2, 2), 5, np.float32)))
    static = variable in {"dem", "soil"}
    options = {} if static else {"start": "2024-01-01", "end": "2024-02-01"}
    if variable == "soil":
        options["asset"] = "projects/example/assets/clay"
    (path,) = gee.download(
        variable, project="example", clone=clone, output_dir=tmp_path / "out", **options
    )
    (call,) = gee.download_grid.call_args_list
    np.testing.assert_array_equal(call.args[3], [[True, False], [False, True]])
    np.testing.assert_array_equal(read_raster(path).array, [[5, -9999], [-9999, 5]])


def test_clone_is_read_in_physical_units_with_its_validity_mask(
    clone, tmp_path, client, monkeypatch
):
    # Stored 2 with scale 0.5 is 1 and inside; stored 1 is 0.5; the last cell is masked.
    crs = read_raster(clone).projection
    scaled = write_geotiff(
        tmp_path / "scaled.tif", np.array([[2, 1], [2, 2]], np.float32), TRANSFORM, crs
    )
    with gdal.Open(str(scaled), gdal.GA_Update) as ds:
        band = ds.GetRasterBand(1)
        band.SetScale(0.5)
        band.CreateMaskBand(gdal.GMF_PER_DATASET)
        band.GetMaskBand().WriteArray(np.array([[255, 255], [255, 0]], dtype=np.uint8))
    monkeypatch.setattr(gee, "download_grid", catchment_downloads(np.full((2, 2), 5, np.float32)))
    gee.download("dem", project="example", clone=scaled, output_dir=tmp_path / "out")
    np.testing.assert_array_equal(
        gee.download_grid.call_args.args[3], [[True, False], [True, False]]
    )


def test_catchment_rule_is_the_rainy_days_rule():
    # One rule and one message for ``rubem preprocess rainy-days`` and the Earth Engine commands.
    assert gee._active_cells is rainy_days_grid._active_cells


def test_clone_values_other_than_0_and_1_warn_before_earth_engine_starts(
    clone, tmp_path, client, caplog
):
    logger = rainy_days_grid.__name__
    caplog.set_level(logging.WARNING, logger=logger)
    basin = np.array([[1, 2], [np.inf, 7]], dtype=np.float32)
    crs = read_raster(clone).projection
    clone = write_geotiff(tmp_path / "basin.tif", basin, TRANSFORM, crs, -9999)
    client.Initialize.side_effect = RuntimeError("offline")
    with pytest.raises(PreprocessingError, match="initialization failed"):
        gee.download("dem", project="example", clone=clone, output_dir=tmp_path / "out")
    (record,) = [record for record in caplog.records if record.name == logger]
    assert record.getMessage() == (
        f"{clone} holds values other than 0 and 1 (2, 7, inf): only cells with value 1 are "
        "inside the catchment; the others are left out."
    )


def test_clone_scale_that_cannot_decode_stops_before_earth_engine_starts(clone, tmp_path, client):
    # A zero scale would turn every stored value into the offset, here 1: all cells inside.
    crs = read_raster(clone).projection
    packed = write_geotiff(
        tmp_path / "packed.tif", np.array([[3, 0], [0, 3]], np.float32), TRANSFORM, crs
    )
    with gdal.Open(str(packed), gdal.GA_Update) as ds:
        ds.GetRasterBand(1).SetScale(0.0)
        ds.GetRasterBand(1).SetOffset(1.0)
    with pytest.raises(PreprocessingError, match="packed.tif: band scale .* cannot decode"):
        gee.download("dem", project="example", clone=packed, output_dir=tmp_path / "out")
    client.Initialize.assert_not_called()
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "start,end", [(None, None), ("2024-01-01", "2024-01-01"), ("2024-01-01", "2024-01-30")]
)
def test_invalid_months(start, end):
    with pytest.raises(ValueError):
        gee._periods("wind", start, end)


def test_static_map_uses_georeference_for_crsless_clone(clone, tmp_path, client, monkeypatch):
    bare = write_geotiff(tmp_path / "bare.tif", np.ones((2, 2)), TRANSFORM)
    data = np.array([[2, 3], [4, -9999]], dtype=np.float32)
    monkeypatch.setattr(gee, "download_grid", Mock(return_value=data))
    (path,) = gee.download(
        "dem",
        project="example",
        clone=bare,
        georeference=clone,
        output_dir=tmp_path / "out",
        output_format="map",
    )
    assert path.name == "dem.map"
    result = read_raster(path)
    assert json.loads((path.parent / "provenance.json").read_text())["nodata"] == result.nodata
    np.testing.assert_array_equal(result.array[result.mask()], [2, 3, 4])


def test_failed_second_download_can_be_retried(clone, tmp_path, client, monkeypatch):
    options = dict(
        project="test",
        clone=clone,
        output_dir=tmp_path / "out",
        start="2020-01-01",
        end="2020-03-01",
    )
    good = np.ones((2, 2), dtype=np.float32)
    monkeypatch.setattr(gee, "download_grid", Mock(side_effect=[good, np.full_like(good, -9999)]))
    with pytest.raises(PreprocessingError, match="no valid cells"):
        gee.download("wind", **options)
    assert not options["output_dir"].exists()
    monkeypatch.setattr(gee, "download_grid", Mock(return_value=good))
    assert len(gee.download("wind", **options)) == 2
    with pytest.raises(PreprocessingError, match="already exists"):
        gee.download("wind", **options)


def test_invalid_grid_or_prefix_prevents_network(tmp_path, clone, client):
    bare = write_geotiff(tmp_path / "bare.tif", np.ones((2, 2)), TRANSFORM)
    with pytest.raises(PreprocessingError, match="needs a CRS"):
        gee.download("dem", clone=bare, project="test", output_dir=tmp_path / "out")
    with pytest.raises(PreprocessingError, match="prefix"):
        gee.download(
            "dem", clone=clone, project="test", output_dir=tmp_path / "out", prefix="../outside"
        )
    client.Initialize.assert_not_called()


@pytest.mark.parametrize("project", ["", "   "])
def test_download_requires_a_project_before_contacting_earth_engine(
    clone, tmp_path, client, project
):
    with pytest.raises(PreprocessingError, match="project is required"):
        gee.download("dem", project=project, clone=clone, output_dir=tmp_path / "out")
    client.Initialize.assert_not_called()


def test_missing_extra_and_auth_failure_have_guidance(client, monkeypatch):
    client.Initialize.side_effect = RuntimeError("denied")
    with pytest.raises(PreprocessingError, match="registered Cloud project"):
        gee._initialize("example")
    monkeypatch.setitem(sys.modules, "ee", None)
    with pytest.raises(PreprocessingError, match=r"rubem\[gee\]"):
        gee._initialize("example")


def test_downloaded_wind_and_humidity_feed_kp(
    clone, tmp_path, client, monkeypatch, restore_logging
):
    monkeypatch.setattr(
        gee,
        "download_grid",
        Mock(
            side_effect=[
                np.full((2, 2), 3.0, np.float32),
                np.full((2, 2), 70.0, np.float32),
            ]
        ),
    )
    for product in ("wind", "relative-humidity"):
        main(
            [
                "preprocess",
                "gee",
                "--project",
                "example",
                "--clone",
                str(clone),
                "-o",
                str(tmp_path / product),
                "--start",
                "2024-02-01",
                "--end",
                "2024-03-01",
                product,
            ]
        )
    output = tmp_path / "kp"
    main(
        [
            "preprocess",
            "kp",
            "--wind",
            str(tmp_path / "wind"),
            "--humidity",
            str(tmp_path / "relative-humidity"),
            "--prefix",
            "kp",
            "--fetch",
            "20",
            "-o",
            str(output),
        ]
    )
    kp = read_raster(output / "kp000000.001")
    np.testing.assert_allclose(kp.array, 0.482 + 0.024 * np.log(20) - 0.000376 * 3 + 0.0045 * 70)


@pytest.mark.parametrize(
    "variable, options, selection",
    [
        (
            "ndvi",
            ["--source", "sentinel-2", "--statistic", "max"],
            {"source": "sentinel-2", "statistic": "max"},
        ),
        ("precipitation", ["--source", "br-dwgd"], {"source": "br-dwgd"}),
        ("rainy-days", [], {"source": "chirps", "threshold": 0.1}),
        (
            "rainy-days",
            ["--source", "br-dwgd", "--threshold", "1"],
            {"source": "br-dwgd", "threshold": 1.0},
        ),
        ("pet", [], {}),
        ("relative-humidity", [], {"source": "fldas"}),
        ("relative-humidity", ["--source", "br-dwgd"], {"source": "br-dwgd"}),
        ("wind", [], {"source": "era5-land"}),
        ("wind", ["--source", "br-dwgd"], {"source": "br-dwgd"}),
        ("dem", ["--source", "glo30"], {"source": "glo30"}),
        ("soil", ["--asset", "example/soil"], {"asset": "example/soil"}),
    ],
)
def test_each_command_dispatches_to_the_public_downloader(
    variable, options, selection, clone, tmp_path, monkeypatch, capsys, restore_logging
):
    output = tmp_path / "series"
    download = Mock(return_value=[output / "member.tif"])
    monkeypatch.setattr(gee, "download", download)

    main(
        [
            "preprocess",
            "gee",
            "--project",
            "example",
            "--clone",
            str(clone),
            "-o",
            str(output),
            variable,
            *options,
        ]
    )

    download.assert_called_once_with(
        variable,
        project="example",
        clone=clone,
        output_dir=output,
        georeference=None,
        area=None,
        start=None,
        end=None,
        prefix=None,
        output_format="tif",
        first_step=1,
        **selection,
    )
    assert str(output / "member.tif") in capsys.readouterr().out


@pytest.mark.parametrize("variable,flag", [("ndvi", "--statistic"), ("soil", "--asset")])
def test_variable_help_without_inputs(variable, flag, capsys, monkeypatch, restore_logging):
    for module in ("ee", "osgeo", "pcraster"):
        monkeypatch.setitem(sys.modules, module, None)
    with pytest.raises(SystemExit) as result:
        main(["preprocess", "gee", variable, "--help"])
    assert result.value.code == 0
    assert flag in capsys.readouterr().out


def test_concurrent_directory_creation_preserves_other_output(tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "dem.tif").touch()
    destination = tmp_path / "claimed"
    destination.mkdir()
    with pytest.raises(PreprocessingError, match="Another process"):
        gee._publish(staging, destination)
    assert not list(destination.iterdir())


@pytest.mark.parametrize(
    "variable, options, message",
    [
        ("dem", {"start": "2024-01-01"}, "Static rasters"),
        ("wind", {"start": "invalid", "end": "2024-02-01"}, "calendar dates"),
        ("dem", {"output_format": "csv"}, "output format"),
        ("dem", {"first_step": 2}, "first step"),
    ],
)
def test_invalid_download_options_are_reported_before_initialization(
    variable, options, message, clone, tmp_path, client
):
    with pytest.raises(PreprocessingError, match=message):
        gee.download(variable, clone=clone, project="test", output_dir=tmp_path / "out", **options)
    client.Initialize.assert_not_called()


def test_earth_engine_failure_leaves_the_destination_available(
    clone, tmp_path, client, monkeypatch
):
    destination = tmp_path / "retry"
    monkeypatch.setattr(
        gee, "build_image", Mock(side_effect=client.EEException("asset unavailable"))
    )
    with pytest.raises(PreprocessingError, match="Could not build dem.*asset unavailable"):
        gee.download("dem", clone=clone, project="example", output_dir=destination)
    assert not destination.exists()


def test_failed_publication_releases_its_directory(tmp_path, monkeypatch):
    staging, destination = tmp_path / "staged", tmp_path / "published"
    staging.mkdir()
    monkeypatch.setattr(type(staging), "rename", Mock(side_effect=OSError("write failed")))
    with pytest.raises(PreprocessingError, match="Could not publish"):
        gee._publish(staging, destination)
    assert not destination.exists()


@pytest.mark.parametrize("threshold", ["0", "-1", "nan", "inf"])
def test_cli_rejects_a_threshold_that_is_not_positive(
    threshold, clone, tmp_path, client, capsys, restore_logging
):
    output = tmp_path / "series"
    arguments = ["preprocess", "gee", "--project", "example", "--clone", str(clone)]
    arguments += ["-o", str(output), "--start", "2024-01-01", "--end", "2024-02-01"]
    with pytest.raises(SystemExit) as stop:
        main([*arguments, "rainy-days", "--threshold", threshold])
    assert stop.value.code == 1
    assert "finite and positive" in capsys.readouterr().err
    client.Initialize.assert_not_called()
    assert not output.exists()


@pytest.mark.parametrize("values", [[[-9999, -9999], [-9999, -9999]], [[0, 2], [0, -9999]]])
@pytest.mark.parametrize("variable", ["dem", "rainy-days"])
def test_a_clone_without_a_cell_set_to_1_stops_before_earth_engine_starts(
    variable, values, clone, tmp_path, client
):
    crs = read_raster(clone).projection
    empty = write_geotiff(
        tmp_path / "empty.tif", np.array(values, np.float32), TRANSFORM, crs, -9999
    )
    dates = {} if variable == "dem" else {"start": "2024-01-01", "end": "2024-02-01"}
    with pytest.raises(PreprocessingError, match="sets no cell to 1"):
        gee.download(variable, project="example", clone=empty, output_dir=tmp_path / "out", **dates)
    client.Initialize.assert_not_called()


def test_rainy_days_member_without_values_in_the_clone_stops_the_run(
    clone, tmp_path, client, monkeypatch
):
    basin = np.array([[1, -9999], [-9999, -9999]], dtype=np.float32)
    crs = read_raster(clone).projection
    clone = write_geotiff(tmp_path / "basin.tif", basin, TRANSFORM, crs, -9999)
    outside_only = np.array([[-9999, 5], [6, 7]], dtype=np.float32)
    monkeypatch.setattr(
        gee, "download_grid", catchment_downloads(np.full((2, 2), 3, np.float32), outside_only)
    )
    destination = tmp_path / "out"
    with pytest.raises(PreprocessingError, match="2024-02-01: no valid cells inside the catchm"):
        gee.download(
            "rainy-days",
            project="example",
            clone=clone,
            output_dir=destination,
            start="2024-01-01",
            end="2024-03-01",
        )
    assert not destination.exists()


def test_pcraster_clone_missing_values_stay_out_of_the_table(clone, tmp_path, client, monkeypatch):
    basin = np.array([[1, 1], [1, -9999]], dtype=np.float32)
    pcraster_clone = write_pcraster_map(
        tmp_path / "basin.map", basin, ValueScale.BOOLEAN, TRANSFORM, -9999
    )
    counts = np.array([[2, 4], [6, 30]], dtype=np.float32)
    monkeypatch.setattr(gee, "download_grid", catchment_downloads(counts))
    destination = tmp_path / "out"
    (path,) = gee.download(
        "rainy-days",
        project="example",
        clone=pcraster_clone,
        georeference=clone,
        output_dir=destination,
        start="2024-05-01",
        end="2024-06-01",
        output_format="map",
    )
    assert (destination / "rainy_days.txt").read_text().splitlines() == ["5 4"]
    may = read_raster(path)
    np.testing.assert_array_equal(may.mask(), [[True, True], [True, False]])
