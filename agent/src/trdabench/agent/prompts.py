"""Prompt text for the agent. Change PROMPT_VERSION whenever the text changes.

The system prompt states the environment and the answer contract only. It
deliberately gives no advice about Turkish data formats (separators, number
formats, character sets, dates): how the model copes with those is what the
experiments measure, so hinting at them would contaminate the results.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence

PROMPT_VERSION = "1.0"

SANDBOX_PYTHON = "3.12"
SANDBOX_PANDAS = "3.0.3"

SYSTEM_TEMPLATE = """\
You are a data analysis assistant. You answer a question about a data file by writing Python code. The code runs in an isolated sandbox.

Environment:
- Python {python} with pandas {pandas} (with pyarrow and openpyxl), numpy, matplotlib and plotly. No other packages are available and nothing can be installed.
- There is no network access.
- The input file is read-only. Its full path is in the variable DATA_PATH, which is already defined; use it and do not redefine it. When there are several input files, DATA_PATHS is the list of all of them and DATA_PATH is the first one.
- Write files only into the directory whose path is in the variable OUT_DIR.
- matplotlib runs without a display; plt.show() does not open a window.
- The code is stopped after {timeout} seconds and may use at most {memory} of memory.

Answer contract:
1. Assign the final answer to a variable named `result`. It can be a number, a string, a list, a dict, a pandas Series or a small DataFrame.
2. If the question asks for a chart, either save a matplotlib chart with plt.savefig(f"{{OUT_DIR}}/chart.png"), or build a plotly figure and call fig.show().
3. Reply with exactly one ```python code block that contains the complete, runnable program. Write nothing outside the code block.
"""


def system_prompt(timeout_s: float, mem_limit: str) -> str:
    """The system prompt, filled with the sandbox's real limits."""
    timeout = f"{timeout_s:g}"
    memory = _memory_text(mem_limit)
    return SYSTEM_TEMPLATE.format(python=SANDBOX_PYTHON, pandas=SANDBOX_PANDAS, timeout=timeout, memory=memory)


def _memory_text(mem_limit: str) -> str:
    """'512m' -> '512 MB', '1g' -> '1 GB'; anything else is shown as given."""
    text = mem_limit.strip().lower()
    units = {"k": "KB", "m": "MB", "g": "GB"}
    if text[:-1].isdigit() and text[-1:] in units:
        return f"{text[:-1]} {units[text[-1]]}"
    if text.endswith("b") and text[:-2].isdigit() and text[-2:-1] in units:
        return f"{text[:-2]} {units[text[-2]]}"
    return mem_limit


def _file_kind(path: Path) -> str:
    suffix = path.suffix.lower().lstrip(".")
    return f"{suffix} file" if suffix else "file without extension"


def files_block(files: Sequence[Path]) -> str:
    """Name the input file(s) so the model knows what it is reading."""
    if not files:
        return "Input file: none (answer without reading a file)."
    if len(files) == 1:
        return f"Input file: {files[0].name} ({_file_kind(files[0])}), available as DATA_PATH."
    lines = ["Input files, available as DATA_PATHS in this order (DATA_PATH is the first):"]
    lines += [f"{i}. {path.name} ({_file_kind(path)})" for i, path in enumerate(files, 1)]
    return "\n".join(lines)


def user_prompt(
    question: str,
    files: Sequence[Path],
    card_text: Optional[str] = None,
    feedback: Optional[str] = None,
    previous_code: Optional[str] = None,
) -> str:
    """Build the user message.

    The question is inserted exactly as given (only surrounding whitespace is
    removed by the caller). Feedback is passed through verbatim.
    """
    parts: List[str] = []
    if card_text:
        parts.append(f"=== DATA CONTEXT ===\n{card_text}\n=== END DATA CONTEXT ===")
    parts.append(files_block(files))
    parts.append(f"Question:\n{question}")
    if previous_code is not None or feedback is not None:
        if previous_code is not None:
            parts.append(f"=== PREVIOUS ATTEMPT ===\n```python\n{previous_code.rstrip()}\n```\n=== END PREVIOUS ATTEMPT ===")
        if feedback is not None:
            parts.append(f"=== FEEDBACK ON THE PREVIOUS ATTEMPT ===\n{feedback.rstrip()}\n=== END FEEDBACK ===")
        parts.append("Write the complete program again, taking the feedback into account.")
    return "\n\n".join(parts) + "\n"
