"""Case-insensitive file-dialog name filters.

Qt's name filters (and the native Linux dialogs) match wildcards case-sensitively,
so "*.toml" hides "USER_x.TOML", which is common on the ISIS archive. On Linux /
macOS each "*.ext" pattern is rewritten as a character-class glob such as
"*.[tT][oO][mM][lL]", which matches any mix of upper and lower case. The Windows
file dialog is already case-insensitive and does not understand "[...]", so
filters are left unchanged there.

Dialogs built with these filters should pass ``FILTER_OPTIONS`` so the label
shows the readable extensions rather than the bracket patterns.
"""
from __future__ import annotations

import re
import sys

from PySide6.QtWidgets import QFileDialog

#: Hide the (unreadable) generated patterns in the filter combo box; the readable
#: extensions are put into the label by ``case_insensitive_filter``.
FILTER_OPTIONS = QFileDialog.Option.HideNameFilterDetails

_FILTER_RE = re.compile(r"^(.*?)\s*\(([^()]*)\)\s*$")


def _any_case(pattern: str) -> str:
    return "".join(f"[{c.lower()}{c.upper()}]" if c.isalpha() else c for c in pattern)


def case_insensitive_filter(file_filter: str, platform: str = sys.platform) -> str:
    """Rewrite a Qt filter string (";;"-separated) so its patterns ignore case.

    "User files (*.toml *.txt);;All (*)" becomes
    "User files [.toml .txt] (*.[tT][oO][mM][lL] *.[tT][xX][tT]);;All (*)".
    """
    parts = []
    for part in file_filter.split(";;"):
        m = _FILTER_RE.match(part)
        if not m:
            parts.append(part)
            continue
        label, patterns = m.group(1).strip(), m.group(2).split()
        if all(p in ("*", "*.*") for p in patterns):
            parts.append(part)
            continue
        shown = " ".join(p.lstrip("*") or p for p in patterns)
        readable = f"{label} [{shown}]" if label else f"[{shown}]"
        if platform == "win32":
            parts.append(f"{readable} ({' '.join(patterns)})")
        else:
            parts.append(f"{readable} ({' '.join(_any_case(p) for p in patterns)})")
    return ";;".join(parts)
