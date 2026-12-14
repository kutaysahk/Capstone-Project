"""Closed vocabularies shared by every host contract (ARCHITECTURE §4.3, §6.1.7, §7.2.6)."""

from enum import StrEnum  # str-valued enums serialize as plain strings in JSON and SQLite


class TerminalStatus(StrEnum):
    """Terminal states of one run (§4.3); exactly one is stored per `runs` row."""

    SUCCESS = "SUCCESS"  # accepted by all enabled gates
    MAX_RETRIES_EXHAUSTED = "MAX_RETRIES_EXHAUSTED"  # attempt budget used without acceptance
    STALLED_LOOP = "STALLED_LOOP"  # stall rule R1/R2/R3 fired
    TIMEOUT = "TIMEOUT"  # second sandbox timeout, or run wall-clock budget exceeded
    OOM_KILLED = "OOM_KILLED"  # second OOM kill in the run
    SECURITY_VIOLATION = "SECURITY_VIOLATION"  # audit-hook block or second policy violation
    API_ERROR = "API_ERROR"  # LLM endpoint failed after transport retries
    INFRA_ERROR = "INFRA_ERROR"  # harness/Docker/profile fault; excluded from metrics, re-run


class ErrorTaxonomy(StrEnum):
    """Flat error code set (§7.2.6); the category is the prefix and is never stored separately."""

    # Format: the response had no usable fenced code block (ADR-004).
    FORMAT_NO_CODE_BLOCK = "FORMAT_NO_CODE_BLOCK"  # no ```python or generic ``` block

    # Syntax: ast.parse failed.
    SYNTAX_ERROR = "SYNTAX_ERROR"  # generated code is not valid Python

    # Policy: static security check before execution (§5.5.4).
    POLICY_DISALLOWED_IMPORT = "POLICY_DISALLOWED_IMPORT"  # import outside the allowlist
    POLICY_DISALLOWED_CALL = "POLICY_DISALLOWED_CALL"  # forbidden call or dunder access

    # Runtime: the script raised; mapped from the exception type (exit 1).
    RUNTIME_FILE_NOT_FOUND = "RUNTIME_FILE_NOT_FOUND"  # FileNotFoundError
    RUNTIME_UNICODE_DECODE = "RUNTIME_UNICODE_DECODE"  # UnicodeDecodeError (wrong encoding)
    RUNTIME_PARSER_ERROR = "RUNTIME_PARSER_ERROR"  # pandas ParserError / EmptyDataError
    RUNTIME_KEY_ERROR = "RUNTIME_KEY_ERROR"  # KeyError (e.g. wrong column name)
    RUNTIME_VALUE_ERROR = "RUNTIME_VALUE_ERROR"  # ValueError not related to date parsing
    RUNTIME_TYPE_ERROR = "RUNTIME_TYPE_ERROR"  # TypeError
    RUNTIME_ATTRIBUTE_ERROR = "RUNTIME_ATTRIBUTE_ERROR"  # AttributeError
    RUNTIME_NAME_ERROR = "RUNTIME_NAME_ERROR"  # NameError
    RUNTIME_INDEX_ERROR = "RUNTIME_INDEX_ERROR"  # IndexError
    RUNTIME_DATE_PARSE = "RUNTIME_DATE_PARSE"  # dateutil ParserError, OutOfBounds, format errors
    RUNTIME_ZERO_DIVISION = "RUNTIME_ZERO_DIVISION"  # ZeroDivisionError
    RUNTIME_IMPORT_ERROR = "RUNTIME_IMPORT_ERROR"  # ImportError / ModuleNotFoundError
    RUNTIME_PERMISSION = "RUNTIME_PERMISSION"  # PermissionError not caused by the audit hook
    RUNTIME_OTHER = "RUNTIME_OTHER"  # any other exception type

    # Contract: the script ran but broke the df/result contract (exit 2, ADR-012).
    CONTRACT_MISSING_DF = "CONTRACT_MISSING_DF"  # `df` not defined
    CONTRACT_MISSING_RESULT = "CONTRACT_MISSING_RESULT"  # `result` not defined
    CONTRACT_RESULT_UNSERIALIZABLE = "CONTRACT_RESULT_UNSERIALIZABLE"  # result not JSON-able

    # Resource: limits enforced by the host or the kernel (§5.6, §5.7).
    RESOURCE_TIMEOUT = "RESOURCE_TIMEOUT"  # host timer killed the container
    RESOURCE_OOM = "RESOURCE_OOM"  # OOM kill (reported or inferred from exit 137)
    RESOURCE_OUTPUT_LIMIT = "RESOURCE_OUTPUT_LIMIT"  # summary/chart/output size caps exceeded

    # Silent data: wrong results without an exception (§6.3).
    SILENT_DATA_SINGLE_COLUMN = "SILENT_DATA_SINGLE_COLUMN"  # wrong delimiter
    SILENT_DATA_HEADER_MISMATCH = "SILENT_DATA_HEADER_MISMATCH"  # header row not parsed
    SILENT_DATA_MOJIBAKE = "SILENT_DATA_MOJIBAKE"  # wrong encoding garbled the text
    SILENT_DATA_ROW_LOSS = "SILENT_DATA_ROW_LOSS"  # df lost data rows while loading
    SILENT_DATA_TOTAL_ROW_INCLUDED = "SILENT_DATA_TOTAL_ROW_INCLUDED"  # footer total kept in df
    SILENT_DATA_NUMERIC_AS_TEXT = "SILENT_DATA_NUMERIC_AS_TEXT"  # numbers left as strings
    SILENT_DATA_SCALE_MISMATCH = "SILENT_DATA_SCALE_MISMATCH"  # off by a power of ten
    SILENT_DATA_NAN_SPIKE = "SILENT_DATA_NAN_SPIKE"  # values coerced to NaN
    SILENT_DATA_INF_VALUES = "SILENT_DATA_INF_VALUES"  # infinities in result
    SILENT_DATA_CATEGORY_VARIANTS = "SILENT_DATA_CATEGORY_VARIANTS"  # space/case variants
    SILENT_DATE_NAT_SPIKE = "SILENT_DATE_NAT_SPIKE"  # dates lost to NaT
    SILENT_DATE_DAY_MONTH_SWAP = "SILENT_DATE_DAY_MONTH_SWAP"  # dates read month-first
    SILENT_DATE_LEFT_AS_TEXT = "SILENT_DATE_LEFT_AS_TEXT"  # date column still text
    SILENT_ID_LEADING_ZERO_LOST = "SILENT_ID_LEADING_ZERO_LOST"  # code read as a number
    SILENT_TEXT_CASEFOLD_RISK = "SILENT_TEXT_CASEFOLD_RISK"  # Python casing on Turkish I/İ
    SILENT_RESULT_EMPTY = "SILENT_RESULT_EMPTY"  # empty, None or NaN result
    SILENT_RESULT_ZERO = "SILENT_RESULT_ZERO"  # scalar result equal to 0

    # Silent chart: figure problems detected by introspection and pixels (§6.4).
    SILENT_CHART_MISSING = "SILENT_CHART_MISSING"  # no figure / no chart.png
    SILENT_CHART_NO_DATA = "SILENT_CHART_NO_DATA"  # axes without plotted artists
    SILENT_CHART_BLANK = "SILENT_CHART_BLANK"  # image blank or nearly uniform
    SILENT_CHART_BAD_GEOMETRY = "SILENT_CHART_BAD_GEOMETRY"  # size or aspect out of range
    SILENT_CHART_MISSING_GLYPH = "SILENT_CHART_MISSING_GLYPH"  # characters not renderable
    SILENT_CHART_NO_TITLE = "SILENT_CHART_NO_TITLE"  # no axis title and no suptitle
    SILENT_CHART_NO_AXIS_LABELS = "SILENT_CHART_NO_AXIS_LABELS"  # empty x and y labels
    SILENT_CHART_TICK_OVERLAP = "SILENT_CHART_TICK_OVERLAP"  # tick labels overlap
    SILENT_CHART_TOO_MANY_CATEGORIES = "SILENT_CHART_TOO_MANY_CATEGORIES"  # > 40 ticks
    SILENT_CHART_ENGLISH_LABELS = "SILENT_CHART_ENGLISH_LABELS"  # English words in labels

    # Security (runtime): the audit hook blocked an operation (exit 3, §5.5.3).
    SECURITY_RUNTIME_AUDIT = "SECURITY_RUNTIME_AUDIT"  # blocked syscall-level event

    # Stalled: the repair loop stopped making progress (§4.7).
    STALLED_DUPLICATE_CODE = "STALLED_DUPLICATE_CODE"  # R1: same normalized code hash
    STALLED_REPEATED_ERROR = "STALLED_REPEATED_ERROR"  # R2: similar code + same error hash
    STALLED_OSCILLATION = "STALLED_OSCILLATION"  # R3: A -> B -> A

    # Infrastructure: faults outside the model's control; never counted as model failures.
    INFRA_LLM_UNAVAILABLE = "INFRA_LLM_UNAVAILABLE"  # endpoint unreachable after retries
    INFRA_LLM_HTTP_4XX = "INFRA_LLM_HTTP_4XX"  # endpoint rejected the request
    INFRA_SANDBOX_FAILURE = "INFRA_SANDBOX_FAILURE"  # Docker/harness/mount failure
    INFRA_PROFILE_FAILURE = "INFRA_PROFILE_FAILURE"  # profiler job failed or file rejected
    INFRA_RUN_BUDGET_EXCEEDED = "INFRA_RUN_BUDGET_EXCEEDED"  # run wall-clock budget exceeded


class ColumnKind(StrEnum):
    """The 14 profiler column kinds, in §6.1.7 rule order (first matching rule wins)."""

    EMPTY = "EMPTY"  # 0 non-null values
    BOOLEAN_TR = "BOOLEAN_TR"  # Evet/Hayır, Var/Yok, E/H, Doğru/Yanlış
    POSTAL_CODE = "POSTAL_CODE"  # 5-digit Turkish postal codes
    IDENTIFIER = "IDENTIFIER"  # digit-only codes/IDs; kept as strings
    YEAR = "YEAR"  # 4-digit years 1900-2100
    DATE_DMY = "DATE_DMY"  # day-first dates (Turkish default)
    DATE_MDY = "DATE_MDY"  # month-first dates
    DATE_ISO = "DATE_ISO"  # YYYY-MM-DD dates
    DATE_TR_MONTH = "DATE_TR_MONTH"  # dates with Turkish month names
    TR_NUMERIC = "TR_NUMERIC"  # 1.234,56 style numbers
    EN_NUMERIC = "EN_NUMERIC"  # 1,234.56 style numbers
    PLAIN_INTEGER = "PLAIN_INTEGER"  # signed integers (counts, quantities)
    CATEGORICAL_TEXT = "CATEGORICAL_TEXT"  # low-cardinality text
    FREE_TEXT = "FREE_TEXT"  # everything else


class Severity(StrEnum):
    """Validation issue severity (§7.2.7); only ERROR can block, and only with silent_gate."""

    WARNING = "WARNING"  # recorded, never blocks
    ERROR = "ERROR"  # blocks acceptance when silent_gate=true


class FeedbackStyle(StrEnum):
    """Repair feedback renderer (§6.6); the A1-vs-A2 information channel under study."""

    RAW_TRACEBACK = "RAW_TRACEBACK"  # A0/A1: stderr tail or one-line message
    STRUCTURED = "STRUCTURED"  # A2: parsed frames, blocking issues and fixed hints
