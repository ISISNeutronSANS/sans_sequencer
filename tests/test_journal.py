"""Run journal: end-of-run stats reach RunRecorded and are written as text / CSV."""
import time
from types import SimpleNamespace

from sans_sequencer.drivers.genie import GenieDriver
from sans_sequencer.journal import Journal, JournalEntry, format_seconds, journal_stem
from sans_sequencer.worker.protocol import RunRecorded

from test_worker_events import _events, _seq


def test_run_recorded_carries_journal_stats():
    seq, *_ = _seq()
    recorded = [e for e in _events(seq, {"first_run_number": 500}) if isinstance(e, RunRecorded)]
    assert recorded
    info = recorded[0].info
    for key in ("began_at", "ended_at", "duration_seconds", "uamps", "users", "rb_number", "instrument"):
        assert key in info, key
    assert info["ended_at"] >= info["began_at"]
    entry = JournalEntry.from_run_info(info)
    assert entry.run_number == "500" and entry.instrument == "LARMOR"
    assert entry.duration == "0:00:01" and entry.start and entry.end


def test_genie_run_stats():
    pvs = {"DAE:RUNDURATION": 3725.4}
    g = SimpleNamespace(
        get_title=lambda: "water_cell T=20",
        get_rb=lambda: "2410001",
        get_uamps=lambda: 12.3456,
        get_dashboard=lambda: {"user": "Smith, Jones"},
        get_pv=lambda name, is_local=True: pvs.get(name),
    )
    drv = GenieDriver(log=lambda *_: None, instrument="LARMOR", genie=g)
    stats = drv._run_stats()
    assert stats == {
        "instrument": "LARMOR", "dae_title": "water_cell T=20", "rb_number": "2410001",
        "uamps": 12.3456, "duration_seconds": 3725.4, "users": "Smith, Jones",
    }
    entry = JournalEntry.from_run_info(dict(stats, run_number=123456, title="seq title", began_at=0, ended_at=3800))
    assert entry.title == "water_cell T=20" and entry.uamps == "12.346" and entry.duration == "1:02:05"


def test_journal_files(tmp_path):
    started = time.mktime((2026, 12, 16, 15, 4, 5, 0, 0, -1))
    journal = Journal(tmp_path, str(tmp_path / "my run.sansseq.json"), started)
    assert journal.txt_path.name == "my_run_journal_20261216_150405.txt"
    now = time.time()
    for n in (101, 102):
        journal.add(JournalEntry.from_run_info({
            "instrument": "LARMOR", "run_number": n, "title": f"sample {n}_bg", "users": "A. User",
            "began_at": now, "ended_at": now + 60, "duration_seconds": 59.6, "uamps": 1.5, "rb_number": 2410001,
        }), pdf=False)
    # a restarted sequencer continuing the run carries on with the latest journal
    again = Journal.latest(tmp_path, str(tmp_path / "my run.sansseq.json"))
    assert again.txt_path == journal.txt_path and again.started == started
    assert [e.run_number for e in again.entries()] == ["101", "102"]
    text = again.txt_path.read_text()
    assert "started 2026-12-16 15:04:05" in text
    # a new run of the sequence gets its own journal
    other = Journal(tmp_path, str(tmp_path / "my run.sansseq.json"), started + 3600)
    assert other.txt_path.name == "my_run_journal_20261216_160405.txt" and other.entries() == []
    assert Journal.latest(tmp_path, str(tmp_path / "other.sansseq.json")) is None
    assert "Instrument" in text and "Good uAh" in text and "RB number" in text
    assert "sample 102_bg" in text and "0:01:00" in text and "1.500" in text and "2410001" in text


def test_helpers():
    assert format_seconds(None) == "" and format_seconds(59.5) == "0:01:00"
    assert journal_stem(None).startswith("untitled_journal_")
