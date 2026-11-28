"""The installed Python library can be used independently of its CLI adapters."""

import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest

from tests.helpers.config import REPO_ROOT

CLI_MODULES = {
    "rubem.__main__",
    "rubem.cli",
    "rubem.preprocessing.cli",
    "rubem.validation.cli_validators",
}


def imported_names(tree, package):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            yield module
            yield from (f"{module}.{alias.name}" for alias in node.names)


@pytest.mark.unit
def test_library_imports_are_independent_of_cli_adapters():
    root = Path(REPO_ROOT)
    violations = []
    for path in sorted((root / "rubem").rglob("*.py")):
        module = ".".join(path.relative_to(root).with_suffix("").parts)
        if module in CLI_MODULES:
            continue
        package = module.rpartition(".")[0]
        for name in imported_names(ast.parse(path.read_text(encoding="utf-8")), package):
            if name.partition(".")[0] in {"typer", "click", "argparse"} or any(
                name == cli or name.startswith(cli + ".") for cli in CLI_MODULES
            ):
                violations.append(f"{module} imports {name}")
    assert not violations, "\n".join(violations)
