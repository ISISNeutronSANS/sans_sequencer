"""A small hard-coded example Sequence for demos and for exercising the UI without an import.

Samples sit in two racks with independent temperature control: rack T (top
changer row) holds the calibration samples plus sample A, rack B (bottom row)
holds sample B (2 mm thick). It starts with an Instrument setup step; the
first Temperature step sets both racks, the second only heats rack B.
"""
from __future__ import annotations

import uuid

from .blocktree import assign_meas_ids
from .instruments.base import default_setup, default_setup_block
from .models import (
    Duration,
    DurationUnit,
    LoopBlock,
    RunType,
    Sample,
    SampleBlock,
    SampleEnvironmentBlock,
    Sequence,
    WaitBlock,
)


def build_example_sequence() -> Sequence:
    seq = Sequence(setup=default_setup("LARMOR"))
    # slots are sample-changer slot names (A..T); rack T slot C is changer
    # position "CT" (top row), rack B slot A is "AB" (bottom row).
    # Each physical sample has a TRANS and a SANS run at the same slot, as the
    # spreadsheet import produces them.
    empty_cell_uuid = str(uuid.uuid4())
    sample_a_uuid = str(uuid.uuid4())
    sample_b_uuid = str(uuid.uuid4())
    samples = [
        Sample("Empty cell", "A", Duration(2, DurationUnit.MINUTES), RunType.TRANS, rack="T", sample_uuid=empty_cell_uuid),
        Sample("Water", "B", Duration(5, DurationUnit.MINUTES), RunType.SANS, rack="T", background="Empty cell", background_uuid=empty_cell_uuid),
        Sample("Sample A", "C", Duration(10, DurationUnit.UAMPS), RunType.SANS, rack="T", sample_uuid=sample_a_uuid, background="Empty cell", background_uuid=empty_cell_uuid),
        Sample("Sample A", "C", Duration(60, DurationUnit.SECONDS), RunType.TRANS, rack="T", sample_uuid=sample_a_uuid, background="Empty cell", background_uuid=empty_cell_uuid),
        Sample("Sample B", "A", Duration(10, DurationUnit.UAMPS), RunType.SANS, rack="B", thickness=2.0, sample_uuid=sample_b_uuid, background="Empty cell", background_uuid=empty_cell_uuid),
        Sample("Sample B", "A", Duration(60, DurationUnit.SECONDS), RunType.TRANS, rack="B", thickness=2.0, sample_uuid=sample_b_uuid, background="Empty cell", background_uuid=empty_cell_uuid),
    ]
    for s in samples:
        seq.add_sample(s)
    empty, water, a, a_t, b, b_t = samples

    def measure_ab():
        return [SampleBlock(a_t.id), SampleBlock(a.id), SampleBlock(b_t.id), SampleBlock(b.id)]

    setup = default_setup_block("LARMOR")
    setup.width, setup.height = 6.0, 8.0
    seq.blocks = [
        setup,
        SampleEnvironmentBlock({"T": 25.0, "B": 25.0}, equilibration=Duration(5, DurationUnit.MINUTES)),
        SampleBlock(empty.id),
        SampleBlock(water.id),
        LoopBlock(children=measure_ab(), repeat_count=2),
        SampleEnvironmentBlock({"B": 40.0}, equilibration=Duration(10, DurationUnit.MINUTES)),
        WaitBlock(Duration(2, DurationUnit.MINUTES)),
        LoopBlock(children=measure_ab(), repeat_count=2),
    ]
    assign_meas_ids(seq.blocks, seq.samples)
    return seq
