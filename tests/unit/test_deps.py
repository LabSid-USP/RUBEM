from importlib.machinery import ModuleSpec

import pytest

from rubem import _deps


@pytest.mark.unit
@pytest.mark.parametrize(
    ("check", "dependencies"),
    [
        (_deps.missing_runtime_deps, ["pcraster", "osgeo"]),
        (_deps.missing_preprocessing_deps, ["pykrige", "skgstat"]),
        (_deps.missing_calibration_deps, ["scipy"]),
    ],
)
def test_missing_dependencies_are_reported_in_order(monkeypatch, check, dependencies):
    monkeypatch.setattr(_deps.importlib.util, "find_spec", lambda name: None)

    assert check() == dependencies


@pytest.mark.unit
def test_only_dependencies_without_a_spec_are_reported(monkeypatch):
    def find_spec(name):
        if name == "pcraster":
            return ModuleSpec(name, loader=None)
        return None

    monkeypatch.setattr(_deps.importlib.util, "find_spec", find_spec)

    assert _deps.missing_runtime_deps() == ["osgeo"]


@pytest.mark.unit
@pytest.mark.parametrize("exception", [ImportError, ValueError])
def test_a_failed_lookup_counts_as_missing(monkeypatch, exception):
    def find_spec(name):
        raise exception(name)

    monkeypatch.setattr(_deps.importlib.util, "find_spec", find_spec)

    assert _deps.missing_calibration_deps() == ["scipy"]


@pytest.mark.unit
def test_calibration_guidance_defaults_to_every_calibration_dependency():
    assert _deps.calibration_deps_message() == _deps.calibration_deps_message(["scipy"])
