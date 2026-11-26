"""Locating and loading the ISIS InstrumentScripts (github.com/ISISNeutronMuon/InstrumentScripts).

On an instrument PC they live in C:\\Instrument\\scripts; elsewhere set
$SANS_INSTRUMENT_SCRIPTS (or choose the folder in the app: Run -> Instrument
scripts folder...). The live driver imports the instrument's SANS module
(e.g. instrument.larmor.sans), which provides do_sans(), do_trans() and the
instrument object `obj`. Importing it only *reads* from the instrument (the
sample changer position list); genie_python must already be pointed at the
instrument (g.set_instrument) when it is imported.
"""
from __future__ import annotations

import importlib
import os
import re
import sys
import types
from pathlib import Path
from typing import List, Optional

ENV_VAR = "SANS_INSTRUMENT_SCRIPTS"
_MARKER = Path("technique") / "sans" / "instrument.py"
_CANDIDATES = (
    Path("C:/Instrument/scripts"),
    Path.home() / "Code" / "InstrumentScripts",
    Path.home() / "InstrumentScripts",
)


def is_scripts_folder(path) -> bool:
    return bool(path) and (Path(path) / _MARKER).is_file()


def find_scripts_path(preferred: Optional[str] = None) -> Optional[str]:
    """The InstrumentScripts folder: `preferred`, $SANS_INSTRUMENT_SCRIPTS, or a usual place."""
    for candidate in (preferred, os.environ.get(ENV_VAR), *_CANDIDATES):
        if candidate and is_scripts_folder(candidate):
            return str(Path(candidate))
    return None


def module_file(scripts_path: str, module: str) -> Path:
    return Path(scripts_path).joinpath(*module.split(".")).with_suffix(".py")


def check(scripts_path: Optional[str], module: str) -> Optional[str]:
    """Problem preventing a live run, or None."""
    if not scripts_path:
        return (
            "the ISIS InstrumentScripts folder was not found: set it with Run \u2192 Instrument scripts folder\u2026 "
            f"(or ${ENV_VAR})"
        )
    if not is_scripts_folder(scripts_path):
        return f"{scripts_path} is not an InstrumentScripts folder (no {_MARKER.as_posix()})"
    if not module_file(scripts_path, module).is_file():
        return f"{module} was not found in {scripts_path}"
    return None


def dae_modes(scripts_path: Optional[str], module: str) -> List[str]:
    """DAE modes the instrument's SANS module defines (setup_dae_<mode>), read from
    the source without importing it. Empty if it cannot be read."""
    if not scripts_path:
        return []
    try:
        text = module_file(scripts_path, module).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    modes = re.findall(r"^\s*def\s+setup_dae_(\w+)\s*\(", text, flags=re.MULTILINE)
    return sorted(dict.fromkeys(modes), key=lambda m: (m not in ("event", "transmission", "histogram"), m))


def _stub_missing_lss() -> None:
    """instrument/larmor/__init__.py imports LSS.SESANSroutines, which lives
    outside the InstrumentScripts repository; a placeholder lets the SANS module
    load when it is absent (the SESANS routines are not used here)."""
    try:
        importlib.import_module("LSS.SESANSroutines")
    except ImportError:
        lss = types.ModuleType("LSS")
        lss.__path__ = []  # a package
        routines = types.ModuleType("LSS.SESANSroutines")
        lss.SESANSroutines = routines
        sys.modules.setdefault("LSS", lss)
        sys.modules.setdefault("LSS.SESANSroutines", routines)


def load(scripts_path: str, module: str):
    """Import the instrument's SANS module (genie_python must already be connected)."""
    problem = check(scripts_path, module)
    if problem:
        raise ImportError(problem)
    if scripts_path not in sys.path:
        sys.path.insert(0, scripts_path)
    _stub_missing_lss()
    mod = importlib.import_module(module)
    missing = [name for name in ("do_sans", "do_trans", "obj") if not hasattr(mod, name)]
    if missing:
        raise ImportError(f"{module} has no {', '.join(missing)}")
    return mod
