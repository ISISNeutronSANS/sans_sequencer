"""IPC message types exchanged between the GUI process and the worker process.

All of these must be picklable (plain dataclasses over plain data only) since
they cross a multiprocessing.Queue.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from ..models import Sequence
from ..recovery import StartPoint

# --- GUI -> worker ---


@dataclass(frozen=True)
class RunSequence:
    sequence: Sequence
    driver_mode: str  # "mock" or "genie"
    # Extra keyword arguments for drivers.factory.get_driver, e.g.
    # {"sleep_scale": 0.01} to pace a mock dry-run visibly in the UI.
    driver_options: Dict[str, Any] = field(default_factory=dict)
    # --- starting part-way / recovering after a crash ---
    # Start at this step (and these loop iterations) instead of the top.
    start: Optional[StartPoint] = None
    # Rack setpoints to set (no equilibration wait) before the first step.
    apply_setpoints: Dict[str, float] = field(default_factory=dict)
    # A DAE run that is still counting from before a crash: the step at
    # `start` waits for it to reach its target and ends it, instead of
    # measuring again. Keys: run_number, title, mode, duration {value, unit}.
    adopt_run: Optional[Dict[str, Any]] = None
    start_paused: bool = False
    # Checkpoint file the worker keeps up to date (None: no checkpoint).
    checkpoint_path: Optional[str] = None
    document_path: Optional[str] = None  # sequence file name, for the checkpoint
    initial_statuses: Dict[str, str] = field(default_factory=dict)  # step statuses carried over
    run_id: Optional[str] = None  # identifies the run in the checkpoint / autosave


@dataclass(frozen=True)
class UpdateSequence:
    """Replace the sequence being run (sent on resume after editing while
    paused, or whenever a sample's "done" flag changes mid-run). The worker
    continues from its current position in the new tree; matching is by
    block id, so unchanged blocks keep their place."""

    sequence: Sequence


@dataclass(frozen=True)
class Pause:
    pass


@dataclass(frozen=True)
class Resume:
    pass


@dataclass(frozen=True)
class Abort:
    save_data: bool = True


@dataclass(frozen=True)
class SkipStep:
    save_data: bool = True


@dataclass(frozen=True)
class SkipLoop:
    save_data: bool = True


@dataclass(frozen=True)
class JumpTo:
    """Continue from another step / loop iteration (sent while paused).
    A run counting in the current step is ended (data saved)."""

    start: StartPoint
    apply_setpoints: Dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Shutdown:
    pass


# --- worker -> GUI ---


@dataclass(frozen=True)
class WorkerReady:
    pass


# loop_info: one (loop_block_id, iteration_index, repeat_count) tuple per
# nesting level, innermost last -- enough for the UI to render e.g.
# "Loop iteration 2/5" without needing the LoopBlock object itself.
LoopInfo = Tuple[Tuple[str, int, int], ...]


@dataclass(frozen=True)
class BlockStarted:
    block_id: str
    loop_info: LoopInfo


@dataclass(frozen=True)
class BlockFinished:
    block_id: str
    status: str  # "completed" | "skipped" | "aborted" | "done" (sample marked done, not run) | "interrupted"
    kind: str = "run"  # "run" | "environment" | "wait" | "setup"


@dataclass(frozen=True)
class Paused:
    pass


@dataclass(frozen=True)
class LogMessage:
    text: str
    level: str = "info"


@dataclass(frozen=True)
class RunFinished:
    summary: Dict[str, Any]


@dataclass(frozen=True)
class RunError:
    block_id: Optional[str]
    message: str


@dataclass(frozen=True)
class RunRecorded:
    """A DAE run has ended (its data is saved): used to trigger autoreduction.

    `info` is what the driver reported when the run began (run_number, title,
    mode, dae_mode, duration); `loop_info` the loop iterations it ran in."""

    block_id: Optional[str]
    info: Dict[str, Any]
    loop_info: LoopInfo


@dataclass(frozen=True)
class LoopFinished:
    """A loop has run its last iteration (or was skipped / its outer loop was).
    `loop_info` are the iterations of the loops *around* it."""

    loop_id: str
    loop_info: LoopInfo
