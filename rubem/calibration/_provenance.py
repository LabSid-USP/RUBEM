"""Software, inputs and search settings recorded before calibration starts."""

import json
import os
import platform
import subprocess
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import __version__
from .._formulation import FORMULATION

PROVENANCE_LOCK = ".provenance.json.lock"


def _source(package: Path) -> dict[str, str | bool | None] | None:
    """Describe the checkout only if Git tracks the imported package."""

    environment = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}

    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "-C", str(package), *args],
            env=environment,
            stdin=subprocess.DEVNULL,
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
        branch = git("rev-parse", "--abbrev-ref", "HEAD")
        dirty = bool(git("status", "--porcelain", "--untracked-files=normal", "--", "."))
    except (OSError, subprocess.SubprocessError):
        return None
    return {"commit": commit, "branch": None if branch == "HEAD" else branch, "dirty": dirty}


def write_provenance(
    path: Path,
    *,
    configuration: Path,
    observed: Path,
    cpu_count: int | None,
    settings: dict[str, Any],
    argv: Sequence[str],
    ignored_stations: Sequence[str] = (),
) -> None:
    """Record the environment used by this run, including optional checkout details."""
    import numpy
    import pcraster
    import scipy
    from osgeo import gdal

    document = {
        "started_at": datetime.now(UTC).isoformat(),
        "rubem": __version__,
        "formulation": FORMULATION,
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
        "ignored_stations": list(ignored_stations),
    }
    source = _source(Path(__file__).resolve().parents[1])
    if source is not None:
        document["source"] = source
    payload = json.dumps(document, indent=2) + "\n"
    output = path.open("x", encoding="utf-8")
    try:
        with output:
            output.write(payload)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


@contextmanager
def lock_provenance(path: Path) -> Generator[None, None, None]:
    """Keep a single search in the directory; the OS releases the lock on process exit."""
    # Windows byte-range locks can block readers of the provenance document.
    # Keep the separate lock file so all contenders lock the same file.
    lock_path = path.with_name(PROVENANCE_LOCK)
    with lock_path.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError(f"Cannot lock {lock_path} for this calibration: {error}") from error
        try:
            yield
        finally:
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
