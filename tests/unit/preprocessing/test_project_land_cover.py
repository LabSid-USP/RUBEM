"""Project scenarios directly from GeoTIFF inputs and read back the PCRaster outputs."""

import csv
import json
from xml.etree import ElementTree

import numpy as np
import pytest

from rubem.preprocessing._io import PreprocessingError, read_raster, write_geotiff
from rubem.preprocessing.land_cover import project_land_cover

pytestmark = pytest.mark.unit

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
        "base_cover": raster(tmp_path / "cover.tif", [4, 4, 9, 4, 4]),
        "base_ndvi": raster(tmp_path / "ndvi.tif", [0.5] * 5),
        "base_erosivity": raster(tmp_path / "r_base.tif", [10] * 5),
        "projected_erosivity": raster(tmp_path / "r_proj.tif", [20, NODATA, 20, 20, 20]),
        "erodibility": raster(tmp_path / "k.tif", [0.5, 0.5, 0, 0.5, 0.5]),
        "ls": raster(tmp_path / "ls.tif", [4] * 5),
        "samples": samples,
        "percent_change": -20,
        "fixed_classes": [9, 23],
        "protected_mask": raster(tmp_path / "app.tif", [0, 1, NODATA, NODATA, 1]),
        "lookup_tables": [lookup],
        "output_dir": tmp_path / "future",
    }


def assert_map(path, expected):
    data = read_raster(path)
    assert data.geotransform == TRANSFORM
    np.testing.assert_allclose(np.where(data.mask(), data.array, np.nan), [expected])


def test_percent_scenario_preserves_base_cover_and_reports_missing_keys(scenario, tmp_path, caplog):
    partial = tmp_path / "kc_max.tbl"
    partial.write_text("3 1.0\n", encoding="utf-8")
    scenario["lookup_tables"].append(partial)
    manifest = project_land_cover(**scenario)
    out = scenario["output_dir"]
    assert manifest == out / "manifest.csv"
    assert f"missing from {partial}: [4, 9]" in caplog.text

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
    assert provenance["inputs"]["protected_mask"] == str(scenario["protected_mask"])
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
        "percent_change",
        "base_ndvi",
        "base_erosivity",
        "fixed_classes",
        "protected_mask",
    ):
        del scenario[option]
    history = [
        raster(tmp_path / f"ndvi_{year}.tif", [value] * 5)
        for year, value in [(2020, 0.25), (2021, 0.75)]
    ]
    scenario.update(
        {
            "absolute_tolerance": 12,
            "history": [(path, scenario["base_cover"]) for path in history],
        }
    )
    project_land_cover(**scenario)
    out = scenario["output_dir"]
    assert_map(out / "ndvi_cp.map", [0.4, np.nan, np.nan, 0.4, np.nan])
    # Identical triangles for 4 and 9; the lower ID wins the tie.
    assert_map(out / "projected_cover.map", [4, np.nan, np.nan, 4, np.nan])
    provenance = json.loads((out / "provenance.json").read_text())
    assert provenance["history"] == [
        {"ndvi": str(path), "cover": str(scenario["base_cover"])} for path in history
    ]
    assert provenance["tolerance"]["absolute_t_ha_yr"] == 12


@pytest.mark.parametrize("target", ["ndvi_cp.map", "manifest.csv"])
def test_input_at_an_output_path_survives(scenario, target):
    out = scenario["output_dir"]
    out.mkdir()
    victim = out / target
    original = scenario["samples"].read_bytes()
    victim.write_bytes(original)
    scenario["samples"] = victim
    with pytest.raises(PreprocessingError, match="would be overwritten"):
        project_land_cover(**scenario)
    assert victim.read_bytes() == original
    assert list(out.iterdir()) == [victim]


@pytest.mark.parametrize(
    ("option", "values", "error_message"),
    [
        ("base_cover", [-2] * 5, "land cover IDs"),
        ("base_cover", [3.5] * 5, "land cover IDs"),
        ("protected_mask", [2] * 5, "protected mask"),
        ("projected_erosivity", [2, 2], "geometry"),
    ],
)
def test_incompatible_raster_fails_before_writing(
    scenario, tmp_path, option, values, error_message
):
    scenario[option] = raster(tmp_path / "invalid.tif", values)
    with pytest.raises(PreprocessingError, match=error_message):
        project_land_cover(**scenario)
    assert not scenario["output_dir"].exists()


def test_base_ndvi_outside_the_range_stops_before_writing(scenario, tmp_path):
    # NDVI still scaled by 10 000; the last cell is outside the clone.
    scaled = raster(tmp_path / "ndvi_scaled.tif", [6500, 0.5, -1.5, NODATA, 9000])
    scenario["base_ndvi"] = scaled

    with pytest.raises(PreprocessingError) as error:
        project_land_cover(**scenario)

    message = str(error.value)
    assert str(scaled) in message
    assert "2 cell(s) in the clone have NDVI outside [-1, 1]" in message
    assert not scenario["output_dir"].exists()


def test_historical_ndvi_outside_the_range_stops_before_writing(scenario, tmp_path):
    del scenario["samples"]
    valid = raster(tmp_path / "ndvi_2020.tif", [0.25] * 5)
    scaled = raster(tmp_path / "ndvi_2021.tif", [7500, 0.75, 0.75, 0.75, 7500])
    scenario["history"] = [(valid, scenario["base_cover"]), (scaled, scenario["base_cover"])]

    with pytest.raises(PreprocessingError) as error:
        project_land_cover(**scenario)

    message = str(error.value)
    assert str(scaled) in message
    assert "1 cell(s) in the clone have NDVI outside [-1, 1]" in message
    assert not scenario["output_dir"].exists()


@pytest.mark.parametrize("nested", [False, True])
def test_vrt_source_is_preserved_on_rerun(scenario, tmp_path, nested):
    from osgeo import gdal

    project_land_cover(**scenario)
    out = scenario["output_dir"]
    previous_ndvi = out / "ndvi_cp.map"
    original = previous_ndvi.read_bytes()
    vrt = tmp_path / "previous.vrt"
    gdal.Translate(str(vrt), str(previous_ndvi), format="VRT").Close()
    if nested:
        outer = tmp_path / "outer.vrt"
        # Construct the indirection explicitly: Translate may flatten VRTs.
        tree = ElementTree.parse(vrt)
        source = tree.find(".//SourceFilename")
        assert source is not None
        source.text = vrt.name
        source.set("relativeToVRT", "1")
        tree.write(outer, encoding="utf-8")
        vrt = outer
    scenario["base_ndvi"] = vrt
    with pytest.raises(PreprocessingError, match="would be overwritten"):
        project_land_cover(**scenario)
    assert previous_ndvi.read_bytes() == original
    assert (out / "manifest.csv").is_file()


def test_history_vrt_mask_source_is_preserved_on_rerun(scenario, tmp_path):
    from osgeo import gdal

    manifest = project_land_cover(**scenario)
    previous_cover = manifest.parent / "projected_cover.map"
    original = previous_cover.read_bytes()
    vrt = tmp_path / "history.vrt"
    gdal.Translate(str(vrt), str(scenario["base_ndvi"]), format="VRT").Close()
    tree = ElementTree.parse(vrt)
    mask = ElementTree.SubElement(tree.getroot(), "MaskBand")
    band = ElementTree.SubElement(mask, "VRTRasterBand", dataType="Byte")
    source = ElementTree.SubElement(band, "SimpleSource")
    ElementTree.SubElement(source, "SourceFilename").text = str(previous_cover)
    ElementTree.SubElement(source, "SourceBand").text = "1"
    tree.write(vrt, encoding="utf-8")
    del scenario["samples"]
    scenario["history"] = [(vrt, scenario["base_cover"])]

    with pytest.raises(PreprocessingError, match="would be overwritten"):
        project_land_cover(**scenario)
    assert previous_cover.read_bytes() == original
    assert manifest.is_file()


@pytest.mark.parametrize(("fixed", "expected"), [([], 3), ([9], np.nan)])
def test_base_cover_gap_needs_base_class_only_for_preservation(scenario, tmp_path, fixed, expected):
    scenario["base_cover"] = raster(tmp_path / "gap.tif", [NODATA, 4, 9, 4, 4])
    scenario["fixed_classes"] = fixed
    project_land_cover(**scenario)
    cover = read_raster(scenario["output_dir"] / "projected_cover.map")
    np.testing.assert_equal(np.where(cover.mask(), cover.array, np.nan)[0, 0], expected)


@pytest.mark.parametrize(
    ("omit", "add", "reason"),
    [
        ("percent_change", {}, "exactly one"),
        (None, {"absolute_tolerance": 1}, "exactly one"),
        ("base_erosivity", {}, "requires base NDVI"),
        ("samples", {}, "sample table or historical"),
    ],
)
def test_invalid_scenario_fails_before_writing(scenario, omit, add, reason):
    if omit:
        del scenario[omit]
    with pytest.raises(ValueError, match=reason):
        project_land_cover(**(scenario | add))
    assert not scenario["output_dir"].exists()
