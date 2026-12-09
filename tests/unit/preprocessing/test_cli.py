import subprocess
import sys

import pytest

from rubem.cli import main
from tests.helpers.config import REPO_ROOT
from tests.helpers.synthetic import write_synthetic_dataset


class TestPreprocessCommand:
    @pytest.mark.unit
    def test_help_lists_the_tools(self, capsys, restore_logging):
        with pytest.raises(SystemExit) as error:
            main(["preprocess", "--help"])

        assert error.value.code == 0
        assert "info" in capsys.readouterr().out

    @pytest.mark.unit
    def test_help_works_without_the_native_dependencies(self, tmp_path):
        """The sub-application must not import GDAL or PCRaster at module level."""
        code = (
            "import sys; sys.modules['osgeo'] = None; sys.modules['pcraster'] = None; "
            "from rubem.cli import main; main(['preprocess', '--help'])"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=tmp_path,
            env={"PYTHONPATH": REPO_ROOT, "PATH": ""},
            capture_output=True,
            text=True,
            timeout=120,
        )

        assert result.returncode == 0, result.stderr
        assert "Prepare model inputs" in result.stdout

    @pytest.mark.unit
    def test_info_describes_a_raster(self, tmp_path, capsys, restore_logging):
        config = write_synthetic_dataset(str(tmp_path))

        main(["preprocess", "info", config["RASTERS"]["dem"]])

        output = capsys.readouterr().out
        assert "Size: 3 columns x 3 rows" in output
        assert "Cell: 500.0 (west 0.0, north 1500.0)" in output
        assert "Valid cells: 9 of 9" in output
        assert "Range: 100.0 to 140.0" in output

    @pytest.mark.unit
    def test_info_needs_an_existing_file(self, tmp_path, capsys, restore_logging):
        with pytest.raises(SystemExit) as error:
            main(["preprocess", "info", str(tmp_path / "absent.tif")])

        assert error.value.code == 2

    @pytest.mark.unit
    def test_info_reports_an_unreadable_raster_without_a_traceback(
        self, tmp_path, capsys, restore_logging
    ):
        """An existing file GDAL cannot open goes through ``_run``, like every other tool."""
        broken = tmp_path / "broken.tif"
        broken.write_text("not a raster", encoding="utf8")

        with pytest.raises(SystemExit) as error:
            main(["preprocess", "info", str(broken)])

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "cannot be opened as a raster" in captured.err
        assert "Traceback" not in captured.err

    @pytest.mark.unit
    def test_check_stations_reports_and_maps_errors(self, tmp_path, capsys, restore_logging):
        source, report = tmp_path / "stations.csv", tmp_path / "report.csv"
        series = tmp_path / "series.csv"
        months = [f"{10 + (month * 7) % 5}" for month in range(120)]
        source.write_text(
            "".join(
                f"{i},0," + ",".join(str(i * float(v)) for v in months) + "\n" for i in range(1, 7)
            )
        )
        command = [
            "preprocess",
            "check-stations",
            str(source),
            "--start-year",
            "2000",
            "--delimiter",
            ",",
            "--significance",
            "0.05",
            "--exclude-from-reference",
            "5",
            "--series",
            str(series),
            "-o",
        ]

        main([*command, str(report)])
        output = capsys.readouterr().out
        assert str(report) in output
        assert "Tested 6 of 6 stations at the 5% level per statistic; flagged 0." in output
        assert report.is_file() and series.is_file()

        with pytest.raises(SystemExit) as error:
            main([*command, str(source)])
        assert error.value.code == 1
        assert "different files" in capsys.readouterr().err

        blocker = tmp_path / "blocker.txt"
        blocker.write_text("kept\n")
        with pytest.raises(SystemExit) as error:
            main([*command, str(blocker / "report.csv")])
        assert error.value.code == 1
        captured = capsys.readouterr().err
        assert "inside a file" in captured
        assert "Traceback" not in captured

    @pytest.mark.unit
    def test_fill_ndvi_runs_with_cli_arguments_and_reports_input_errors(
        self, tmp_path, capsys, restore_logging
    ):
        config = write_synthetic_dataset(str(tmp_path))
        output = tmp_path / "filled"
        args = [
            "preprocess",
            "fill-ndvi",
            config["DIRECTORIES"]["ndvi"],
            "--prefix",
            "ndvi",
            "--land-cover",
            config["DIRECTORIES"]["landuse"],
            "--land-cover-prefix",
            "cob",
            "--land-cover-mode",
            "steps",
            "--clone",
            config["RASTERS"]["clone"],
            "--output-dir",
            str(output),
            "--last-step",
            "1",
            "--start-year",
            "2000",
            "--start-month",
            "1",
        ]

        main(args)
        captured = capsys.readouterr()
        assert "Step 1 filled cells: criterion 1=0, 2=0, 3=0" in captured.out
        assert str(output / "ndvi0000.001") in captured.out
        assert (output / "ndvi0000.001").is_file()

        with pytest.raises(SystemExit) as error:
            main(args)
        assert error.value.code == 1
        assert "Choose a new output directory" in capsys.readouterr().err

    @pytest.mark.unit
    def test_align_prints_the_written_path(self, tmp_path, capsys, restore_logging):
        config = write_synthetic_dataset(str(tmp_path))
        dem = config["RASTERS"]["dem"]
        out = tmp_path / "aligned"
        main(["preprocess", "align", dem, "--clone", dem, "-o", str(out)])
        [target] = out.glob("*.tif")
        assert capsys.readouterr().out.strip() == str(target)

    @pytest.mark.unit
    @pytest.mark.parametrize("missing", ["source", "clone"])
    def test_align_names_the_missing_crs_option(self, missing, tmp_path, capsys, restore_logging):
        import numpy as np

        from rubem.preprocessing._io import write_geotiff

        data = np.ones((1, 1))
        grid = (0, 1, 0, 1, 0, -1)
        bare = write_geotiff(tmp_path / "bare.tif", data, grid)
        tagged = write_geotiff(tmp_path / "tagged.tif", data, grid, "EPSG:4326")
        src, clone = (bare, tagged) if missing == "source" else (tagged, bare)
        with pytest.raises(SystemExit) as error:
            main(
                [
                    "preprocess",
                    "align",
                    str(src),
                    "--clone",
                    str(clone),
                    "-o",
                    str(tmp_path / "out"),
                ]
            )
        assert error.value.code == 1
        assert f"--{missing}-crs" in capsys.readouterr().err

    @pytest.mark.unit
    def test_align_warns_about_interpolation_on_stderr(self, tmp_path, capsys, restore_logging):
        config = write_synthetic_dataset(str(tmp_path))
        dem = config["RASTERS"]["dem"]
        out = tmp_path / "aligned"
        main(["preprocess", "align", dem, "--clone", dem, "-o", str(out)])
        captured = capsys.readouterr()
        assert "Bilinear resampling mixes neighboring source cells" in captured.err
        assert "mixes" not in captured.out

    @pytest.mark.unit
    def test_align_asks_for_and_selects_a_band(self, tmp_path, capsys, restore_logging):
        from osgeo import gdal

        src = tmp_path / "months.tif"
        dataset = gdal.GetDriverByName("GTiff").Create(str(src), 1, 1, 2, gdal.GDT_Byte)
        dataset.SetGeoTransform((0, 1, 0, 1, 0, -1))
        dataset = None
        out = tmp_path / "out"
        arguments = ["preprocess", "align", str(src), "--clone", str(src), "-o", str(out)]
        with pytest.raises(SystemExit) as error:
            main(arguments)
        assert error.value.code == 1
        message = capsys.readouterr().err
        assert "has 2 bands" in message
        assert "Check --band." in message

        with pytest.raises(SystemExit) as error:
            main([*arguments, "--band", "3"])
        assert error.value.code == 1
        message = capsys.readouterr().err
        assert "band 3 does not exist" in message
        assert "Check --band." in message
        with pytest.raises(SystemExit) as error:
            main([*arguments, "--band", "0"])
        assert error.value.code == 2
        capsys.readouterr()

        main([*arguments, "--band", "2"])
        captured = capsys.readouterr()
        assert captured.out.strip() == str(out / "months_band2.tif")
        assert "Using only band 2 of" in captured.err

    @pytest.mark.unit
    def test_rainy_days_translates_cli_arguments(self, tmp_path, mocker, capsys, restore_logging):
        source, output, inspection = (
            tmp_path / name for name in ("daily.csv", "basin.txt", "stations.csv")
        )
        source.touch()
        build = mocker.patch(
            "rubem.preprocessing.rainy_days.build_rainy_days", return_value=(output, inspection)
        )
        options = "--period 1991-2020 --delimiter , --threshold 2 --max-missing 0.1".split()

        main(
            [
                "preprocess",
                "rainy-days",
                str(source),
                "-o",
                str(output),
                "--inspection",
                str(inspection),
                *options,
            ]
        )

        build.assert_called_once_with(
            source,
            output,
            inspection=inspection,
            clone=None,
            period=(1991, 2020),
            delimiter=",",
            threshold=2,
            max_missing=0.1,
        )
        assert capsys.readouterr().out.splitlines() == [str(output), str(inspection)]

    @pytest.mark.unit
    def test_rainy_days_cli_defaults_match_the_library(
        self, tmp_path, mocker, capsys, restore_logging
    ):
        import inspect

        from rubem.preprocessing.rainy_days import build_rainy_days

        source, output = tmp_path / "daily.csv", tmp_path / "basin.txt"
        source.touch()
        build = mocker.patch(
            "rubem.preprocessing.rainy_days.build_rainy_days", return_value=(output, output)
        )

        main(["preprocess", "rainy-days", str(source), "-o", str(output)])

        library = inspect.signature(build_rainy_days).parameters
        passed = build.call_args.kwargs
        for name in ("inspection", "clone", "delimiter", "threshold", "period", "max_missing"):
            assert passed[name] == library[name].default, name
        assert passed["threshold"] == 0.1

    @pytest.mark.unit
    def test_rainy_days_rejects_invalid_period_spelling(self, tmp_path, capsys, restore_logging):
        source = tmp_path / "daily.csv"
        source.touch()
        with pytest.raises(SystemExit) as error:
            main(
                [
                    "preprocess",
                    "rainy-days",
                    str(source),
                    "-o",
                    str(tmp_path / "basin.txt"),
                    "--period",
                    "1991:2020",
                ]
            )
        assert error.value.code == 1
        assert "--period" in capsys.readouterr().err

    @pytest.mark.unit
    def test_missing_grid_dependencies_are_catchable_in_python(
        self, tmp_path, monkeypatch, restore_logging
    ):
        from rubem import _deps
        from rubem.preprocessing.rainy_days import build_rainy_days

        monkeypatch.setattr(_deps, "missing_runtime_deps", lambda: ["osgeo"])
        clone = tmp_path / "clone.map"
        clone.touch()
        output = tmp_path / "table.txt"
        with pytest.raises(ImportError) as python_error:
            build_rainy_days(tmp_path, output, clone=clone)
        with pytest.raises(SystemExit) as cli_error:
            main(
                [
                    "preprocess",
                    "rainy-days",
                    str(tmp_path),
                    "--clone",
                    str(clone),
                    "-o",
                    str(output),
                ]
            )
        assert (
            str(cli_error.value) == str(python_error.value) == _deps.runtime_deps_message(["osgeo"])
        )
