"""Exercise the project-land-cover command with real GeoTIFF inputs and PCRaster outputs."""

import csv
import json

import numpy as np
import pytest

from rubem.cli import main
from rubem.preprocessing._io import read_raster, write_geotiff

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("restore_logging")]

TRANSFORM = (0, 500, 0, 1500, 0, -500)
NODATA = -9999


def raster(path, values, transform=TRANSFORM):
    return write_geotiff(path, np.array([values], dtype=float), transform, nodata=NODATA)


@pytest.fixture
def scenario(tmp_path):
    """Four in-basin cells: eligible, protected, fixed, unknown protection."""
    samples = tmp_path / "samples.csv"
    samples.write_text("class_id,ndvi\n3,0.25\n3,0.75\n9,0.5\n", encoding="utf-8")
    lookup = tmp_path / "a_v.tbl"
    lookup.write_text("[3,4] 0.6\n9 0.2\n", encoding="utf-8")
    return {
        "clone": raster(tmp_path / "clone.tif", [1, 1, 1, 1, NODATA]),
        "base-cover": raster(tmp_path / "cover.tif", [4, 4, 9, 4, 4]),
        "base-ndvi": raster(tmp_path / "ndvi.tif", [0.5] * 5),
        "base-erosivity": raster(tmp_path / "r_base.tif", [10] * 5),
        "projected-erosivity": raster(tmp_path / "r_proj.tif", [20, NODATA, 20, 20, 20]),
        "erodibility": raster(tmp_path / "k.tif", [0.5, 0.5, 0, 0.5, 0.5]),
        "ls": raster(tmp_path / "ls.tif", [4] * 5),
        "samples": samples,
        "percent-change": -20,
        "fixed-class": [9, 23],
        "protected-mask": raster(tmp_path / "app.tif", [0, 1, NODATA, NODATA, 1]),
        "lookup-table": [lookup],
        "output-dir": tmp_path / "future",
    }


def run(options):
    argv = ["preprocess", "project-land-cover"]
    for option, values in options.items():
        for value in values if isinstance(values, list) else [values]:
            argv.extend([f"--{option}", str(value)])
    main(argv)


def assert_map(path, expected):
    data = read_raster(path)
    assert data.geotransform == TRANSFORM
    np.testing.assert_allclose(np.where(data.mask(), data.array, np.nan), [expected])


def test_percent_scenario_preserves_base_cover_and_reports_missing_keys(scenario, tmp_path, capsys):
    partial = tmp_path / "kc_max.tbl"
    partial.write_text("3 1.0\n", encoding="utf-8")
    scenario["lookup-table"].append(partial)
    run(scenario)
    out = scenario["output-dir"]
    captured = capsys.readouterr()
    assert captured.out.strip() == str(out / "manifest.csv")
    assert f"missing from {partial}: [4, 9]" in captured.err

    # W = 5, T = 4 and denominator = 40. The two missing projections keep their base cover.
    assert_map(out / "ndvi_cp.map", [0.8, np.nan, np.nan, 0.8, np.nan])
    assert_map(out / "projected_cover.map", [3, 4, 9, np.nan, np.nan])
    assert read_raster(out / "projected_cover.map").array.dtype == np.int32
    with (out / "triangles.csv").open(encoding="utf-8") as handle:
        assert list(csv.DictReader(handle)) == [
            {"class_id": "3", "a": "0.0", "b": "0.5", "c": "1.0"}
        ]
    provenance = json.loads((out / "provenance.json").read_text())
    assert provenance["fixed_classes"] == [9, 23]
    assert provenance["missing_lookup_classes"] == {str(partial): [4, 9]}
    assert provenance["missing_ndvi_cells_in_clone"] == 2
    assert provenance["tolerance"]["percent_change"] == -20
    assert provenance["inputs"]["samples"] == str(scenario["samples"])
    assert provenance["inputs"]["protected_mask"] == str(scenario["protected-mask"])
    with (out / "manifest.csv").open(encoding="utf-8") as handle:
        assert {row["target"] for row in csv.DictReader(handle)} == {
            "ndvi_cp.map",
            "projected_cover.map",
            "triangles.csv",
            "provenance.json",
        }


def test_absolute_tolerance_from_paired_history_without_base_usle_inputs(scenario, tmp_path):
    for option in (
        "samples",
        "percent-change",
        "base-ndvi",
        "base-erosivity",
        "fixed-class",
        "protected-mask",
    ):
        del scenario[option]
    history = [
        raster(tmp_path / f"ndvi_{year}.tif", [value] * 5)
        for year, value in [(2020, 0.25), (2021, 0.75)]
    ]
    scenario.update(
        {
            "absolute-tolerance": 12,
            "history-ndvi": history,
            "history-cover": [scenario["base-cover"]] * 2,
        }
    )
    run(scenario)
    out = scenario["output-dir"]
    assert_map(out / "ndvi_cp.map", [0.4, np.nan, np.nan, 0.4, np.nan])
    # Identical triangles for 4 and 9; the lower ID wins the tie.
    assert_map(out / "projected_cover.map", [4, np.nan, np.nan, 4, np.nan])
    provenance = json.loads((out / "provenance.json").read_text())
    assert provenance["history"] == [
        {"ndvi": str(path), "cover": str(scenario["base-cover"])} for path in history
    ]
    assert provenance["tolerance"]["absolute_t_ha_yr"] == 12


@pytest.mark.parametrize("target", ["ndvi_cp.map", "manifest.csv"])
def test_input_at_an_output_path_survives(scenario, target, capsys):
    out = scenario["output-dir"]
    out.mkdir()
    victim = out / target
    original = scenario["samples"].read_bytes()
    victim.write_bytes(original)
    scenario["samples"] = victim
    with pytest.raises(SystemExit) as error:
        run(scenario)
    assert error.value.code == 1
    assert "would be overwritten" in capsys.readouterr().err
    assert victim.read_bytes() == original
    assert list(out.iterdir()) == [victim]


@pytest.mark.parametrize(
    ("option", "values", "error_message"),
    [
        ("base-cover", [-2] * 5, "land cover IDs"),
        ("base-cover", [3.5] * 5, "land cover IDs"),
        ("protected-mask", [2] * 5, "protected mask"),
        ("projected-erosivity", [2, 2], "geometry"),
    ],
)
def test_incompatible_raster_fails_before_writing(
    scenario, tmp_path, capsys, option, values, error_message
):
    scenario[option] = raster(tmp_path / "invalid.tif", values)
    with pytest.raises(SystemExit) as error:
        run(scenario)
    assert error.value.code == 1
    assert error_message in capsys.readouterr().err
    assert not scenario["output-dir"].exists()


@pytest.mark.parametrize(
    ("omit", "add", "exit_code"),
    [
        ("percent-change", {}, 1),
        (None, {"absolute-tolerance": 1}, 1),
        ("base-erosivity", {}, 1),
        (None, {"absolute-tolerance": -1}, 2),
        (None, {"percent-change": -101}, 2),
        ("lookup-table", {}, 2),
        ("samples", {}, 1),
    ],
)
def test_invalid_options_fail_before_writing(scenario, omit, add, exit_code):
    if omit:
        del scenario[omit]
    scenario.update(add)
    with pytest.raises(SystemExit) as error:
        run(scenario)
    assert error.value.code == exit_code
    assert not scenario["output-dir"].exists()


def test_history_pair_count_mismatch_is_reported(scenario, capsys):
    del scenario["samples"]
    scenario["history-ndvi"] = scenario["base-ndvi"]
    with pytest.raises(SystemExit) as error:
        run(scenario)
    assert error.value.code == 1
    assert "one --history-cover for each --history-ndvi" in capsys.readouterr().err


@pytest.mark.parametrize("nested", [False, True])
def test_vrt_source_is_preserved_on_rerun(scenario, tmp_path, capsys, nested):
    from osgeo import gdal

    run(scenario)
    out = scenario["output-dir"]
    previous_ndvi = out / "ndvi_cp.map"
    original = previous_ndvi.read_bytes()
    vrt = tmp_path / "previous.vrt"
    gdal.Translate(str(vrt), str(previous_ndvi), format="VRT").Close()
    if nested:
        outer = tmp_path / "outer.vrt"
        # Construct the indirection explicitly: Translate may flatten VRTs.
        outer.write_text(vrt.read_text().replace("future/ndvi_cp.map", "previous.vrt"))
        assert "previous.vrt" in outer.read_text()
        vrt = outer
    scenario["base-ndvi"] = vrt
    with pytest.raises(SystemExit) as error:
        run(scenario)
    assert error.value.code == 1
    assert "would be overwritten" in capsys.readouterr().err
    assert previous_ndvi.read_bytes() == original
    assert (out / "manifest.csv").is_file()


@pytest.mark.parametrize(("fixed", "expected"), [([], 3), ([9], np.nan)])
def test_base_cover_gap_needs_base_class_only_for_preservation(scenario, tmp_path, fixed, expected):
    scenario["base-cover"] = raster(tmp_path / "gap.tif", [NODATA, 4, 9, 4, 4])
    scenario["fixed-class"] = fixed
    run(scenario)
    cover = read_raster(scenario["output-dir"] / "projected_cover.map")
    np.testing.assert_equal(np.where(cover.mask(), cover.array, np.nan)[0, 0], expected)
