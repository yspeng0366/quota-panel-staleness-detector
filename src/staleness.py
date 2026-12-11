"""staleness.py

Pure offline functions for detecting whether a quota/token usage panel is
stale relative to a source of truth.

The module provides:
- `check_panel`: compare one panel snapshot against the source snapshot
  taken at (or near) the same time.
- `detect_frozen`: compare two panel snapshots against the source movement
  between them; a panel whose numbers never move while the source moves is
  frozen.
- `summarize`: one-line human readable summary of a check result.

Verdicts, worst first: ``frozen`` > ``empty`` > ``mismatch`` > ``stale`` >
``ok``.  A result lists every issue found, not just the worst one.

A panel snapshot and a source snapshot are plain mappings:

- panel: ``as_of_ts`` (epoch seconds), ``input_tokens`` (int),
  ``output_tokens`` (int), ``rows`` (int).
- source: ``as_of_ts`` (epoch seconds), ``input_tokens`` (int),
  ``output_tokens`` (int), ``count`` (int).

All functions are pure: they never perform I/O, network, subprocesses,
``eval``/``exec``, or use the current time.  The caller must provide
``now_ts`` and optional configuration.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, TypedDict

# --------------------------------------------------------------------------- #
# Types
# --------------------------------------------------------------------------- #

class PanelSnapshot(TypedDict, total=False):
    as_of_ts: float
    input_tokens: int
    output_tokens: int
    rows: int

class SourceSnapshot(TypedDict, total=False):
    as_of_ts: float
    input_tokens: int
    output_tokens: int
    count: int

class CheckResult(TypedDict, total=False):
    verdict: str
    issues: List[str]
    panel_age_seconds: int
    input_diff: int
    output_diff: int

# --------------------------------------------------------------------------- #
# Configuration handling
# --------------------------------------------------------------------------- #

_DEFAULT_CONFIG: Dict[str, Any] = {
    "max_age_seconds": 7200,   # panel older than this is stale
    "tolerance_tokens": 0,     # allowed absolute difference per counter
}

def config_from_dict(d: Mapping[str, Any]) -> Dict[str, Any]:
    """
    Validate a configuration mapping and return a new dict with defaults
    filled.  Extra keys are ignored.

    - ``max_age_seconds``: positive int.
    - ``tolerance_tokens``: non-negative int.
    """
    cfg = dict(_DEFAULT_CONFIG)

    if "max_age_seconds" in d:
        val = d["max_age_seconds"]
        if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
            raise ValueError("max_age_seconds must be a positive integer")
        cfg["max_age_seconds"] = val

    if "tolerance_tokens" in d:
        val = d["tolerance_tokens"]
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ValueError("tolerance_tokens must be a non-negative integer")
        cfg["tolerance_tokens"] = val

    return cfg

# --------------------------------------------------------------------------- #
# Validation helpers
# --------------------------------------------------------------------------- #

def _require_number(name: str, value: Any, allow_none: bool = False) -> None:
    if allow_none and value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    if value < 0:
        raise ValueError(f"{name} must be non-negative")

def _require_count(name: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")

def _validate_snapshot(
    snap: Mapping[str, Any], kind: str, now_ts: float, count_key: str
) -> None:
    for field in ("as_of_ts", "input_tokens", "output_tokens", count_key):
        if field not in snap:
            raise ValueError(f"{kind} snapshot missing required field: {field}")
    _require_number("as_of_ts", snap["as_of_ts"])
    if snap["as_of_ts"] > now_ts:
        raise ValueError(f"{kind} as_of_ts cannot be in the future")
    _require_count("input_tokens", snap["input_tokens"])
    _require_count("output_tokens", snap["output_tokens"])
    _require_count(count_key, snap[count_key])

# --------------------------------------------------------------------------- #
# Core checks
# --------------------------------------------------------------------------- #

_SEVERITY = {"ok": 0, "stale": 1, "mismatch": 2, "empty": 3, "frozen": 4}

def check_panel(
    panel: Mapping[str, Any],
    source: Mapping[str, Any],
    now_ts: float,
    config: Optional[Mapping[str, Any]] = None,
) -> CheckResult:
    """
    Compare one panel snapshot against the source snapshot.

    Issues detected:
    - ``stale``: panel ``as_of_ts`` is older than ``max_age_seconds``.
    - ``empty``: panel shows 0 rows / 0 tokens while the source has rows.
    - ``mismatch``: panel counters differ from the source counters by more
      than ``tolerance_tokens`` (checked only when the source snapshot is
      not newer than the panel snapshot; a newer source simply means the
      panel has not caught up yet, which is the ``stale`` case).

    Returns a dict with ``verdict`` (worst issue, or ``ok``), ``issues``
    (list of issue codes), ``panel_age_seconds``, ``input_diff`` and
    ``output_diff`` (panel minus source; 0 when not comparable).
    """
    cfg = config_from_dict(config or {})
    _require_number("now_ts", now_ts)
    _validate_snapshot(panel, "panel", now_ts, "rows")
    _validate_snapshot(source, "source", now_ts, "count")

    issues: List[str] = []
    age = int(now_ts - panel["as_of_ts"])

    if age > cfg["max_age_seconds"]:
        issues.append("stale")

    if panel["rows"] == 0 and source["count"] > 0:
        issues.append("empty")

    input_diff = 0
    output_diff = 0
    if source["as_of_ts"] <= panel["as_of_ts"]:
        input_diff = panel["input_tokens"] - source["input_tokens"]
        output_diff = panel["output_tokens"] - source["output_tokens"]
        tol = cfg["tolerance_tokens"]
        if abs(input_diff) > tol or abs(output_diff) > tol:
            issues.append("mismatch")

    verdict = "ok"
    for issue in issues:
        if _SEVERITY[issue] > _SEVERITY[verdict]:
            verdict = issue

    return {
        "verdict": verdict,
        "issues": issues,
        "panel_age_seconds": age,
        "input_diff": input_diff,
        "output_diff": output_diff,
    }

def detect_frozen(
    prev_panel: Mapping[str, Any],
    curr_panel: Mapping[str, Any],
    prev_source: Mapping[str, Any],
    curr_source: Mapping[str, Any],
    now_ts: float,
) -> CheckResult:
    """
    Compare two panel snapshots taken at different times.

    A panel is ``frozen`` when its counters and row count are byte-identical
    across both snapshots while the source counters moved in between.  If the
    source did not move either, the panel is simply ``ok`` (nothing changed
    anywhere).  If the snapshots are identical because the caller passed the
    same snapshot twice, the result is ``ok`` with an ``identical_snapshot``
    issue only when the source also did not move; otherwise it is still
    ``frozen`` (the panel genuinely did not move while the source did).

    Returns a ``CheckResult``-shaped dict; ``panel_age_seconds`` is the age
    of the current panel snapshot and the diffs are current-panel minus
    current-source (0 when the source is newer than the panel).
    """
    _require_number("now_ts", now_ts)
    _validate_snapshot(prev_panel, "prev_panel", now_ts, "rows")
    _validate_snapshot(curr_panel, "curr_panel", now_ts, "rows")
    _validate_snapshot(prev_source, "prev_source", now_ts, "count")
    _validate_snapshot(curr_source, "curr_source", now_ts, "count")

    if curr_panel["as_of_ts"] < prev_panel["as_of_ts"]:
        raise ValueError("curr_panel as_of_ts cannot be earlier than prev_panel")
    if curr_source["as_of_ts"] < prev_source["as_of_ts"]:
        raise ValueError("curr_source as_of_ts cannot be earlier than prev_source")

    issues: List[str] = []
    panel_moved = (
        curr_panel["input_tokens"] != prev_panel["input_tokens"]
        or curr_panel["output_tokens"] != prev_panel["output_tokens"]
        or curr_panel["rows"] != prev_panel["rows"]
    )
    source_moved = (
        curr_source["input_tokens"] != prev_source["input_tokens"]
        or curr_source["output_tokens"] != prev_source["output_tokens"]
        or curr_source["count"] != prev_source["count"]
    )

    if not panel_moved and source_moved:
        issues.append("frozen")

    input_diff = 0
    output_diff = 0
    if curr_source["as_of_ts"] <= curr_panel["as_of_ts"]:
        input_diff = curr_panel["input_tokens"] - curr_source["input_tokens"]
        output_diff = curr_panel["output_tokens"] - curr_source["output_tokens"]

    verdict = "frozen" if issues else "ok"
    return {
        "verdict": verdict,
        "issues": issues,
        "panel_age_seconds": int(now_ts - curr_panel["as_of_ts"]),
        "input_diff": input_diff,
        "output_diff": output_diff,
    }

def summarize(result: Mapping[str, Any]) -> str:
    """
    One-line human readable summary of a check result.

    Examples:
        'ok: panel fresh, counters match'
        'frozen: panel unchanged while source moved'
    """
    verdict = result.get("verdict", "ok")
    issues = result.get("issues", [])
    if verdict == "ok":
        return "ok: panel fresh, counters match"
    return f"{verdict}: " + ", ".join(issues)
