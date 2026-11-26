"""Per-instrument profiles: valid ranges and default setup fields.

Profiles live in YAML files next to this module (one per instrument) so
instrument scientists can adjust ranges/defaults without touching code.
The values shipped here are PLACEHOLDERS to be confirmed with ISIS
instrument scientists before any live use (see PLAN.md, M8).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from ..models import normalize_rack

_PROFILE_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class InstrumentProfile:
    name: str
    description: str = ""
    genie_instrument: str = ""  # name for g.set_instrument, e.g. NDXLARMOR; "" = no live access
    # True when a transmission monitor sits on the beamstop, so SANS and
    # transmission can be measured in one SANS/TRANS run (SANS2D, ZOOM).
    beamstop_transmission_monitor: bool = False
    temperature_range: Optional[Tuple[float, float]] = None
    # Default key/value fields rendered by SetupPanel; the keys define the form.
    detector_distances: Dict[str, Any] = field(default_factory=dict)
    rack_init_options: Dict[str, Any] = field(default_factory=dict)
    # rack name -> genie_python temperature block for that rack
    rack_temperature_blocks: Dict[str, Any] = field(default_factory=dict)
    # rack name -> sample-changer position name template ("{position}T")
    rack_position_formats: Dict[str, Any] = field(default_factory=dict)
    # {"SANS": {block: value}, "TRANS": {block: value}} applied before each run
    run_mode_blocks: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # InstrumentScripts: package / module, default DAE modes, aperture names
    instrument_scripts: Dict[str, Any] = field(default_factory=dict)

    @property
    def scripts_package(self) -> str:
        return str(self.instrument_scripts.get("package") or f"instrument.{self.name.lower()}")

    @property
    def scripts_module(self) -> str:
        return str(self.instrument_scripts.get("module") or f"{self.scripts_package}.sans")

    @property
    def apertures(self) -> List[str]:
        return [str(a) for a in (self.instrument_scripts.get("apertures") or [])]


def _from_dict(data: Dict[str, Any]) -> InstrumentProfile:
    temp = data.get("temperature_range")
    return InstrumentProfile(
        name=str(data["name"]),
        description=str(data.get("description", "")),
        genie_instrument=str(data.get("genie_instrument") or ""),
        beamstop_transmission_monitor=bool(data.get("beamstop_transmission_monitor", False)),
        temperature_range=(float(temp[0]), float(temp[1])) if temp else None,
        detector_distances=dict(data.get("detector_distances") or {}),
        rack_init_options=dict(data.get("rack_init_options") or {}),
        rack_temperature_blocks={
            normalize_rack(k): v for k, v in (data.get("rack_temperature_blocks") or {}).items()
        },
        rack_position_formats={normalize_rack(k): v for k, v in (data.get("rack_position_formats") or {}).items()},
        run_mode_blocks={str(k): dict(v or {}) for k, v in (data.get("run_mode_blocks") or {}).items()},
        instrument_scripts=dict(data.get("instrument_scripts") or {}),
    )


@lru_cache(maxsize=None)
def _all_profiles() -> Dict[str, InstrumentProfile]:
    profiles: Dict[str, InstrumentProfile] = {}
    for path in sorted(_PROFILE_DIR.glob("*.yaml")):
        with path.open(encoding="utf-8") as f:
            profile = _from_dict(yaml.safe_load(f))
        profiles[profile.name.upper()] = profile
    return profiles


def available_instruments() -> List[str]:
    return list(_all_profiles().keys())


def load_profile(name: str) -> Optional[InstrumentProfile]:
    return _all_profiles().get(name.upper()) if name else None


def default_setup(name: str):
    """A SetupConfig holding every default from the instrument's profile."""
    from ..models import SetupConfig  # local import: models must not depend on profiles

    profile = load_profile(name)
    if profile is None:
        return SetupConfig(instrument_name=name)
    return SetupConfig(
        instrument_name=profile.name,
        detector_distances=dict(profile.detector_distances),
        rack_init_options=dict(profile.rack_init_options),
        rack_temperature_blocks=dict(profile.rack_temperature_blocks),
        rack_position_formats=dict(profile.rack_position_formats),
        run_mode_blocks={k: dict(v) for k, v in profile.run_mode_blocks.items()},
    )


def default_setup_block(name: str):
    """A new sequence's Instrument setup step, with the instrument's defaults."""
    from ..models import InstrumentSetupBlock

    profile = load_profile(name)
    scripts = profile.instrument_scripts if profile else {}
    return InstrumentSetupBlock(
        sans_dae=str(scripts.get("sans_dae") or "event"),
        trans_dae=str(scripts.get("trans_dae") or "transmission"),
        sans_trans_dae=str(scripts.get("sans_trans_dae") or ""),
    )
