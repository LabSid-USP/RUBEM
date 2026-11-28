"""End-to-end tests of ``rubem preprocess project-land-cover`` (issue #378).

The command projects one land-cover scenario onto the clone grid with the
USLE and the fuzzy NDVI analysis of Méllo Júnior et al. (2023). These tests
drive the Typer command in process, from GeoTIFF inputs on a 3x3 grid to the
PCRaster maps, the fitted triangles, the provenance record and the manifest,
following the contract of ``doc/source/preprocessing.rst``:

* the projected NDVI is ``NDVI_CP = 1 - 2 * CP``, with ``CP`` from a
  percentage change of each cell's base soil loss or from one basin-wide
  absolute tolerance;
* the land cover of a cell is the fitted class whose peak ``b`` is closest
  to the weighted membership mean, missing where no triangle applies;
* fixed classes and protected cells keep their base cover, even where the
  projection itself is missing;
* every class ID must be covered by each supplied lookup table, on pain of
  a warning recorded in the provenance.
"""

import csv
import json

import numpy as np
import pytest

from rubem.cli import main
from rubem.preprocessing._io import read_raster, write_geotiff
from rubem.preprocessing.land_cover_model import Triangle, classify
from tests.helpers.compare import ensure_gdal_drivers

pytestmark = pytest.mark.unit

TRANSFORM = (0.0, 500.0, 0.0, 1500.0, 0.0, -500.0)
NO_DATA = -9999.0

CLASS_THREE = (0.7, 0.8, 0.9)
CLASS_FOUR = (-0.5, 0.0, 0.1)
CLASS_NINE = (0.7, 0.9)

# Every base NDVI below is valid and, with --percent-change -20 and equal
# base and projected erosivity, projects to NDVI_CP = 0.2 + 0.8 * NDVI.
BASE_NDVI = np.array([[0.75, 0.625, 0.1875], [0.375, 0.875, 0.5], [-1.0, 0.75, 0.75]])
BASE_COVER = np.array([[3, 3, 4], [4, 3, 4], [4, 4, 9]])
# The same grid without the missing-USLE cells, so a fully valid run has a
# projection everywhere.
VALID_BASE_NDVI = np.array([[0.75, 0.625, 0.1875], [0.375, 0.875, 0.75], [-1.0, 0.75, 0.75]])
PLAIN_BASE_COVER = np.array([[3, 3, 4], [4, 3, 4], [4, 4, 3]])
# Cell (0, 0) is outside the clone footprint; its value must never be read.
EDGE_BASE_NDVI = np.array([[1.5, 0.625, 0.1875], [0.375, 0.875, 0.75], [-1.0, 0.75, 0.75]])


def expected_triangle(class_id, values):
    """The triangle the documented fitting rule gives a class' samples."""
    values = np.asarray(values, dtype=np.float64)
    spread = float(np.std(values))
    return Triangle(
        class_id,
        float(values.min()) - spread,
        float(values.mean()),
        min(1.0, float(values.max()) + spread),
    )


def write_tif(path, values, dtype=np.float32, nodata=NO_DATA):
    ensure_gdal_drivers()
    return write_geotiff(path, np.asarray(values, dtype=dtype), TRANSFORM, nodata=nodata)


def write_samples(path, classes):
    lines = ["class_id,ndvi"]
    for class_id, values in classes:
        lines += [f"{class_id},{value}" for value in values]
    path.write_text("\n".join(lines) + "\n", encoding="utf8")
    return path


def write_table(path, values):
    path.write_text("".join(f"{class_id} {value}\n" for class_id, value in values.items()), "utf8")
    return path


def write_mask(path, values):
    """A protected-area raster; ``None`` marks a cell without protection data."""
    array = np.array(
        [[255 if cell is None else cell for cell in row] for row in values], dtype=np.uint8
    )
    return write_tif(path, array, dtype=np.uint8, nodata=255)


def write_default_inputs(tmp_path, out="out"):
    """The main scenario: samples CSV, one fixed class, protected cells, and
    missing USLE inputs at cells (1, 2) and (2, 1)."""
    missing_k = np.full((3, 3), 0.5)
    missing_k[1, 2] = NO_DATA
    missing_r = np.full((3, 3), 10.0)
    missing_r[2, 1] = NO_DATA
    return {
        "clone": write_tif(tmp_path / "clone.tif", np.ones((3, 3))),
        "base_ndvi": write_tif(tmp_path / "ndvi.tif", BASE_NDVI),
        "base_cover": write_tif(tmp_path / "cover.tif", BASE_COVER),
        "base_erosivity": write_tif(tmp_path / "r_base.tif", np.full((3, 3), 10.0)),
        "projected_erosivity": write_tif(tmp_path / "r_future.tif", missing_r),
        "erodibility": write_tif(tmp_path / "k.tif", missing_k),
        "ls": write_tif(tmp_path / "ls.tif", np.full((3, 3), 2.0)),
        "samples": write_samples(
            tmp_path / "samples.csv",
            ((3, CLASS_THREE), (4, CLASS_FOUR), (9, CLASS_NINE)),
        ),
        "lookup_table": [write_table(tmp_path / "a_v.tbl", {3: 0.8, 4: 0.6, 9: 0.2})],
        "protected_mask": write_mask(
            tmp_path / "app.tif", [[0, 0, 0], [0, None, 0], [0, 1, None]]
        ),
        "output_dir": tmp_path / out,
        "fixed_class": [9],
        "percent_change": -20.0,
    }


def write_plain_inputs(tmp_path, out="out"):
    """The scenario without fixed classes, protection or missing USLE inputs."""
    inputs = write_default_inputs(tmp_path, out=out)
    inputs.update(
        base_ndvi=write_tif(tmp_path / "valid_ndvi.tif", VALID_BASE_NDVI),
        base_cover=write_tif(tmp_path / "plain_cover.tif", PLAIN_BASE_COVER),
        projected_erosivity=write_tif(tmp_path / "valid_r.tif", np.full((3, 3), 10.0)),
        erodibility=write_tif(tmp_path / "valid_k.tif", np.full((3, 3), 0.5)),
        samples=write_samples(
            tmp_path / "plain_samples.csv", ((3, CLASS_THREE), (4, CLASS_FOUR))
        ),
        lookup_table=[write_table(tmp_path / "plain.tbl", {3: 0.8, 4: 0.6})],
        protected_mask=None,
        fixed_class=[],
    )
    return inputs


def command_args(inputs):
    """The ``main()`` argv of the command for a set of inputs."""
    argv = ["preprocess", "project-land-cover"]
    for option in (
        "clone",
        "base_ndvi",
        "base_erosivity",
        "projected_erosivity",
        "erodibility",
        "ls",
        "base_cover",
    ):
        argv += [f"--{option.replace('_', '-')}", str(inputs[option])]
    for table in inputs["lookup_table"]:
        argv += ["--lookup-table", str(table)]
    argv += ["--output-dir", str(inputs["output_dir"])]
    if inputs.get("samples") is not None:
        argv += ["--samples", str(inputs["samples"])]
    for ndvi, cover in inputs.get("history", ()):
        argv += ["--history-ndvi", str(ndvi), "--history-cover", str(cover)]
    if inputs.get("percent_change") is not None:
        argv += ["--percent-change", repr(inputs["percent_change"])]
    if inputs.get("absolute_tolerance") is not None:
        argv += ["--absolute-tolerance", repr(inputs["absolute_tolerance"])]
    for value in inputs.get("fixed_class") or ():
        argv += ["--fixed-class", str(value)]
    if inputs.get("protected_mask") is not None:
        argv += ["--protected-mask", str(inputs["protected_mask"])]
    return argv


def read_triangles(path):
    with path.open(encoding="utf8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == ["class_id", "a", "b", "c"]
        return {int(row["class_id"]): row for row in reader}


def assert_map_values(path, expected, *, approx=False):
    """Compare a written map against ``expected``, missing cells included."""
    data = read_raster(path)
    expected = np.asarray(expected, dtype=np.float64)
    valid = data.mask()
    np.testing.assert_array_equal(valid, np.isfinite(expected))
    assert data.geotransform == pytest.approx(TRANSFORM)
    values = expected[valid]
    if approx:
        np.testing.assert_allclose(data.array[valid], values, atol=1e-6)
    else:
        np.testing.assert_array_equal(data.array[valid], values.astype(data.array.dtype))


def read_provenance(out):
    return json.loads((out / "provenance.json").read_text(encoding="utf8"))


def read_manifest(out):
    with (out / "manifest.csv").open(encoding="utf8", newline="") as handle:
        return list(csv.reader(handle))


class TestProjectLandCoverCommand:
    def test_percent_change_writes_the_full_scenario(self, tmp_path, capsys, caplog, restore_logging):
        inputs = write_default_inputs(tmp_path)
        out = inputs["output_dir"]

        with caplog.at_level("WARNING"):
            main(command_args(inputs))

        # The command prints the manifest, whose presence means a full set.
        assert capsys.readouterr().out.strip() == str(out / "manifest.csv")
        for name in (
            "ndvi_cp.map",
            "projected_cover.map",
            "triangles.csv",
            "provenance.json",
            "manifest.csv",
        ):
            assert (out / name).is_file(), name
        # Every class ID is covered by the table: nothing is warned about.
        assert "missing from" not in caplog.text

        # NDVI_CP = 1 - 2 * 0.8 * (1 - NDVI) / 2, missing with the USLE inputs.
        assert_map_values(
            out / "ndvi_cp.map",
            [[0.8, 0.7, 0.35], [0.5, 0.9, np.nan], [-0.6, np.nan, 0.8]],
            approx=True,
        )
        # Row 1: (1, 0) lies outside every triangle, (1, 1) has no protection
        # data and (1, 2) lost its USLE inputs; the fixed and protected cells
        # keep their base cover instead.
        assert_map_values(
            out / "projected_cover.map",
            [[3, 3, 4], [np.nan, np.nan, np.nan], [4, 4, 9]],
        )

        # Only the sampled, non-fixed classes are fitted.
        rows = read_triangles(out / "triangles.csv")
        assert set(rows) == {3, 4}
        for class_id, values in ((3, CLASS_THREE), (4, CLASS_FOUR)):
            triangle = expected_triangle(class_id, values)
            for column in ("a", "b", "c"):
                assert float(rows[class_id][column]) == pytest.approx(getattr(triangle, column))

        provenance = read_provenance(out)
        assert provenance["tolerance"] == {"percent_change": -20.0, "absolute_t_ha_yr": None}
        assert provenance["fixed_classes"] == [9]
        assert provenance["missing_lookup_classes"] == {}
        assert provenance["missing_ndvi_cells_in_clone"] == 2
        assert provenance["inputs"]["clone"] == str(inputs["clone"].resolve())
        assert provenance["inputs"]["samples"] == str(inputs["samples"].resolve())
        assert provenance["inputs"]["protected_mask"] == str(inputs["protected_mask"].resolve())
        assert provenance["lookup_tables"] == [str(inputs["lookup_table"][0].resolve())]

        assert read_manifest(out)[0] == ["source", "target"]
        assert {tuple(row) for row in read_manifest(out)[1:]} == {
            (str(inputs["base_ndvi"]), "ndvi_cp.map"),
            (str(inputs["base_cover"]), "projected_cover.map"),
            (str(inputs["samples"]), "triangles.csv"),
            (str(inputs["clone"]), "provenance.json"),
        }

    def test_absolute_tolerance_from_history_pairs(self, tmp_path, capsys, restore_logging):
        inputs = write_plain_inputs(tmp_path, out="scenario")
        history_ndvi = (
            np.array([[0.6, 0.8, 1.0], [0.7, 0.9, 0.5], [0.6, 0.8, 0.7]]),
            np.array([[0.0, 0.1, 0.2], [-0.1, 0.05, 0.15], [0.0, 0.1, 0.2]]),
            np.full((3, 3), 0.95),
        )
        covers = (3.0, 4.0, 5.0)
        inputs["samples"] = None
        inputs["percent_change"] = None
        inputs["absolute_tolerance"] = 1.0
        inputs["lookup_table"] = [write_table(tmp_path / "history.tbl", {3: 0.8, 4: 0.6, 5: 0.2})]
        inputs["history"] = [
            (
                write_tif(tmp_path / f"ndvi{step}.tif", values),
                write_tif(tmp_path / f"cover{step}.tif", np.full((3, 3), cover)),
            )
            for step, (values, cover) in enumerate(zip(history_ndvi, covers), start=1)
        ]

        main(command_args(inputs))
        out = inputs["output_dir"]
        assert capsys.readouterr().out.strip() == str(out / "manifest.csv")

        # One basin-wide tolerance: CP = 1 / (10 * 0.5 * 2) = 0.1 everywhere.
        assert_map_values(out / "ndvi_cp.map", np.full((3, 3), 0.8), approx=True)

        triangles = [expected_triangle(3, history_ndvi[0].ravel())]
        triangles.append(expected_triangle(4, history_ndvi[1].ravel()))
        triangles.append(expected_triangle(5, history_ndvi[2].ravel()))
        rows = read_triangles(out / "triangles.csv")
        assert set(rows) == {3, 4, 5}
        for triangle in triangles:
            for column in ("a", "b", "c"):
                assert float(rows[triangle.class_id][column]) == pytest.approx(
                    getattr(triangle, column)
                )
        # A constant sample has unit membership at its peak, and the highest
        # sample plus its spread is capped at NDVI 1.
        assert float(rows[3]["c"]) == 1.0
        assert float(rows[5]["a"]) == float(rows[5]["b"]) == float(rows[5]["c"])

        assert_map_values(out / "projected_cover.map", classify(np.full((3, 3), 0.8), triangles))

        provenance = read_provenance(out)
        assert provenance["tolerance"] == {"percent_change": None, "absolute_t_ha_yr": 1.0}
        assert provenance["fixed_classes"] == []
        assert provenance["missing_lookup_classes"] == {}
        assert provenance["history"] == [
            {"ndvi": str(ndvi.resolve()), "cover": str(cover.resolve())}
            for ndvi, cover in inputs["history"]
        ]
        assert "samples" not in provenance["inputs"]

        assert {tuple(row) for row in read_manifest(out)[1:]} == {
            (str(inputs["base_ndvi"]), "ndvi_cp.map"),
            (str(inputs["base_cover"]), "projected_cover.map"),
            (str(inputs["clone"]), "provenance.json"),
            *{
                (str(ndvi), "triangles.csv")
                for ndvi, _ in inputs["history"]
            },
        }

    def test_cells_outside_the_clone_footprint_are_ignored(self, tmp_path, capsys, restore_logging):
        inputs = write_plain_inputs(tmp_path)
        inputs["clone"] = write_tif(
            tmp_path / "holed.tif", [[NO_DATA, 1, 1], [1, 1, 1], [1, 1, 1]]
        )
        # An invalid NDVI outside the footprint must never be read.
        inputs["base_ndvi"] = write_tif(tmp_path / "edge.tif", EDGE_BASE_NDVI)

        main(command_args(inputs))
        out = inputs["output_dir"]

        assert_map_values(
            out / "ndvi_cp.map",
            [[np.nan, 0.7, 0.35], [0.5, 0.9, 0.8], [-0.6, 0.8, 0.8]],
            approx=True,
        )
        assert_map_values(
            out / "projected_cover.map",
            [[np.nan, 3, 4], [np.nan, 3, 3], [4, 3, 3]],
        )
        # The out-of-footprint cell is not a missing projection.
        assert read_provenance(out)["missing_ndvi_cells_in_clone"] == 0

    def test_fixed_and_protected_cells_survive_a_fully_missing_projection(
        self, tmp_path, capsys, restore_logging
    ):
        inputs = write_default_inputs(tmp_path)
        inputs["erodibility"] = write_tif(tmp_path / "empty_k.tif", np.full((3, 3), NO_DATA))
        inputs["protected_mask"] = write_mask(
            tmp_path / "app2.tif", [[1, 0, 0], [0, 0, 0], [0, 0, 0]]
        )

        main(command_args(inputs))
        out = inputs["output_dir"]

        assert_map_values(out / "ndvi_cp.map", np.full((3, 3), np.nan), approx=True)
        # Without the USLE inputs nothing can be projected or classified, but
        # the protected cell (0, 0) and the fixed class 9 keep their base cover.
        assert_map_values(
            out / "projected_cover.map",
            [[3, np.nan, np.nan], [np.nan, np.nan, np.nan], [np.nan, np.nan, 9]],
        )
        assert read_provenance(out)["missing_ndvi_cells_in_clone"] == 9

    def test_classes_missing_from_a_lookup_table_only_warn(
        self, tmp_path, capsys, caplog, restore_logging
    ):
        inputs = write_plain_inputs(tmp_path)
        partial = write_table(tmp_path / "partial.tbl", {3: 1.8})
        inputs["lookup_table"] = [inputs["lookup_table"][0], partial]

        with caplog.at_level("WARNING"):
            main(command_args(inputs))

        # The run completes; the uncovered class 4 is warned about and named.
        out = inputs["output_dir"]
        assert (out / "manifest.csv").is_file()
        assert "missing from" in caplog.text
        assert str(partial) in caplog.text and "[4]" in caplog.text
        assert read_provenance(out)["missing_lookup_classes"] == {str(partial.resolve()): [4]}

    @pytest.mark.parametrize("target", ["ndvi_cp.map", "manifest.csv"])
    def test_an_input_sitting_on_an_output_name_is_refused(
        self, tmp_path, target, capsys, restore_logging
    ):
        inputs = write_default_inputs(tmp_path)
        out = inputs["output_dir"]
        out.mkdir()
        victim = out / target
        victim.write_text("class_id,ndvi\n3,0.7\n", encoding="utf8")
        inputs["samples"] = victim

        with pytest.raises(SystemExit) as error:
            main(command_args(inputs))

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "would be overwritten" in captured.err
        assert "Traceback" not in captured.err
        # Nothing was written and the input is intact.
        assert victim.read_text(encoding="utf8") == "class_id,ndvi\n3,0.7\n"
        assert list(out.iterdir()) == [victim]

    def test_an_input_on_another_grid_is_refused(self, tmp_path, capsys, restore_logging):
        inputs = write_default_inputs(tmp_path)
        inputs["projected_erosivity"] = write_geotiff(
            tmp_path / "shifted.tif",
            np.full((3, 3), 10.0, dtype=np.float32),
            (250.0, 500.0, 0.0, 1500.0, 0.0, -500.0),
            nodata=NO_DATA,
        )

        with pytest.raises(SystemExit) as error:
            main(command_args(inputs))

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "does not share the geometry" in captured.err
        assert "Traceback" not in captured.err
        assert not inputs["output_dir"].exists()

    @pytest.mark.parametrize("value", [-3, 3.5])
    def test_negative_or_fractional_cover_ids_are_refused(
        self, tmp_path, value, capsys, restore_logging
    ):
        inputs = write_default_inputs(tmp_path)
        cover = np.array(BASE_COVER, dtype=np.float64)
        cover[0, 0] = value
        inputs["base_cover"] = write_tif(tmp_path / f"bad{value}.tif", cover)

        with pytest.raises(SystemExit) as error:
            main(command_args(inputs))

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "land cover IDs must be nonnegative Int32 values" in captured.err
        assert "Traceback" not in captured.err

    def test_a_protected_mask_with_other_values_is_refused(self, tmp_path, capsys, restore_logging):
        inputs = write_default_inputs(tmp_path)
        inputs["protected_mask"] = write_mask(
            tmp_path / "bad_mask.tif", [[0, 0, 0], [0, 2, 0], [0, 1, None]]
        )

        with pytest.raises(SystemExit) as error:
            main(command_args(inputs))

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "protected mask must contain 0 or 1" in captured.err
        assert "Traceback" not in captured.err
        assert not inputs["output_dir"].exists()

    def test_a_negative_fixed_class_is_refused(self, tmp_path, capsys, restore_logging):
        inputs = write_default_inputs(tmp_path)
        inputs["fixed_class"] = [-1]

        with pytest.raises(SystemExit) as error:
            main(command_args(inputs))

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "Fixed class IDs must be nonnegative Int32 values" in captured.err
        assert "Traceback" not in captured.err

    @pytest.mark.parametrize(
        "tolerance",
        [{"percent_change": None}, {"percent_change": -20.0, "absolute_tolerance": 1.0}],
    )
    def test_both_or_neither_tolerance_is_an_error(
        self, tmp_path, tolerance, capsys, restore_logging
    ):
        inputs = write_default_inputs(tmp_path)
        inputs.update(tolerance)

        with pytest.raises(SystemExit) as error:
            main(command_args(inputs))

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "exactly one of percent or absolute" in captured.err
        assert "Traceback" not in captured.err

    @pytest.mark.parametrize(
        "tolerance", [{"percent_change": -101.0}, {"percent_change": None, "absolute_tolerance": -1.0}]
    )
    def test_tolerance_bounds_are_usage_errors(self, tmp_path, tolerance, capsys, restore_logging):
        inputs = write_default_inputs(tmp_path)
        inputs.update(tolerance)

        with pytest.raises(SystemExit) as error:
            main(command_args(inputs))

        assert error.value.code == 2

    @pytest.mark.parametrize("option", ["--clone", "--lookup-table"])
    def test_required_options_may_not_be_omitted(self, tmp_path, option, capsys, restore_logging):
        inputs = write_default_inputs(tmp_path)
        argv = command_args(inputs)
        index = argv.index(option)
        del argv[index : index + 2]

        with pytest.raises(SystemExit) as error:
            main(argv)

        assert error.value.code == 2

    def test_history_pairs_must_match_in_number(self, tmp_path, capsys, restore_logging):
        inputs = write_plain_inputs(tmp_path)
        inputs["samples"] = None
        period = (
            write_tif(tmp_path / "h1.tif", np.ones((3, 3))),
            write_tif(tmp_path / "c1.tif", np.full((3, 3), 3.0)),
        )
        inputs["history"] = [period]
        argv = command_args(inputs)
        extra = write_tif(tmp_path / "h2.tif", np.ones((3, 3)))
        pair_end = argv.index("--history-cover") + 2
        argv[pair_end:pair_end] = ["--history-ndvi", str(extra)]

        with pytest.raises(SystemExit) as error:
            main(argv)

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "one --history-cover for each --history-ndvi" in captured.err
        assert "Traceback" not in captured.err

    def test_no_historical_samples_is_an_error(self, tmp_path, capsys, restore_logging):
        """The samples come from ``--samples`` or from the history pairs."""
        inputs = write_default_inputs(tmp_path)
        inputs["samples"] = None

        with pytest.raises(SystemExit) as error:
            main(command_args(inputs))

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "Traceback" not in captured.err
        assert not inputs["output_dir"].exists()
