"""Portability rules (ARCHITECTURE §1.4.4, §7.6 P1/P2/P5/P6/P7/P8), enforced by static scans.

This file holds the banned patterns itself, so it is on the P6 exemption list.
"""

import ast  # static analysis of Python sources; nothing scanned is executed
import os  # only for os.X_OK in the executable-bit check
from pathlib import Path  # P1

import pytest  # parametrize over files

from tdagent.settings import repo_root  # P1: single repo-root helper

ROOT = repo_root()  # every scan and every allow/exempt key is relative to the repo root
# Directories whose Python code falls under §7.6 (LLM-generated scripts live under runs/, excluded).
CODE_DIRS = ["src", "ui", "tests", "scripts", "benchmark/generators", "benchmark/references"]
# Extra directories and files scanned for hardcoded endpoints (§1.4.4: source, config, templates).
TEXT_DIRS = [*CODE_DIRS, "configs", "prompts", "sandbox", ".github"]
# Root-level config files scanned for hardcoded endpoints.
TEXT_FILES = ["pyproject.toml", "Makefile", ".pre-commit-config.yaml"]
# P6 banned substrings: loopback hosts, the Ollama port, and Docker socket paths.
BANNED_ENDPOINTS = ("localhost", "127.0.0.1", "0.0.0.0", ":11434", "docker.sock")
# P6 exemption list, exact (no globbing); docs/ and .env.example are outside the scan anyway.
P6_EXEMPT = {
    "tests/unit/test_portability.py",
    "tests/unit/test_settings.py",
    "tests/unit/test_doctor.py",
}
# P5: the only module allowed to branch on the platform.
P5_EXEMPT = {"src/tdagent/doctor.py"}
# P5 banned attribute accesses as (object name, attribute).
PLATFORM_ATTRS = {
    ("os", "name"),
    ("sys", "platform"),
    ("platform", "system"),
    ("platform", "release"),
}
# P7 allowlist: file -> the only executable it may launch. test_gitattributes.py is required by
# ROADMAP M0 (`git check-attr`).
SUBPROCESS_ALLOWED = {
    "src/tdagent/telemetry/fingerprint.py": "git",
    "src/tdagent/sandbox/image.py": "git",
    "src/tdagent/doctor.py": "bash",
    "tests/unit/test_gitattributes.py": "git",
}
# Characters that can appear in an open() mode string; anything else means "not a mode".
MODE_CHARS = set("rwxabt+")


def _rel(path: Path) -> str:
    """Repo-relative POSIX path, the key format of every allow/exempt list above."""
    # as_posix keeps the keys stable on every host.
    return path.relative_to(ROOT).as_posix()


def _files(dirs: list[str], pattern: str) -> list[Path]:
    """All files matching `pattern` below the existing directories in `dirs`, caches excluded."""
    # Collected matches, in a stable order for test ids.
    out: list[Path] = []
    # Missing directories (created in later milestones) are simply skipped.
    for d in dirs:
        # rglob on a missing directory yields nothing.
        out.extend(
            p for p in (ROOT / d).rglob(pattern) if p.is_file() and "__pycache__" not in p.parts
        )
    # Sorted for deterministic parametrization.
    return sorted(out)


# Python files under the §7.6 scope.
PY_FILES = _files(CODE_DIRS, "*.py")
# Every file scanned for P6, plus the root config files that exist.
TEXT_SCAN = _files(TEXT_DIRS, "*") + [ROOT / f for f in TEXT_FILES if (ROOT / f).is_file()]


def _tree(path: Path) -> ast.Module:
    """Parse a Python file (P2: explicit UTF-8)."""
    # Parse only; the module is never imported.
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    """Value node of keyword `name` in `call`, or None if absent."""
    # Linear scan of the call's keywords.
    return next((k.value for k in call.keywords if k.arg == name), None)


def _is_str(node: ast.expr | None, value: str | None = None) -> bool:
    """True if `node` is a string literal (optionally equal to `value`)."""
    # Only constant strings count; variables cannot be verified statically.
    if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
        return False
    # Compare the literal when a value is requested.
    return value is None or node.value == value


def p1_p2_violations(tree: ast.Module) -> list[str]:
    """P1 (no os.path) and P2 (explicit utf-8 text I/O, newline on writes) violations."""
    # Human-readable violation list.
    bad: list[str] = []
    # Every node in the module.
    for node in ast.walk(tree):
        # P1: `os.path` attribute access in any form.
        if isinstance(node, ast.Attribute) and node.attr == "path" and _is_name(node.value, "os"):
            bad.append(f"line {node.lineno}: os.path (P1)")
        # P1: `from os import path` hides os.path from the attribute check above.
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "os"
            and any(a.name == "path" for a in node.names)
        ):
            bad.append(f"line {node.lineno}: from os import path (P1)")
        # P2 applies only to calls.
        if not isinstance(node, ast.Call):
            continue
        # Classify the call: builtin open(), x.open(), x.read_text(), x.write_text().
        func = node.func
        # Method name, or "open" for the builtin.
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        # Mode node: keyword `mode`, else the positional slot (open(path, mode) vs Path.open(mode)).
        pos = 1 if isinstance(func, ast.Name) else 0
        # Explicit mode literal, if any.
        mode = _kw(node, "mode") or (node.args[pos] if len(node.args) > pos else None)
        # Decide whether this call is text-mode file I/O.
        if name in {"read_text", "write_text"}:
            text_io, write = True, name == "write_text"
        elif name == "open" and (isinstance(func, ast.Name) or not node.args or _is_str(mode)):
            # A literal of mode characters is a mode; anything else (e.g. Image.open(path)) is not.
            literal = mode.value if isinstance(mode, ast.Constant) else "r"
            # Non-mode literals (file names) mean this is not Path.open / builtin open.
            if not set(literal) <= MODE_CHARS:
                continue
            # Text mode = no "b"; writes are any of w/a/x/+.
            text_io, write = "b" not in literal, bool(set(literal) & set("wax+"))
        else:
            continue
        # Text I/O must pass encoding="utf-8".
        if text_io and not _is_str(_kw(node, "encoding"), "utf-8"):
            bad.append(f"line {node.lineno}: {name}() without encoding='utf-8' (P2)")
        # Text writes must pass newline="\n".
        if text_io and write and not _is_str(_kw(node, "newline"), "\n"):
            bad.append(f"line {node.lineno}: {name}() write without newline='\\n' (P2)")
    # All violations found.
    return bad


def _is_name(node: ast.expr, name: str) -> bool:
    """True if `node` is the bare name `name`."""
    # Plain identifier comparison.
    return isinstance(node, ast.Name) and node.id == name


def p5_violations(tree: ast.Module) -> list[str]:
    """P5: platform branching attributes (os.name, sys.platform, platform.system/release)."""
    # Every matching attribute access.
    return [
        f"line {n.lineno}: {n.value.id}.{n.attr} (P5)"
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Name)
        and (n.value.id, n.attr) in PLATFORM_ATTRS
    ]


def p7_violations(tree: ast.Module, allowed_exe: str | None) -> list[str]:
    """P7: subprocess only via list arguments, shell=False, and only the allowlisted executable."""
    # Violation list.
    bad: list[str] = []
    # Every node in the module.
    for node in ast.walk(tree):
        # `from subprocess import run` would hide call sites from this scan, so it is banned.
        if isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            bad.append(f"line {node.lineno}: from subprocess import ... (P7)")
        # Only calls matter below.
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        # Receiver name, e.g. "subprocess" or "os".
        owner = getattr(node.func.value, "id", "")
        # os.system / os.popen spawn a shell and are never allowed.
        if owner == "os" and node.func.attr in {"system", "popen"}:
            bad.append(f"line {node.lineno}: os.{node.func.attr} (P7)")
        # Remaining checks apply to subprocess.* calls only.
        if owner != "subprocess":
            continue
        # The file must be on the allowlist at all.
        if allowed_exe is None:
            bad.append(f"line {node.lineno}: subprocess call outside the P7 allowlist")
            continue
        # shell=True is never allowed.
        shell = _kw(node, "shell")
        if shell is not None and not (isinstance(shell, ast.Constant) and shell.value is False):
            bad.append(f"line {node.lineno}: shell must be False (P7)")
        # First argument must be a list literal whose first item is the allowed executable.
        argv = node.args[0] if node.args else _kw(node, "args")
        if not (isinstance(argv, ast.List) and argv.elts and _is_str(argv.elts[0], allowed_exe)):
            bad.append(f"line {node.lineno}: argv must be a list starting with '{allowed_exe}'")
    # All violations found.
    return bad


@pytest.mark.parametrize("path", PY_FILES, ids=_rel)
def test_pathlib_and_utf8(path: Path) -> None:
    """P1 + P2 on every in-scope Python file."""
    # No violations allowed.
    assert p1_p2_violations(_tree(path)) == []


@pytest.mark.parametrize("path", PY_FILES, ids=_rel)
def test_no_platform_branching(path: Path) -> None:
    """P5: only tdagent/doctor.py may inspect the platform."""
    # doctor.py is the single exemption.
    if _rel(path) in P5_EXEMPT:
        return
    # Any platform attribute access is a violation.
    assert p5_violations(_tree(path)) == []


@pytest.mark.parametrize("path", PY_FILES, ids=_rel)
def test_subprocess_allowlist(path: Path) -> None:
    """P7: subprocess call sites and executables match the exhaustive allowlist."""
    # Allowed executable for this file, or None.
    assert p7_violations(_tree(path), SUBPROCESS_ALLOWED.get(_rel(path))) == []


@pytest.mark.parametrize("path", TEXT_SCAN, ids=_rel)
def test_no_hardcoded_endpoints(path: Path) -> None:
    """P6 / §1.4.4: no loopback hosts, Ollama port or Docker socket paths outside .env."""
    # Exempt files legitimately contain the patterns.
    if _rel(path) in P6_EXEMPT:
        return
    # Read bytes and decode leniently: binary fixtures must not crash the scan.
    text = path.read_bytes().decode("utf-8", errors="replace")
    # Every banned substring present in the file.
    found = [b for b in BANNED_ENDPOINTS if b in text]
    # None may appear.
    assert found == [], f"{_rel(path)} contains {found}"


@pytest.mark.parametrize("path", sorted((ROOT / "scripts").glob("*.sh")), ids=_rel)
def test_shell_script_header_and_mode(path: Path) -> None:
    """P8: bash shebang, strict mode, and the executable bit."""
    # First lines of the script.
    lines = path.read_text(encoding="utf-8").splitlines()
    # Portable bash shebang.
    assert lines[0] == "#!/usr/bin/env bash"
    # Strict mode is set as a statement of its own.
    assert "set -euo pipefail" in lines
    # Executable for the owner (committed via git mode +x).
    assert os.access(path, os.X_OK)


@pytest.mark.parametrize(
    ("source", "rule"),
    [
        ("import os\nos.path.join('a', 'b')\n", "P1"),
        ("open(p)\n", "P2"),
        ("p.read_text()\n", "P2"),
        ("p.write_text(s, encoding='utf-8')\n", "P2"),
        ("p.open('w', encoding='utf-8')\n", "P2"),
        ("import sys\nif sys.platform == 'win32': pass\n", "P5"),
        ("import subprocess\nsubprocess.run('ls', shell=True)\n", "P7"),
    ],
)
def test_scanners_detect_violations(source: str, rule: str) -> None:
    """Self-test: each scanner flags a known-bad snippet."""
    # Parse the snippet.
    tree = ast.parse(source)
    # Run every scanner; the snippet file is not on the P7 allowlist.
    found = p1_p2_violations(tree) + p5_violations(tree) + p7_violations(tree, None)
    # At least one violation mentions the expected rule.
    assert any(rule in v or (rule == "P7" and "allowlist" in v) for v in found), found


def test_scanners_accept_clean_code() -> None:
    """Self-test: compliant I/O and binary/Pillow opens are not flagged."""
    # Mixture of allowed patterns.
    source = (
        "p.read_text(encoding='utf-8')\n"
        "p.write_text(s, encoding='utf-8', newline='\\n')\n"
        "p.open('rb')\n"
        "Image.open('chart.png')\n"
    )
    # No P1/P2 violation is reported.
    assert p1_p2_violations(ast.parse(source)) == []
