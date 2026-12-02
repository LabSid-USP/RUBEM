"""Validation for callers that require a readable JSON configuration file."""

import os
from pathlib import Path


def validate_config_path(path: Path) -> None:
    """Raise ValueError if the path cannot name a readable, nonempty JSON file."""
    if not path.exists():
        raise ValueError(f'Specified file path "{path}" does not exist.')
    if not path.is_file():
        raise ValueError(f'Specified file path "{path}" is not a valid file.')
    if not os.access(path, os.R_OK):
        raise ValueError(f'Specified file path "{path}" is not readable.')
    if path.stat().st_size == 0:
        raise ValueError(f'Specified file path "{path}" is empty.')
    if path.suffix != ".json":
        raise ValueError(
            f'Specified file path "{path}" is not a valid file format. '
            "Only JSON file format is supported."
        )
