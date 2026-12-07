import hashlib
import multiprocessing
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor

import pytest

from rubem.calibration._checkpoint import file_digest
from rubem.calibration._provenance import _source, lock_provenance, write_provenance


@pytest.mark.unit
@pytest.mark.skipif(shutil.which("git") is None, reason="requires a Git checkout")
def test_source_describes_only_the_imported_package(tmp_path, monkeypatch):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    package = tmp_path / "rubem"
    package.mkdir()
    git("init", "-b", "main")
    (package / "__init__.py").touch()
    git("add", "rubem")
    git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-m",
        "Initial package",
    )
    (tmp_path / "outside.txt").touch()

    head = git("rev-parse", "HEAD")
    assert _source(package) == {"commit": head, "branch": "main", "dirty": False}
    (package / "untracked.py").touch()
    assert _source(package)["dirty"] is True
    git("checkout", "--detach", "HEAD")
    assert _source(package) == {"commit": head, "branch": None, "dirty": True}

    installed = tmp_path / "venv" / "site-packages" / "rubem"
    installed.mkdir(parents=True)
    (installed / "__init__.py").touch()
    # Hooks pass repository-local variables to child processes. Even when the
    # inherited work tree has a tracked __init__.py, this install has none.
    monkeypatch.setenv("GIT_DIR", str(tmp_path / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(package))
    assert _source(installed) is None
    assert _source(package)["commit"] == head


@pytest.mark.unit
def test_unserializable_metadata_leaves_the_destination_available(tmp_path):
    pytest.importorskip("scipy")
    path = tmp_path / "provenance.json"
    with pytest.raises(TypeError, match="JSON serializable"):
        write_provenance(
            path,
            configuration=tmp_path / "config.json",
            observed=tmp_path / "series.csv",
            cpu_count=1,
            settings={"workers": 1, "value": object()},
            argv=(),
        )
    assert not path.exists()


@pytest.mark.unit
def test_one_calibration_owns_the_directory_until_its_provenance_is_unlocked(tmp_path):
    path = tmp_path / "provenance.json"
    path.write_text("{}", encoding="utf-8")
    digest = hashlib.sha256(b"{}").hexdigest()

    with pytest.raises(RuntimeError, match="Search interrupted"), lock_provenance(path):
        assert path.read_text(encoding="utf-8") == "{}"
        assert file_digest(path) == digest
        with pytest.raises(ValueError, match="Cannot lock"), lock_provenance(path):
            pytest.fail("Overlapping calibrations acquired the same directory")
        raise RuntimeError("Search interrupted")

    # Keep reusing the same file so all contenders lock the same filesystem entry.
    lock_path = tmp_path / ".provenance.json.lock"
    assert lock_path.is_file()
    with lock_provenance(path):
        assert file_digest(path) == digest


def _lock_and_read(path):
    with lock_provenance(path):
        return path.read_bytes()


@pytest.mark.unit
def test_another_process_can_take_over_only_after_release(tmp_path):
    path = tmp_path / "provenance.json"
    path.write_bytes(b"{}")
    with ProcessPoolExecutor(
        max_workers=1, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        with lock_provenance(path):
            with pytest.raises(ValueError, match="Cannot lock"):
                pool.submit(_lock_and_read, path).result(timeout=30)
        assert pool.submit(_lock_and_read, path).result(timeout=30) == b"{}"
