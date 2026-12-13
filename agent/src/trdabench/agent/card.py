"""Context Card input: accept a card in any common form and render it for the prompt.

A card comes from outside the agent (the data profiler). It may be a dict,
a JSON string, plain text, or a path to a .json / .md / .txt file. Nothing
about its fields is required; see docs/interfaces.md for the recommended
schema. Rendering is deterministic: the same card always gives the same text.

Rules for structured cards:
- dict keys keep their order (a producer's order is meaningful); sets are sorted;
- strings are shown quoted, so leading/trailing spaces stay visible;
- long lists and long values are cut, and the cut is stated in the text;
- the whole text is capped at `max_chars`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Union

from trdabench.llm.base import estimate_tokens

CardInput = Union[None, str, Path, dict, list]

CARD_FILE_SUFFIXES = (".json", ".md", ".txt")


class CardError(ValueError):
    """The card could not be read."""


@dataclass
class RenderedCard:
    """A card ready to go into the prompt."""

    text: str
    source: str  # "dict" | "json" | "text" | "file:<name>"
    truncated: bool
    approx_tokens: int


def load_card(card: CardInput) -> "tuple[Any, str]":
    """Return (parsed card, source label). Paths are read; JSON text is parsed."""
    if isinstance(card, Path) or (isinstance(card, str) and _looks_like_card_path(card)):
        path = Path(card)
        if not path.is_file():
            raise CardError(f"card file not found: {path}")
        if path.suffix.lower() not in CARD_FILE_SUFFIXES:
            raise CardError(f"card file must be one of {CARD_FILE_SUFFIXES}, got {path.name}")
        text = path.read_text(encoding="utf-8-sig")
        if path.suffix.lower() == ".json":
            try:
                return json.loads(text), f"file:{path.name}"
            except json.JSONDecodeError as exc:
                raise CardError(f"card file {path.name} is not valid JSON: {exc}") from exc
        return text, f"file:{path.name}"
    if isinstance(card, (dict, list)):
        return card, "dict" if isinstance(card, dict) else "list"
    if isinstance(card, str):
        stripped = card.strip()
        if stripped[:1] in ("{", "["):
            try:
                return json.loads(stripped), "json"
            except json.JSONDecodeError:
                pass  # not JSON after all: treat as text
        return card, "text"
    raise CardError(f"unsupported card type: {type(card).__name__}")


def _looks_like_card_path(text: str) -> bool:
    candidate = text.strip()
    if "\n" in candidate or len(candidate) > 1024:
        return False
    return candidate.lower().endswith(CARD_FILE_SUFFIXES)


def render_card(card: CardInput, max_chars: int, max_list_items: int, max_value_chars: int) -> Optional[RenderedCard]:
    """Render a card for the prompt; None (or an empty card) gives None."""
    if card is None:
        return None
    parsed, source = load_card(card)
    if isinstance(parsed, str):
        body = parsed.strip()
    else:
        body = "\n".join(_render(parsed, 0, max_list_items, max_value_chars))
    if not body:
        return None
    truncated = False
    if len(body) > max_chars:
        cut = len(body) - max_chars
        body = body[:max_chars].rstrip() + f"\n[card truncated: {cut} more characters]"
        truncated = True
    return RenderedCard(text=body, source=source, truncated=truncated, approx_tokens=estimate_tokens(body))


def _scalar(value: Any, max_value_chars: int) -> str:
    if isinstance(value, str):
        shown = json.dumps(value, ensure_ascii=False)
    elif value is None or isinstance(value, (bool, int, float)):
        shown = json.dumps(value, ensure_ascii=False)
    else:
        shown = json.dumps(str(value), ensure_ascii=False)
    if len(shown) > max_value_chars:
        shown = shown[:max_value_chars] + f"… [+{len(shown) - max_value_chars} chars]"
    return shown


def _is_scalar(value: Any) -> bool:
    return not isinstance(value, (dict, list, tuple, set, frozenset))


def _as_list(value: Any) -> List[Any]:
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True, default=str))
    return list(value)


def _render(value: Any, indent: int, max_items: int, max_value_chars: int) -> List[str]:
    pad = "  " * indent
    if isinstance(value, dict):
        lines: List[str] = []
        for key, item in value.items():
            if _is_scalar(item):
                lines.append(f"{pad}{key}: {_scalar(item, max_value_chars)}")
            elif isinstance(item, (list, tuple, set, frozenset)) and all(_is_scalar(v) for v in item):
                lines.append(f"{pad}{key}: {_inline_list(_as_list(item), max_items, max_value_chars)}")
            else:
                lines.append(f"{pad}{key}:")
                lines.extend(_render(item, indent + 1, max_items, max_value_chars))
        return lines or [f"{pad}{{}}"]
    if isinstance(value, (list, tuple, set, frozenset)):
        items = _as_list(value)
        if all(_is_scalar(v) for v in items):
            return [f"{pad}{_inline_list(items, max_items, max_value_chars)}"]
        lines = []
        for item in items[:max_items]:
            sub = _render(item, indent + 1, max_items, max_value_chars)
            first = sub[0].lstrip() if sub else ""
            lines.append(f"{pad}- {first}")
            lines.extend(sub[1:])
        if len(items) > max_items:
            lines.append(f"{pad}- … ({len(items) - max_items} more items not shown)")
        return lines
    return [f"{pad}{_scalar(value, max_value_chars)}"]


def _inline_list(items: List[Any], max_items: int, max_value_chars: int) -> str:
    shown = ", ".join(_scalar(v, max_value_chars) for v in items[:max_items])
    more = f", … (+{len(items) - max_items} more)" if len(items) > max_items else ""
    return f"[{shown}{more}]"
