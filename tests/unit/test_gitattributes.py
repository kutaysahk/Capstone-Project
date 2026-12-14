"""`.gitattributes` behavior as Git resolves it (ARCHITECTURE §7.5.1, ROADMAP M0)."""

import subprocess  # `git check-attr` is the only authoritative view of resolved attributes

import pytest  # parametrize

from tdagent.settings import repo_root  # P1: single repo-root helper


def _attrs(path: str) -> dict[str, str]:
    """Return {attribute: value} for `path` as resolved by `git check-attr` at the repo root."""
    # Argument list, shell=False (P7); the path need not exist for check-attr.
    proc = subprocess.run(
        ["git", "check-attr", "binary", "text", "diff", "merge", "eol", "--", path],
        cwd=repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    # Split each "<path>: <attr>: <value>" line from the right into its three fields.
    rows = [line.rsplit(": ", 2) for line in proc.stdout.splitlines()]
    # Map attribute name -> value (set / unset / unspecified / lf ...).
    return {attr: value for _path, attr, value in rows}


@pytest.mark.parametrize("path", ["benchmark/datasets/ds03/data.csv", "x.xlsx", "chart.png"])
def test_data_files_are_binary(path: str) -> None:
    """Datasets and images are byte-exact: `binary` set, text/diff/merge unset."""
    # Resolve attributes for a representative path.
    attrs = _attrs(path)
    # The `binary` macro is applied.
    assert attrs["binary"] == "set"
    # The macro expands to -text -diff -merge, so no normalization or merging can occur.
    assert (attrs["text"], attrs["diff"], attrs["merge"]) == ("unset", "unset", "unset")


@pytest.mark.parametrize("path", ["src/tdagent/settings.py", "scripts/check_env.sh"])
def test_source_files_are_lf(path: str) -> None:
    """Python and shell sources are text with LF line endings on every host."""
    # Resolve attributes for the source file.
    attrs = _attrs(path)
    # Text normalization is on.
    assert attrs["text"] == "set"
    # Working-tree line endings are LF regardless of core.autocrlf.
    assert attrs["eol"] == "lf"
