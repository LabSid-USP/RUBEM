"""Validation for callers that require a readable JSON configuration file."""

import os
from pathlib import Path


def validate_config_path(path: str | os.PathLike[str]) -> None:
    """Check that a path names a readable, nonempty JSON file.

    :param path: The configuration file path.
    :type path: str | os.PathLike[str]

    :raises ValueError: If the path does not exist, is not a regular file, is
        not readable, is empty or does not end in ``.json``.
    :raises OSError: If the file system cannot report on the path.
    """
    shown = os.fspath(path)
    resolved = Path(shown)
    if not resolved.exists():
        raise ValueError(f'Specified file path "{shown}" does not exist.')
    # Checked on the path as given: pathlib drops a trailing separator, and a
    # file name followed by one is not a file.
    if not os.path.isfile(shown):  # noqa: PTH113
        raise ValueError(f'Specified file path "{shown}" is not a valid file.')
    if not os.access(shown, os.R_OK):
        raise ValueError(f'Specified file path "{shown}" is not readable.')
    if resolved.stat().st_size == 0:
        raise ValueError(f'Specified file path "{shown}" is empty.')
    if resolved.suffix != ".json":
        raise ValueError(
            f'Specified file path "{shown}" is not a valid file format. '
            "Only JSON file format is supported."
        )
