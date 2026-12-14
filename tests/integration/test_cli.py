import json
import os
import subprocess
import sys
import tempfile

import pytest

from tests.helpers.compare import compare_csv, compare_rasters
from tests.helpers.config import (
    CSV_GOLDENS,
    GOLDEN_DIR,
    RASTER_GOLDENS,
    REPO_ROOT,
    TIFF_GOLDENS,
    base_model_config,
)

RUBEM_COMMAND = [sys.executable, "-m", "rubem"]


def cli_environment():
    """Environment for a ``python -m rubem`` child that runs the checkout.

    The repository root goes first on ``PYTHONPATH`` so that the command works
    from any working directory whether or not the package is installed, and
    the packaged settings are used whatever the caller's ``PYTHON_ENVIRONMENT``.
    """
    env = dict(os.environ)
    env.pop("PYTHON_ENVIRONMENT", None)
    env["PYTHONPATH"] = os.pathsep.join(path for path in (REPO_ROOT, env.get("PYTHONPATH")) if path)
    return env


def run_cli(*args):
    return subprocess.check_output([*RUBEM_COMMAND, *args], cwd=REPO_ROOT, env=cli_environment())


def run_cli_capture(*args):
    """Run the CLI without raising, capturing both streams."""
    return subprocess.run(
        [*RUBEM_COMMAND, *args],
        cwd=REPO_ROOT,
        env=cli_environment(),
        capture_output=True,
        text=True,
        check=False,
    )


class TestCliApp:
    @pytest.mark.integration
    def test_rainy_days_grid_table_loads_in_pcraster(self, tmp_path):
        import numpy as np
        import pcraster as pcr
        import pcraster.framework as pcrfw

        from rubem.preprocessing._io import ValueScale, write_geotiff, write_pcraster_map

        directory = tmp_path / "daily"
        directory.mkdir()
        transform = (0, 1, 0, 1, 0, -1)
        clone = tmp_path / "clone.map"
        write_pcraster_map(clone, np.array([[1, 1, 0]]), ValueScale.BOOLEAN, transform)
        # The second active cell rains on one day in 2020 and two in 2021, the first never.
        wet = np.array([[0.0, 2.0, 0.0]], dtype=np.float32)
        dry = np.array([[0.0, 0.0, 40.0]], dtype=np.float32)
        for month in range(1, 13):
            for year, second_day in ((2020, dry), (2021, wet)):
                for day, values in enumerate((wet, second_day), 1):
                    path = directory / f"{year}-{month:02}-{day:02}.tif"
                    write_geotiff(path, values, transform, "", nodata=-9999)

        table = tmp_path / "rainy.txt"
        run_cli(
            "preprocess",
            "rainy-days",
            directory,
            "--clone",
            clone,
            "-o",
            table,
            "--max-missing",
            "1",
        )
        pcr.setclone(str(clone))
        for month in range(1, 13):
            assert pcr.cellvalue(pcrfw.lookupscalar(str(table), month), 1) == (0.75, True)

    @pytest.mark.integration
    def test_cli_app_help_ext(self):
        result = run_cli("--help")
        assert b"Usage: rubem [OPTIONS] COMMAND [ARGS]..." in result

    @pytest.mark.integration
    def test_cli_app_help_short(self):
        result = run_cli("-h")
        assert b"Usage: rubem [OPTIONS] COMMAND [ARGS]..." in result

    @pytest.mark.integration
    def test_cli_app_version_ext(self):
        result = run_cli("--version")
        assert b"RUBEM v" in result

    @pytest.mark.integration
    def test_cli_app_version_short(self):
        result = run_cli("-V")
        assert b"RUBEM v" in result

    @pytest.mark.integration
    def test_cli_app_no_args(self):
        with pytest.raises(subprocess.CalledProcessError):
            run_cli()

    @pytest.mark.integration
    def test_cli_app_invalid_args(self):
        with pytest.raises(subprocess.CalledProcessError):
            run_cli("run", "-c", "invalid_path")

    @pytest.mark.integration
    def test_cli_app_not_a_file_config(self):
        with pytest.raises(subprocess.CalledProcessError):
            run_cli("run", "-c", os.path.dirname(__file__))

    @pytest.mark.integration
    def test_cli_app_invalid_extension_config_json_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = os.path.join(temp_dir, "bagheera.jaguar")
            with open(file=config_path, mode="w", encoding="utf8") as f:
                f.write(json.dumps(base_model_config(temp_dir)))

            with pytest.raises(subprocess.CalledProcessError):
                run_cli("run", "-c", config_path)

    @pytest.mark.integration
    def test_cli_app_invalid_config_json_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = os.path.join(temp_dir, "config.json")
            with open(file=config_path, mode="w", encoding="utf8") as f:
                f.write("invalid_json")

            with pytest.raises(subprocess.CalledProcessError):
                run_cli("run", "-c", config_path)

    @pytest.mark.integration
    def test_cli_app_empty_config_json_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = os.path.join(temp_dir, "config.json")
            with open(file=config_path, mode="w", encoding="utf8") as f:
                f.write(json.dumps({}))

            with pytest.raises(subprocess.CalledProcessError):
                run_cli("run", "-c", config_path)

    @pytest.mark.integration
    def test_cli_app_reports_an_invalid_configuration(self):
        """An unreadable configuration is reported on the console, without a traceback.

        The packaged ``appsettings.json`` carries no ``logging`` block, so the CLI
        falls back to its built-in configuration. That configuration must keep the
        loggers created at import time -- ``rubem.cli``'s own among them -- enabled,
        otherwise these diagnostics are dropped and the run fails in silence.
        """
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = os.path.join(temp_dir, "config.json")
            with open(file=config_path, mode="w", encoding="utf8") as f:
                f.write("invalid_json")

            result = run_cli_capture("run", "-c", config_path)

        assert result.returncode == 1
        assert "Invalid configuration:" in result.stderr
        assert "Error parsing JSON file" in result.stderr
        assert "Traceback" not in result.stderr

    @pytest.mark.integration
    def test_cli_app_legacy_spelling_still_runs(self):
        """``rubem -c <config>`` keeps working for one minor release, with a warning."""
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = os.path.join(temp_dir, "config.json")
            with open(file=config_path, mode="w", encoding="utf8") as f:
                f.write(json.dumps(base_model_config(temp_dir)))

            result = run_cli_capture("-s", "-c", config_path)

            assert result.returncode == 0, result.stderr
            assert "Simulation finished successfully!" in result.stdout
            assert "is deprecated; use 'rubem run -c <config>'" in result.stderr
            assert os.path.exists(os.path.join(temp_dir, CSV_GOLDENS[0]))

    def _run_and_compare(self, temp_dir, *cli_flags):
        config_path = os.path.join(temp_dir, "config.json")
        with open(file=config_path, mode="w", encoding="utf8") as f:
            f.write(json.dumps(base_model_config(temp_dir)))

        run_cli("run", *cli_flags, "-c", config_path)

        self._compare_with_goldens(temp_dir)

    def _compare_with_goldens(self, temp_dir):
        for raster_file in RASTER_GOLDENS + TIFF_GOLDENS:
            candidate = os.path.join(temp_dir, raster_file)
            assert os.path.exists(candidate), f"missing output {raster_file}"
            result = compare_rasters(candidate, os.path.join(GOLDEN_DIR, raster_file))
            assert result.equal, f"{raster_file}:\n{result.report()}"

        for table_file in CSV_GOLDENS:
            candidate = os.path.join(temp_dir, table_file)
            assert os.path.exists(candidate), f"missing output {table_file}"
            result = compare_csv(candidate, os.path.join(GOLDEN_DIR, table_file))
            assert result.equal, f"{table_file}:\n{result.report()}"

    @pytest.mark.slow
    @pytest.mark.integration
    def test_cli_app_valid_config_json_file(self):
        """Run the model on the synthetic dataset and compare with the goldens.

        .. note::

            To obtain reproducible results, the LDD raster must be set.
            See the `LDD` section in the `config.json` file.
            Refer to LabSid-USP/RUBEM#120 for more information.
        """
        with tempfile.TemporaryDirectory() as temp_dir:
            self._run_and_compare(temp_dir)

    @pytest.mark.slow
    @pytest.mark.integration
    def test_cli_app_reports_progress_on_stdout(self):
        """The console output documented in doc/source/tutorials.rst."""
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = os.path.join(temp_dir, "config.json")
            with open(file=config_path, mode="w", encoding="utf8") as f:
                f.write(json.dumps(base_model_config(temp_dir)))

            output = run_cli("run", "-c", config_path).decode("utf8")

        for expected in (
            "Loading configuration and validating inputs...",
            "Simulation started...",
            "## Timestep 1 of 2",
            "Simulation finished successfully!",
            "Elapsed time:",
        ):
            assert expected in output, f"missing progress line: {expected!r}\n{output}"

    @pytest.mark.slow
    @pytest.mark.integration
    def test_cli_app_skip_input_data_validation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._run_and_compare(temp_dir, "-s")

    @pytest.mark.integration
    def test_cli_app_refuses_allowing_blocking_problems_with_skipped_validation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = os.path.join(temp_dir, "config.json")
            with open(file=config_path, mode="w", encoding="utf8") as f:
                f.write(json.dumps(base_model_config(temp_dir)))

            result = run_cli_capture("run", "-s", "--allow-blocking-problems", "-c", config_path)

        assert result.returncode == 2
        assert "Invalid value for '--allow-blocking-problems'" in result.stderr
        assert "Loading configuration" not in result.stdout

    @pytest.mark.slow
    @pytest.mark.integration
    def test_cli_app_allows_blocking_problems(self):
        """A forced run over a table that fails a check the run never reads.

        The rainy days table lacks December, which the January and February
        run does not use, so the outputs still match the goldens.
        """
        with tempfile.TemporaryDirectory() as temp_dir:
            config = base_model_config(temp_dir)
            rainy_days = os.path.join(temp_dir, "rainydays.txt")
            # The line endings of the fixture are kept as they are on every platform.
            with open(config["TABLES"]["rainydays"], encoding="utf8", newline="") as source:
                rows = [line for line in source if not line.startswith("12")]
            with open(rainy_days, "w", encoding="utf8", newline="") as f:
                f.writelines(rows)
            config["TABLES"]["rainydays"] = rainy_days
            config_path = os.path.join(temp_dir, "config.json")
            with open(file=config_path, mode="w", encoding="utf8") as f:
                f.write(json.dumps(config))

            refused = run_cli_capture("run", "-c", config_path)
            assert refused.returncode == 1
            assert "The configuration has 1 blocking problem(s)" in refused.stderr

            result = run_cli_capture("run", "--allow-blocking-problems", "-c", config_path)

            assert result.returncode == 0, result.stderr
            assert "Simulation finished successfully!" in result.stdout
            assert "[ERR]" in result.stderr
            assert "Rainy days lookup table does not cover every month" in result.stderr
            assert "Simulation continues despite 1 blocking problem(s)." in result.stderr
            self._compare_with_goldens(temp_dir)

    @pytest.mark.slow
    @pytest.mark.integration
    def test_cli_app_runs_from_any_working_directory(self):
        """The run must not depend on, or change, the caller's cwd."""
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = os.path.join(temp_dir, "out")
            os.makedirs(output_dir)
            scratch_cwd = os.path.join(temp_dir, "elsewhere")
            os.makedirs(scratch_cwd)
            config_path = os.path.join(temp_dir, "config.json")
            with open(file=config_path, mode="w", encoding="utf8") as f:
                f.write(json.dumps(base_model_config(output_dir)))

            subprocess.check_output(
                [*RUBEM_COMMAND, "run", "-c", config_path], cwd=scratch_cwd, env=cli_environment()
            )

            assert not os.listdir(scratch_cwd)
            for raster_file in RASTER_GOLDENS + TIFF_GOLDENS:
                result = compare_rasters(
                    os.path.join(output_dir, raster_file),
                    os.path.join(GOLDEN_DIR, raster_file),
                )
                assert result.equal, f"{raster_file}:\n{result.report()}"
            for table_file in CSV_GOLDENS:
                result = compare_csv(
                    os.path.join(output_dir, table_file),
                    os.path.join(GOLDEN_DIR, table_file),
                )
                assert result.equal, f"{table_file}:\n{result.report()}"
