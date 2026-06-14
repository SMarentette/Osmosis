"""Raw IDF block view, jump-to-reference, and delete helpers."""
from __future__ import annotations

from .reader import TOPOLOGY

__all__ = ["TOPOLOGY", "format_idf_block"]


def format_idf_block(obj) -> str:
    """Return a fenced IDF code block for the detail pane."""
    return f"```idf\n{obj}\n```"
