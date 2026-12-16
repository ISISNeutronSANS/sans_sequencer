"""Core data model: samples, blocks, setup config, and the overall sequence."""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class DurationUnit(Enum):
    SECONDS = "seconds"
    MINUTES = "minutes"
    UAMPS = "uamps"


class RunType(Enum):
    SANS = "SANS"
    TRANS = "TRANS"
    # One run recording scattering and transmission together, using the
    # transmission monitor on the beamstop (SANS2D, ZOOM).
    SANS_TRANS = "SANS/TRANS"


@dataclass(frozen=True)
class Duration:
    value: float
    unit: DurationUnit

    def __post_init__(self) -> None:
        if self.value <= 0:
            raise ValueError(f"duration value must be positive, got {self.value}")


# Sample racks are named after the sample-changer row they sit in:
# T = top row, B = bottom row (position "C" in rack T is changer position "CT").
DEFAULT_RACKS = ("T", "B")
_RACK_ALIASES = {"TOP": "T", "BOTTOM": "B", "BOT": "B", "1": "T", "2": "B"}  # 1/2: names before Nov 2026


def normalize_rack(text: str) -> str:
    """'Rack T' / 'top' / 't' / legacy '1' -> 'T'; 'bottom' / '2' -> 'B'; others upper-cased."""
    value = str(text).strip()
    if value.lower().startswith("rack"):
        value = value[4:].strip(" _-:#")
    if value.endswith(".0") and value[:-2].isdigit():  # Excel numeric cell "2.0"
        value = value[:-2]
    value = value.upper()
    return _RACK_ALIASES.get(value, value)


@dataclass
class Sample:
    name: str
    rack_position: str  # slot within its rack
    duration: Duration
    run_type: RunType
    # Which sample rack (sample-changer row, T or B) holds it; each rack has its
    # own temperature control, so this decides which setpoint applies.
    rack: str = DEFAULT_RACKS[0]
    # Sample thickness in mm for the run journal (do_sans(thickness=...));
    # None = the default thickness of the Instrument setup step in effect.
    thickness: Optional[float] = None
    source_row: Optional[int] = None
    raw: Dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    # Persistent UUID identifying the physical sample (shared by TRANS/SANS runs
    # from the same spreadsheet row and written to ISIS sample_pars['ID']).
    sample_uuid: str = field(default_factory=lambda: str(uuid.uuid4()))
    # Background sample to subtract: name used in run title `{name}_{background}`
    # and UUID written to ISIS sample_pars['MEAS:SUBID'].
    background: str = ""
    background_uuid: str = ""


class BlockVisitor(ABC):
    @abstractmethod
    def visit_sample_block(self, block: "SampleBlock") -> Any: ...

    @abstractmethod
    def visit_loop_block(self, block: "LoopBlock") -> Any: ...

    @abstractmethod
    def visit_environment_block(self, block: "SampleEnvironmentBlock") -> Any: ...

    @abstractmethod
    def visit_wait_block(self, block: "WaitBlock") -> Any: ...

    @abstractmethod
    def visit_instrument_setup_block(self, block: "InstrumentSetupBlock") -> Any: ...


class Block(ABC):
    def __init__(self) -> None:
        self.id: str = str(uuid.uuid4())

    @abstractmethod
    def accept(self, visitor: BlockVisitor) -> Any: ...


class SampleBlock(Block):
    """One measurement step of a sample.

    `done` belongs to this step only (not to the sample): once enough data has
    been collected *here* -- e.g. at this temperature -- the step is skipped in
    any remaining loop iterations, while other steps measuring the same sample
    (say at another temperature) still run. Toggleable at any time, even mid-run.
    """

    def __init__(self, sample_id: str, done: bool = False, meas_id: str = "") -> None:
        super().__init__()
        self.sample_id = sample_id
        self.done = done
        # Measurement UUID (ISIS sample_pars['MEAS:ID']), assigned by condition
        # (physical sample, rack temperature/thermal segment, instrument setup).
        self.meas_id = meas_id

    def accept(self, visitor: BlockVisitor) -> Any:
        return visitor.visit_sample_block(self)


class SampleEnvironmentBlock(Block):
    """Change rack temperature setpoints, then optionally wait `equilibration`
    before the next step so the samples can equilibrate.

    `setpoints` maps rack name -> temperature; racks not listed keep their
    current setpoint. Temperature is a property of the sequence, not of a
    sample: a sample is measured at the setpoint of *its rack* in effect at
    that point in the sequence.
    """

    def __init__(
        self,
        setpoints: Dict[str, float],
        equilibration: Optional[Duration] = None,
        new_meas_id: bool = True,
    ) -> None:
        super().__init__()
        if not setpoints:
            raise ValueError("a sample-environment block needs at least one rack setpoint")
        self.setpoints: Dict[str, float] = {str(k): float(v) for k, v in setpoints.items()}
        self.equilibration = equilibration
        # When True (default), returning to a previously measured temperature
        # (e.g. on cooling) allocates a new MEAS:ID. Set False to reuse the
        # MEAS:ID from the earlier visit to the same temperature.
        self.new_meas_id = bool(new_meas_id)

    def accept(self, visitor: BlockVisitor) -> Any:
        return visitor.visit_environment_block(self)


class WaitBlock(Block):
    """A plain pause (e.g. extra equilibration time) with no instrument action."""

    def __init__(self, duration: Duration) -> None:
        super().__init__()
        self.duration = duration

    def accept(self, visitor: BlockVisitor) -> Any:
        return visitor.visit_wait_block(self)


SAMPLE_GEOMETRIES = ("Flat Plate", "Cylinder", "Disc")


class InstrumentSetupBlock(Block):
    """Instrument-specific setup for the runs that follow (normally the first
    step of a sequence; another one later changes the settings from there on).

    The settings feed the ISIS InstrumentScripts SANS functions
    (instrument/<name>/sans.py): each run is set up by do_sans() / do_trans()
    with the DAE mode, aperture and thickness given here, which select the
    DAE tables, move the transmission monitor in or out, etc. The sample
    geometry is written to the journal (change_sample_par), and
    `commands` are extra instrument-script calls run once, in order, e.g.
    "set_lrange('0.9-13.25')".
    """

    def __init__(
        self,
        sans_dae: str = "event",
        trans_dae: str = "transmission",
        sans_trans_dae: str = "",
        aperture: str = "",
        geometry: str = "Flat Plate",
        width: float = 10.0,
        height: float = 10.0,
        thickness: float = 1.0,
        commands: Optional[List[str]] = None,
    ) -> None:
        super().__init__()
        self.sans_dae = sans_dae  # do_sans(dae=...), e.g. "event"
        self.trans_dae = trans_dae  # do_trans(dae=...), e.g. "transmission"
        self.sans_trans_dae = sans_trans_dae  # SANS/TRANS runs ("" = same as SANS)
        self.aperture = aperture  # "" = leave unchanged
        self.geometry = geometry
        self.width = float(width)  # mm
        self.height = float(height)  # mm
        self.thickness = float(thickness)  # mm, default for samples without one
        self.commands: List[str] = [c for c in (commands or []) if c.strip()]

    def settings(self) -> Dict[str, Any]:
        """Plain-data copy (what the driver receives)."""
        return {
            "sans_dae": self.sans_dae,
            "trans_dae": self.trans_dae,
            "sans_trans_dae": self.sans_trans_dae,
            "aperture": self.aperture,
            "geometry": self.geometry,
            "width": self.width,
            "height": self.width if self.is_disc else self.height,  # a disc: diameter both ways
            "thickness": self.thickness,
            "commands": list(self.commands),
        }

    @property
    def is_disc(self) -> bool:
        return self.geometry.strip().lower() == "disc"

    def describe_size(self) -> str:
        """'diameter 8 mm' for a disc, else '6 x 8 mm' (width x height)."""
        if self.is_disc:
            return f"diameter {self.width:g} mm"
        return f"{self.width:g} \u00d7 {self.height:g} mm"

    def dae_for(self, run_type: "RunType") -> str:
        if run_type == RunType.TRANS:
            return self.trans_dae
        if run_type == RunType.SANS_TRANS:
            return self.sans_trans_dae or self.sans_dae
        return self.sans_dae

    def accept(self, visitor: BlockVisitor) -> Any:
        return visitor.visit_instrument_setup_block(self)


# Blocks that are executed directly (everything except loops).
LEAF_BLOCK_TYPES = (SampleBlock, SampleEnvironmentBlock, WaitBlock, InstrumentSetupBlock)


# How the SANS runs of the steps inside a loop are autoreduced:
#   "each"       -- every run is reduced on its own (default);
#   "add"        -- the runs of a step from all iterations are added together and
#                   reduced once, when the loop finishes;
#   "cumulative" -- after every iteration the runs so far are added and reduced.
REDUCE_MODES = ("each", "add", "cumulative")


class LoopBlock(Block):
    def __init__(self, children: Optional[List[Block]] = None, repeat_count: int = 1,
                 reduce_mode: str = "each") -> None:
        super().__init__()
        if repeat_count < 1:
            raise ValueError(f"repeat_count must be >= 1, got {repeat_count}")
        if reduce_mode not in REDUCE_MODES:
            raise ValueError(f"reduce_mode must be one of {REDUCE_MODES}, got {reduce_mode!r}")
        self.children: List[Block] = children if children is not None else []
        self.repeat_count = repeat_count
        self.reduce_mode = reduce_mode

    def accept(self, visitor: BlockVisitor) -> Any:
        return visitor.visit_loop_block(self)


@dataclass
class SetupConfig:
    instrument_name: str = ""
    detector_distances: Dict[str, Any] = field(default_factory=dict)
    rack_init_options: Dict[str, Any] = field(default_factory=dict)
    # rack name -> genie_python block that sets that rack's temperature.
    # Its keys define which racks exist for this sequence.
    rack_temperature_blocks: Dict[str, Any] = field(default_factory=dict)
    # rack name -> sample-changer position name template, e.g. "{position}T"
    # turns position "A" of rack T into the lookup position "AT".
    rack_position_formats: Dict[str, Any] = field(default_factory=dict)
    # Blocks to set before each run type (e.g. move a monitor in for
    # transmission): {"SANS": {block: value}, "TRANS": {...}, "SANS/TRANS": {...}}.
    run_mode_blocks: Dict[str, Dict[str, Any]] = field(default_factory=dict)


def rack_names(setup: SetupConfig) -> List[str]:
    return list(setup.rack_temperature_blocks) or list(DEFAULT_RACKS)


def temperature_block_for(setup: SetupConfig, rack: str) -> str:
    return str(setup.rack_temperature_blocks.get(rack) or f"RACK{rack}_TEMP")


def position_name(setup: SetupConfig, rack: str, position: str) -> str:
    """Sample-changer position name for a slot in a rack ("A" in rack T -> "AT")."""
    template = str(setup.rack_position_formats.get(rack) or "{position}")
    return template.format(position=str(position).strip(), rack=rack)


@dataclass
class Sequence:
    setup: SetupConfig = field(default_factory=SetupConfig)
    samples: Dict[str, Sample] = field(default_factory=dict)
    blocks: List[Block] = field(default_factory=list)
    # Autoreduction settings (plain data, see autoreduce.config.AutoReduceSettings).
    autoreduce: Dict[str, Any] = field(default_factory=dict)
    schema_version: int = 8

    def add_sample(self, sample: Sample) -> None:
        self.samples[sample.id] = sample

    def get_sample(self, sample_id: str) -> Sample:
        return self.samples[sample_id]
