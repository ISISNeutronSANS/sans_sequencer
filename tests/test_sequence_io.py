"""Unit and characterization tests for sans_sequencer.sequence_io."""
import json
import pytest
from pathlib import Path

from sans_sequencer.models import (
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
)
from sans_sequencer.sequence_io import (
    SCHEMA_VERSION,
    load_sequence,
    save_sequence,
    sequence_from_dict,
    sequence_to_dict,
)


def test_sequence_roundtrip(simple_sequence, tmp_path):
    data = sequence_to_dict(simple_sequence)
    assert data["schema_version"] == SCHEMA_VERSION

    recovered = sequence_from_dict(data)
    assert len(recovered.samples) == len(simple_sequence.samples)
    assert len(recovered.blocks) == len(simple_sequence.blocks)
    assert recovered.setup.instrument_name == simple_sequence.setup.instrument_name

    file_path = tmp_path / "test.sansseq.json"
    save_sequence(simple_sequence, file_path)
    loaded = load_sequence(file_path)
    assert len(loaded.samples) == len(simple_sequence.samples)
    assert len(loaded.blocks) == len(simple_sequence.blocks)


def test_migration_from_v1_legacy():
    # v1 format had flat samples with temperature, no racks, and simple blocks
    v1_data = {
        "schema_version": 1,
        "setup": {"instrument_name": "LARMOR"},
        "samples": [
            {
                "id": "s1",
                "name": "Sample 1",
                "rack_position": "A",
                "duration": {"value": 10.0, "unit": "seconds"},
                "run_type": "SANS",
                "temperature": 25.0,
            }
        ],
        "blocks": [
            {"type": "sample", "sample_id": "s1"}
        ]
    }
    recovered = sequence_from_dict(v1_data)
    assert recovered.schema_version == SCHEMA_VERSION
    sample = recovered.samples["s1"]
    assert sample.rack == "T"  # default rack assigned
    assert isinstance(recovered.blocks[0], InstrumentSetupBlock)  # setup block inserted at top


def test_migration_from_v3_racks():
    # v3 had racks named "1" and "2"
    v3_data = {
        "schema_version": 3,
        "setup": {"instrument_name": "LARMOR"},
        "samples": [
            {
                "id": "s1",
                "name": "Sample 1",
                "rack_position": "A",
                "rack": "1",
                "duration": {"value": 10.0, "unit": "seconds"},
                "run_type": "SANS",
            },
            {
                "id": "s2",
                "name": "Sample 2",
                "rack_position": "B",
                "rack": "2",
                "duration": {"value": 10.0, "unit": "seconds"},
                "run_type": "SANS",
            }
        ],
        "blocks": [
            {"type": "environment", "setpoints": {"1": 20.0, "2": 30.0}},
            {"type": "sample", "sample_id": "s1"},
            {"type": "sample", "sample_id": "s2"},
        ]
    }
    recovered = sequence_from_dict(v3_data)
    assert recovered.samples["s1"].rack == "T"
    assert recovered.samples["s2"].rack == "B"
    # Find the environment block (after the inserted InstrumentSetupBlock)
    env_block = [b for b in recovered.blocks if isinstance(b, SampleEnvironmentBlock)][0]
    assert env_block.setpoints == {"T": 20.0, "B": 30.0}
