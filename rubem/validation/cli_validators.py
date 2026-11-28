"""Compatibility adapter for argparse callers."""

import argparse
import logging
from pathlib import Path

from .config_path import validate_config_path

logger = logging.getLogger(__name__)


def file_path_cli_arg_validator(path: str) -> str:
    try:
        validate_config_path(Path(path))
    except ValueError as error:
        logger.error("%s", error)
        raise argparse.ArgumentTypeError(str(error)) from error
    return path
