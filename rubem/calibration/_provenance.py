"""Software, inputs and search settings recorded before calibration starts."""

import json
import os
import platform
import subprocess
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import __version__


def _source(package: Path) -> dict[str, str | bool | None] | None:
    """Describe the checkout only if Git tracks the imported package."""

    environment = os.environ.copy()

    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "--no-optional-locks", "-C", str(package), *args],
            env=environment,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        ).strip()

    try:
        # A caller running inside a Git hook may point Git at another checkout.
        for name in git("rev-parse", "--local-env-vars").splitlines():
            environment.pop(name, None)
        # An installation in a virtual environment may have an unrelated
        # repository above it. Checking a package file excludes that case.
        git("ls-files", "--error-unmatch", "--", "__init__.py")
        commit = git("rev-parse", "--verify", "HEAD")
        branch = git("branch", "--show-current")
        dirty = bool(git("status", "--porcelain", "--untracked-files=normal", "--", "."))
    except (OSError, subprocess.SubprocessError):
        return None
    return {"commit": commit, "branch": branch or None, "dirty": dirty}


def write_provenance(
    path: Path,
    *,
    configuration: Path,
    observed: Path,
    cpu_count: int | None,
    settings: dict[str, Any],
    argv: Sequence[str],
) -> None:
    """Record the environment used by this run, including optional checkout details."""
    import numpy
    import pcraster
    import scipy
    from osgeo import gdal

    document = {
        "started_at": datetime.now(UTC).isoformat(),
        "rubem": __version__,
        "python": platform.python_version(),
        "scipy": scipy.__version__,
        "numpy": numpy.__version__,
        "pcraster": pcraster.__version__,
        "gdal": gdal.VersionInfo("RELEASE_NAME"),
        "platform": platform.platform(),
        "cpu_count": cpu_count,
        "workers": settings["workers"],
        "argv": list(argv),
        "configuration": str(configuration),
        "observed": str(observed),
        "run_dir": str(path.parent),
        "settings": settings,
    }
    source = _source(Path(__file__).resolve().parents[1])
    if source is not None:
        document["source"] = source
    with path.open("x", encoding="utf-8") as output:
        json.dump(document, output, indent=2)
        output.write("\n")
