"""TR-DABench executor harness.

Runs inside the sandbox container. It executes one piece of LLM-generated
code exactly once and writes an evidence package that the host reads.

Directory layout inside the container (all overridable with env vars so the
harness can be unit-tested without Docker):

    HARNESS_IN    /workspace/in       read-only; host writes code.py + task.json
    HARNESS_DATA  /workspace/data     read-only; host copies the input file(s) here
    HARNESS_OUT   /workspace/out      tmpfs (size-limited); the code's output dir
    HARNESS_XFER  /workspace/.harness bind mount; evidence + copied files for the host

Modes:
    --daemon  warm start: import the heavy libraries, write XFER/.ready, wait
              for IN/task.json, run the code once, exit.
    --once    cold start: run IN/code.py immediately, exit.

The harness never judges the answer. It only collects evidence:
result value, error details with the faulty line, captured stdout/stderr,
chart data read from the figure objects, and a log of data conversions that
turned values into nulls.

Exit codes: 0 = evidence written, 70 = the harness itself failed.
Self-contained: stdlib + pandas/numpy/matplotlib (+ plotly if installed).
"""

from __future__ import annotations

import argparse
import builtins
import contextlib
import datetime as _dt
import decimal
import functools
import io
import json
import linecache
import math
import os
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

HARNESS_VERSION = "1.1.0"
LLM_FILENAME = "<llm_code>"

IN_DIR = Path(os.environ.get("HARNESS_IN", "/workspace/in"))
DATA_DIR = Path(os.environ.get("HARNESS_DATA", "/workspace/data"))
OUT_DIR = Path(os.environ.get("HARNESS_OUT", "/workspace/out"))
XFER_DIR = Path(os.environ.get("HARNESS_XFER", "/workspace/.harness"))

MAX_OUTPUT_BYTES = int(os.environ.get("HARNESS_MAX_OUTPUT_BYTES", str(20 * 1024 * 1024)))
MAX_IDLE_S = float(os.environ.get("HARNESS_MAX_IDLE_S", "1800"))
POLL_INTERVAL_S = 0.005

MAX_STREAM_CHARS = 20_000
MAX_MESSAGE_CHARS = 2_000
MAX_TRACEBACK_CHARS = 8_000
MAX_POINTS = 500
MAX_RESULT_ROWS = 200
MAX_LIST_ITEMS = 1_000
MAX_CONVERSION_LOGS = 200
MAX_COLUMNS_LOGGED = 100
JSON_DEPTH = 6

MAIN_PID = os.getpid()
FATAL_EXIT_CODE = 70

# --------------------------------------------------------------------------
# Generic helpers
# --------------------------------------------------------------------------


def _truncate(text: str, limit: int, keep: str = "head") -> str:
    """Cut text to `limit` characters, marking the cut."""
    if len(text) <= limit:
        return text
    marker = f"... [truncated {len(text) - limit} chars]"
    if keep == "tail":
        return marker + text[-limit:]
    return text[:limit] + marker


def _atomic_write_text(path: Path, text: str) -> None:
    """Write a file so that readers never see a partial version."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _timedelta_iso(value: Any) -> Optional[str]:
    """ISO 8601 duration text (e.g. 'P1DT2H0M0S') for any timedelta type."""
    pd = sys.modules.get("pandas")
    if pd is not None:
        try:
            td = pd.Timedelta(value)
            return None if td is pd.NaT else td.isoformat()
        except (ValueError, OverflowError):
            pass
    if isinstance(value, _dt.timedelta):
        days, rem = value.days, value.seconds
        return f"P{days}DT{rem // 3600}H{rem % 3600 // 60}M{rem % 60 + value.microseconds / 1e6:g}S"
    return str(value)


def _array_items(arr: Any) -> List[Any]:
    """Elements of a 1-d numpy array as Python/numpy scalars.

    ``ndarray.tolist()`` turns datetime64[ns]/timedelta64[ns] into plain
    integers (nanoseconds), so those dtypes are iterated element-wise to keep
    np.datetime64/np.timedelta64 scalars, which _jsonable formats as dates.
    """
    if getattr(getattr(arr, "dtype", None), "kind", "") in ("m", "M"):
        return list(arr)
    return arr.tolist()


def _jsonable(value: Any, depth: int = 0) -> Any:
    """Convert any value to something json.dumps accepts (NaN/inf -> None)."""
    if depth > JSON_DEPTH:
        return _truncate(repr(value), 200)
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, decimal.Decimal):
        return _jsonable(float(value), depth)
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        if value is getattr(sys.modules.get("pandas"), "NaT", None):
            return None
        return value.isoformat()
    if isinstance(value, _dt.timedelta):
        return _timedelta_iso(value)
    if isinstance(value, bytes):
        return _truncate(value.decode("utf-8", errors="replace"), 500)
    np = sys.modules.get("numpy")
    pd = sys.modules.get("pandas")
    if pd is not None:
        if value is pd.NaT or (value is getattr(pd, "NA", object())):
            return None
        if isinstance(value, pd.Timestamp):
            return value.isoformat()
        if isinstance(value, pd.Timedelta):
            return _timedelta_iso(value)
        if isinstance(value, pd.Period):
            return str(value)
        if isinstance(value, pd.Interval):
            return str(value)
        if isinstance(value, (pd.Series, pd.Index)):
            return [_jsonable(v, depth + 1) for v in list(value[:MAX_LIST_ITEMS])]
        if isinstance(value, pd.DataFrame):
            return _frame_payload(value)
    if np is not None:
        if isinstance(value, np.datetime64):
            if np.isnat(value):
                return None
            if pd is not None:
                try:
                    return pd.Timestamp(value).isoformat()
                except (ValueError, OverflowError):
                    pass  # outside pandas' range: numpy's own ISO text
            return str(np.datetime_as_string(value))
        if isinstance(value, np.timedelta64):
            if np.isnat(value):
                return None
            return _timedelta_iso(value)
        if isinstance(value, np.generic):
            return _jsonable(value.item(), depth)
        if isinstance(value, np.ndarray):
            flat = value.ravel()[:MAX_LIST_ITEMS]
            return [_jsonable(v, depth + 1) for v in _array_items(flat)]
    if isinstance(value, dict):
        out = {}
        for i, (k, v) in enumerate(value.items()):
            if i >= MAX_LIST_ITEMS:
                break
            out[str(k)] = _jsonable(v, depth + 1)
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)[:MAX_LIST_ITEMS]
        return [_jsonable(v, depth + 1) for v in items]
    return _truncate(repr(value), 500)


def _frame_payload(df: Any) -> Dict[str, Any]:
    """Serialize a DataFrame as columns + index + row records (capped)."""
    head = df.head(MAX_RESULT_ROWS)
    return {
        "columns": [_jsonable(c) for c in head.columns.tolist()],
        "index": [_jsonable(i) for i in head.index.tolist()],
        "records": [[_jsonable(v) for v in row] for row in head.itertuples(index=False, name=None)],
        "shape": list(df.shape),
        "truncated": len(df) > MAX_RESULT_ROWS,
    }


def _llm_line() -> Optional[int]:
    """Line number of the innermost frame that belongs to the LLM code."""
    frame = sys._getframe(1)
    while frame is not None:
        if frame.f_code.co_filename == LLM_FILENAME:
            return frame.f_lineno
        frame = frame.f_back
    return None


def _called_from_llm(skip: int = 2) -> bool:
    """True when the direct caller (above the wrapper) is LLM code."""
    try:
        return sys._getframe(skip).f_code.co_filename == LLM_FILENAME
    except ValueError:
        return False


class _CappedStream(io.TextIOBase):
    """A text stream that keeps at most `limit` characters."""

    def __init__(self, limit: int) -> None:
        super().__init__()
        self._limit = limit
        self._parts: List[str] = []
        self._size = 0
        self.total_chars = 0

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False

    def write(self, s: str) -> int:  # type: ignore[override]
        if not isinstance(s, str):
            s = str(s)
        self.total_chars += len(s)
        room = self._limit - self._size
        if room > 0:
            piece = s[:room]
            self._parts.append(piece)
            self._size += len(piece)
        return len(s)

    def getvalue(self) -> str:
        return "".join(self._parts)

    @property
    def truncated(self) -> bool:
        return self.total_chars > self._limit


# --------------------------------------------------------------------------
# Evidence collector
# --------------------------------------------------------------------------


class Collector:
    """Holds everything the harness learns while the code runs."""

    def __init__(self) -> None:
        self.conversions: List[Dict[str, Any]] = []
        self.conversions_dropped = 0
        self.harness_errors: List[str] = []
        self.backend_requests: List[str] = []
        self.figures: Dict[int, Dict[str, Any]] = {}
        self._figure_refs: Dict[int, Any] = {}
        self.plotly_figures: Dict[int, Any] = {}
        self.plotly_requests: Dict[int, List[str]] = {}
        self._guard = threading.local()
        self._chart_counter = 0

    # -- safety -----------------------------------------------------------

    def safe(self, what: str, fn: Callable[[], Any]) -> Any:
        """Run a harness-internal step; record instead of raising."""
        try:
            return fn()
        except BaseException as exc:  # noqa: BLE001 - harness must never crash
            self.harness_errors.append(f"{what}: {type(exc).__name__}: {_truncate(str(exc), 300)}")
            return None

    @contextlib.contextmanager
    def hook_scope(self):
        """Yield True only for the outermost hooked call (no nested logging)."""
        depth = getattr(self._guard, "depth", 0)
        self._guard.depth = depth + 1
        try:
            yield depth == 0
        finally:
            self._guard.depth = depth

    def log_conversion(self, entry: Dict[str, Any]) -> None:
        if len(self.conversions) >= MAX_CONVERSION_LOGS:
            self.conversions_dropped += 1
            return
        self.conversions.append(entry)

    def next_chart_name(self, prefix: str, suffix: str) -> Path:
        while True:
            self._chart_counter += 1
            path = OUT_DIR / f"{prefix}_{self._chart_counter}{suffix}"
            if not path.exists():
                return path

    def keep_figure_ref(self, fig: Any) -> None:
        self._figure_refs[id(fig)] = fig


COLLECTOR = Collector()

# --------------------------------------------------------------------------
# Conversion hooks (pandas)
# --------------------------------------------------------------------------


def _series_loss(before: Any, after: Any) -> Dict[str, Any]:
    """Compare non-null counts of two aligned Series and sample lost values."""
    pd = sys.modules["pandas"]
    b = before if isinstance(before, pd.Series) else pd.Series(before)
    a = after if isinstance(after, pd.Series) else pd.Series(after)
    if len(a) != len(b):
        return {"n_in": int(len(b)), "nonnull_in": int(b.notna().sum()), "nonnull_out": int(a.notna().sum())}
    b_mask = b.notna().to_numpy(dtype=bool)
    a_mask = a.notna().to_numpy(dtype=bool)
    lost_mask = b_mask & ~a_mask
    keep_mask = b_mask & a_mask
    # Positional selection through the Series keeps pandas scalars
    # (Timestamp, not int nanoseconds as ndarray.tolist() gives on pandas 2.x).
    lost_values = b.iloc[lost_mask.nonzero()[0][:3]]
    keep_pos = keep_mask.nonzero()[0][:3]
    examples = list(zip(b.iloc[keep_pos].tolist(), a.iloc[keep_pos].tolist()))
    nonnull_in = int(b_mask.sum())
    nonnull_out = int(a_mask.sum())
    return {
        "n_in": int(len(b)),
        "nonnull_in": nonnull_in,
        "nonnull_out": nonnull_out,
        "lost": max(nonnull_in - nonnull_out, 0),
        "lost_samples": [_jsonable(v) for v in lost_values.tolist()],
        "examples": [[_jsonable(x), _jsonable(y)] for x, y in examples],
    }


def _kwargs_summary(kwargs: Dict[str, Any], keys: tuple) -> Dict[str, Any]:
    return {k: _truncate(repr(kwargs[k]), 120) for k in keys if k in kwargs}


def _install_pandas_hooks(pd: Any) -> None:
    """Wrap read_csv, read_excel, to_numeric, to_datetime and astype to log conversions."""
    col = COLLECTOR

    def make_reader(name: str, orig: Callable[..., Any], keys: tuple) -> Callable[..., Any]:
        """Wrap a file reader (read_csv / read_excel); logs the call and the frame it built."""

        def describe(args: tuple, kwargs: Dict[str, Any], line: Optional[int]) -> Dict[str, Any]:
            source = args[0] if args else kwargs.get("filepath_or_buffer", kwargs.get("io", ""))
            return {
                "function": name,
                "line_no": line,
                "source": _truncate(str(source), 200),
                "kwargs": _kwargs_summary(kwargs, keys),
            }

        @functools.wraps(orig)
        def reader(*args: Any, **kwargs: Any) -> Any:
            with col.hook_scope() as outer:
                line = _llm_line() if outer else None
                try:
                    frame = orig(*args, **kwargs)
                except BaseException as exc:
                    if outer:
                        def log_error() -> None:
                            entry = describe(args, kwargs, line)
                            entry["error"] = f"{type(exc).__name__}: {_truncate(str(exc), 300)}"
                            col.log_conversion(entry)
                        col.safe(f"hook {name}", log_error)
                    raise
                if outer:
                    def log() -> None:
                        entry = describe(args, kwargs, line)
                        frames = frame if isinstance(frame, dict) else {None: frame}
                        sheets = []
                        for sheet, one in list(frames.items())[:MAX_COLUMNS_LOGGED]:
                            sheets.append({
                                "sheet": _jsonable(sheet),
                                "shape": list(one.shape) if hasattr(one, "shape") else None,
                                "columns": [str(c) for c in list(getattr(one, "columns", []))[:MAX_COLUMNS_LOGGED]],
                                "dtypes": {str(c): str(t) for c, t in list(one.dtypes.items())[:MAX_COLUMNS_LOGGED]}
                                if hasattr(one, "dtypes") else None,
                            })
                        if isinstance(frame, dict):
                            entry["sheets"] = sheets
                        elif sheets:
                            entry.update({k: v for k, v in sheets[0].items() if k != "sheet"})
                        col.log_conversion(entry)
                    col.safe(f"hook {name}", log)
                return frame

        return reader

    def make_converter(name: str, orig: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(orig)
        def converter(arg: Any, *args: Any, **kwargs: Any) -> Any:
            with col.hook_scope() as outer:
                line = _llm_line() if outer else None
                column = getattr(arg, "name", None)
                try:
                    out = orig(arg, *args, **kwargs)
                except BaseException as exc:
                    if outer:
                        col.safe(f"hook {name}", lambda: col.log_conversion({
                            "function": name,
                            "line_no": line,
                            "column": _jsonable(column),
                            "kwargs": _kwargs_summary(kwargs, ("errors", "format", "dayfirst", "downcast", "utc")),
                            "error": f"{type(exc).__name__}: {_truncate(str(exc), 300)}",
                        }))
                    raise
                if outer and not _is_scalar(arg):
                    def log() -> None:
                        entry = {
                            "function": name,
                            "line_no": line,
                            "column": _jsonable(column),
                            "kwargs": _kwargs_summary(kwargs, ("errors", "format", "dayfirst", "downcast", "utc")),
                        }
                        entry.update(_series_loss(arg, out))
                        col.log_conversion(entry)
                    col.safe(f"hook {name}", log)
                return out
        return converter

    def make_series_astype(orig: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(orig)
        def astype(self: Any, dtype: Any, *args: Any, **kwargs: Any) -> Any:
            direct = _called_from_llm()
            with col.hook_scope() as outer:
                log_it = outer and direct
                line = _llm_line() if log_it else None
                try:
                    out = orig(self, dtype, *args, **kwargs)
                except BaseException as exc:
                    if log_it:
                        col.safe("hook astype", lambda: col.log_conversion({
                            "function": "Series.astype",
                            "line_no": line,
                            "column": _jsonable(self.name),
                            "dtype": str(dtype),
                            "error": f"{type(exc).__name__}: {_truncate(str(exc), 300)}",
                        }))
                    raise
                if log_it:
                    def log() -> None:
                        entry = {"function": "Series.astype", "line_no": line, "column": _jsonable(self.name), "dtype": str(dtype)}
                        entry.update(_series_loss(self, out))
                        col.log_conversion(entry)
                    col.safe("hook astype", log)
                return out
        return astype

    def make_frame_astype(orig: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(orig)
        def astype(self: Any, dtype: Any, *args: Any, **kwargs: Any) -> Any:
            direct = _called_from_llm()
            with col.hook_scope() as outer:
                log_it = outer and direct
                line = _llm_line() if log_it else None
                try:
                    out = orig(self, dtype, *args, **kwargs)
                except BaseException as exc:
                    if log_it:
                        col.safe("hook astype", lambda: col.log_conversion({
                            "function": "DataFrame.astype",
                            "line_no": line,
                            "dtype": _truncate(str(dtype), 200),
                            "error": f"{type(exc).__name__}: {_truncate(str(exc), 300)}",
                        }))
                    raise
                if log_it:
                    def log() -> None:
                        for name in list(self.columns)[:MAX_COLUMNS_LOGGED]:
                            if name not in out.columns:
                                continue
                            before, after = self[name], out[name]
                            if not hasattr(before, "notna") or getattr(before, "ndim", 1) != 1:
                                continue
                            entry = {"function": "DataFrame.astype", "line_no": line, "column": _jsonable(name), "dtype": str(after.dtype)}
                            entry.update(_series_loss(before, after))
                            col.log_conversion(entry)
                    col.safe("hook astype", log)
                return out
        return astype

    pd.read_csv = make_reader("read_csv", pd.read_csv, (
        "sep", "delimiter", "encoding", "decimal", "thousands", "header", "skiprows",
        "parse_dates", "dtype", "dayfirst", "engine"))
    pd.read_excel = make_reader("read_excel", pd.read_excel, (
        "sheet_name", "header", "skiprows", "usecols", "nrows", "decimal", "thousands", "dtype", "engine"))
    pd.to_numeric = make_converter("to_numeric", pd.to_numeric)
    pd.to_datetime = make_converter("to_datetime", pd.to_datetime)
    pd.Series.astype = make_series_astype(pd.Series.astype)
    pd.DataFrame.astype = make_frame_astype(pd.DataFrame.astype)


def _is_scalar(value: Any) -> bool:
    np = sys.modules.get("numpy")
    if isinstance(value, (str, bytes, int, float, bool)) or value is None:
        return True
    if np is not None and isinstance(value, np.generic):
        return True
    return not hasattr(value, "__len__")


# --------------------------------------------------------------------------
# matplotlib: headless enforcement + chart evidence
# --------------------------------------------------------------------------


def _install_matplotlib_hooks(matplotlib: Any, plt: Any) -> None:
    """Force Agg, turn show() into a save, and record every saved figure."""
    from matplotlib.figure import Figure

    col = COLLECTOR

    orig_switch_backend = plt.switch_backend

    def use(backend: Any, *args: Any, **kwargs: Any) -> None:
        if str(backend).lower() != "agg":
            col.backend_requests.append(str(backend))

    def switch_backend(newbackend: Any) -> None:
        # pyplot also calls this internally; whatever is asked, stay on Agg.
        if str(newbackend).lower() != "agg":
            col.backend_requests.append(str(newbackend))
        if getattr(plt, "_backend_mod", None) is None:
            orig_switch_backend("agg")

    orig_switch_backend("agg")
    matplotlib.use = use
    plt.switch_backend = switch_backend

    orig_savefig = Figure.savefig

    @functools.wraps(orig_savefig)
    def savefig(self: Any, fname: Any, *args: Any, **kwargs: Any) -> Any:
        out = orig_savefig(self, fname, *args, **kwargs)
        col.safe("chart evidence", lambda: _record_figure(self, saved_to=fname, auto=False))
        return out

    Figure.savefig = savefig

    def show(*args: Any, **kwargs: Any) -> None:
        for num in list(plt.get_fignums()):
            fig = plt.figure(num)
            if id(fig) not in col.figures:
                col.safe("plt.show save", lambda f=fig: _autosave_figure(f))

    def pause(*args: Any, **kwargs: Any) -> None:
        return None

    plt.show = show
    plt.pause = pause

    orig_close = plt.close

    @functools.wraps(orig_close)
    def close(fig: Any = None) -> Any:
        def capture() -> None:
            targets = []
            if fig is None:
                if plt.get_fignums():
                    targets = [plt.gcf()]
            elif fig == "all":
                targets = [plt.figure(n) for n in plt.get_fignums()]
            elif isinstance(fig, Figure):
                targets = [fig]
            elif isinstance(fig, (int, str)) and (fig in plt.get_fignums() or fig in plt.get_figlabels()):
                targets = [plt.figure(fig)]
            for f in targets:
                if id(f) not in col.figures and f.get_axes():
                    _autosave_figure(f)
        col.safe("plt.close capture", capture)
        return orig_close(fig)

    plt.close = close


def _autosave_figure(fig: Any) -> None:
    """Save a figure the code never saved, so the chart is not lost."""
    path = COLLECTOR.next_chart_name("chart", ".png")
    fig.savefig(path)  # goes through the savefig hook, which records evidence
    entry = COLLECTOR.figures.get(id(fig))
    if entry is not None:
        entry["auto_saved"] = True


def _record_figure(fig: Any, saved_to: Any, auto: bool) -> None:
    COLLECTOR.keep_figure_ref(fig)
    entry = _figure_evidence(fig)
    previous = COLLECTOR.figures.get(id(fig))
    saved = list(previous["saved_to"]) if previous else []
    saved.append(_display_path(saved_to))
    entry["saved_to"] = saved
    entry["auto_saved"] = auto if previous is None else previous.get("auto_saved", False)
    COLLECTOR.figures[id(fig)] = entry


def _display_path(fname: Any) -> str:
    if hasattr(fname, "write") and not isinstance(fname, (str, os.PathLike)):
        return "<file object>"
    path = Path(os.fspath(fname))
    if not path.is_absolute():
        path = Path.cwd() / path
    try:
        return str(path.resolve().relative_to(OUT_DIR.resolve()))
    except ValueError:
        return str(path)


def _num_list(values: Any) -> Dict[str, Any]:
    """Return a capped, JSON-safe list plus its full length."""
    np = sys.modules["numpy"]
    arr = np.asarray(values, dtype=object).ravel() if not isinstance(values, np.ndarray) else values.ravel()
    n = int(arr.shape[0])
    return {"values": [_jsonable(v) for v in _array_items(arr[:MAX_POINTS])], "n": n, "truncated": n > MAX_POINTS}


def _finite_count(values: Any) -> int:
    np = sys.modules["numpy"]
    try:
        arr = np.asarray(values, dtype=float)
    except (TypeError, ValueError):
        return 0
    return int(np.isfinite(arr).sum())


def _tick_label_for(ax: Any, positions: List[float], axis: str) -> Optional[List[str]]:
    """Map bar centers to the tick label at the same position, if any."""
    getter = ax.get_xticklabels if axis == "x" else ax.get_yticklabels
    locs = ax.get_xticks() if axis == "x" else ax.get_yticks()
    texts = [t.get_text() for t in getter()]
    if not texts or not any(texts) or len(texts) != len(locs):
        return None
    labels = []
    for p in positions:
        best = min(range(len(locs)), key=lambda i: abs(locs[i] - p))
        labels.append(texts[best] if abs(locs[best] - p) <= 0.5 else "")
    return labels if any(labels) else None


def _overlapping_labels(labels: List[Any], renderer: Any) -> int:
    """Count neighbouring tick labels whose drawn boxes overlap."""
    boxes = []
    for t in labels:
        if t.get_visible() and t.get_text():
            boxes.append(t.get_window_extent(renderer))
    boxes.sort(key=lambda b: b.x0)
    return sum(1 for a, b in zip(boxes, boxes[1:]) if a.overlaps(b))


def _axes_evidence(ax: Any, renderer: Any) -> Dict[str, Any]:
    from matplotlib.collections import PathCollection
    from matplotlib.container import BarContainer
    from matplotlib.patches import Wedge

    series: List[Dict[str, Any]] = []
    kinds: List[str] = []

    for container in ax.containers:
        if not isinstance(container, BarContainer):
            continue
        horizontal = getattr(container, "orientation", "vertical") == "horizontal"
        positions, values = [], []
        for rect in container.patches:
            if horizontal:
                positions.append(rect.get_y() + rect.get_height() / 2)
                values.append(rect.get_width())
            else:
                positions.append(rect.get_x() + rect.get_width() / 2)
                values.append(rect.get_height())
        labels = _tick_label_for(ax, positions, "y" if horizontal else "x")
        kind = "barh" if horizontal else "bar"
        kinds.append(kind)
        series.append({
            "kind": kind,
            "label": container.get_label(),
            "x": _num_list(labels if labels else positions),
            "y": _num_list(values),
            "finite_y": _finite_count(values),
        })

    for line in ax.get_lines():
        x, y = line.get_xdata(), line.get_ydata()
        kinds.append("line")
        series.append({
            "kind": "line",
            "label": line.get_label(),
            "x": _num_list(x),
            "y": _num_list(y),
            "finite_y": _finite_count(y),
        })

    for coll in ax.collections:
        if isinstance(coll, PathCollection):
            offsets = coll.get_offsets()
            xs = offsets[:, 0] if len(offsets) else []
            ys = offsets[:, 1] if len(offsets) else []
            kinds.append("scatter")
            series.append({
                "kind": "scatter",
                "label": coll.get_label(),
                "x": _num_list(xs),
                "y": _num_list(ys),
                "finite_y": _finite_count(ys),
            })

    wedges = [p for p in ax.patches if isinstance(p, Wedge)]
    if wedges:
        fractions = [(w.theta2 - w.theta1) / 360.0 for w in wedges]
        kinds.append("pie")
        series.append({
            "kind": "pie",
            "label": None,
            "x": _num_list([w.get_label() for w in wedges]),
            "y": _num_list(fractions),
            "finite_y": _finite_count(fractions),
        })

    if ax.images:
        kinds.append("image")

    xticks = [t for t in ax.get_xticklabels() if t.get_text()]
    rotation = max((abs(t.get_rotation()) % 180 for t in xticks), default=0.0)
    overlaps = _overlapping_labels(ax.get_xticklabels(), renderer)
    has_values = any(s["finite_y"] > 0 for s in series) or bool(ax.images)
    legend = ax.get_legend()
    return {
        "kinds": sorted(set(kinds)),
        "has_data": bool(ax.has_data()),
        "empty": not has_values,
        "title": ax.get_title(),
        "xlabel": ax.get_xlabel(),
        "ylabel": ax.get_ylabel(),
        "legend": [t.get_text() for t in legend.get_texts()] if legend else [],
        "n_xticklabels": len(xticks),
        "xtick_rotation": float(rotation),
        "xtick_overlaps": overlaps,
        "series": series,
    }


def _figure_evidence(fig: Any) -> Dict[str, Any]:
    renderer = fig.canvas.get_renderer()
    axes = []
    for ax in fig.get_axes():
        result = COLLECTOR.safe("axes evidence", lambda a=ax: _axes_evidence(a, renderer))
        if result is not None:
            axes.append(result)
    data_axes = [a for a in axes if not a["empty"]]
    return {
        "library": "matplotlib",
        "n_axes": len(axes),
        "empty": not data_axes,
        "overlapping_xlabels": any(a["xtick_overlaps"] > 0 for a in axes),
        "axes": axes,
    }


def _finalize_matplotlib() -> List[Dict[str, Any]]:
    """Save still-open figures that were never saved, then return evidence."""
    plt = sys.modules.get("matplotlib.pyplot")
    if plt is not None:
        for num in list(plt.get_fignums()):
            fig = plt.figure(num)
            if id(fig) not in COLLECTOR.figures and fig.get_axes():
                COLLECTOR.safe("autosave figure", lambda f=fig: _autosave_figure(f))
    return list(COLLECTOR.figures.values())


# --------------------------------------------------------------------------
# plotly: never needs a browser or kaleido
# --------------------------------------------------------------------------


def _install_plotly_hooks() -> None:
    """Make show()/write_image() save figure JSON instead of rendering."""
    try:
        import plotly.io as pio
        from plotly.basedatatypes import BaseFigure
    except ImportError:
        return
    col = COLLECTOR

    def remember(fig: Any, request: str) -> None:
        col.plotly_figures[id(fig)] = fig
        col.plotly_requests.setdefault(id(fig), []).append(request)

    def show(self: Any, *args: Any, **kwargs: Any) -> None:
        remember(self, "show")

    def write_image(self: Any, file: Any, *args: Any, **kwargs: Any) -> None:
        remember(self, f"write_image:{_display_path(file)}")

    orig_write_html = BaseFigure.write_html

    @functools.wraps(orig_write_html)
    def write_html(self: Any, *args: Any, **kwargs: Any) -> Any:
        remember(self, "write_html")
        return orig_write_html(self, *args, **kwargs)

    def pio_show(fig: Any, *args: Any, **kwargs: Any) -> None:
        if isinstance(fig, BaseFigure):
            remember(fig, "show")

    def pio_write_image(fig: Any, file: Any, *args: Any, **kwargs: Any) -> None:
        if isinstance(fig, BaseFigure):
            remember(fig, f"write_image:{_display_path(file)}")

    BaseFigure.show = show
    BaseFigure.write_image = write_image
    BaseFigure.write_html = write_html
    pio.show = pio_show
    pio.write_image = pio_write_image


def _plotly_trace_evidence(trace: Any) -> Dict[str, Any]:
    entry: Dict[str, Any] = {"type": trace.type, "name": getattr(trace, "name", None)}
    for key in ("x", "y", "labels", "values"):
        if key in trace and trace[key] is not None:
            entry[key] = _num_list(list(trace[key]))
    ys = trace["y"] if "y" in trace and trace["y"] is not None else (trace["values"] if "values" in trace else None)
    entry["finite_y"] = _finite_count(list(ys)) if ys is not None else 0
    return entry


def _finalize_plotly(namespace: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Save every plotly figure (requested or left in globals) as JSON."""
    try:
        from plotly.basedatatypes import BaseFigure
    except ImportError:
        return []
    figures = dict(COLLECTOR.plotly_figures)
    for value in list(namespace.values()):
        if isinstance(value, BaseFigure):
            figures.setdefault(id(value), value)
    evidence = []
    for key, fig in figures.items():
        def one(f: Any = fig, k: int = key) -> Dict[str, Any]:
            path = COLLECTOR.next_chart_name("plotly", ".json")
            path.write_text(f.to_json(), encoding="utf-8")
            traces = [_plotly_trace_evidence(t) for t in f.data]
            return {
                "library": "plotly",
                "file": path.name,
                "requests": COLLECTOR.plotly_requests.get(k, []),
                "title": _jsonable(f.layout.title.text) if f.layout.title is not None else None,
                "empty": not any(t["finite_y"] > 0 for t in traces),
                "traces": traces,
            }
        item = COLLECTOR.safe("plotly evidence", one)
        if item is not None:
            evidence.append(item)
    return evidence


# --------------------------------------------------------------------------
# Result serialization
# --------------------------------------------------------------------------


def serialize_result(namespace: Dict[str, Any]) -> Dict[str, Any]:
    """Serialize the `result` variable following the answer contract."""
    if "result" not in namespace:
        return {"present": False}
    value = namespace["result"]
    np = sys.modules.get("numpy")
    pd = sys.modules.get("pandas")
    payload: Dict[str, Any] = {"present": True, "python_type": type(value).__name__}

    if value is None:
        payload.update(type="none", value=None)
    elif isinstance(value, bool) or (np is not None and isinstance(value, np.bool_)):
        payload.update(type="bool", value=bool(value))
    elif isinstance(value, (int, float, decimal.Decimal)) or (np is not None and isinstance(value, (np.integer, np.floating))):
        number = value.item() if np is not None and isinstance(value, np.generic) else value
        number = float(number) if isinstance(number, decimal.Decimal) else number
        payload["type"] = "number"
        if isinstance(number, float) and not math.isfinite(number):
            payload["value"] = None
            payload["special"] = "nan" if math.isnan(number) else ("inf" if number > 0 else "-inf")
        else:
            payload["value"] = number
    elif isinstance(value, str):
        payload.update(type="string", value=value)
    elif pd is not None and isinstance(value, pd.DataFrame):
        payload.update(type="dataframe", value=_frame_payload(value))
    elif pd is not None and isinstance(value, pd.Series):
        head = value.head(MAX_RESULT_ROWS)
        payload.update(type="series", value={
            "name": _jsonable(value.name),
            "index": [_jsonable(i) for i in head.index.tolist()],
            "values": [_jsonable(v) for v in head.tolist()],
            "length": int(len(value)),
            "truncated": len(value) > MAX_RESULT_ROWS,
        })
    elif isinstance(value, (_dt.datetime, _dt.date)) or (pd is not None and isinstance(value, pd.Timestamp)) or (np is not None and isinstance(value, np.datetime64)):
        payload.update(type="datetime", value=_jsonable(value))
    elif isinstance(value, dict):
        payload.update(type="dict", value=_jsonable(value))
    elif isinstance(value, (list, tuple, set, frozenset)) or (np is not None and isinstance(value, np.ndarray)) or (pd is not None and isinstance(value, pd.Index)):
        payload.update(type="list", value=_jsonable(value))
    else:
        payload.update(type="other", value=_truncate(repr(value), 2000))
    return payload


# --------------------------------------------------------------------------
# Error details
# --------------------------------------------------------------------------


def error_details(exc: BaseException, code: str) -> Dict[str, Any]:
    """Exception type, message, faulty LLM line and a trimmed traceback."""
    lines = code.splitlines()
    line_no: Optional[int] = None
    if isinstance(exc, SyntaxError) and exc.filename == LLM_FILENAME:
        line_no = exc.lineno
        tb_text = "".join(traceback.format_exception_only(type(exc), exc))
        in_pandas = False
    else:
        frames = traceback.extract_tb(exc.__traceback__)
        llm_frames = [f for f in frames if f.filename == LLM_FILENAME]
        if llm_frames:
            line_no = llm_frames[-1].lineno
        in_pandas = bool(frames) and "pandas" in Path(frames[-1].filename).parts
        tb = exc.__traceback__
        while tb is not None and tb.tb_frame.f_code.co_filename != LLM_FILENAME:
            tb = tb.tb_next
        tb_text = "".join(traceback.format_exception(type(exc), exc, tb if tb is not None else exc.__traceback__))
    line_src = lines[line_no - 1].strip() if line_no and 0 < line_no <= len(lines) else None
    return {
        "type": type(exc).__name__,
        "message": _truncate(str(exc), MAX_MESSAGE_CHARS),
        "line_no": line_no,
        "line_src": line_src,
        "traceback": _truncate(tb_text, MAX_TRACEBACK_CHARS, keep="tail"),
        "in_pandas": in_pandas,
    }


# --------------------------------------------------------------------------
# Running one attempt
# --------------------------------------------------------------------------


def _limit_pyarrow_threads() -> None:
    """Keep pyarrow's thread pools at one thread each.

    pyarrow sizes its pools from the host's CPU count, not the container's
    CPU cap; with a 64-process limit that can starve the code of threads.
    """
    try:
        import pyarrow
    except ImportError:
        return
    for setter in ("set_cpu_count", "set_io_thread_count"):
        try:
            getattr(pyarrow, setter)(1)
        except Exception:  # noqa: BLE001 - an old pyarrow without the setter is fine
            pass


def _import_libraries() -> Dict[str, str]:
    """Import the heavy libraries once and install every hook."""
    seed = os.environ.get("HARNESS_MPL_SEED")
    config_dir = os.environ.get("MPLCONFIGDIR")
    if seed and config_dir and Path(seed).is_dir():
        Path(config_dir).mkdir(parents=True, exist_ok=True)
        for item in Path(seed).iterdir():
            target = Path(config_dir) / item.name
            if item.is_file() and not target.exists():
                shutil.copy2(item, target)

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy
    import pandas

    versions = {
        "python": sys.version.split()[0],
        "pandas": pandas.__version__,
        "numpy": numpy.__version__,
        "matplotlib": matplotlib.__version__,
    }
    for optional in ("plotly", "pyarrow", "openpyxl"):
        try:
            module = __import__(optional)
            versions[optional] = getattr(module, "__version__", None)
        except ImportError:
            versions[optional] = None
    _limit_pyarrow_threads()

    _install_pandas_hooks(pandas)
    _install_matplotlib_hooks(matplotlib, plt)
    _install_plotly_hooks()
    return versions


def _copy_outputs() -> List[Dict[str, Any]]:
    """Copy the code's output files to the host transfer dir, within budget."""
    dest_root = XFER_DIR / "files"
    dest_root.mkdir(parents=True, exist_ok=True)
    budget = MAX_OUTPUT_BYTES
    files = []
    if not OUT_DIR.is_dir():
        return files
    if OUT_DIR.resolve() == XFER_DIR.resolve():
        return files
    for path in sorted(p for p in OUT_DIR.rglob("*") if p.is_file()):
        rel = path.relative_to(OUT_DIR)
        size = path.stat().st_size
        copied = size <= budget
        if copied:
            target = dest_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            budget -= size
        files.append({"name": rel.as_posix(), "bytes": size, "copied": copied})
    return files


def run_attempt(code: str, task: Dict[str, Any], mode: str, versions: Dict[str, str], import_s: float) -> Dict[str, Any]:
    """Execute the code once and return the evidence dictionary."""
    data_files = [str(name) for name in (task.get("data_files") or []) if name]
    if not data_files and task.get("data_file"):
        data_files = [str(task["data_file"])]
    data_paths = [str(DATA_DIR / name) for name in data_files]
    data_path = data_paths[0] if data_paths else None
    namespace: Dict[str, Any] = {
        "__name__": "__main__",
        "__builtins__": builtins,
        "DATA_PATH": data_path,
        "DATA_PATHS": list(data_paths),
        "OUT_DIR": str(OUT_DIR),
    }
    linecache.cache[LLM_FILENAME] = (len(code), None, code.splitlines(True), LLM_FILENAME)

    stdout, stderr = _CappedStream(MAX_STREAM_CHARS), _CappedStream(MAX_STREAM_CHARS)
    status, exit_code, error = "ok", None, None
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    os.chdir(OUT_DIR)

    started = time.perf_counter()
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            compiled = compile(code, LLM_FILENAME, "exec")
            exec(compiled, namespace)
    except SystemExit as exc:
        status = "system_exit"
        exit_code = exc.code if isinstance(exc.code, int) or exc.code is None else str(exc.code)
    except BaseException as exc:  # noqa: BLE001 - every failure is evidence
        status = "exception"
        error = COLLECTOR.safe("error details", lambda: error_details(exc, code)) or {
            "type": type(exc).__name__, "message": _truncate(str(exc), MAX_MESSAGE_CHARS),
            "line_no": None, "line_src": None, "traceback": "", "in_pandas": False,
        }
    exec_s = time.perf_counter() - started

    if os.getpid() != MAIN_PID:
        # A process forked by the code must never write evidence.
        os._exit(0)

    collect_started = time.perf_counter()
    result = COLLECTOR.safe("serialize result", lambda: serialize_result(namespace)) or {"present": False, "error": "serialization failed"}
    charts = COLLECTOR.safe("matplotlib evidence", _finalize_matplotlib) or []
    plotly_charts = COLLECTOR.safe("plotly evidence", lambda: _finalize_plotly(namespace)) or []
    files = COLLECTOR.safe("copy outputs", _copy_outputs) or []
    collect_s = time.perf_counter() - collect_started

    return {
        "harness_version": HARNESS_VERSION,
        "attempt_id": task.get("attempt_id"),
        "mode": mode,
        "status": status,
        "exit_code": exit_code,
        "error": error,
        "stdout": stdout.getvalue(),
        "stdout_truncated": stdout.truncated,
        "stderr": stderr.getvalue(),
        "stderr_truncated": stderr.truncated,
        "result": result,
        "charts": charts,
        "plotly": plotly_charts,
        "conversions": COLLECTOR.conversions,
        "conversions_dropped": COLLECTOR.conversions_dropped,
        "backend_requests": COLLECTOR.backend_requests,
        "files": files,
        "data_path": data_path,
        "data_paths": data_paths,
        "timings": {"import_s": import_s, "exec_s": exec_s, "collect_s": collect_s},
        "versions": versions,
        "harness_errors": COLLECTOR.harness_errors,
    }


def _write_evidence(evidence: Dict[str, Any]) -> None:
    XFER_DIR.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(XFER_DIR / "result.json", json.dumps(evidence["result"], ensure_ascii=False, allow_nan=False, default=str))
    _atomic_write_text(XFER_DIR / "evidence.json", json.dumps(evidence, ensure_ascii=False, allow_nan=False, default=str))


def _wait_for_task() -> bool:
    """Daemon mode: block until the host hands over a task."""
    deadline = time.monotonic() + MAX_IDLE_S
    marker = IN_DIR / "task.json"
    while time.monotonic() < deadline:
        if marker.exists():
            return True
        time.sleep(POLL_INTERVAL_S)
    return False


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--daemon", action="store_true", help="warm start: pre-import, then wait for one task")
    group.add_argument("--once", action="store_true", help="cold start: run the task that is already there")
    args = parser.parse_args(argv)
    mode = "warm" if args.daemon else "cold"

    started = time.perf_counter()
    versions = _import_libraries()
    import_s = time.perf_counter() - started

    if args.daemon:
        XFER_DIR.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(XFER_DIR / ".ready", json.dumps({"import_s": import_s, "pid": os.getpid()}))
        if not _wait_for_task():
            return 0

    task = json.loads((IN_DIR / "task.json").read_text(encoding="utf-8"))
    code = (IN_DIR / "code.py").read_text(encoding="utf-8")
    evidence = run_attempt(code, task, mode, versions, import_s)
    _write_evidence(evidence)
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except BaseException:  # noqa: BLE001 - report harness failures distinctly
        if os.getpid() != MAIN_PID:
            os._exit(0)
        sys.__stderr__.write("HARNESS_FATAL\n" + traceback.format_exc())
        sys.__stderr__.flush()
        os._exit(FATAL_EXIT_CODE)
    sys.__stdout__.flush()
    sys.__stderr__.flush()
    # os._exit: do not wait for threads the code may have left running.
    os._exit(code)
