"""Deterministic ticket-level task quality metrics (stdlib only, no LLM)."""

from taskquality.formats import ToolError

__version__ = "0.12.0"
SCHEMA_VERSION = 2

__all__ = ["__version__", "SCHEMA_VERSION", "ToolError"]
