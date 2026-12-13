"""Import-direction rules of the component map (ARCHITECTURE §4.1), enforced by parsing imports."""

import ast  # static import extraction; nothing under test is imported or executed
import sys  # stdlib module names for the tdharness dependency rule
from pathlib import Path  # P1

import pytest  # parametrize over source files

from tdagent.settings import repo_root  # P1: single repo-root helper

# Layer of each first-level tdagent submodule/subpackage (§4.1); higher may import lower or equal.
# settings (env contract) sits with the contracts; doctor is an experiment-preflight module (§4.2).
TDAGENT_LAYERS: dict[str, int] = {
    "cli": 5,
    "eval": 4,
    "doctor": 4,
    "orchestrator": 3,
    "llm": 2,
    "prompts": 2,
    "codeparse": 2,
    "sandbox": 2,
    "profiling": 2,
    "errors": 2,
    "validators": 2,
    "telemetry": 2,
    "schemas": 1,
    "config": 1,
    "settings": 1,
}
# The bare `tdagent` package (version constant) is importable from every layer.
ROOT_LAYER = 0
# Third-party packages tdharness may use inside the sandbox besides the stdlib (§4.1 layer 0).
HARNESS_THIRD_PARTY = {"pandas", "numpy", "matplotlib", "openpyxl"}
# Source roots scanned by the rules below.
SRC = repo_root() / "src"


def _module_name(path: Path) -> str:
    """Dotted module name of a file under src/ or ui/ (package __init__ maps to the package)."""
    # Path relative to its source root, without the .py suffix.
    base = SRC if path.is_relative_to(SRC) else repo_root()
    # Parts of the dotted name.
    parts = list(path.relative_to(base).with_suffix("").parts)
    # `pkg/__init__.py` is the module `pkg` itself.
    if parts[-1] == "__init__":
        parts.pop()
    # Join to a dotted name.
    return ".".join(parts)


def _imports(path: Path) -> list[str]:
    """All absolute module names imported by the file at `path`."""
    # Parse with the file's own module name so relative imports resolve correctly.
    text = path.read_text(encoding="utf-8")  # P2: explicit UTF-8
    # Delegate to the pure parser.
    return _parse_imports(text, _module_name(path), path.name == "__init__.py")


def _parse_imports(source: str, mod: str, is_package: bool) -> list[str]:
    """All absolute module names imported by `source` (module `mod`), relative ones resolved."""
    # Parse only; nothing is imported or executed.
    tree = ast.parse(source)
    # A package's __init__ resolves relative imports against itself, a module against its parent.
    package = mod if is_package else mod.rpartition(".")[0]
    # Collected absolute import targets.
    found: list[str] = []
    # Walk every node; imports inside functions count too.
    for node in ast.walk(tree):
        # `import a.b` -> "a.b".
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        # `from x import y` -> "x" (relative forms are anchored to the package).
        elif isinstance(node, ast.ImportFrom):
            # Absolute form: take the module as written.
            if node.level == 0:
                found.append(node.module or "")
            else:
                # Climb `level - 1` packages above the current package.
                anchor = package.split(".")[: len(package.split(".")) - (node.level - 1)]
                # Append the explicit module part, if any.
                found.append(".".join(anchor + ([node.module] if node.module else [])))
    # Every import target of the source.
    return found


def _tdagent_layer(name: str) -> int | None:
    """Layer of a `tdagent...` module name, or None if it is not part of tdagent."""
    # Split into top-level package and first sub-part.
    parts = name.split(".")
    # Only tdagent modules have layers in this map.
    if parts[0] != "tdagent":
        return None
    # The bare package is layer 0 (version only).
    if len(parts) == 1:
        return ROOT_LAYER
    # Unknown subpackages fail loudly so the map is updated alongside new modules.
    assert parts[1] in TDAGENT_LAYERS, f"tdagent.{parts[1]} has no layer in TDAGENT_LAYERS"
    # Known subpackage: its declared layer.
    return TDAGENT_LAYERS[parts[1]]


# Every host source file; empty lists are fine while packages do not exist yet.
TDAGENT_FILES = sorted((SRC / "tdagent").rglob("*.py"))
# Every in-sandbox source file (created in M2).
HARNESS_FILES = sorted((SRC / "tdharness").rglob("*.py"))
# Demo UI files (created in M12); layer 5.
UI_FILES = sorted((repo_root() / "ui").rglob("*.py"))


@pytest.mark.parametrize("path", TDAGENT_FILES, ids=lambda p: str(p.relative_to(SRC)))
def test_tdagent_imports_point_down(path: Path) -> None:
    """A tdagent module imports only its own layer or lower, and never tdharness or ui."""
    # Layer of the importing module itself.
    own = _tdagent_layer(_module_name(path))
    # Every file under src/tdagent has a layer.
    assert own is not None
    # Check each imported name.
    for target in _imports(path):
        # Host runtime never imports the sandbox package (§4.1).
        assert target.split(".")[0] not in {"tdharness", "ui"}, f"{path}: imports {target}"
        # Layer of the target, if it is a tdagent module.
        layer = _tdagent_layer(target)
        # Upward imports break the strict top-down direction.
        assert layer is None or layer <= own, f"{path}: layer {own} imports {target} (L{layer})"


def test_tdharness_is_self_contained() -> None:
    """tdharness imports only stdlib, its own package, and the sandbox data libraries."""
    # One loop over all harness files (none exist before M2, so this passes vacuously).
    for path in HARNESS_FILES:
        # Check each imported top-level package.
        for target in _imports(path):
            # Top-level distribution/package name.
            top = target.split(".")[0]
            # Allowed: stdlib, itself, and the four pinned data libraries.
            ok = top in sys.stdlib_module_names or top == "tdharness" or top in HARNESS_THIRD_PARTY
            # Anything else (notably tdagent or pydantic) is not present in the sandbox image.
            assert ok, f"{path}: tdharness may not import {target}"


def test_ui_never_imports_tdharness() -> None:
    """The UI (layer 5) may import tdagent but never the sandbox package."""
    # One loop over all UI files (none exist before M12, so this passes vacuously).
    for path in UI_FILES:
        # Check each imported top-level package.
        for target in _imports(path):
            # tdharness is reachable only through the JSON wire format.
            assert target.split(".")[0] != "tdharness", f"{path}: imports {target}"


def test_layer_rules_catch_violations() -> None:
    """Self-test: a relative upward import from schemas resolves and is detected as a violation."""
    # `from ..orchestrator import run` written inside tdagent/schemas/enums.py.
    targets = _parse_imports("from ..orchestrator import run\n", "tdagent.schemas.enums", False)
    # The relative import resolves to the absolute orchestrator package.
    assert targets == ["tdagent.orchestrator"]
    # schemas (L1) importing the orchestrator (L3) is an upward import.
    assert _tdagent_layer(targets[0]) == 3 > _tdagent_layer("tdagent.schemas.enums") == 1
