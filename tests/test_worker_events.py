"""The worker reports recorded runs and finished loops (autoreduction triggers)."""
import queue

from sans_sequencer.models import (
    Duration, DurationUnit, LoopBlock, RunType, Sample, SampleBlock, Sequence, SetupConfig)
from sans_sequencer.worker.protocol import LoopFinished, RunFinished, RunRecorded, RunSequence
from sans_sequencer.worker.runner import _run


def _events(seq, options):
    cmd_q, ev_q = queue.Queue(), queue.Queue()
    _run(RunSequence(sequence=seq, driver_mode="mock", driver_options=options), cmd_q, ev_q)
    events = []
    while True:
        try:
            events.append(ev_q.get_nowait())
        except queue.Empty:
            return events


def _seq():
    s = Sample(name="B", rack_position="A", duration=Duration(1, DurationUnit.SECONDS), run_type=RunType.SANS_TRANS)
    blk = SampleBlock(s.id)
    inner = LoopBlock([blk], repeat_count=2, reduce_mode="add")
    outer = LoopBlock([inner], repeat_count=2)
    seq = Sequence(setup=SetupConfig(instrument_name="LARMOR"))
    seq.add_sample(s)
    seq.blocks = [outer]
    return seq, blk, inner, outer


def test_run_recorded_and_loop_finished_order():
    seq, blk, inner, outer = _seq()
    events = [e for e in _events(seq, {"first_run_number": 500}) if isinstance(e, (RunRecorded, LoopFinished, RunFinished))]
    summary = []
    for e in events:
        if isinstance(e, RunRecorded):
            assert e.block_id == blk.id
            summary.append(("run", e.info["run_number"], tuple((lid, it) for lid, it, _ in e.loop_info)))
        elif isinstance(e, LoopFinished):
            summary.append(("loop", e.loop_id, tuple((lid, it) for lid, it, _ in e.loop_info)))
        else:
            summary.append(("finished",))
    o, i = outer.id, inner.id
    assert summary == [
        ("run", 500, ((o, 0), (i, 0))), ("run", 501, ((o, 0), (i, 1))), ("loop", i, ((o, 0),)),
        ("run", 502, ((o, 1), (i, 0))), ("run", 503, ((o, 1), (i, 1))), ("loop", i, ((o, 1),)),
        ("loop", o, ()), ("finished",),
    ]


def test_no_run_recorded_without_run_numbers():
    seq, *_ = _seq()
    assert not [e for e in _events(seq, {}) if isinstance(e, RunRecorded)]
