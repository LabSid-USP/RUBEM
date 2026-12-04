"""Diagnostics for the conda-only native runtime dependencies."""

import importlib.util

_CONDA_ONLY_DEPENDENCIES = ("pcraster", "osgeo")
_ENVIRONMENT_YML_URL = "https://github.com/LabSid-USP/RUBEM/blob/main/environment.yml"


class MissingDependencyError(ImportError):
    """A requested operation needs dependencies that are absent or broken."""


def _missing_dependencies(names: tuple[str, ...]) -> list[str]:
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
    """Return the missing or broken conda-only dependencies in lookup order."""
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


def require_runtime_deps() -> None:
    """Fail fast with guidance when pcraster or GDAL are not importable.

    :raises MissingDependencyError: If any conda-only dependency is missing.
    """
    missing = missing_runtime_deps()
    if missing:
        raise MissingDependencyError(runtime_deps_message(missing))


_PREPROCESSING_DEPENDENCIES = ("pykrige", "skgstat")


def require_preprocessing_deps() -> None:
    """Fail fast with guidance when the optional kriging dependencies are missing.

    :raises MissingDependencyError: If pykrige or scikit-gstat is not importable.
    """
    missing = _missing_dependencies(_PREPROCESSING_DEPENDENCIES)
    if missing:
        raise MissingDependencyError(
            "This preprocessing tool needs the optional dependencies "
            f"{', '.join(missing)}. Install them with 'pip install \"rubem[preprocessing]\"'."
        )


_CALIBRATION_DEPENDENCIES = ("scipy",)


def missing_calibration_deps() -> list[str]:
    """Return the optional calibration dependencies that are not importable.

    As in :func:`missing_runtime_deps`, a dependency whose lookup itself fails
    counts as missing: the calibration would not get past it either.

    :return: The missing dependency names, in the order they are checked.
    """
    return _missing_dependencies(_CALIBRATION_DEPENDENCIES)


def calibration_deps_message(missing: list[str] | None = None) -> str:
    """Return the installation guidance for the missing calibration dependencies.

    :func:`require_calibration_deps` raises it as :class:`MissingDependencyError`
    and the calibration runner as ``CalibrationError``, so the command line and
    Python callers get the same instructions.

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


def require_calibration_deps() -> None:
    """Fail fast with guidance when SciPy is not importable.

    :raises MissingDependencyError: If any optional calibration dependency is missing.
    """
    missing = missing_calibration_deps()
    if missing:
        raise MissingDependencyError(calibration_deps_message(missing))
