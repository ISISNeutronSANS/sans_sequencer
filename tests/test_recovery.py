"""Unit and characterization tests for sans_sequencer.recovery."""
import os
import subprocess
import sys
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
    WaitBlock,
)
from sans_sequencer.recovery import (
    StartPoint,
    atomic_write_json,
    check_active_run,
    clear_checkpoint,
    clear_document_autosave,
    pid_alive,
    read_checkpoint,
    read_document_autosave,
    resume_point,
    step_index,
    worker_running,
    write_document_autosave,
)


def test_pid_alive_current_process():
    # Must not raise KeyboardInterrupt on Windows or fail on Linux
    assert pid_alive(os.getpid()) is True


def test_pid_alive_nonexistent_process():
    assert pid_alive(999999) is False
    assert pid_alive(None) is False
    assert pid_alive(0) is False


def test_worker_running_detection():
    # Self process is running python
    assert worker_running(os.getpid()) is True
    assert worker_running(999999) is False


def test_start_point_serialization():
    sp = StartPoint("block_42", {"loop_1": 2, "loop_2": 0})
    data = sp.to_dict()
    assert data["block_id"] == "block_42"
    assert data["loop_iterations"] == {"loop_1": 2, "loop_2": 0}

    recovered = StartPoint.from_dict(data)
    assert recovered.block_id == sp.block_id
    assert recovered.loop_iterations == sp.loop_iterations


def test_atomic_write_and_read_checkpoint(temp_recovery_dir):
    checkpoint_data = {
        "format": 1,
        "run_id": "test-run-123",
        "sequence": {
            "schema_version": 7,
            "setup": {"instrument_name": "LARMOR"},
            "samples": [],
            "blocks": [],
        },
        "position": {"block_id": "b1", "loop_iterations": {}},
        "state": "running",
    }
    # Write checkpoint
    atomic_write_json(temp_recovery_dir / "run_checkpoint.json", checkpoint_data)

    loaded = read_checkpoint()
    assert loaded is not None
    assert loaded["run_id"] == "test-run-123"
    assert loaded["state"] == "running"

    clear_checkpoint()
    assert read_checkpoint() is None


def test_check_active_run():
    # When no active run and DAE in SETUP -> OK
    res = check_active_run(None, "SETUP", None)
    assert res.ok is True

    # When expected run matches DAE run number and state is RUNNING -> OK
    active = {"run_number": 12345, "title": "Test Run"}
    res2 = check_active_run(active, "RUNNING", 12345)
    assert res2.ok is True
    assert "12345" in res2.message

    # When expected run does not match DAE run number -> Not OK
    res3 = check_active_run(active, "RUNNING", 99999)
    assert res3.ok is False
