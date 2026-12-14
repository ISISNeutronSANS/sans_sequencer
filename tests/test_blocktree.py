"""Unit and characterization tests for sans_sequencer.blocktree."""
import uuid
import pytest

from sans_sequencer.models import (
    Duration,
    DurationUnit,
    InstrumentSetupBlock,
    LoopBlock,
    RunType,
    Sample,
    SampleBlock,
    SampleEnvironmentBlock,
    WaitBlock,
)
from sans_sequencer.blocktree import (
    Step,
    assign_meas_ids,
    is_done_sample_block,
    iter_blocks,
    iter_steps,
    temperature_in_effect,
)


def test_iter_steps_flat():
    b1 = WaitBlock(Duration(10.0, DurationUnit.SECONDS))
    b2 = SampleBlock("sample_1")
    steps = list(iter_steps([b1, b2]))
    assert len(steps) == 2
    assert steps[0].block is b1
    assert steps[0].loop_path == ()
    assert steps[1].block is b2
    assert steps[1].loop_path == ()


def test_iter_steps_nested_loops():
    b1 = WaitBlock(Duration(10.0, DurationUnit.SECONDS))
    inner = LoopBlock(repeat_count=2, children=[b1])
    outer = LoopBlock(repeat_count=3, children=[inner])

    steps = list(iter_steps([outer]))
    assert len(steps) == 6  # 3 * 2
    for i, step in enumerate(steps):
        assert step.block is b1
        assert len(step.loop_path) == 2
        outer_loop, outer_it = step.loop_path[0]
        inner_loop, inner_it = step.loop_path[1]
        assert outer_loop is outer
        assert inner_loop is inner
        assert outer_it == i // 2
        assert inner_it == i % 2


def test_iter_blocks_non_expanding():
    b1 = WaitBlock(Duration(10.0, DurationUnit.SECONDS))
    b2 = SampleBlock("sample_1")
    loop = LoopBlock(repeat_count=5, children=[b1, b2])

    blocks = list(iter_blocks([loop]))
    assert len(blocks) == 3
    assert blocks[0] is loop
    assert blocks[1] is b1
    assert blocks[2] is b2


def test_is_done_sample_block():
    sb = SampleBlock("sample_1", done=False)
    assert not is_done_sample_block(sb)
    sb.done = True
    assert is_done_sample_block(sb)

    wb = WaitBlock(Duration(5.0, DurationUnit.SECONDS))
    assert not is_done_sample_block(wb)


def test_temperature_in_effect():
    s1 = Sample("S1", "A", Duration(1, DurationUnit.MINUTES), RunType.SANS, rack="T")
    s2 = Sample("S2", "B", Duration(1, DurationUnit.MINUTES), RunType.SANS, rack="B")
    samples = {s1.id: s1, s2.id: s2}

    sb1 = SampleBlock(s1.id)
    sb2 = SampleBlock(s2.id)
    env1 = SampleEnvironmentBlock(setpoints={"T": 25.0})
    env2 = SampleEnvironmentBlock(setpoints={"B": 50.0})

    blocks = [env1, sb1, env2, sb2]
    temps = temperature_in_effect(blocks, samples)

    assert temps[sb1.id] == 25.0
    assert temps[sb2.id] == 50.0


def test_assign_meas_ids_pairs_trans_and_sans():
    sample_uuid = str(uuid.uuid4())
    s_trans = Sample("S1", "A", Duration(1, DurationUnit.MINUTES), RunType.TRANS, rack="T", sample_uuid=sample_uuid)
    s_sans = Sample("S1", "A", Duration(5, DurationUnit.MINUTES), RunType.SANS, rack="T", sample_uuid=sample_uuid)
    samples = {s_trans.id: s_trans, s_sans.id: s_sans}

    sb_trans = SampleBlock(s_trans.id)
    sb_sans = SampleBlock(s_sans.id)
    env = SampleEnvironmentBlock(setpoints={"T": 25.0})
    setup = InstrumentSetupBlock()

    blocks = [setup, env, sb_trans, sb_sans]
    meas_ids = assign_meas_ids(blocks, samples)

    assert meas_ids[sb_trans.id] == meas_ids[sb_sans.id]
    assert sb_trans.meas_id == sb_sans.meas_id
    assert len(meas_ids[sb_trans.id]) > 0


def test_assign_meas_ids_distinguishes_different_samples_and_temperatures():
    uuid1 = str(uuid.uuid4())
    uuid2 = str(uuid.uuid4())
    s1 = Sample("S1", "A", Duration(1, DurationUnit.MINUTES), RunType.SANS, rack="T", sample_uuid=uuid1)
    s2 = Sample("S2", "B", Duration(1, DurationUnit.MINUTES), RunType.SANS, rack="T", sample_uuid=uuid2)
    samples = {s1.id: s1, s2.id: s2}

    sb1_t25 = SampleBlock(s1.id)
    sb2_t25 = SampleBlock(s2.id)
    sb1_t50 = SampleBlock(s1.id)

    blocks = [
        InstrumentSetupBlock(),
        SampleEnvironmentBlock(setpoints={"T": 25.0}),
        sb1_t25,
        sb2_t25,
        SampleEnvironmentBlock(setpoints={"T": 50.0}),
        sb1_t50,
    ]
    meas_ids = assign_meas_ids(blocks, samples)

    # Different samples at same temperature have different MEAS:ID
    assert meas_ids[sb1_t25.id] != meas_ids[sb2_t25.id]
    # Same sample at different temperatures has different MEAS:ID
    assert meas_ids[sb1_t25.id] != meas_ids[sb1_t50.id]
