"""Read-only genie_python helpers shared by the live driver and the GUI.

Everything here only *reads* from the instrument (set_instrument, get_pv,
cget, get_blocks); nothing writes. The live driver (drivers/genie.py) builds
on it, and the GUI uses it for the status banner and the "Check instrument"
dialog.

genie_python is imported lazily so the rest of the app works without it.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..instruments.base import load_profile

UNREACHABLE = "UNREACHABLE"

# Instrument names that may be passed to g.set_instrument, keyed by our profile name.
# Profiles can override this with a `genie_instrument:` entry.
_DEFAULT_GENIE_NAMES = {"LARMOR": "NDXLARMOR", "SANS2D": "NDXSANS2D", "ZOOM": "NDXZOOM"}


def load_genie():
    """Import genie_python.genie (raises ImportError with a helpful message)."""
    try:
        from genie_python import genie as g  # noqa: WPS433 (lazy import is the point)
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise ImportError(
            "genie_python is not installed in this Python environment (activate the 'genie' conda env)"
        ) from exc
    return g


def genie_available() -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec("genie_python") is not None
    except (ImportError, ValueError):
        return False


def genie_instrument_name(instrument: str) -> Optional[str]:
    """Our profile name ('LARMOR') -> genie_python instrument ('NDXLARMOR'), or None."""
    if not instrument:
        return None
    profile = load_profile(instrument)
    if profile is not None and profile.genie_instrument:
        return profile.genie_instrument
    return _DEFAULT_GENIE_NAMES.get(instrument.upper())


def connect(g, instrument: str) -> str:
    """Point genie_python at an instrument (read access; no instrument scripts loaded)."""
    name = genie_instrument_name(instrument)
    if not name:
        raise ValueError(f"no genie_python instrument is configured for {instrument!r}")
    g.set_instrument(name, import_instrument_init=False)
    return name


def read_pv(g, name: str, default: Any = None) -> Any:
    """Read a PV relative to the instrument prefix; never raises."""
    try:
        value = g.get_pv(name, is_local=True)
    except Exception:  # disconnected PV, timeout, ...
        return default
    return default if value is None else value


# ---------------------------------------------------------------- status banner

# label/value pairs shown on the ISIS web dashboard banner and table
_BANNER_PLACES = ("LEFT", "MIDDLE", "RIGHT")
_TABLE_CELLS = tuple((row, col) for col in (1, 2) for row in (1, 2, 3))


@dataclass
class InstrumentStatus:
    instrument: str
    runstate: str = UNREACHABLE
    run_number: str = ""
    config: str = ""
    title: str = ""
    users: str = ""
    banner: List[Tuple[str, str]] = field(default_factory=list)  # (label, value) left/middle/right
    table: List[Tuple[str, str]] = field(default_factory=list)  # (label, value) x 6
    error: str = ""

    @property
    def reachable(self) -> bool:
        return self.runstate != UNREACHABLE


def read_status(g, instrument: str) -> InstrumentStatus:
    """Read the same PVs the ISIS web dashboard top bar shows."""
    status = InstrumentStatus(instrument=instrument)
    runstate = read_pv(g, "DAE:RUNSTATE_STR")
    if runstate in (None, ""):
        status.error = "DAE run state not readable"
        return status
    status.runstate = str(runstate)
    status.run_number = str(read_pv(g, "DAE:RUNNUMBER", "")).strip()
    status.config = str(read_pv(g, "CS:BLOCKSERVER:CURR_CONFIG_NAME", ""))
    status.title = str(read_pv(g, "DAE:WDTITLE", ""))
    status.users = str(read_pv(g, "DAE:WDUSERS", ""))
    status.banner = [
        (str(read_pv(g, f"CS:DASHBOARD:BANNER:{p}:LABEL", "")), str(read_pv(g, f"CS:DASHBOARD:BANNER:{p}:VALUE", "")))
        for p in _BANNER_PLACES
    ]
    status.table = [
        (str(read_pv(g, f"CS:DASHBOARD:TAB:{r}:{c}:LABEL", "")), str(read_pv(g, f"CS:DASHBOARD:TAB:{r}:{c}:VALUE", "")))
        for r, c in _TABLE_CELLS
    ]
    return status


# ------------------------------------------------------- configuration discovery

# IOC names of sample-environment devices (the part of the PV after the
# instrument prefix, e.g. IN:LARMOR:JULABO_01:TEMP:SP -> JULABO).
SE_DEVICE_FAMILIES = {
    "JULABO": "Julabo water bath",
    "HAAKE": "Haake water bath",
    "EUROTHRM": "Eurotherm",
    "LINKAM95": "Linkam stage",
    "LINKAM": "Linkam stage",
    "LKSH336": "Lakeshore 336",
    "LKSH340": "Lakeshore 340",
    "LKSH372": "Lakeshore 372",
    "LKSH218": "Lakeshore 218",
    "ITC503": "Oxford ITC503",
    "MERCURY": "Oxford Mercury",
    "NANODAC": "Eurotherm nanodac",
    "NEOCERA": "Neocera",
    "KEPCO": "Kepco power supply",
    "DFKPS": "Danfysik power supply",
    "TTIEX355P": "TTi power supply",
    "RKNPS": "Rikon power supply",
    "CRYOSMS": "Cryomagnet",
    "TRITON": "Triton",
    "HLX": "Helium level meter",
    "IPS": "Oxford IPS magnet",
    "SKFMB350": "Magnetic bearing",
    "IEG": "Gas handling",
    "TPG": "Pressure gauge",
    "SPRLG": "Syringe pump",
    "HIDEN": "Humidity",
    "RHEOMETER": "Rheometer",
}
_DEVICE_RE = re.compile(r"^(?:[A-Z0-9]+:){2}(?P<ioc>[A-Z0-9]+?)(?:_(?P<num>\d+))?:(?P<rest>.*)$")
_CHANNEL_RE = re.compile(r"^(?P<chan>A\d\d|CH\d+):")  # Eurotherm / nanodac channels
# PV segments marking controller tuning / status rather than the quantity itself
_PARAM_SEGMENTS = {
    "P", "I", "D", "MAX_OUTPUT", "OUTPUT", "RATE", "RAMPON", "RAMP", "MODE", "CAL", "SEL", "RBV",
    "STATUS", "PUMP", "_APPLY", "HEATER", "POWER", "AUTOTUNE", "LIMIT",
}


@dataclass
class BlockInfo:
    name: str
    pv: str
    group: str = ""
    component: str = ""
    family: str = ""  # SE_DEVICE_FAMILIES key, "" if not a sample-environment device
    device: str = ""  # e.g. "JULABO_01" or "EUROTHRM_01:A01"
    role: str = ""  # "setpoint" | "readback" | "parameter"
    temperature: bool = False

    @property
    def description(self) -> str:
        return SE_DEVICE_FAMILIES.get(self.family, "")


@dataclass
class SEChannel:
    """A settable sample-environment quantity: setpoint block + best readback."""

    setpoint: str
    readback: str = ""
    device: str = ""
    description: str = ""
    group: str = ""
    temperature: bool = False
    # filled by read_channel_values
    connected: bool = False
    setpoint_value: Any = None
    readback_value: Any = None
    units: str = ""


@dataclass
class InstrumentConfig:
    instrument: str
    config_name: str = ""
    runstate: str = UNREACHABLE
    blocks: List[BlockInfo] = field(default_factory=list)
    channels: List[SEChannel] = field(default_factory=list)
    sample_changer_block: str = ""
    positions: List[str] = field(default_factory=list)
    suggested_rack_formats: Dict[str, str] = field(default_factory=dict)

    @property
    def se_blocks(self) -> List[BlockInfo]:
        return [b for b in self.blocks if b.family]

    def find_block(self, name: str) -> Optional[BlockInfo]:
        """Case-insensitive lookup (IBEX block names are case-insensitive)."""
        wanted = name.strip().upper()
        return next((b for b in self.blocks if b.name.upper() == wanted), None)


def dehex_and_decompress(value) -> str:
    """Decode a blockserver PV value (hex of zlib-compressed JSON)."""
    import binascii
    import zlib

    if isinstance(value, (list, tuple)):
        value = bytes(value)
    if isinstance(value, bytes):
        value = value.decode("ascii")
    value = value.strip("\x00").strip()
    return zlib.decompress(binascii.unhexlify(value)).decode("utf-8")


def classify_block(name: str, pv: str) -> Tuple[str, str, str, bool]:
    """(family, device, role, is_temperature) for one block's PV address."""
    match = _DEVICE_RE.match(pv.upper())
    if not match:
        return "", "", "", False
    ioc, num, rest = match.group("ioc"), match.group("num"), match.group("rest")
    family = next((f for f in SE_DEVICE_FAMILIES if ioc == f or ioc.startswith(f)), "")
    if not family:
        return "", "", "", False
    device = f"{ioc}_{num}" if num else ioc
    channel = _CHANNEL_RE.match(rest)
    if channel:
        device += ":" + channel.group("chan")
        rest = rest[channel.end():]
    temperature = "TEMP" in rest or "TEMP" in name.upper()
    segments = set(rest.split(":"))
    if segments & _PARAM_SEGMENTS:
        role = "parameter"
    elif rest.endswith(":SP") or rest == "SP":
        role = "setpoint"
    else:
        role = "readback"
    return family, device, role, temperature


def _pair_readback(sp: BlockInfo, blocks: List[BlockInfo]) -> str:
    """Best readback block for a setpoint block on the same device."""
    same_device = [b for b in blocks if b.device == sp.device and b.role == "readback" and b.name != sp.name]
    if not same_device:
        return ""

    def score(b: BlockInfo) -> Tuple[int, int]:
        pv = b.pv.upper()
        # external sensor (at the sample) beats the bath's internal one
        return (0 if "EXTTEMP" in pv else 1 if pv.endswith(":TEMP") else 2, len(b.name))

    return sorted(same_device, key=score)[0].name


def parse_config(details: Dict[str, Any]) -> Tuple[str, List[BlockInfo]]:
    """Blockserver config JSON -> (config name, blocks with SE classification)."""
    group_of: Dict[str, str] = {}
    for group in details.get("groups", []):
        for block_name in group.get("blocks", []):
            group_of[block_name] = group.get("name", "")
    blocks = []
    for raw in details.get("blocks", []):
        name, pv = raw.get("name", ""), raw.get("pv", "")
        family, device, role, temperature = classify_block(name, pv)
        blocks.append(
            BlockInfo(
                name=name,
                pv=pv,
                group="" if group_of.get(name) in (None, "NONE") else group_of.get(name, ""),
                component=raw.get("component") or "",
                family=family,
                device=device,
                role=role,
                temperature=temperature,
            )
        )
    return details.get("name", ""), blocks


def build_channels(blocks: List[BlockInfo]) -> List[SEChannel]:
    channels = []
    for block in blocks:
        if block.family and block.role == "setpoint":
            channels.append(
                SEChannel(
                    setpoint=block.name,
                    readback=_pair_readback(block, blocks),
                    device=block.device,
                    description=block.description,
                    group=block.group,
                    temperature=block.temperature,
                )
            )
    # temperature controllers first, then by device
    channels.sort(key=lambda c: (not c.temperature, c.device, c.setpoint.upper()))
    return channels


def parse_positions(value) -> List[str]:
    """LKUP:...:POSITIONS is a fixed-width character waveform of names."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        value = "".join(chr(c) if isinstance(c, int) else str(c) for c in value)
    return [p for p in str(value).replace("\x00", " ").split() if p]


def suggest_rack_formats(positions: List[str]) -> Dict[str, str]:
    """Sample-changer rows named '<slot>T' / '<slot>B' -> rack T = top row, rack B = bottom row."""
    tops = sum(1 for p in positions if p.endswith("T"))
    bottoms = sum(1 for p in positions if p.endswith("B"))
    if tops and bottoms:
        return {"T": "{position}T", "B": "{position}B"}
    return {}


def discover(g, instrument: str) -> InstrumentConfig:
    """Read the current configuration: blocks, sample-environment channels and
    sample-changer positions. Read-only."""
    result = InstrumentConfig(instrument=instrument)
    result.runstate = str(read_pv(g, "DAE:RUNSTATE_STR", UNREACHABLE) or UNREACHABLE)
    raw = read_pv(g, "CS:BLOCKSERVER:GET_CURR_CONFIG_DETAILS")
    if raw is None:
        raise RuntimeError("could not read the current configuration from the blockserver")
    result.config_name, result.blocks = parse_config(json.loads(dehex_and_decompress(raw)))
    result.channels = build_channels(result.blocks)

    changer = next((b for b in result.blocks if ":LKUP:SAMPLE:POSN" in b.pv.upper()), None)
    if changer is None:
        changer = next((b for b in result.blocks if b.name.upper() == "SAMPLEPOS"), None)
    if changer is not None:
        result.sample_changer_block = changer.name
        base = changer.pv[: -len(":POSN")] if changer.pv.upper().endswith(":POSN") else changer.pv
        try:
            result.positions = parse_positions(g.get_pv(base + ":POSITIONS"))
        except Exception:
            result.positions = []
        result.suggested_rack_formats = suggest_rack_formats(result.positions)
    return result


def read_channel_values(g, config: InstrumentConfig) -> None:
    """Fill in connection state, current setpoint / readback and units (read-only)."""
    by_name = {b.name: b for b in config.blocks}
    wanted = [n for c in config.channels for n in (c.setpoint, c.readback) if n]
    pvs = [by_name[n].pv for n in wanted if n in by_name]
    try:
        connected = set(g.connected_pvs_in_list(pvs))
    except Exception:
        connected = set()

    def value(block_name: str):
        block = by_name.get(block_name)
        if block is None or block.pv not in connected:
            return None
        try:
            return g.get_pv(block.pv)
        except Exception:
            return None

    for channel in config.channels:
        sp = by_name.get(channel.setpoint)
        channel.connected = bool(sp and sp.pv in connected)
        channel.setpoint_value = value(channel.setpoint)
        channel.readback_value = value(channel.readback) if channel.readback else None
        if channel.connected:
            try:
                channel.units = g.get_pv(sp.pv + ".EGU") or ""
            except Exception:
                channel.units = ""
