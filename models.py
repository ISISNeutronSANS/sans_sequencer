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
    source_row: Optional[int] = None
    raw: Dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: str(uuid.uuid4()))


class BlockVisitor(ABC):
    @abstractmethod
    def visit_sample_block(self, block: "SampleBlock") -> Any: ...

    @abstractmethod
    def visit_loop_block(self, block: "LoopBlock") -> Any: ...

    @abstractmethod
    def visit_environment_block(self, block: "SampleEnvironmentBlock") -> Any: ...

    @abstractmethod
    def visit_wait_block(self, block: "WaitBlock") -> Any: ...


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

    def __init__(self, sample_id: str, done: bool = False) -> None:
        super().__init__()
        self.sample_id = sample_id
        self.done = done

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

    def __init__(self, setpoints: Dict[str, float], equilibration: Optional[Duration] = None) -> None:
        super().__init__()
        if not setpoints:
            raise ValueError("a sample-environment block needs at least one rack setpoint")
        self.setpoints: Dict[str, float] = {str(k): float(v) for k, v in setpoints.items()}
        self.equilibration = equilibration

    def accept(self, visitor: BlockVisitor) -> Any:
        return visitor.visit_environment_block(self)


class WaitBlock(Block):
    """A plain pause (e.g. extra equilibration time) with no instrument action."""

    def __init__(self, duration: Duration) -> None:
        super().__init__()
        self.duration = duration

    def accept(self, visitor: BlockVisitor) -> Any:
        return visitor.visit_wait_block(self)


# Blocks that are executed directly (everything except loops).
LEAF_BLOCK_TYPES = (SampleBlock, SampleEnvironmentBlock, WaitBlock)


class LoopBlock(Block):
    def __init__(self, children: Optional[List[Block]] = None, repeat_count: int = 1) -> None:
        super().__init__()
        if repeat_count < 1:
            raise ValueError(f"repeat_count must be >= 1, got {repeat_count}")
        self.children: List[Block] = children if children is not None else []
        self.repeat_count = repeat_count

    def accept(self, visitor: BlockVisitor) -> Any:
        return visitor.visit_loop_block(self)


@dataclass
class SetupConfig:
    instrument_name: str = ""
    dae_settings: Dict[str, Any] = field(default_factory=dict)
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
    schema_version: int = 4

    def add_sample(self, sample: Sample) -> None:
        self.samples[sample.id] = sample

    def get_sample(self, sample_id: str) -> Sample:
        return self.samples[sample_id]
