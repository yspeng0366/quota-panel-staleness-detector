"""Public interface for the quota-panel-staleness-detector package."""

from .staleness import (
    check_panel,
    detect_frozen,
    summarize,
    config_from_dict,
)

__all__ = [
    "check_panel",
    "detect_frozen",
    "summarize",
    "config_from_dict",
]
