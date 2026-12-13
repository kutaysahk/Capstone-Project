"""Pull the program out of the model's reply, and describe what was found.

Order of preference:
1. ```python fences (also ```py / ```python3): the last block that parses;
2. other ``` fences: the last block that parses;
3. no fences: the whole reply, if it parses as Python;
4. otherwise nothing ("none").

If fenced blocks exist but none parses, the last one is still returned with
parse_ok=False: running it gives the loop a real SyntaxError to work with.
An unclosed final fence (common when generation hits the token cap) is
accepted and reported as `unclosed_fence`.

The code itself is never edited. Patterns worth studying are flagged instead:
reassigning DATA_PATH, hard-coded data paths, no `result` assignment.
"""

from __future__ import annotations

import ast
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

PYTHON_TAGS = {"python", "py", "python3"}
METHOD_FENCED_PYTHON = "fenced_python"
METHOD_FENCED_GENERIC = "fenced_generic"
METHOD_UNFENCED = "unfenced"
METHOD_NONE = "none"

_FENCE = re.compile(r"^[ \t]*```[ \t]*([A-Za-z0-9_+-]*)[^\n]*\n(.*?)^[ \t]*```[ \t]*$", re.DOTALL | re.MULTILINE)
_OPEN_FENCE = re.compile(r"^[ \t]*```[ \t]*([A-Za-z0-9_+-]*)[^\n]*\n", re.MULTILINE)
_DATA_FILE_LITERAL = re.compile(r"""['"]([^'"\n]+\.(?:csv|tsv|txt|xlsx|xls|json))['"]""", re.IGNORECASE)
_DATA_FILE_NAME = re.compile(r"^[^\n]+\.(?:csv|tsv|txt|xlsx|xls|json)$", re.IGNORECASE)
_ASSIGN_DATA_PATH = re.compile(r"^\s*DATA_PATHS?\s*=(?!=)", re.MULTILINE)
_ASSIGN_RESULT = re.compile(r"^\s*result\s*(?:\[[^\]]*\])?\s*=(?!=)", re.MULTILINE)


@dataclass
class Extraction:
    """The code found in a reply, and how it was found."""

    code: str
    method: str
    parse_ok: bool
    syntax_error: Optional[Dict[str, Any]] = None  # {"msg", "line", "offset"}
    blocks_found: int = 0
    unclosed_fence: bool = False
    flags: Dict[str, Any] = field(default_factory=dict)

    @property
    def found(self) -> bool:
        return self.method != METHOD_NONE

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _parse(code: str) -> Tuple[bool, Optional[Dict[str, Any]], Optional[ast.AST]]:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return False, {"msg": exc.msg, "line": exc.lineno, "offset": exc.offset}, None
    except (ValueError, RecursionError) as exc:  # e.g. null bytes
        return False, {"msg": str(exc), "line": None, "offset": None}, None
    return True, None, tree


def _blocks(text: str) -> "tuple[List[Tuple[str, str]], bool]":
    """All fenced blocks as (tag, body); plus whether a final fence was left open."""
    blocks = [(m.group(1).lower(), m.group(2)) for m in _FENCE.finditer(text)]
    last_end = 0
    for m in _FENCE.finditer(text):
        last_end = m.end()
    tail = text[last_end:]
    opened = _OPEN_FENCE.search(tail)
    if opened:
        body = tail[opened.end():]
        if body.strip():
            blocks.append((opened.group(1).lower(), body))
            return blocks, True
    return blocks, False


def _pick(bodies: List[str]) -> Tuple[str, bool, Optional[Dict[str, Any]], Optional[ast.AST], int]:
    """Last body that parses; else the last body. Returns (code, ok, error, tree, index)."""
    for index in range(len(bodies) - 1, -1, -1):
        ok, error, tree = _parse(bodies[index])
        if ok:
            return bodies[index], True, None, tree, index
    ok, error, tree = _parse(bodies[-1])
    return bodies[-1], ok, error, tree, len(bodies) - 1


def extract_code(reply: str) -> Extraction:
    """Find the program in a model reply."""
    text = reply.replace("\r\n", "\n").replace("\r", "\n")
    blocks, unclosed = _blocks(text)
    python_bodies = [(i, body) for i, (tag, body) in enumerate(blocks) if tag in PYTHON_TAGS]
    generic_bodies = [(i, body) for i, (tag, body) in enumerate(blocks) if tag == ""]

    for method, candidates in ((METHOD_FENCED_PYTHON, python_bodies), (METHOD_FENCED_GENERIC, generic_bodies)):
        if candidates:
            code, ok, error, tree, chosen = _pick([body for _, body in candidates])
            chosen_is_unclosed = unclosed and candidates[chosen][0] == len(blocks) - 1
            code = code.strip("\n") + "\n"
            return Extraction(code=code, method=method, parse_ok=ok, syntax_error=error,
                              blocks_found=len(blocks), unclosed_fence=chosen_is_unclosed,
                              flags=code_flags(code, tree))

    if not blocks:
        candidate = text.strip("\n")
        ok, error, tree = _parse(candidate)
        if candidate.strip() and ok:
            code = candidate + "\n"
            return Extraction(code=code, method=METHOD_UNFENCED, parse_ok=True,
                              blocks_found=0, flags=code_flags(code, tree))
        return Extraction(code="", method=METHOD_NONE, parse_ok=False, syntax_error=error, blocks_found=0)

    # Only fences in other languages (```bash, ```json ...): nothing to run.
    return Extraction(code="", method=METHOD_NONE, parse_ok=False, blocks_found=len(blocks))


def code_flags(code: str, tree: Optional[ast.AST] = None) -> Dict[str, Any]:
    """Behaviours worth recording, found by AST when the code parses, by regex otherwise."""
    if tree is None:
        ok, _, tree = _parse(code)
    if tree is not None:
        assigned = _assigned_names(tree)
        reassigns = bool({"DATA_PATH", "DATA_PATHS"} & assigned)
        assigns_result = "result" in assigned
        uses_data_path = any(isinstance(n, ast.Name) and n.id in ("DATA_PATH", "DATA_PATHS") and isinstance(n.ctx, ast.Load)
                             for n in ast.walk(tree))
        literals = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        hardcoded = sorted({s for s in literals if _DATA_FILE_NAME.match(s.strip())})
    else:
        reassigns = bool(_ASSIGN_DATA_PATH.search(code))
        assigns_result = bool(_ASSIGN_RESULT.search(code))
        uses_data_path = "DATA_PATH" in code
        hardcoded = sorted(set(_DATA_FILE_LITERAL.findall(code)))
    return {
        "reassigns_data_path": reassigns,
        "uses_data_path": uses_data_path,
        "hardcoded_data_paths": hardcoded,
        "assigns_result": assigns_result,
    }


def _assigned_names(tree: ast.AST) -> set:
    names = set()
    for node in ast.walk(tree):
        targets: List[ast.AST] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
            targets = [node.target]
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            targets = [node.target]
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            targets = [item.optional_vars for item in node.items if item.optional_vars is not None]
        for target in targets:
            for sub in ast.walk(target):
                if isinstance(sub, ast.Name):
                    names.add(sub.id)
    return names
