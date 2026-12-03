import os
import sys
from pathlib import Path

import pytest

from rubem.validation.config_path import validate_config_path


def write(path, text="{}"):
    path.write_text(text, encoding="utf8")
    return path


class TestValidateConfigPath:
    @pytest.mark.unit
    @pytest.mark.parametrize("as_type", [str, Path])
    def test_a_readable_json_file_passes(self, tmp_path, as_type):
        target = write(tmp_path / "config.json")

        assert validate_config_path(as_type(target)) is None

    @pytest.mark.unit
    @pytest.mark.parametrize(
        "name, text, message",
        [
            ("absent.json", None, "does not exist."),
            ("folder.json", None, "is not a valid file."),
            ("config.json", "", "is empty."),
            ("config.txt", "{}", "is not a valid file format. Only JSON file format is supported."),
        ],
    )
    def test_an_unusable_path_raises_value_error(self, tmp_path, name, text, message):
        target = tmp_path / name
        if name == "folder.json":
            target.mkdir()
        elif text is not None:
            write(target, text)

        with pytest.raises(ValueError) as error:
            validate_config_path(target)

        assert str(error.value) == f'Specified file path "{target}" {message}'

    @pytest.mark.unit
    def test_an_unreadable_file_raises_value_error(self, tmp_path, monkeypatch):
        target = write(tmp_path / "config.json")
        monkeypatch.setattr(os, "access", lambda path, mode: False)

        with pytest.raises(ValueError) as error:
            validate_config_path(target)

        assert str(error.value) == f'Specified file path "{target}" is not readable.'

    @pytest.mark.unit
    def test_a_file_system_error_is_not_turned_into_a_value_error(self, tmp_path, monkeypatch):
        target = write(tmp_path / "config.json")
        failure = PermissionError("permission denied")

        def deny(path, mode):
            raise failure

        monkeypatch.setattr(os, "access", deny)

        with pytest.raises(PermissionError) as error:
            validate_config_path(target)

        assert error.value is failure

    @pytest.mark.unit
    def test_the_message_names_the_path_as_given(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)

        with pytest.raises(ValueError) as error:
            validate_config_path("./absent.json")

        assert str(error.value) == 'Specified file path "./absent.json" does not exist.'

    @pytest.mark.unit
    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX resolves a trailing separator")
    def test_a_file_name_with_a_trailing_separator_is_not_readable(self, tmp_path):
        target = write(tmp_path / "config.json")
        given = f"{target}/"

        with pytest.raises(ValueError) as error:
            validate_config_path(given)

        assert str(error.value) == f'Specified file path "{given}" is not readable.'
