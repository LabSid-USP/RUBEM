"""Argparse adapter for the configuration path check."""

import argparse
import logging

from .config_path import validate_config_path

logger = logging.getLogger(__name__)


def file_path_cli_arg_validator(path: str) -> str:
    """Check a configuration path given on an argparse command line.

    :param path: The configuration file path.
    :type path: str

    :returns: The path, unchanged.
    :rtype: str

    :raises argparse.ArgumentTypeError: If
        :func:`~rubem.validation.config_path.validate_config_path` rejects the path
        or the file system cannot report on it.
    """
    try:
        validate_config_path(path)
    except (ValueError, OSError) as error:
        logger.error("%s", error)
        raise argparse.ArgumentTypeError(str(error)) from error
    return path
