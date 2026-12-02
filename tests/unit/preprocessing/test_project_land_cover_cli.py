"""The CLI maps options onto the projection function and presents its result."""

from unittest.mock import Mock

import pytest

from rubem.cli import main
from rubem.preprocessing import land_cover

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("restore_logging")]


@pytest.fixture
def command(tmp_path):
    source = tmp_path / "input"
    source.touch()
    argv = ["preprocess", "project-land-cover", "--output-dir", str(tmp_path)]
    for option in (
        "clone",
        "projected-erosivity",
        "erodibility",
        "ls",
        "base-cover",
        "lookup-table",
    ):
        argv.extend([f"--{option}", str(source)])
    return argv


def test_command_maps_paths_history_and_classes(command, tmp_path, monkeypatch, capsys):
    source = tmp_path / "input"
    second = tmp_path / "later"
    second.touch()
    manifest = tmp_path / "manifest.csv"
    project = Mock(return_value=manifest)
    monkeypatch.setattr(land_cover, "project_land_cover", project)
    main(
        [
            *command,
            "--history-ndvi",
            str(source),
            "--history-cover",
            str(second),
            "--history-ndvi",
            str(second),
            "--history-cover",
            str(source),
            "--absolute-tolerance",
            "12",
            "--fixed-class",
            "9",
            "--fixed-class",
            "23",
        ]
    )
    project.assert_called_once_with(
        clone=source,
        base_ndvi=None,
        base_erosivity=None,
        projected_erosivity=source,
        erodibility=source,
        ls=source,
        base_cover=source,
        lookup_tables=[source],
        output_dir=tmp_path,
        samples=None,
        history=[(source, second), (second, source)],
        percent_change=None,
        absolute_tolerance=12.0,
        fixed_classes=[9, 23],
        protected_mask=None,
    )
    assert capsys.readouterr().out.strip() == str(manifest)


def test_history_pair_count_mismatch_is_reported(command, tmp_path, capsys):
    with pytest.raises(SystemExit) as error:
        main([*command, "--history-ndvi", str(tmp_path / "input")])
    assert error.value.code == 1
    assert "one --history-cover for each --history-ndvi" in capsys.readouterr().err


def test_command_reports_projection_errors(command, monkeypatch, capsys):
    project = Mock(side_effect=ValueError("Supply exactly one of percent or absolute."))
    monkeypatch.setattr(land_cover, "project_land_cover", project)
    with pytest.raises(SystemExit) as error:
        main(command)
    assert error.value.code == 1
    assert "exactly one" in capsys.readouterr().err


@pytest.mark.parametrize(
    "extra",
    [
        ["--percent-change", "-101"],
        ["--absolute-tolerance", "-1"],
    ],
)
def test_tolerance_bounds_are_usage_errors(command, extra):
    with pytest.raises(SystemExit) as error:
        main([*command, *extra])
    assert error.value.code == 2


def test_lookup_table_is_required(command):
    del command[-2:]
    with pytest.raises(SystemExit) as error:
        main(command)
    assert error.value.code == 2
