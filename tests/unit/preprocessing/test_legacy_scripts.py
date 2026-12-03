import runpy
from pathlib import Path

import pytest

import rubem.preprocessing

LEGACY_SCRIPTS = ["kriging.py", "minmax.py", "pcrtss2tif.py", "tif2map.py", "tif2pcrtss.py"]


@pytest.mark.unit
@pytest.mark.parametrize("name", LEGACY_SCRIPTS)
def test_a_legacy_script_loads_outside_the_package(name):
    """The scripts are run by file name, where a relative import has no package."""
    if name == "kriging.py":
        pytest.importorskip("pykrige")
        pytest.importorskip("skgstat")
    script = Path(rubem.preprocessing.__file__).with_name(name)

    with pytest.warns(DeprecationWarning, match="deprecated"):
        namespace = runpy.run_path(str(script))

    assert namespace["__name__"] == "<run_path>"
