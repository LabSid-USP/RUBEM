import os
import runpy
import subprocess
import sys

import pytest

import rubem
from tests.helpers.config import REPO_ROOT


class TestMainModule:
    @pytest.mark.unit
    def test_module_passes_the_original_invocation_separately_from_rubem_arguments(
        self, monkeypatch
    ):
        calls = []

        def recorder(*args, **kwargs):
            calls.append((args, kwargs))

        invocation = ["python", "-B", "-m", "rubem", "--version"]
        monkeypatch.setattr(sys, "orig_argv", invocation)
        monkeypatch.setattr("rubem.cli._run_cli", recorder)
        monkeypatch.setattr(sys, "argv", ["rubem", "--version"])

        runpy.run_module("rubem", run_name="__main__", alter_sys=True)

        assert calls == [((["--version"], invocation), {})]

    @pytest.mark.unit
    def test_module_invocation_version_flag(self, tmp_path):
        env = dict(os.environ)
        env["PYTHONPATH"] = REPO_ROOT

        result = subprocess.run(
            [sys.executable, "-m", "rubem", "--version"],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

        assert result.returncode == 0
        assert result.stdout.strip() == f"RUBEM v{rubem.__release__}"

    @pytest.mark.unit
    def test_module_invocation_without_arguments_prints_the_help(self, tmp_path):
        env = dict(os.environ)
        env["PYTHONPATH"] = REPO_ROOT

        result = subprocess.run(
            [sys.executable, "-m", "rubem"],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

        assert result.returncode == 2
        assert "Usage: rubem [OPTIONS] COMMAND [ARGS]..." in result.stdout + result.stderr
