"""Subprocess entry point: runs a Sequence against a driver, reacting to control
messages drained from the command queue between (and within) steps.

Live editing
------------
The sequence can be replaced mid-run (UpdateSequence -- sent by the GUI when a
paused run is resumed after edits, or when a sample is marked done). So rather
than iterating a precomputed list of steps, the executor walks the tree
*live*: before choosing each next step it re-reads the current tree by block
id. Within each container (the top level, or one iteration of a loop) it
remembers which child ids it has already executed, and the next child is the
first not-yet-executed one *after* the most recently executed child that still
exists. Consequences:

  * blocks added after the current position run when reached;
  * blocks added *above* the current position are not run in this pass (in a
    loop they run from the next iteration on);
  * deleted blocks are simply never reached; a deleted block that is already
    running finishes its current step (use Skip Step to cut it short);
  * a loop's repeat count is re-read before each iteration;
  * a SampleBlock marked done is skipped (status "done") -- only that step,
    other steps measuring the same sample still run; a run already in
    progress when its step is marked done is not interrupted.

Starting part-way, jumping and crash recovery
---------------------------------------------
RunSequence.start (and JumpTo while paused) names a step plus the iteration
of each enclosing loop. The executor fast-forwards to it: in each container
on the way down, the children before the path are treated as executed, and
each loop on the path starts at the given iteration.

With RunSequence.checkpoint_path the worker rewrites a checkpoint file
(recovery.py) at every step boundary and whenever a DAE run begins or ends.
If the GUI process dies, the worker notices within a second, *leaves any DAE
run counting* (so no beam time is lost), records "interrupted" in the
checkpoint and exits; the restarted GUI then continues from the checkpoint,
adopting the run that is still counting (RunSequence.adopt_run).

With no edits this visits blocks in exactly the order of blocktree.iter_steps,
and leaf blocks become driver calls via scriptgen.block_to_calls -- the same
code script generation uses -- so a live run matches the generated script.
"""
from __future__ import annotations

import multiprocessing
import os
import queue
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import recovery
from ..blocktree import assign_meas_ids
from ..drivers.factory import get_driver
from ..models import Block, InstrumentSetupBlock, LoopBlock, SampleBlock, SampleEnvironmentBlock, Sequence, WaitBlock
from ..recovery import StartPoint
from ..scriptgen import block_to_calls, setup_calls
from ..sequence_io import sequence_to_dict
from .protocol import (
    Abort,
    BlockFinished,
    BlockStarted,
    JumpTo,
    LogMessage,
    LoopFinished,
    Pause,
    Paused,
    Resume,
    RunError,
    RunFinished,
    RunRecorded,
    RunSequence,
    Shutdown,
    SkipLoop,
    SkipStep,
    UpdateSequence,
    WorkerReady,
)

SETUP_BLOCK_ID = "__setup__"
_PAUSE_POLL_INTERVAL_SECONDS = 0.05
_PARENT_CHECK_SECONDS = 1.0


class _Aborted(Exception):
    """Unwinds the recursive executor once an abort has been reported."""


class _Orphaned(Exception):
    """The GUI process has gone: stop issuing commands, leave the DAE as it is."""


class _Jump(Exception):
    """Unwinds to the top so execution restarts at state.jump."""


@dataclass
class _RunState:
    sequence: Sequence
    blocks_by_id: Dict[str, Block] = field(default_factory=dict)
    paused: bool = False
    aborted: bool = False
    orphaned: bool = False
    skip_step: bool = False
    skip_loop_target: Optional[str] = None
    discard_current_run: bool = False
    jump: Optional[JumpTo] = None
    # (loop id, iteration) per active loop, innermost last
    loop_stack: List[Tuple[str, int]] = field(default_factory=list)

    def __post_init__(self) -> None:
        assign_meas_ids(self.sequence.blocks, self.sequence.samples)
        self.reindex()

    def reindex(self) -> None:
        index: Dict[str, Block] = {}

        def walk(blocks: List[Block]) -> None:
            for block in blocks:
                index[block.id] = block
                if isinstance(block, LoopBlock):
                    walk(block.children)

        walk(self.sequence.blocks)
        self.blocks_by_id = index

    def children_of(self, container_id: Optional[str]) -> List[Block]:
        if container_id is None:
            return self.sequence.blocks
        block = self.blocks_by_id.get(container_id)
        return block.children if isinstance(block, LoopBlock) else []

    def loop_info(self) -> Tuple[Tuple[str, int, int], ...]:
        info = []
        for loop_id, iteration in self.loop_stack:
            loop = self.blocks_by_id.get(loop_id)
            count = loop.repeat_count if isinstance(loop, LoopBlock) else iteration + 1
            info.append((loop_id, iteration, count))
        return tuple(info)

    @property
    def stopping(self) -> bool:
        return self.aborted or self.orphaned


class _Checkpoint:
    """The worker's side of recovery.py's run_checkpoint.json."""

    def __init__(self, command: RunSequence, state: _RunState, event_queue) -> None:
        self.path = command.checkpoint_path
        self.events = event_queue
        self.data: Dict[str, Any] = {
            "format": recovery.CHECKPOINT_FORMAT,
            "run_id": command.run_id or str(uuid.uuid4()),
            "state": "running",
            "mode": command.driver_mode,
            "driver_options": {k: v for k, v in command.driver_options.items() if isinstance(v, (str, int, float, bool))},
            "instrument": command.sequence.setup.instrument_name,
            "document_path": command.document_path,
            "started_at": recovery.now(),
            "worker_pid": os.getpid(),
            "gui_pid": os.getppid(),
            "position": dict(command.start.to_dict(), finished=False) if command.start else None,
            "statuses": dict(command.initial_statuses),
            "active_run": dict(command.adopt_run) if command.adopt_run else None,
            "error": "",
        }
        self.set_sequence(state.sequence, write=False)
        self._warned = False

    @property
    def run_id(self) -> str:
        return self.data["run_id"]

    def set_sequence(self, sequence: Sequence, write: bool = True) -> None:
        self.data["sequence"] = sequence_to_dict(sequence)
        if write:
            self.write()

    def update(self, **fields: Any) -> None:
        self.data.update(fields)
        self.write()

    def position(self, block_id: str, loop_info, finished: bool, status: str = "") -> None:
        self.data["position"] = {
            "block_id": block_id,
            "loop_iterations": {loop_id: it for loop_id, it, _n in loop_info},
            "finished": finished,
            "status": status,
        }
        if finished:
            self.data["statuses"][block_id] = status
        self.write()

    def write(self) -> None:
        if not self.path:
            return
        self.data["updated_at"] = recovery.now()
        try:
            recovery.atomic_write_json(self.path, self.data)
        except Exception as exc:  # never let a full disk stop the measurement
            if not self._warned:
                self._warned = True
                self.events.put(LogMessage(f"could not write the recovery checkpoint: {exc}", level="warning"))

    def clear(self) -> None:
        if self.path:
            recovery.remove(self.path)


def main(cmd_queue, event_queue) -> None:
    """Worker process main loop: wait for a RunSequence, run it, repeat."""
    parent = multiprocessing.parent_process()
    parent_alive = parent.is_alive if parent is not None else None
    event_queue.put(WorkerReady())
    while True:
        try:
            command = cmd_queue.get(timeout=_PARENT_CHECK_SECONDS)
        except queue.Empty:
            if parent_alive is not None and not parent_alive():
                return  # the GUI has gone and nothing is running: exit
            continue
        if isinstance(command, Shutdown):
            return
        if isinstance(command, RunSequence):
            if _run(command, cmd_queue, event_queue, parent_alive) == "interrupted":
                return
        # other stray control messages with no active run are ignored


def _run(command: RunSequence, cmd_queue, event_queue, parent_alive: Optional[Callable[[], bool]] = None) -> str:
    state = _RunState(sequence=command.sequence, paused=command.start_paused)
    checkpoint = _Checkpoint(command, state, event_queue)
    try:
        driver = _make_driver(command, event_queue)
    except Exception as exc:
        event_queue.put(RunError(None, f"could not create {command.driver_mode!r} driver: {exc}"))
        event_queue.put(RunFinished({"status": "error", "run_id": checkpoint.run_id}))
        return "error"
    checkpoint.update(state="paused" if state.paused else "running")
    if state.paused:
        event_queue.put(Paused())
    last_parent_check = [0.0]

    def check_parent() -> None:
        if parent_alive is None or state.orphaned:
            return
        t = time.monotonic()
        if t - last_parent_check[0] < _PARENT_CHECK_SECONDS:
            return
        last_parent_check[0] = t
        if not parent_alive():
            state.orphaned = True
            # Leave a counting DAE run alone: the restarted GUI adopts it.
            hook("on_abandon")

    def drain_commands() -> None:
        while True:
            try:
                control = cmd_queue.get_nowait()
            except queue.Empty:
                return
            if isinstance(control, Shutdown):
                # Not consumed here -- leave it for main()'s own blocking
                # get() once this run finishes naturally. Shutdown is a
                # "stop after this run" signal, not a mid-run abort; callers
                # that want to stop an in-progress run should send Abort.
                cmd_queue.put(control)
                return
            _apply_control(control, state, event_queue, checkpoint)
            driver.discard_run = state.discard_current_run

    def hook(name: str, *args) -> None:
        method = getattr(driver, name, None)
        if method is None:
            return
        try:
            method(*args)
        except Exception as exc:  # a failing hook must not kill the run loop
            event_queue.put(LogMessage(f"{name} failed: {exc}", level="error"))

    def should_abort() -> bool:
        drain_commands()
        check_parent()
        if state.paused and not state.stopping:
            hook("on_pause")  # e.g. pause the DAE run that is counting
            checkpoint.update(state="paused")
            while state.paused and not state.stopping:
                time.sleep(_PAUSE_POLL_INTERVAL_SECONDS)
                drain_commands()
                check_parent()
            # aborting / skipping / jumping: the run in this step is about to be
            # ended or aborted straight from PAUSED, so do not resume counting
            if not state.stopping and state.jump is None and not state.skip_step and state.skip_loop_target is None:
                hook("on_resume")
            if not state.stopping:
                checkpoint.update(state="running")
        return state.stopping

    current_run: Dict[str, Any] = {}

    def on_run_change(info: Optional[Dict[str, Any]]) -> None:
        """Driver callback: a DAE run began (info) or ended (None)."""
        if info is not None:
            position = checkpoint.data.get("position") or {}
            info = dict(info, block_id=position.get("block_id"), began_at=info.get("began_at") or recovery.now())
            current_run.clear()
            current_run.update(info=info, loop_info=state.loop_info())
        elif current_run:
            # The run has finished: emit RunRecorded only if its data was saved
            # (not aborted/discarded by Skip or Abort).
            began = current_run.pop("info")
            loop_info = current_run.pop("loop_info", ())
            current_run.clear()
            discarded = state.discard_current_run
            state.discard_current_run = False
            stats = getattr(driver, "last_run_stats", None) or {}
            driver.last_run_stats = None
            if not discarded and began.get("run_number") not in (None, ""):
                # end-of-run values (title as actually set, users, RB, uA.h, ...) for the journal
                began = dict(began, **stats, ended_at=recovery.now())
                plain = {k: v for k, v in began.items() if isinstance(v, (str, int, float, bool, dict, type(None)))}
                event_queue.put(RunRecorded(began.get("block_id"), plain, loop_info))
        checkpoint.update(active_run=info)

    driver.run_listener = on_run_change
    driver.expected_run = dict(command.adopt_run) if command.adopt_run else None

    status = "completed"
    try:
        _Executor(driver, state, should_abort, event_queue, checkpoint, command).run()
    except _Aborted:
        status = "aborted"
    except _Orphaned:
        status = "interrupted"
    except Exception as exc:  # defensive: surface driver/runtime errors to the GUI
        status = "error"
        checkpoint.data["error"] = str(exc)
        event_queue.put(RunError(None, str(exc)))
    if state.orphaned:
        status = "interrupted"
    if status == "interrupted":
        checkpoint.update(state="interrupted")  # driver left as it is, on purpose
    else:
        hook("on_run_finished", status)  # never leave e.g. a DAE run going
        if status == "error":
            checkpoint.update(state="error", active_run=checkpoint.data.get("active_run"))
        else:
            checkpoint.clear()  # completed, or aborted by the user
    event_queue.put(RunFinished({"status": status, "run_id": checkpoint.run_id}))
    return status


def _make_driver(command: RunSequence, event_queue):
    return get_driver(
        command.driver_mode,
        log=lambda text: event_queue.put(LogMessage(text)),
        **command.driver_options,
    )


def _apply_control(control, state: _RunState, event_queue, checkpoint: Optional[_Checkpoint] = None) -> None:
    if isinstance(control, Pause):
        if not state.paused:
            state.paused = True
            event_queue.put(Paused())
    elif isinstance(control, Resume):
        state.paused = False
    elif isinstance(control, Abort):
        state.aborted = True
        if not control.save_data:
            state.discard_current_run = True
    elif isinstance(control, SkipStep):
        state.skip_step = True
        if not control.save_data:
            state.discard_current_run = True
    elif isinstance(control, SkipLoop):
        if state.loop_stack:
            state.skip_loop_target = state.loop_stack[-1][0]
            if not control.save_data:
                state.discard_current_run = True
        else:
            event_queue.put(LogMessage("Skip Loop ignored: no active loop", level="warning"))
    elif isinstance(control, JumpTo):
        problem = recovery.validate_start(state.sequence.blocks, control.start)
        if problem:
            event_queue.put(LogMessage(f"cannot continue from there: {problem}", level="error"))
            return
        state.jump = control
        state.skip_loop_target = None
        event_queue.put(LogMessage("Start point changed: the run continues from the chosen step on resume"))
    elif isinstance(control, UpdateSequence):
        state.sequence = control.sequence
        assign_meas_ids(state.sequence.blocks, state.sequence.samples)
        state.reindex()
        # A loop being skipped may have been deleted; forget the target then.
        if state.skip_loop_target is not None and state.skip_loop_target not in state.blocks_by_id:
            state.skip_loop_target = None
        if checkpoint is not None:
            checkpoint.set_sequence(state.sequence)
        event_queue.put(LogMessage("Sequence updated; continuing from the current position"))
    elif isinstance(control, RunSequence):
        event_queue.put(LogMessage("ignoring RunSequence received mid-run", level="warning"))


def _block_kind(block: Block) -> str:
    if isinstance(block, SampleEnvironmentBlock):
        return "environment"
    if isinstance(block, WaitBlock):
        return "wait"
    if isinstance(block, InstrumentSetupBlock):
        return "instrument"
    return "run"


class _Executor:
    def __init__(self, driver, state: _RunState, should_abort, event_queue, checkpoint: _Checkpoint,
                 command: RunSequence) -> None:
        self.driver = driver
        self.state = state
        self.should_abort = should_abort
        self.events = event_queue
        self.checkpoint = checkpoint
        self.adopt: Optional[Dict[str, Any]] = dict(command.adopt_run) if command.adopt_run else None
        self.start = command.start
        self.apply_setpoints = dict(command.apply_setpoints)
        # fast-forward state (see run_container / run_loop)
        self._ff_path: List[str] = []
        self._ff_iterations: Dict[str, int] = {}

    # Poll handed to driver calls within a step: a pending Skip Step / Skip
    # Loop / jump must cut a long counting wait short too, not just Abort.
    def should_interrupt(self) -> bool:
        stopping = self.should_abort()
        s = self.state
        return stopping or s.skip_step or s.skip_loop_target is not None or s.jump is not None

    def _stop(self, block_id: str, kind: str) -> None:
        """Abort / orphan detected: report and unwind."""
        if self.state.orphaned:
            raise _Orphaned()
        self.events.put(BlockFinished(block_id, "aborted", kind))
        raise _Aborted()

    def _started(self, block_id: str) -> None:
        info = self.state.loop_info()
        self.events.put(BlockStarted(block_id, info))
        self.checkpoint.position(block_id, info, finished=False)

    def _finished(self, block_id: str, status: str, kind: str) -> None:
        self.events.put(BlockFinished(block_id, status, kind))
        self.checkpoint.position(block_id, self.state.loop_info(), finished=True, status=status)

    def run(self) -> None:
        state = self.state
        self.events.put(BlockStarted(SETUP_BLOCK_ID, ()))
        for call in setup_calls(state.sequence.setup):
            # setup is never skippable, only abortable
            getattr(self.driver, call.method)(*call.args, should_abort=self.should_abort)
            if state.stopping:
                self._stop(SETUP_BLOCK_ID, "setup")
        if state.skip_step:
            self.events.put(LogMessage("Skip Step ignored during instrument setup", level="warning"))
            state.skip_step = False
        # Starting part-way skips the Instrument setup step(s) before the start
        # point: apply the one in effect there (while a counting run is taken
        # over after a crash, only record its settings -- the instrument is set).
        self._apply_setup_before(self.start, apply=self.adopt is None)
        self._set_temperatures(self.apply_setpoints, SETUP_BLOCK_ID, "setup")
        self.events.put(BlockFinished(SETUP_BLOCK_ID, "completed", "setup"))

        start = self.start
        while True:
            self._fast_forward_to(start)
            try:
                self.run_container(None)
                return
            except _Jump:
                jump, state.jump = state.jump, None
                state.skip_step = False
                state.skip_loop_target = None
                state.loop_stack.clear()
                start = jump.start
                self.adopt = None
                self.events.put(LogMessage("Continuing from the chosen step"))
                self._apply_setup_before(start, apply=True)
                self._set_temperatures(jump.apply_setpoints, SETUP_BLOCK_ID, "setup")

    def _apply_setup_before(self, start: Optional[StartPoint], apply: bool) -> None:
        if start is None:
            return
        block = recovery.setup_before(self.state.sequence.blocks, start)
        if block is None:
            return
        self.events.put(LogMessage("applying the Instrument setup step in effect at the start point"))
        self.driver.instrument_setup(block.settings(), should_abort=self.should_abort, apply=apply)
        if self.state.stopping:
            self._stop(SETUP_BLOCK_ID, "setup")

    def _set_temperatures(self, setpoints: Dict[str, float], block_id: str, kind: str) -> None:
        if not setpoints:
            return
        self.events.put(LogMessage(
            "setting the rack temperatures in effect at the start point (no equilibration wait): "
            + ", ".join(f"rack {r} {v:g} °C" for r, v in setpoints.items())
        ))
        for rack, value in setpoints.items():
            self.driver.set_temperature(rack, value, should_abort=self.should_abort)
            if self.state.stopping:
                self._stop(block_id, kind)

    def _fast_forward_to(self, start: Optional[StartPoint]) -> None:
        self._ff_path, self._ff_iterations = [], {}
        if start is None:
            return
        path = recovery.find_path(self.state.sequence.blocks, start.block_id)
        if path is None:
            raise RuntimeError("the start step is no longer in the sequence")
        self._ff_path = [b.id for b in path]
        on_path = {b.id for b in path if isinstance(b, LoopBlock)}
        self._ff_iterations = {k: v for k, v in start.loop_iterations.items() if k in on_path}

    # ------------------------------------------------------------ traversal

    def run_container(self, container_id: Optional[str]) -> None:
        executed: List[str] = []
        if self._ff_path:
            target = self._ff_path.pop(0)
            ids = [c.id for c in self.state.children_of(container_id)]
            if target in ids:
                executed = ids[: ids.index(target)]  # treat the steps before the start as done
            else:
                self._ff_path, self._ff_iterations = [], {}
        while True:
            # Blocks while paused, so edits sent on resume are seen below.
            if self.should_abort():
                if self.state.orphaned:
                    raise _Orphaned()
                raise _Aborted()
            if self.state.jump is not None:
                raise _Jump()
            if self.state.skip_loop_target is not None:
                return
            block = _next_child(self.state.children_of(container_id), executed)
            if block is None:
                return
            executed.append(block.id)
            if isinstance(block, LoopBlock):
                self.run_loop(block.id)
            else:
                self._ff_path = []
                self.run_leaf(block)

    def run_loop(self, loop_id: str) -> None:
        self._loop_iterations(loop_id)
        # Reached only when the loop is over (not on abort / jump): lets the GUI
        # reduce the runs added up over its iterations.
        self.events.put(LoopFinished(loop_id, self.state.loop_info()))

    def _loop_iterations(self, loop_id: str) -> None:
        state = self.state
        iteration = self._ff_iterations.pop(loop_id, 0)
        while True:
            loop = state.blocks_by_id.get(loop_id)  # live: may be edited or deleted
            if not isinstance(loop, LoopBlock) or iteration >= loop.repeat_count:
                return
            state.loop_stack.append((loop_id, iteration))
            try:
                self.run_container(loop_id)
            finally:
                state.loop_stack.pop()
            if state.skip_loop_target == loop_id:
                state.skip_loop_target = None
                return
            if state.skip_loop_target is not None:
                return
            iteration += 1

    def run_leaf(self, block: Block) -> None:
        state = self.state
        kind = _block_kind(block)
        if self.adopt is not None and self.adopt.get("block_id") in (block.id, None):
            self._adopt(block, kind)
            return
        if self.adopt is not None:
            # the step whose run was still counting is not the first one reached
            raise RuntimeError(
                f"DAE run {self.adopt.get('run_number')} is still counting but its step was not reached; "
                "end it on the instrument and start again"
            )
        if isinstance(block, SampleBlock):
            sample = state.sequence.samples.get(block.sample_id)
            if sample is None:
                self.events.put(LogMessage("Skipping a step whose sample is no longer in the pool", level="warning"))
                self._finished(block.id, "skipped", kind)
                return
            if block.done:
                self.events.put(LogMessage(f"Skipping {sample.name!r} (rack {sample.rack}): step marked done"))
                self._finished(block.id, "done", kind)
                return

        self._started(block.id)
        status = "completed"
        for call in block_to_calls(block, state.sequence.samples):
            if self.should_abort():
                self._stop(block.id, kind)
            if self._interrupting():
                status = "skipped"
                break
            getattr(self.driver, call.method)(*call.args, should_abort=self.should_interrupt)
            # The driver returns early when interrupted, so re-check before
            # reporting the step as completed.
            if state.stopping:
                self._stop(block.id, kind)
            if self._interrupting():
                status = "skipped"
                break
        state.skip_step = False
        state.discard_current_run = False
        self.driver.discard_run = False
        self._finished(block.id, status, kind)

    def _interrupting(self) -> bool:
        s = self.state
        return s.skip_step or s.skip_loop_target is not None or s.jump is not None

    def _adopt(self, block: Block, kind: str) -> None:
        """Finish the DAE run that kept counting while the sequencer was down."""
        info, self.adopt = self.adopt, None
        self._started(block.id)
        self.checkpoint.update(active_run=dict(info, block_id=block.id))
        self.events.put(LogMessage(
            f"continuing run {info.get('run_number')} ({info.get('title', '')}) that kept counting during the restart"
        ))
        self.driver.adopt_run(info, should_abort=self.should_interrupt)
        if self.state.stopping:
            self._stop(block.id, kind)
        status = "skipped" if self._interrupting() else "completed"
        self.state.skip_step = False
        self.state.discard_current_run = False
        self.driver.discard_run = False
        self._finished(block.id, status, kind)


def _next_child(children: List[Block], executed: List[str]) -> Optional[Block]:
    """First child not yet executed in this pass, after the most recently
    executed child that is still present (or from the top if none is)."""
    done = set(executed)
    positions = {block.id: i for i, block in enumerate(children)}
    start = 0
    for block_id in reversed(executed):
        if block_id in positions:
            start = positions[block_id] + 1
            break
    for block in children[start:]:
        if block.id not in done:
            return block
    return None
