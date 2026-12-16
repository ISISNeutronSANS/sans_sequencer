"""JSON save/load of a Sequence (the planning document, not the generated script).

Schema history (older files are upgraded on load):
  v1  temperature was a per-sample field; no racks.
  v2  temperature moved to SampleEnvironmentBlock (one value); "done" was a
      per-sample flag.
  v3  samples belong to a rack; environment blocks hold one setpoint per rack;
      "done" is per sequence step (SampleBlock). Racks were named "1" / "2".
  v4  racks are named after the sample-changer row: "T" (top) / "B" (bottom);
      run type may also be "SANS/TRANS". Older rack names are converted on load
      ("1" -> "T", "2" -> "B").
  v5  data collection uses the ISIS instrument scripts (do_sans / do_trans):
      an "instrument_setup" step (DAE modes, aperture, sample geometry,
      default thickness, extra commands) replaces the setup's DAE settings,
      and samples may have a thickness. Older files get a default
      Instrument setup step at the top; their DAE settings are dropped.
  v6  samples carry a persistent physical-sample UUID (`sample_uuid`, written
      to ISIS sample_pars["ID"]), SampleBlocks carry a condition-based
      `meas_id` (written to ISIS sample_pars["MEAS:ID"]), and
      SampleEnvironmentBlocks carry `new_meas_id` (default True: returning to
      a previous temperature allocates a new MEAS:ID).
  v7  samples may specify a `background` title (used in `{name}_{background}`
      run titles) and `background_uuid` (written to ISIS sample_pars["MEAS:SUBID"]).
  v8  autoreduction: a top-level `autoreduce` settings object (see
      autoreduce.config) and a loop `reduce_mode` ("each" | "add" |
      "cumulative"). Older files get autoreduction off and "each".
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .blocktree import assign_meas_ids
from .instruments.base import default_setup_block, load_profile
from .models import (
    DEFAULT_RACKS,
    REDUCE_MODES,
    Block,
    Duration,
    DurationUnit,
    InstrumentSetupBlock,
    LoopBlock,
    RunType,
    Sample,
    SampleBlock,
    SampleEnvironmentBlock,
    Sequence,
    SetupConfig,
    WaitBlock,
    normalize_rack,
    rack_names,
)

SCHEMA_VERSION = 8
_READABLE_VERSIONS = (1, 2, 3, 4, 5, 6, 7, 8)
FILE_FILTER = "SANS sequence (*.sansseq.json);;JSON (*.json)"


def sequence_to_dict(sequence: Sequence) -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "setup": {
            "instrument_name": sequence.setup.instrument_name,
            "detector_distances": sequence.setup.detector_distances,
            "rack_init_options": sequence.setup.rack_init_options,
            "rack_temperature_blocks": sequence.setup.rack_temperature_blocks,
            "rack_position_formats": sequence.setup.rack_position_formats,
            "run_mode_blocks": sequence.setup.run_mode_blocks,
        },
        "samples": [_sample_to_dict(s) for s in sequence.samples.values()],
        "blocks": [_block_to_dict(b) for b in sequence.blocks],
        "autoreduce": dict(sequence.autoreduce),
    }


def sequence_from_dict(data: Dict[str, Any]) -> Sequence:
    version = data.get("schema_version")
    if version not in _READABLE_VERSIONS:
        raise ValueError(f"unsupported sequence schema_version {version!r} (expected {SCHEMA_VERSION})")
    setup = _setup_from_dict(data.get("setup", {}))
    sequence = Sequence(setup=setup, schema_version=SCHEMA_VERSION)
    autoreduce = data.get("autoreduce")
    if isinstance(autoreduce, dict):
        sequence.autoreduce = json.loads(json.dumps(autoreduce))  # deep, plain-data copy
    legacy_temperatures: Dict[str, Optional[float]] = {}
    legacy_done: set = set()
    legacy_sample_uuids: Dict[tuple, str] = {}
    for sample_data in data.get("samples", []):
        sample = _sample_from_dict(sample_data, legacy_sample_uuids)
        legacy_temperatures[sample.id] = sample_data.get("temperature")
        if sample_data.get("done"):
            legacy_done.add(sample.id)
        sequence.add_sample(sample)
    racks = rack_names(setup)
    sequence.blocks = [_block_from_dict(b, sequence, racks) for b in data.get("blocks", [])]
    if version == 1:
        _migrate_v1_temperatures(sequence.blocks, sequence.samples, legacy_temperatures, {})
    if version == 2 and legacy_done:
        # v2 "done" applied to every step of the sample: keep that meaning
        _mark_done(sequence.blocks, legacy_done)
    if version < 5 and not any(isinstance(b, InstrumentSetupBlock) for b in sequence.blocks):
        sequence.blocks.insert(0, default_setup_block(setup.instrument_name))
    assign_meas_ids(sequence.blocks, sequence.samples)
    return sequence


def _setup_from_dict(setup_data: Dict[str, Any]) -> SetupConfig:
    instrument = setup_data.get("instrument_name", "")
    profile = load_profile(instrument)
    racks = setup_data.get("rack_temperature_blocks")
    if racks is None:  # pre-v3 file: take the racks from the instrument profile
        racks = dict(profile.rack_temperature_blocks) if profile else {}
    formats = setup_data.get("rack_position_formats")
    if formats is None:
        formats = dict(profile.rack_position_formats) if profile else {}
    modes = setup_data.get("run_mode_blocks")
    if modes is None:
        modes = {k: dict(v) for k, v in profile.run_mode_blocks.items()} if profile else {}
    return SetupConfig(
        instrument_name=instrument,
        detector_distances=dict(setup_data.get("detector_distances", {})),
        rack_init_options=dict(setup_data.get("rack_init_options", {})),
        rack_temperature_blocks={normalize_rack(k): v for k, v in racks.items()},
        rack_position_formats={normalize_rack(k): v for k, v in formats.items()},
        run_mode_blocks={str(k): dict(v or {}) for k, v in modes.items()},
    )


def _migrate_v1_temperatures(
    blocks: List[Block],
    samples: Dict[str, Sample],
    temperatures: Dict[str, Optional[float]],
    current: Dict[str, float],
) -> None:
    """v1 stored a temperature on each sample. Re-express that as a
    SampleEnvironmentBlock (for the sample's rack) inserted before each sample
    step whose temperature differs from the rack's setpoint in effect."""
    i = 0
    while i < len(blocks):
        block = blocks[i]
        if isinstance(block, LoopBlock):
            # Each iteration starts at whatever the previous one ended with, so
            # inside a loop (and right after it) setpoints are unknown: forget
            # them, which makes the first temperature-bearing sample re-set it.
            current.clear()
            _migrate_v1_temperatures(block.children, samples, temperatures, current)
            current.clear()
        elif isinstance(block, SampleBlock):
            wanted = temperatures.get(block.sample_id)
            rack = samples[block.sample_id].rack
            if wanted is not None and current.get(rack) != wanted:
                blocks.insert(i, SampleEnvironmentBlock({rack: float(wanted)}))
                current[rack] = wanted
                i += 1
        i += 1


def _mark_done(blocks: List[Block], sample_ids: set) -> None:
    for block in blocks:
        if isinstance(block, SampleBlock) and block.sample_id in sample_ids:
            block.done = True
        elif isinstance(block, LoopBlock):
            _mark_done(block.children, sample_ids)


def save_sequence(sequence: Sequence, path: str | Path) -> None:
    Path(path).write_text(json.dumps(sequence_to_dict(sequence), indent=2), encoding="utf-8")


def load_sequence(path: str | Path) -> Sequence:
    return sequence_from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _sample_to_dict(sample: Sample) -> Dict[str, Any]:
    return {
        "id": sample.id,
        "sample_uuid": sample.sample_uuid,
        "background": sample.background,
        "background_uuid": sample.background_uuid,
        "name": sample.name,
        "rack": sample.rack,
        "rack_position": sample.rack_position,
        "thickness": sample.thickness,
        "duration": _duration_to_dict(sample.duration),
        "run_type": sample.run_type.value,
        "source_row": sample.source_row,
        "raw": sample.raw,
    }


def _sample_from_dict(data: Dict[str, Any], legacy_sample_uuids: Optional[Dict[tuple, str]] = None) -> Sample:
    rack = normalize_rack(data.get("rack") or DEFAULT_RACKS[0])
    sample_uuid = str(data.get("sample_uuid") or "").strip()
    if not sample_uuid:
        # Pre-v6 files: pair TRANS/SANS entries from the same physical sample
        source_row = data.get("source_row")
        key = ("row", source_row) if source_row is not None else ("slot", rack, str(data["rack_position"]))
        if legacy_sample_uuids is not None:
            sample_uuid = legacy_sample_uuids.setdefault(key, str(uuid.uuid4()))
        else:
            sample_uuid = str(uuid.uuid4())
    return Sample(
        id=data["id"],
        sample_uuid=sample_uuid,
        background=str(data.get("background") or ""),
        background_uuid=str(data.get("background_uuid") or ""),
        name=data["name"],
        rack=rack,
        rack_position=data["rack_position"],
        thickness=None if data.get("thickness") is None else float(data["thickness"]),
        duration=_duration_from_dict(data["duration"]),
        run_type=RunType(data["run_type"]),
        source_row=data.get("source_row"),
        raw=dict(data.get("raw") or {}),
    )


def _block_to_dict(block: Block) -> Dict[str, Any]:
    if isinstance(block, SampleBlock):
        return {
            "type": "sample",
            "id": block.id,
            "sample_id": block.sample_id,
            "done": block.done,
            "meas_id": block.meas_id,
        }
    if isinstance(block, LoopBlock):
        return {
            "type": "loop",
            "id": block.id,
            "repeat_count": block.repeat_count,
            "reduce_mode": block.reduce_mode,
            "children": [_block_to_dict(c) for c in block.children],
        }
    if isinstance(block, SampleEnvironmentBlock):
        return {
            "type": "environment",
            "id": block.id,
            "setpoints": dict(block.setpoints),
            "equilibration": _duration_to_dict(block.equilibration),
            "new_meas_id": block.new_meas_id,
        }
    if isinstance(block, WaitBlock):
        return {"type": "wait", "id": block.id, "duration": _duration_to_dict(block.duration)}
    if isinstance(block, InstrumentSetupBlock):
        return {"type": "instrument_setup", "id": block.id, **block.settings()}
    raise TypeError(f"unknown block type: {type(block)!r}")


def _duration_to_dict(duration: Optional[Duration]) -> Optional[Dict[str, Any]]:
    return None if duration is None else {"value": duration.value, "unit": duration.unit.value}


def _duration_from_dict(data: Optional[Dict[str, Any]]) -> Optional[Duration]:
    return None if not data else Duration(data["value"], DurationUnit(data["unit"]))


def _block_from_dict(data: Dict[str, Any], sequence: Sequence, racks: List[str]) -> Block:
    kind = data.get("type")
    if kind == "sample":
        if data["sample_id"] not in sequence.samples:
            raise ValueError(f"block {data.get('id')!r} references unknown sample {data['sample_id']!r}")
        block: Block = SampleBlock(
            data["sample_id"],
            done=bool(data.get("done", False)),
            meas_id=str(data.get("meas_id") or ""),
        )
    elif kind == "loop":
        children: List[Block] = [_block_from_dict(c, sequence, racks) for c in data.get("children", [])]
        mode = str(data.get("reduce_mode") or "each")
        block = LoopBlock(children=children, repeat_count=int(data["repeat_count"]),
                          reduce_mode=mode if mode in REDUCE_MODES else "each")
    elif kind == "environment":
        if "setpoints" in data:
            setpoints = {normalize_rack(k): float(v) for k, v in data["setpoints"].items()}
        else:  # v2: one temperature for the whole sample environment -> every rack
            setpoints = {rack: float(data["temperature"]) for rack in racks}
        block = SampleEnvironmentBlock(
            setpoints,
            _duration_from_dict(data.get("equilibration")),
            new_meas_id=bool(data.get("new_meas_id", True)),
        )
    elif kind == "wait":
        block = WaitBlock(_duration_from_dict(data["duration"]))
    elif kind == "instrument_setup":
        fields = {k: data[k] for k in InstrumentSetupBlock().settings() if k in data}
        block = InstrumentSetupBlock(**fields)
    else:
        raise ValueError(f"unknown block type {kind!r}")
    if data.get("id"):
        block.id = data["id"]
    return block
