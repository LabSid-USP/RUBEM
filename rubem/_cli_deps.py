"""Report missing dependencies at the command-line boundary."""

from . import _deps


def require_runtime_deps() -> None:
    """Exit with installation guidance if a native dependency is missing."""
    missing = _deps.missing_runtime_deps()
    if missing:
        raise SystemExit(_deps.runtime_deps_message(missing))


def require_preprocessing_deps() -> None:
    """Exit with installation guidance if a kriging dependency is missing."""
    missing = _deps.missing_preprocessing_deps()
    if missing:
        raise SystemExit(_deps.preprocessing_deps_message(missing))


def require_calibration_deps() -> None:
    """Exit with installation guidance if a calibration dependency is missing."""
    missing = _deps.missing_calibration_deps()
    if missing:
        raise SystemExit(_deps.calibration_deps_message(missing))
