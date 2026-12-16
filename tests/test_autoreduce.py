"""Autoreduction: settings, planning, the replay log and the manager (no Qt)."""
import json
import os
import queue
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from sans_sequencer.autoreduce import planner as P
from sans_sequencer.autoreduce.config import (
    DIRECT_RUN, DIRECT_SAMPLE, AutoReduceSettings, BackgroundSpec, is_valid_run_spec, normalize_run_spec)
from sans_sequencer.autoreduce.logfile import ReductionLog
from sans_sequencer.autoreduce.manager import AutoReduceManager
from sans_sequencer.autoreduce.planner import Planner
from sans_sequencer.models import (
    Duration, DurationUnit, LoopBlock, RunType, Sample, SampleBlock, SampleEnvironmentBlock, Sequence, SetupConfig)
from sans_sequencer.sequence_io import sequence_from_dict, sequence_to_dict


# ---------------------------------------------------------------- helpers

def sample(name, run_type, background="", rack="T"):
    return Sample(name=name, rack_position="A", duration=Duration(10, DurationUnit.SECONDS),
                  run_type=run_type, rack=rack, background=background)


def build(blocks_spec, samples, loops=None):
    seq = Sequence(setup=SetupConfig(instrument_name="LARMOR"))
    for s in samples:
        seq.add_sample(s)
    # background_uuid as the importer links it
    by_name = {s.name: s for s in samples}
    for s in samples:
        if s.background in by_name:
            s.background_uuid = by_name[s.background].sample_uuid
    seq.blocks = blocks_spec
    return seq


def settings(**kw):
    base = dict(enabled=True, output_dir="/reduced", direct_beam_source=DIRECT_RUN, direct_beam_run="99",
                default_can_confirmed=True, submit_delay_seconds=0)
    base.update(kw)
    return AutoReduceSettings.from_dict(base)


class Feeder:
    """Feeds runs to a planner as the worker would report them."""

    def __init__(self, planner, start=1000):
        self.planner = planner
        self.run = start
        self.t = 0.0

    def run_block(self, block, loop_info=()):
        self.run += 1
        self.t += 1
        sample = self.planner.sequence.samples[block.sample_id]
        record = self.planner.make_record(block.id, {"run_number": f"{self.run:08d}", "mode": sample.run_type.value},
                                          loop_info, self.t)
        return self.planner.add_record(record)


# ---------------------------------------------------------------- config / io

def test_run_specs():
    assert normalize_run_spec(" 00123456 ") == "123456"
    assert normalize_run_spec("00123456-ADD") == "123456-add"
    assert is_valid_run_spec("123456-add") and is_valid_run_spec(123)
    assert not is_valid_run_spec("12a") and not is_valid_run_spec("") and not is_valid_run_spec("-add")


def test_settings_round_trip():
    s = settings(backgrounds={"D2O": {"can_sans": "0100", "can_trans": "101-add"}})
    again = AutoReduceSettings.from_dict(json.loads(json.dumps(s.to_dict())))
    assert again.backgrounds["D2O"] == BackgroundSpec("100", "101-add")
    assert again.background_spec("d2o").can_trans == "101-add"
    assert again == s


def test_sequence_io_round_trip():
    a = sample("A", RunType.SANS)
    loop = LoopBlock([SampleBlock(a.id)], repeat_count=3, reduce_mode="add")
    seq = build([loop], [a])
    seq.autoreduce = settings().to_dict()
    data = json.loads(json.dumps(sequence_to_dict(seq)))
    assert data["schema_version"] == 8
    back = sequence_from_dict(data)
    assert back.blocks[0].reduce_mode == "add"
    assert back.autoreduce == seq.autoreduce
    data["blocks"][0].pop("reduce_mode")
    assert sequence_from_dict(data).blocks[0].reduce_mode == "each"


# ---------------------------------------------------------------- planner

def standard():
    can = sample("Can", RunType.SANS)
    can_t = sample("Can", RunType.TRANS)
    can_t.sample_uuid = can.sample_uuid
    a = sample("A", RunType.SANS, background="Can")
    a_t = sample("A", RunType.TRANS, background="Can")
    a_t.sample_uuid = a.sample_uuid
    blocks = [SampleBlock(x.id) for x in (a_t, can_t, a, can)]
    return build(blocks, [can, can_t, a, a_t]), blocks


def test_sample_with_in_sequence_can_waits_then_resolves():
    seq, (bat, bct, ba, bc) = standard()
    pl = Planner(seq, settings())
    f = Feeder(pl)
    f.run_block(bat)  # 1001
    f.run_block(bct)  # 1002
    [item] = f.run_block(ba)  # 1003: can SANS still to come
    assert item.state == P.WAITING and "can run" in item.reason
    changed = f.run_block(bc)  # 1004
    assert item in changed and item.state == P.READY
    assert item.request == {
        "sample_run": "1003", "sample_trans": "1001", "sample_direct": "99", "can_run": "1004",
        "can_trans": "1002", "can_direct": "99", "strategy": "standard_1d", "output_dir": "/reduced",
        "output_prefix": "LARMOR_1003_1D"}
    assert item.expected_dir == "LARMOR_1003"
    assert item.expected_names == ["LARMOR_1003_1D.h5", "LARMOR_1003_1D.nxs"]
    # the can itself is reduced too (no background -> reducer default, confirmed)
    can_items = pl.items_for_block(bc.id)
    assert can_items[0].state == P.READY and "can_run" not in can_items[0].request


def test_sans_trans_is_its_own_transmission_and_no_background_is_reduced_without_can():
    b = sample("B", RunType.SANS_TRANS)
    blk = SampleBlock(b.id)
    pl = Planner(build([blk], [b]), settings(default_can_confirmed=False))
    [item] = Feeder(pl).run_block(blk)
    assert item.state == P.READY and item.request["sample_trans"] == "1001"
    assert "can_run" not in item.request and not item.warnings


def test_external_background_and_unresolved():
    a = sample("A", RunType.SANS, background="D2O")
    at = sample("A", RunType.TRANS, background="D2O")
    at.sample_uuid = a.sample_uuid
    blocks = [SampleBlock(at.id), SampleBlock(a.id)]
    pl = Planner(build(blocks, [a, at]), settings())
    f = Feeder(pl)
    f.run_block(blocks[0])
    [item] = f.run_block(blocks[1])
    assert item.state == P.BLOCKED and "D2O" in item.reason
    report = pl.preflight()
    assert report.rows[0].problem and "NOT FOUND" in report.rows[0].background
    pl.update_settings(settings(backgrounds={"D2O": {"can_sans": "555-add", "can_trans": "556"}}))
    pl.reresolve(now=10)
    assert item.state == P.READY
    assert item.request["can_run"] == "555-add" and item.request["can_trans"] == "556"


def test_missing_transmission_waits_then_reduces_without_with_warning():
    a = sample("A", RunType.SANS)
    at = sample("A", RunType.TRANS)
    at.sample_uuid = a.sample_uuid
    blocks = [SampleBlock(a.id), SampleBlock(at.id)]
    pl = Planner(build(blocks, [a, at]), settings())
    f = Feeder(pl)
    [item] = f.run_block(blocks[0])
    assert item.state == P.WAITING  # TRANS is planned later
    pl.finish(now=5)
    assert item.state == P.READY and "sample_trans" not in item.request
    assert any("transmission" in w for w in item.warnings)


def test_no_transmission_and_no_direct_beam_still_reduced():
    a = sample("A", RunType.SANS)
    blk = SampleBlock(a.id)
    pl = Planner(build([blk], [a]), settings(direct_beam_source="default", default_can_confirmed=False))
    report = pl.preflight()
    assert not report.errors and not report.needs_direct_confirm and not report.needs_can_confirm
    assert any("direct beam" in w for w in report.warnings)
    [item] = Feeder(pl).run_block(blk)
    assert item.state == P.READY
    assert item.request["sample_run"] == "1001" and "sample_trans" not in item.request
    assert "sample_direct" not in item.request and item.warnings


def test_transmission_prefers_same_temperature():
    a = sample("A", RunType.SANS)
    at = sample("A", RunType.TRANS)
    at.sample_uuid = a.sample_uuid
    blocks = [SampleEnvironmentBlock({"T": 20.0}), SampleBlock(at.id), SampleBlock(a.id),
              SampleEnvironmentBlock({"T": 40.0}), SampleBlock(a.id), SampleBlock(at.id)]
    pl = Planner(build(blocks, [a, at]), settings())
    f = Feeder(pl)
    f.run_block(blocks[1])  # 1001 trans @20
    [i20] = f.run_block(blocks[2])  # 1002
    assert i20.request["sample_trans"] == "1001"
    [i40] = f.run_block(blocks[4])  # 1003 @40: its trans comes next
    assert i40.state == P.WAITING
    f.run_block(blocks[5])  # 1004 trans @40
    assert i40.state == P.READY and i40.request["sample_trans"] == "1004"


def test_direct_beam_from_sample_and_default():
    eb = sample("Empty beam", RunType.TRANS)
    b = sample("B", RunType.SANS_TRANS)
    blocks = [SampleBlock(b.id), SampleBlock(eb.id)]
    seq = build(blocks, [eb, b])
    pl = Planner(seq, settings(direct_beam_source=DIRECT_SAMPLE, direct_beam_sample_uuid=eb.sample_uuid))
    f = Feeder(pl)
    [item] = f.run_block(blocks[0])
    assert item.state == P.WAITING and "direct beam" in item.reason
    f.run_block(blocks[1])
    assert item.state == P.READY and item.request["sample_direct"] == "1002"
    pl2 = Planner(seq, settings(direct_beam_source="default"))
    [item2] = Feeder(pl2).run_block(blocks[0])
    assert item2.state == P.READY and "sample_direct" not in item2.request and "can_direct" not in item2.request
    assert any("direct beam" in w for w in item2.warnings)


def _loop_seq(mode):
    b = sample("B", RunType.SANS_TRANS)
    blk = SampleBlock(b.id)
    loop = LoopBlock([blk], repeat_count=3, reduce_mode=mode)
    return build([loop], [b]), loop, blk


def test_add_mode_reduces_once_when_loop_finishes():
    seq, loop, blk = _loop_seq("add")
    pl = Planner(seq, settings())
    f = Feeder(pl)
    for it in range(3):
        [group] = f.run_block(blk, ((loop.id, it, 3),))
        assert group.state == P.COLLECTING
    assert pl.loop_finished("other", (), 5) == []
    assert pl.loop_finished(loop.id, (), 5) == [group]
    assert group.state == P.READY
    assert group.request["sample_run"] == "1001"
    assert group.request["extra_params"] == {"add_runs": {"sample": ["1001", "1002", "1003"]}}
    assert group.request["output_prefix"] == "LARMOR_1001_add3_1D"
    assert group.expected_dir == "LARMOR_1001"
    assert len(pl.items_for_block(blk.id)) == 1


def test_add_mode_in_outer_loop_groups_per_outer_iteration():
    b = sample("B", RunType.SANS_TRANS)
    blk = SampleBlock(b.id)
    inner = LoopBlock([blk], repeat_count=2, reduce_mode="add")
    outer = LoopBlock([inner], repeat_count=2)
    pl = Planner(build([outer], [b]), settings())
    f = Feeder(pl)
    for o in range(2):
        for i in range(2):
            f.run_block(blk, ((outer.id, o, 2), (inner.id, i, 2)))
        [g] = pl.loop_finished(inner.id, ((outer.id, o, 2),), 1)
        assert g.runs == [str(1001 + 2 * o), str(1002 + 2 * o)] and g.state == P.READY
    assert len(pl.items_for_block(blk.id)) == 2


def test_cumulative_mode():
    seq, loop, blk = _loop_seq("cumulative")
    pl = Planner(seq, settings())
    f = Feeder(pl)
    for it in range(3):
        f.run_block(blk, ((loop.id, it, 3),))
    items = sorted(pl.items_for_block(blk.id), key=lambda i: len(i.runs))
    assert [len(i.runs) for i in items] == [1, 2, 3]
    assert items[0].request["output_prefix"] == "LARMOR_1001_1D"
    assert items[2].request["output_prefix"] == "LARMOR_1001_add3_1D"
    pl.loop_finished(loop.id, (), 9)
    assert len(pl.items_for_block(blk.id)) == 3  # nothing extra on loop end


def test_add_group_closed_by_finish():
    seq, loop, blk = _loop_seq("add")
    pl = Planner(seq, settings())
    f = Feeder(pl)
    f.run_block(blk, ((loop.id, 0, 3),))
    [g] = pl.finish(3)  # aborted after one iteration
    assert g.state == P.READY and g.request["sample_run"] == "1001" and "extra_params" not in g.request


def test_rerun_of_submitted_item_gets_new_key():
    b = sample("B", RunType.SANS_TRANS)
    blk = SampleBlock(b.id)
    pl = Planner(build([blk], [b]), settings())
    f = Feeder(pl)
    [i1] = f.run_block(blk)
    i1.state = P.SUBMITTED
    [i2] = f.run_block(blk)
    assert i2.key != i1.key and len(pl.items_for_block(blk.id)) == 2


# ---------------------------------------------------------------- log script

class _FakeReducer(BaseHTTPRequestHandler):
    received = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _FakeReducer.received.append(body)
        self._json(202, {"job_id": "j%d" % len(_FakeReducer.received), "status": "queued"})

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"status": "ok", "instrument": "LARMOR", "strategies": ["standard_1d"]})
        else:
            self._json(200, {"job_id": self.path.split("/")[-1], "status": "completed"})

    def _json(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def fake_reducer():
    try:
        server = HTTPServer(("127.0.0.1", 0), _FakeReducer)
    except OSError as exc:  # sandbox without sockets
        pytest.skip(f"cannot open a local socket: {exc}")
    _FakeReducer.received = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_log_script_replays_requests(tmp_path, fake_reducer):
    log = ReductionLog(str(tmp_path), "my seq", "http://unused:1")
    log.session_start("genie", False, {})
    req = {"sample_run": "1003", "sample_trans": "1001", "can_run": "555-add", "output_prefix": "LARMOR_1003_1D",
           "extra_params": {"add_runs": {"sample": ["1003", "1004"]}}, "job_id": "seqabc"}
    log.submitted("k", "A run 1003", "seqabc", req, ["a note"], ["x.h5"], 1.0)
    log.status("k", "seqabc", "completed", "", ["/x.h5"])
    assert os.path.basename(log.script_path) == "reduction_log_my_seq.py"
    compile(open(log.script_path).read(), log.script_path, "exec")
    out = subprocess.run([sys.executable, log.script_path, "--server", fake_reducer], capture_output=True, text=True,
                         timeout=30)
    assert out.returncode == 0, out.stderr
    [sent] = _FakeReducer.received
    assert sent["sample_run"] == "1003" and sent["can_run"] == "555-add" and "job_id" not in sent
    assert sent["extra_params"] == {"add_runs": {"sample": ["1003", "1004"]}}
    printed = subprocess.run([sys.executable, log.script_path, "--print", "--only", "999"], capture_output=True,
                             text=True, timeout=30)
    assert printed.returncode == 0 and printed.stdout.strip() == ""
    kinds = [e["event"] for e in log.events_since_session()]
    assert kinds == ["session_start", "submitted", "status"]


# ---------------------------------------------------------------- manager

class FakeClient:
    def __init__(self, url):
        self.url = url
        self.submitted = []
        self.status = {}

    def submit(self, payload):
        self.submitted.append(payload)
        self.status[payload["job_id"]] = "queued"
        return {"job_id": payload["job_id"], "status": "queued"}

    def job(self, job_id):
        return {"job_id": job_id, "status": self.status.get(job_id, "queued")}

    def health(self):
        return {"status": "ok", "instrument": "LARMOR"}


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def test_manager_submits_and_detects_output(tmp_path):
    b = sample("B", RunType.SANS_TRANS)
    blk = SampleBlock(b.id)
    seq = build([blk], [b])
    clients = []
    clock = Clock()
    changes, logs = [], []
    mgr = AutoReduceManager(on_change=changes.append, on_log=lambda lvl, txt: logs.append((lvl, txt)),
                            client_factory=lambda url: clients.append(FakeClient(url)) or clients[-1], clock=clock)
    st = settings(output_dir=str(tmp_path / "out"), log_dir=str(tmp_path / "logs"), submit_delay_seconds=20)
    mgr.start_session(seq, st, "genie", simulate=False, document_stem="exp")
    mgr.stop()  # drive tick() by hand
    mgr.record_run(blk.id, {"run_number": "00001234", "mode": "SANS/TRANS"}, ())
    [item] = mgr.items_for_block(blk.id)
    assert item.state == P.READY
    mgr.tick()
    assert clients[-1].submitted == []  # submit delay
    clock.t += 21
    mgr.tick()
    [sent] = clients[-1].submitted
    assert sent["sample_run"] == "1234" and sent["output_dir"] == str(tmp_path / "out")
    assert item.state == P.SUBMITTED
    folder = tmp_path / "out" / "LARMOR_1234"
    folder.mkdir(parents=True)
    out = folder / "LARMOR_1234_1D.h5"
    out.write_bytes(b"x" * 100)
    os.utime(out, (clock.t, clock.t))
    clock.t += 10
    mgr.tick()  # size seen once, job not completed: wait for a stable size
    assert item.state == P.SUBMITTED
    mgr.tick()
    assert item.state == P.COMPLETED and item.output_files == [str(out)]
    script = open(tmp_path / "logs" / "reduction_log_exp.py").read()
    assert "reduce(**{" in script and "'sample_run': '1234'" in script and "completed" in script


def test_manager_failure_and_timeout(tmp_path):
    b = sample("B", RunType.SANS_TRANS)
    blk = SampleBlock(b.id)
    clock = Clock()
    client = FakeClient("")
    mgr = AutoReduceManager(client_factory=lambda url: client, clock=clock)
    st = settings(output_dir=str(tmp_path), timeout_seconds=120)
    mgr.start_session(build([blk], [b]), st, "genie", False, "exp")
    mgr.stop()
    mgr.record_run(blk.id, {"run_number": 1}, ())
    mgr.tick()
    mgr.record_run(blk.id, {"run_number": 2}, ())  # re-measured after submission: a second item
    mgr.tick()
    i1, i2 = mgr.items_for_block(blk.id)
    client.status[i1.job_id] = "failed"
    mgr.tick()
    assert i1.state == P.FAILED
    clock.t += 200
    mgr.tick()
    assert i2.state == P.FAILED and "no output" in i2.message


class ErrorClient(FakeClient):
    def __init__(self, url):
        super().__init__(url)
        self.errors = {}

    def job(self, job_id):
        out = super().job(job_id)
        if job_id in self.errors:
            out["error"] = self.errors[job_id]
        return out


def _one_item_manager(tmp_path, **kw):
    b = sample("B", RunType.SANS_TRANS)
    blk = SampleBlock(b.id)
    clock = Clock()
    client = ErrorClient("")
    mgr = AutoReduceManager(client_factory=lambda url: client, clock=clock)
    mgr.start_session(build([blk], [b]), settings(output_dir=str(tmp_path), **kw), "genie", False, "exp")
    mgr.stop()
    mgr.record_run(blk.id, {"run_number": 1}, ())
    mgr.tick()
    [item] = mgr.items_for_block(blk.id)
    assert item.state == P.SUBMITTED
    return mgr, client, clock, item


def _fail(client, item, error):
    client.status[item.job_id] = "failed"
    client.errors[item.job_id] = error


def test_missing_file_is_retried_automatically(tmp_path):
    mgr, client, clock, item = _one_item_manager(tmp_path, retry_missing_attempts=2, retry_missing_seconds=60)
    for attempt in (1, 2):
        _fail(client, item, "Could not resolve sample run '1'.")
        mgr.tick()
        assert item.state == P.READY and item.attempts == attempt
        clock.t += 30
        mgr.tick()
        assert item.state == P.READY  # still waiting for the retry delay
        clock.t += 31
        mgr.tick()
        assert item.state == P.SUBMITTED and len(client.submitted) == attempt + 1
    _fail(client, item, "Could not resolve sample run '1'.")
    mgr.tick()
    assert item.state == P.FAILED  # attempts exhausted


def test_other_failures_are_not_retried(tmp_path):
    mgr, client, clock, item = _one_item_manager(tmp_path)
    _fail(client, item, "Reduction raised ValueError: bad mask")
    mgr.tick()
    assert item.state == P.FAILED and item.attempts == 0


def test_manual_retry_resubmits_failed(tmp_path):
    mgr, client, clock, item = _one_item_manager(tmp_path, retry_missing_attempts=0)
    _fail(client, item, "Could not resolve sample run '1'.")
    mgr.tick()
    assert item.state == P.FAILED
    assert mgr.retry() == 1
    assert item.state == P.READY
    mgr.tick()
    assert item.state == P.SUBMITTED and len(client.submitted) == 2


def test_manager_dry_run_is_not_sent(tmp_path):
    b = sample("B", RunType.SANS_TRANS)
    blk = SampleBlock(b.id)
    client = FakeClient("")
    logs = []
    mgr = AutoReduceManager(client_factory=lambda url: client, on_log=lambda l, t: logs.append(t), clock=Clock())
    mgr.start_session(build([blk], [b]), settings(output_dir=str(tmp_path)), "mock", True, "exp")
    mgr.stop()
    mgr.record_run(blk.id, {"run_number": 7}, ())
    mgr.tick()
    [item] = mgr.items_for_block(blk.id)
    assert item.state == P.SIMULATED and client.submitted == []
    assert any("would request" in t for t in logs)
    assert not os.path.exists(tmp_path / "reduction_log_exp.py")


def test_manager_restores_when_continuing(tmp_path):
    seq, loop, blk = _loop_seq("add")
    client = FakeClient("")
    clock = Clock()
    st = settings(output_dir=str(tmp_path))
    mgr = AutoReduceManager(client_factory=lambda url: client, clock=clock)
    mgr.start_session(seq, st, "genie", False, "exp")
    mgr.stop()
    mgr.record_run(blk.id, {"run_number": 1}, ((loop.id, 0, 3),))
    mgr.record_run(blk.id, {"run_number": 2}, ((loop.id, 1, 3),))
    # GUI crashes; a new manager continues the run
    mgr2 = AutoReduceManager(client_factory=lambda url: client, clock=clock)
    mgr2.start_session(seq, st, "genie", False, "exp", continuing=True)
    mgr2.stop()
    mgr2.record_run(blk.id, {"run_number": 3}, ((loop.id, 2, 3),))
    mgr2.loop_finished(loop.id, ())
    mgr2.tick()
    [sent] = client.submitted
    assert sent["extra_params"]["add_runs"]["sample"] == ["1", "2", "3"]


def test_manager_swallows_errors():
    mgr = AutoReduceManager()
    mgr.record_run("x", {"run_number": 1}, ())  # no session: ignored
    mgr.loop_finished("x", ())
    mgr.run_finished()
    assert mgr.retry() == 0
