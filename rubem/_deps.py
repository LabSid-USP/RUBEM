"""Dependency availability checks and installation guidance."""

import importlib.util

_CONDA_ONLY_DEPENDENCIES = ("pcraster", "osgeo")
_PREPROCESSING_DEPENDENCIES = ("pykrige", "skgstat")
_CALIBRATION_DEPENDENCIES = ("scipy",)
_ENVIRONMENT_YML_URL = "https://github.com/LabSid-USP/RUBEM/blob/main/environment.yml"


def _missing_dependencies(names: tuple[str, ...]) -> list[str]:
    """Find dependencies with no discoverable import spec, without importing them."""
    missing = []
    for name in names:
        try:
            found = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            missing.append(name)
    return missing


def missing_runtime_deps() -> list[str]:
    """Return the conda-only runtime dependencies that cannot be found."""
    return _missing_dependencies(_CONDA_ONLY_DEPENDENCIES)


def runtime_deps_message(missing: list[str]) -> str:
    """Return the installation guidance for the missing runtime dependencies.

    :param missing: The missing dependency names, see :func:`missing_runtime_deps`.
    """
    return (
        "RUBEM cannot run because the following conda-only dependencies are "
        f"not installed: {', '.join(missing)}. Install them from conda-forge, "
        "for example with 'conda install -c conda-forge pcraster gdal' (or the "
        "micromamba equivalent), and run RUBEM from that environment. The pinned "
        f"specification is environment.yml: {_ENVIRONMENT_YML_URL}"
    )


def missing_preprocessing_deps() -> list[str]:
    """Return the optional kriging dependencies that cannot be found."""
    return _missing_dependencies(_PREPROCESSING_DEPENDENCIES)


def preprocessing_deps_message(missing: list[str]) -> str:
    """Return the installation guidance for the missing kriging dependencies."""
    return (
        "This preprocessing tool needs the optional dependencies "
        f"{', '.join(missing)}. Install them with 'pip install \"rubem[preprocessing]\"'."
    )


def missing_calibration_deps() -> list[str]:
    """Return the optional calibration dependencies that cannot be found."""
    return _missing_dependencies(_CALIBRATION_DEPENDENCIES)


def calibration_deps_message(missing: list[str] | None = None) -> str:
    """Return the installation guidance for the missing calibration dependencies.

    :param missing: The missing dependency names, see
        :func:`missing_calibration_deps`. Defaults to ``None``, which names
        every optional calibration dependency.
    """
    names = list(_CALIBRATION_DEPENDENCIES) if missing is None else missing
    plural = "dependencies" if len(names) > 1 else "dependency"
    return (
        f"Calibration needs the optional {plural} {', '.join(names)}. "
        "Install it with 'pip install \"rubem[calibration]\"'."
    )
