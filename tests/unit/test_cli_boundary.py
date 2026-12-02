"""Keep the command-line adapter out of every reusable RUBEM module."""

import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest

import rubem

CLI_MODULES = {
    "rubem.__main__",
    "rubem.cli",
    "rubem._cli_deps",
    "rubem.preprocessing.cli",
    "rubem.validation.cli_validators",
}


def imported_names(source, package):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            yield module
            yield from (f"{module}.{alias.name}" for alias in node.names)


@pytest.mark.unit
def test_library_modules_do_not_import_cli_adapters_or_argument_parsers():
    root = Path(rubem.__file__).parent
    violations = []
    for path in sorted(root.rglob("*.py")):
        parts = path.relative_to(root).with_suffix("").parts
        module = ".".join(("rubem", *parts))
        if module in CLI_MODULES:
            continue
        package = module.rpartition(".")[0]
        for name in imported_names(path.read_text(encoding="utf-8"), package):
            if name in CLI_MODULES or name.split(".")[0] in {"argparse", "click", "typer"}:
                violations.append(f"{module} imports {name}")
    assert not violations, "\n".join(violations)
