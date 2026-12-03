import json
import logging
import sys

import humanize
import pytest

from rubem import __release__
from rubem.cli import main
from rubem.configuration.app_settings import AppSettings
from tests.helpers.synthetic import series_name, write_synthetic_dataset


class SettingsOverride:
    """Stand in for ``AppSettings`` with a few settings replaced.

    The command line asks the class for ``AppSettings.default()``, so the
    replacement is installed as the class and answers that call with this
    object. Every setting that is not overridden comes from the packaged
    ``appsettings.json``.
    """

    def __init__(self, **overrides):
        self.overrides = overrides
        self.packaged = AppSettings.default()

    def default(self):
        return self

    def get_setting(self, key):
        if key in self.overrides:
            return self.overrides[key]
        return self.packaged.get_setting(key)


@pytest.fixture(name="config")
def config_fixture(tmp_path):
    return write_synthetic_dataset(str(tmp_path))


@pytest.fixture(name="config_path")
def config_path_fixture(tmp_path, config):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf8")
    return path


def drop_december_from_rainy_days(config):
    """Leave the rainy days table without December: a blocking problem the
    two-step run (January and February) never reads."""
    with open(config["TABLES"]["rainydays"], "w", encoding="utf8") as f:
        for month in range(1, 12):
            f.write(f"{month}\t{10 + month % 3}\n")


@pytest.fixture(name="english_humanize")
def english_humanize_fixture():
    """Leave ``humanize`` in its default language whatever a test activated."""
    yield
    humanize.i18n.deactivate()


class TestCliRun:
    """Exercise the command line in process, where its output can be read."""

    @pytest.mark.unit
    def test_missing_dependencies_exit_with_installation_guidance(
        self, config_path, monkeypatch, restore_logging
    ):
        from rubem import _deps

        monkeypatch.setattr(_deps, "missing_runtime_deps", lambda: ["pcraster"])
        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(config_path)])
        assert error.value.code == _deps.runtime_deps_message(["pcraster"])

    @pytest.mark.unit
    def test_an_unexpected_import_error_propagates(self, config_path, monkeypatch, restore_logging):
        failure = ImportError("unexpected import failure")

        def fail():
            raise failure

        monkeypatch.setattr("rubem.cli.require_runtime_deps", fail)

        with pytest.raises(ImportError) as error:
            main(["run", "-c", str(config_path)])

        assert error.value is failure

    @pytest.mark.unit
    def test_run_prints_the_documented_progress(
        self, tmp_path, config_path, capsys, restore_logging
    ):
        """The console output promised by doc/source/tutorials.rst."""
        main(["run", "-c", str(config_path)])

        output = capsys.readouterr().out
        for expected in (
            "Loading configuration and validating inputs...",
            "Simulation started...",
            "## Timestep 1 of 2",
            "Simulation finished successfully!",
            "Elapsed time:",
        ):
            assert expected in output, f"missing progress line: {expected!r}\n{output}"
        assert (tmp_path / "out" / "tss_itp.csv").is_file()

    @pytest.mark.unit
    def test_arguments_default_to_the_interpreter_ones(
        self, config_path, monkeypatch, capsys, restore_logging
    ):
        """The console script calls ``main()`` without arguments."""
        monkeypatch.setattr(sys, "argv", ["rubem", "run", "-s", "-c", str(config_path)])

        main()

        assert "Simulation finished successfully!" in capsys.readouterr().out

    @pytest.mark.unit
    def test_skipping_validation_says_so(self, config_path, capsys, restore_logging):
        main(["run", "-s", "-c", str(config_path)])

        output = capsys.readouterr().out
        assert "Loading configuration...\n" in output
        assert "Simulation finished successfully!" in output

    @pytest.mark.unit
    def test_a_failing_run_logs_one_traceback(
        self, config_path, monkeypatch, capsys, restore_logging
    ):
        """The library reports the failure; only the CLI prints its traceback."""
        from pcraster.framework import DynamicFramework

        def fail(self):
            raise RuntimeError("the framework failed")

        monkeypatch.setattr(DynamicFramework, "run", fail)

        with pytest.raises(SystemExit):
            main(["run", "-c", str(config_path)])

        logged = capsys.readouterr().err
        assert logged.count("Traceback (most recent call last)") == 1
        assert "Simulation failed: the framework failed" in logged

    @pytest.mark.unit
    def test_an_invalid_configuration_exits_with_one_without_a_traceback(
        self, tmp_path, capsys, restore_logging
    ):
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps({}), encoding="utf8")

        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(config_path)])

        captured = capsys.readouterr().err
        assert error.value.code == 1
        assert "Invalid configuration:" in captured
        assert "SIM_TIME" in captured and "Field required" in captured
        assert "Traceback" not in captured

    @pytest.mark.unit
    def test_a_value_error_setting_up_the_framework_is_a_configuration_error(
        self, config_path, monkeypatch, capsys, restore_logging
    ):
        def fail(*args, **kwargs):
            raise ValueError("invalid simulation period")

        monkeypatch.setattr("rubem.core.DynamicFramework", fail)

        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(config_path)])

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "Invalid configuration: invalid simulation period" in captured.err
        assert "Traceback" not in captured.err
        assert "Simulation started..." not in captured.out

    @pytest.mark.unit
    def test_a_value_error_from_the_run_is_not_an_invalid_configuration(
        self, config_path, monkeypatch, capsys, restore_logging
    ):
        """A ``ValueError`` raised once the model is running is a crash, not a bad config."""
        from pcraster.framework import DynamicFramework

        def fail(self):
            raise ValueError("the framework failed")

        monkeypatch.setattr(DynamicFramework, "run", fail)

        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(config_path)])

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "RUBEM unexpectedly quit." in captured.err
        assert "Traceback (most recent call last)" in captured.err
        assert "Invalid configuration" not in captured.err

    @pytest.mark.unit
    def test_a_value_error_from_the_csv_export_is_not_an_invalid_configuration(
        self, config_path, monkeypatch, capsys, restore_logging
    ):
        """A ``ValueError`` from the post-run CSV export happens after a successful run."""

        def fail(*args, **kwargs):
            raise ValueError("cannot export the tables")

        monkeypatch.setattr("rubem.core.tss2csv", fail)

        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(config_path)])

        captured = capsys.readouterr()
        assert error.value.code == 1
        # The framework run itself succeeded; only the export afterwards failed.
        assert "Elapsed time:" in captured.out
        assert "RUBEM unexpectedly quit." in captured.err
        assert "Traceback (most recent call last)" in captured.err
        assert "Invalid configuration" not in captured.err

    @pytest.mark.unit
    def test_an_interrupted_run_exits_with_two(
        self, config_path, monkeypatch, capsys, restore_logging
    ):
        from pcraster.framework import DynamicFramework

        def interrupt(self):
            raise KeyboardInterrupt

        monkeypatch.setattr(DynamicFramework, "run", interrupt)

        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(config_path)])

        captured = capsys.readouterr()
        assert error.value.code == 2
        assert "RUBEM was interrupted by the user." in captured.err
        assert "Elapsed time:" in captured.out


class TestCliAllowBlockingProblems:
    """``--allow-blocking-problems`` reports the blocking problems and runs anyway."""

    @pytest.mark.unit
    def test_a_blocking_problem_stops_the_run_by_default(
        self, config, config_path, capsys, restore_logging
    ):
        drop_december_from_rainy_days(config)

        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(config_path)])

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "Invalid configuration: The configuration has 1 blocking problem(s):" in captured.err
        assert "Rainy days lookup table does not cover every month" in captured.err
        assert "Simulation started..." not in captured.out

    @pytest.mark.unit
    def test_the_option_logs_the_blocking_problems_as_errors_and_runs(
        self, tmp_path, config, config_path, capsys, restore_logging
    ):
        drop_december_from_rainy_days(config)

        main(["run", "-c", str(config_path), "--allow-blocking-problems"])

        captured = capsys.readouterr()
        assert "Loading configuration and validating inputs..." in captured.out
        assert "Simulation started..." in captured.out
        assert "Simulation finished successfully!" in captured.out
        assert (tmp_path / "out" / "tss_itp.csv").is_file()
        assert (
            "[ERR] rubem.configuration.model_configuration: Configuration problem: "
            "Rainy days lookup table does not cover every month.: Missing months: [12]."
        ) in captured.err
        assert (
            "[ERR] rubem.configuration.model_configuration: "
            "Simulation continues despite 1 blocking problem(s)."
        ) in captured.err
        assert "Invalid configuration" not in captured.err

    @pytest.mark.unit
    def test_the_option_stays_silent_without_blocking_problems(
        self, config_path, capsys, restore_logging
    ):
        main(["run", "-c", str(config_path), "--allow-blocking-problems"])

        captured = capsys.readouterr()
        assert "Simulation finished successfully!" in captured.out
        assert "[ERR]" not in captured.err
        assert "continues despite" not in captured.err

    @pytest.mark.unit
    def test_a_forced_run_that_fails_exits_with_one(
        self, config, config_path, capsys, restore_logging
    ):
        """A structural problem forced past validation fails inside the run."""
        import os

        os.remove(os.path.join(config["DIRECTORIES"]["prec"], series_name("prec", 2)))

        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(config_path), "--allow-blocking-problems"])

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "precipitation raster series is incomplete" in captured.err
        assert "Simulation continues despite 1 blocking problem(s)." in captured.err
        assert "Simulation started..." in captured.out
        assert "Simulation finished successfully!" not in captured.out
        assert "RUBEM unexpectedly quit." in captured.err

    @pytest.mark.unit
    def test_a_configuration_that_does_not_parse_is_still_fatal(
        self, tmp_path, capsys, restore_logging
    ):
        config_path = tmp_path / "config.json"
        config_path.write_text(json.dumps({}), encoding="utf8")

        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(config_path), "--allow-blocking-problems"])

        captured = capsys.readouterr()
        assert error.value.code == 1
        assert "Invalid configuration:" in captured.err
        assert "Simulation started..." not in captured.out

    @pytest.mark.unit
    @pytest.mark.parametrize("skip", ["-s", "--skip-inputs-validation"])
    def test_the_option_cannot_be_combined_with_skipping_the_validation(
        self, config_path, capsys, restore_logging, skip
    ):
        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(config_path), skip, "--allow-blocking-problems"])

        captured = capsys.readouterr()
        assert error.value.code == 2
        assert "Usage: rubem run [OPTIONS]" in captured.err
        assert (
            "Invalid value for '--allow-blocking-problems': cannot be combined with "
            "'-s' / '--skip-inputs-validation'"
        ) in captured.err
        assert "Loading configuration" not in captured.out

    @pytest.mark.unit
    def test_the_legacy_spelling_does_not_take_the_option(
        self, config_path, capsys, restore_logging
    ):
        """``rubem -c <config> --allow-blocking-problems`` is not mapped to ``run``."""
        with pytest.raises(SystemExit) as error:
            main(["-c", str(config_path), "--allow-blocking-problems"])

        captured = capsys.readouterr()
        assert error.value.code == 2
        assert "No such option" in captured.err
        assert "Loading configuration" not in captured.out

    @pytest.mark.unit
    def test_the_help_describes_the_option(self, capsys, restore_logging):
        with pytest.raises(SystemExit) as error:
            main(["run", "-h"])

        assert error.value.code == 0
        assert "--allow-blocking-problems" in capsys.readouterr().out


class TestCliArguments:
    @pytest.mark.unit
    @pytest.mark.parametrize("flag", ["--version", "-V"])
    def test_version_is_printed_and_exits_cleanly(self, capsys, restore_logging, flag):
        with pytest.raises(SystemExit) as error:
            main([flag])

        assert error.value.code == 0
        assert capsys.readouterr().out == f"RUBEM v{__release__}\n"


class TestConfigSchema:
    @pytest.mark.unit
    def test_prints_the_legacy_schema_as_json(self, capsys, restore_logging):
        import json

        main(["config", "schema", "--format", "legacy"])

        schema = json.loads(capsys.readouterr().out)
        assert schema["title"] == "ModelConfigurationFile"
        assert set(schema["required"]) >= {"SIM_TIME", "RASTERS", "TABLES"}

    @pytest.mark.unit
    def test_the_legacy_schema_dates_match_the_loader_pattern(self, capsys, restore_logging):
        import json

        main(["config", "schema", "--format", "legacy"])

        schema = json.loads(capsys.readouterr().out)
        sim_time = schema["$defs"]["SimTime"]["properties"]
        for field in ("start", "end"):
            assert sim_time[field]["type"] == "string"
            assert sim_time[field]["pattern"] == r"^\d{2}/\d{2}/\d{4}$"
            assert "format" not in sim_time[field]

    @pytest.mark.unit
    def test_1_0_is_the_default_format(self, capsys, restore_logging):
        import json

        main(["config", "schema"])

        assert "simulation_period" in json.loads(capsys.readouterr().out)["properties"]

    @pytest.mark.unit
    def test_an_unknown_format_is_rejected(self, capsys, restore_logging):
        with pytest.raises(SystemExit) as error:
            main(["config", "schema", "--format", "yaml"])

        assert error.value.code == 2

    @pytest.mark.unit
    def test_the_configuration_file_is_required(self, capsys, restore_logging):
        with pytest.raises(SystemExit) as error:
            main(["run"])

        assert error.value.code == 2
        assert "Missing option '-c' / '--configfile'" in capsys.readouterr().err

    @pytest.mark.unit
    def test_no_arguments_prints_the_help(self, capsys, restore_logging):
        with pytest.raises(SystemExit) as error:
            main([])

        assert error.value.code == 2
        output = capsys.readouterr()
        assert "Usage: rubem [OPTIONS] COMMAND [ARGS]..." in output.out + output.err
        assert "run" in output.out + output.err and "config" in output.out + output.err

    @pytest.mark.unit
    def test_help_lists_the_commands_and_the_epilog(self, capsys, restore_logging):
        with pytest.raises(SystemExit) as error:
            main(["--help"])

        assert error.value.code == 0
        output = capsys.readouterr().out
        assert "Run a simulation from a configuration file." in output
        assert "ABSOLUTELY NO WARRANTY" in output

    @pytest.mark.unit
    def test_an_unknown_command_is_rejected(self, capsys, restore_logging):
        with pytest.raises(SystemExit) as error:
            main(["bogus"])

        assert error.value.code == 2
        assert "No such command 'bogus'" in capsys.readouterr().err

    @pytest.mark.unit
    def test_the_legacy_spelling_still_runs_with_a_deprecation_warning(
        self, config_path, capsys, restore_logging
    ):
        with pytest.warns(DeprecationWarning, match="rubem run -c"):
            main(["-s", "-c", str(config_path)])

        captured = capsys.readouterr()
        assert "Simulation finished successfully!" in captured.out
        assert "is deprecated; use 'rubem run -c <config>'" in captured.err

    @pytest.mark.unit
    def test_the_legacy_spelling_needs_the_configuration_option(self, capsys, restore_logging):
        """Bare unknown options are not mapped to ``run``: the error names the command line."""
        with pytest.raises(SystemExit) as error:
            main(["-s"])

        assert error.value.code == 2
        assert "No such option: -s" in capsys.readouterr().err

    @pytest.mark.unit
    def test_a_missing_configuration_file_is_rejected_before_anything_runs(
        self, tmp_path, capsys, restore_logging
    ):
        missing = tmp_path / "missing.json"

        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(missing)])

        captured = capsys.readouterr()
        assert error.value.code == 2
        assert f'Specified file path "{missing}" does not exist.' in captured.err
        assert "Loading configuration" not in captured.out

    @pytest.mark.unit
    def test_a_configuration_file_the_system_cannot_inspect_is_a_usage_error(
        self, config_path, monkeypatch, capsys, restore_logging
    ):
        def deny(path):
            raise PermissionError(f"Permission denied: '{path}'")

        monkeypatch.setattr("rubem.cli.validate_config_path", deny)

        with pytest.raises(SystemExit) as error:
            main(["run", "-c", str(config_path)])

        assert error.value.code == 2
        assert "Permission denied" in capsys.readouterr().err

    @pytest.mark.unit
    def test_an_unexpected_error_checking_the_configuration_file_propagates(
        self, config_path, monkeypatch, restore_logging
    ):
        failure = RuntimeError("unexpected failure")

        def fail(path):
            raise failure

        monkeypatch.setattr("rubem.cli.validate_config_path", fail)

        with pytest.raises(RuntimeError) as error:
            main(["run", "-c", str(config_path)])

        assert error.value is failure


class TestCliSettings:
    @pytest.mark.unit
    def test_a_custom_logging_configuration_is_applied(
        self, config_path, monkeypatch, capsys, restore_logging
    ):
        """A ``logging`` block in the settings replaces the default console setup."""
        monkeypatch.setattr(
            "rubem.cli.AppSettings",
            SettingsOverride(
                logging={
                    "version": 1,
                    "formatters": {"custom": {"format": "custom-format %(message)s"}},
                    "handlers": {
                        "console": {
                            "class": "logging.StreamHandler",
                            "formatter": "custom",
                            "level": "INFO",
                        }
                    },
                    "root": {"handlers": ["console"], "level": "INFO"},
                }
            ),
        )

        main(["run", "-s", "-c", str(config_path)])

        assert logging.getLogger().level == logging.INFO
        assert "custom-format RUBEM successfully finished!" in capsys.readouterr().err

    @pytest.mark.unit
    def test_the_configured_language_localizes_the_elapsed_time(
        self, config_path, monkeypatch, capsys, restore_logging, english_humanize
    ):
        monkeypatch.setattr("rubem.cli.AppSettings", SettingsOverride(i18n={"language": "pt_BR"}))

        main(["run", "-s", "-c", str(config_path)])

        output = capsys.readouterr().out
        assert "Elapsed time:" in output
        assert "segundo" in output
        assert "second" not in output

    @pytest.mark.unit
    def test_an_unavailable_language_is_reported_and_english_is_kept(
        self, config_path, monkeypatch, capsys, restore_logging, english_humanize
    ):
        monkeypatch.setattr("rubem.cli.AppSettings", SettingsOverride(i18n={"language": "xx_XX"}))

        main(["run", "-s", "-c", str(config_path)])

        captured = capsys.readouterr()
        assert "Failed to set language" in captured.err
        assert "second" in captured.out

    @pytest.mark.unit
    def test_english_needs_no_activation(self, config_path, monkeypatch, capsys, restore_logging):
        def refuse(language):
            raise AssertionError(f"activate called for {language}")

        monkeypatch.setattr(humanize.i18n, "activate", refuse)
        monkeypatch.setattr("rubem.cli.AppSettings", SettingsOverride(i18n={"language": "en_US"}))

        main(["run", "-s", "-c", str(config_path)])

        assert "Simulation finished successfully!" in capsys.readouterr().out
