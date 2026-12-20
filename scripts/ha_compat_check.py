"""Check the integration against a real Home Assistant install (#225).

The test suite stubs every ``homeassistant.*`` module, so an API that Home
Assistant removes still "exists" in the tests. This script runs in CI against
the latest Home Assistant release instead:

``requirements``
    Print the pip requirements of the HA components the integration imports
    (they are not installed with the ``homeassistant`` package itself).

``check``
    1. Every ``from homeassistant... import name`` in the integration resolves,
       including imports inside functions. Imports inside an ``except`` handler
       are fallbacks for older cores and are skipped; the ``try`` side (the
       current API) must resolve, otherwise a silent fallback would hide the
       removal.
    2. The package and all its modules import without errors.
    3. Importing them triggers no deprecation report that names the
       integration (HA logs these months before it removes an API).
"""

# CLI script: prints its report; HA is imported lazily so `requirements` runs before
# the component dependencies are installed.
# ruff: noqa: T201, PLC0415

from __future__ import annotations

import ast
import importlib
import json
import logging
import pathlib
import pkgutil
import re
import sys
import warnings

ROOT = pathlib.Path(__file__).resolve().parent.parent
PACKAGE = "custom_components.oclean_ble"
PACKAGE_DIR = ROOT / "custom_components" / "oclean_ble"


def _sources() -> list[pathlib.Path]:
    return sorted(PACKAGE_DIR.rglob("*.py"))


def _ha_components_dir() -> pathlib.Path:
    import homeassistant.components

    return pathlib.Path(homeassistant.components.__path__[0])


def requirements() -> list[str]:
    """Pip requirements of every HA component the integration uses, with dependencies."""
    manifest = json.loads((PACKAGE_DIR / "manifest.json").read_text())
    pending = set(manifest.get("dependencies", [])) | set(manifest.get("after_dependencies", []))
    for path in _sources():
        pending |= set(re.findall(r"homeassistant\.components\.(\w+)", path.read_text()))
    components_dir = _ha_components_dir()
    seen: set[str] = set()
    reqs: set[str] = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        path = components_dir / name / "manifest.json"
        if not path.exists():
            continue
        data = json.loads(path.read_text())
        reqs.update(data.get("requirements", []))
        # after_dependencies too: e.g. bluetooth imports hassio (aiohasupervisor).
        pending |= set(data.get("dependencies", [])) | set(data.get("after_dependencies", []))
    return sorted(reqs)


class _ImportCollector(ast.NodeVisitor):
    """Collect ``homeassistant`` imports that are not old-core fallbacks."""

    def __init__(self) -> None:
        self.imports: list[tuple[int, str, list[str]]] = []

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        return  # fallback branch for older cores

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level == 0 and node.module and node.module.split(".")[0] == "homeassistant":
            self.imports.append((node.lineno, node.module, [a.name for a in node.names]))

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name.split(".")[0] == "homeassistant":
                self.imports.append((node.lineno, alias.name, []))


def _has_name(module, name: str) -> bool:
    """``from pkg import name`` also works when *name* is a submodule (``components.bluetooth``)."""
    if hasattr(module, name):
        return True
    try:
        importlib.import_module(f"{module.__name__}.{name}")
    except ModuleNotFoundError:
        return False
    return True


def _check_ha_imports() -> list[str]:
    errors = []
    for path in _sources():
        collector = _ImportCollector()
        collector.visit(ast.parse(path.read_text(), str(path)))
        rel = path.relative_to(ROOT)
        for lineno, module, names in collector.imports:
            try:
                mod = importlib.import_module(module)
            except Exception as err:  # noqa: BLE001 - report every failure
                errors.append(f"{rel}:{lineno}: cannot import {module}: {err!r}")
                continue
            errors.extend(
                f"{rel}:{lineno}: {module} has no attribute {name!r}" for name in names if not _has_name(mod, name)
            )
    return errors


class _Collect(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def _check_package_import() -> list[str]:
    sys.path.insert(0, str(ROOT))
    handler = _Collect()
    logging.getLogger().addHandler(handler)
    errors = []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        package = importlib.import_module(PACKAGE)
        for info in pkgutil.walk_packages(package.__path__, f"{PACKAGE}."):
            try:
                importlib.import_module(info.name)
            except Exception as err:  # noqa: BLE001 - report every failure
                errors.append(f"cannot import {info.name}: {err!r}")
    logging.getLogger().removeHandler(handler)
    for record in handler.records:
        message = record.getMessage()
        if "oclean_ble" in message or "custom_components" in message:
            errors.append(f"log {record.levelname} {record.name}: {message}")
    errors.extend(
        f"{w.category.__name__} at {w.filename}:{w.lineno}: {w.message}"
        for w in caught
        if "custom_components" in str(w.filename) or "oclean_ble" in str(w.message)
    )
    return errors


def check() -> int:
    from homeassistant.const import __version__ as ha_version

    print(f"Home Assistant {ha_version}")
    errors = _check_ha_imports()
    try:
        errors += _check_package_import()
    except Exception as err:  # noqa: BLE001 - the package itself failed to import
        errors.append(f"cannot import {PACKAGE}: {err!r}")
    for error in errors:
        print(f"ERROR {error}")
    print("OK" if not errors else f"{len(errors)} problem(s)")
    return 1 if errors else 0


def main() -> int:
    command = sys.argv[1] if len(sys.argv) > 1 else "check"
    if command == "requirements":
        print("\n".join(requirements()))
        return 0
    if command == "check":
        return check()
    print(f"usage: {sys.argv[0]} requirements|check", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
