"""Single place that chooses which InstrumentDriver implementation to construct."""
from __future__ import annotations

from typing import Any

from .base import InstrumentDriver
from .mock import MockDriver


def get_driver(mode: str, **kwargs: Any) -> InstrumentDriver:
    if mode == "mock":
        return MockDriver(**kwargs)
    if mode == "genie":
        # Imported lazily so the app can run without genie_python installed
        # (dev machines, tests, CI) when mode == "mock" is all that's used.
        from .genie import GenieDriver

        return GenieDriver(**kwargs)
    raise ValueError(f"unknown driver mode: {mode!r}")
