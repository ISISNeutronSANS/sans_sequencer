"""Shared pytest fixtures for sans_sequencer test suite."""
import os
import uuid
from pathlib import Path
import pytest

from sans_sequencer.models import (
    DEFAULT_RACKS,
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
from sans_sequencer.instruments.base import default_setup


@pytest.fixture
def empty_cell_sample():
    sample_id = str(uuid.uuid4())
    return Sample(
        name="Empty Cell",
        rack_position="A",
        duration=Duration(2.0, DurationUnit.MINUTES),
        run_type=RunType.TRANS,
        rack="T",
        sample_uuid=sample_id,
    )


@pytest.fixture
def sample_a():
    sample_id = str(uuid.uuid4())
    return Sample(
        name="Sample A",
        rack_position="C",
        duration=Duration(10.0, DurationUnit.UAMPS),
        run_type=RunType.SANS,
        rack="T",
        thickness=1.0,
        sample_uuid=sample_id,
    )


@pytest.fixture
def sample_pool(empty_cell_sample, sample_a):
    sample_b_id = str(uuid.uuid4())
    sample_b = Sample(
        name="Sample B",
        rack_position="A",
        duration=Duration(15.0, DurationUnit.UAMPS),
        run_type=RunType.SANS,
        rack="B",
        thickness=2.0,
        sample_uuid=sample_b_id,
        background="Empty Cell",
        background_uuid=empty_cell_sample.sample_uuid,
    )
    return {
        s.id: s
        for s in [empty_cell_sample, sample_a, sample_b]
    }


@pytest.fixture
def simple_sequence(sample_pool):
    setup = default_setup("LARMOR")
    samples = list(sample_pool.values())
    blocks = [
        InstrumentSetupBlock(sans_dae="event", trans_dae="transmission", geometry="Flat Plate", thickness=1.0),
        SampleEnvironmentBlock(setpoints={"T": 25.0, "B": 25.0}, equilibration=Duration(5.0, DurationUnit.MINUTES)),
        SampleBlock(samples[0].id),
        SampleBlock(samples[1].id),
        SampleBlock(samples[2].id),
    ]
    return Sequence(setup=setup, samples=sample_pool, blocks=blocks)


@pytest.fixture
def looped_sequence(sample_pool):
    setup = default_setup("LARMOR")
    samples = list(sample_pool.values())
    loop = LoopBlock(
        repeat_count=3,
        children=[
            SampleEnvironmentBlock(setpoints={"T": 30.0, "B": 30.0}),
            SampleBlock(samples[1].id),
        ],
    )
    blocks = [
        InstrumentSetupBlock(),
        loop,
    ]
    return Sequence(setup=setup, samples=sample_pool, blocks=blocks)


@pytest.fixture
def temp_recovery_dir(tmp_path, monkeypatch):
    rec_dir = tmp_path / "recovery"
    rec_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("SANS_SEQUENCER_RECOVERY_DIR", str(rec_dir))
    return rec_dir
