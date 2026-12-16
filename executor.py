"""GUI-side process execution engine.

Live execution runs in a separate OS process (sans_sequencer.worker.runner),
not a QThread in the GUI process, so a GUI crash/hang cannot interrupt an
in-progress instrument run and vice versa. This module owns that child
process and bridges its IPC events onto ordinary Qt signals so the rest of
the UI never touches multiprocessing directly.
"""
from __future__ import annotations

import multiprocessing
from queue import Empty
from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal

from .models import Sequence
from .worker import protocol
from .worker.runner import main as worker_main

_PUMP_POLL_TIMEOUT_SECONDS = 0.2

# Always spawn (never fork): forking a multi-threaded Qt process can deadlock
# the child, and spawn is what Windows instrument PCs use anyway.
_MP = multiprocessing.get_context("spawn")


class _EventPump(QThread):
    """Blocks on the event queue in its own thread and re-emits each item as
    a Qt signal, which Qt automatically delivers on the receiver's thread
    (the GUI thread, since ProcessExecutionEngine is constructed there).
    """

    event_received = Signal(object)

    def __init__(self, event_queue) -> None:
        super().__init__()
        self._event_queue = event_queue
        self._stop_requested = False

    def run(self) -> None:
        while not self._stop_requested:
            try:
                event = self._event_queue.get(timeout=_PUMP_POLL_TIMEOUT_SECONDS)
            except Empty:
                continue
            self.event_received.emit(event)

    def request_stop(self) -> None:
        self._stop_requested = True


class ProcessExecutionEngine(QObject):
    worker_ready = Signal()
    block_started = Signal(str, tuple)  # block_id, loop_info
    block_finished = Signal(str, str, str)  # block_id, status, kind
    paused = Signal()
    log_message = Signal(str, str)  # text, level
    run_finished = Signal(dict)
    run_error = Signal(object, str)  # block_id (str or None), message
    run_recorded = Signal(object, dict, tuple)  # block_id, run info (run_number, title, mode...), loop_info
    loop_finished = Signal(str, tuple)  # loop id, loop_info of the loops around it

    def __init__(self) -> None:
        super().__init__()
        self._cmd_queue = _MP.Queue()
        self._event_queue = _MP.Queue()
        self._process: Optional[multiprocessing.process.BaseProcess] = None
        self._pump: Optional[_EventPump] = None

    def start(self) -> None:
        if self._process is not None:
            raise RuntimeError("ProcessExecutionEngine already started")
        self._process = _MP.Process(
            target=worker_main,
            args=(self._cmd_queue, self._event_queue),
            daemon=False,  # must survive a GUI crash, not be killed with it
        )
        self._process.start()

        self._pump = _EventPump(self._event_queue)
        self._pump.event_received.connect(self._dispatch_event)
        self._pump.start()

    def restart(self) -> None:
        """Replace a worker process that has died (crash recovery)."""
        if self._pump is not None:
            self._pump.request_stop()
            self._pump.wait(2000)
            self._pump = None
        if self._process is not None:
            if self._process.is_alive():
                self._process.terminate()
            self._process.join(timeout=2.0)
            self._process = None
        # fresh queues: the old ones may hold commands for the dead worker
        self._cmd_queue = _MP.Queue()
        self._event_queue = _MP.Queue()
        self.start()

    @property
    def exitcode(self) -> Optional[int]:
        return None if self._process is None else self._process.exitcode

    def shutdown(self, timeout_seconds: float = 5.0) -> None:
        self._cmd_queue.put(protocol.Shutdown())
        if self._pump is not None:
            self._pump.request_stop()
            self._pump.wait(int(timeout_seconds * 1000))
            self._pump = None
        if self._process is not None:
            self._process.join(timeout=timeout_seconds)
            self._process = None

    # --- commands the UI's run controls call ---

    def run_sequence(
        self, sequence: Sequence, driver_mode: str, driver_options: Optional[dict] = None, **options
    ) -> None:
        """options: the optional RunSequence fields (start, adopt_run, checkpoint_path, ...)."""
        self._cmd_queue.put(protocol.RunSequence(sequence, driver_mode, dict(driver_options or {}), **options))

    def jump_to(self, start, apply_setpoints: Optional[dict] = None) -> None:
        self._cmd_queue.put(protocol.JumpTo(start, dict(apply_setpoints or {})))

    def update_sequence(self, sequence: Sequence) -> None:
        """Hand the worker an edited copy of the sequence to continue with."""
        self._cmd_queue.put(protocol.UpdateSequence(sequence))

    @property
    def is_alive(self) -> bool:
        return self._process is not None and self._process.is_alive()

    def pause(self) -> None:
        self._cmd_queue.put(protocol.Pause())

    def resume(self) -> None:
        self._cmd_queue.put(protocol.Resume())

    def abort(self, save_data: bool = True) -> None:
        self._cmd_queue.put(protocol.Abort(save_data=save_data))

    def skip_step(self, save_data: bool = True) -> None:
        self._cmd_queue.put(protocol.SkipStep(save_data=save_data))

    def skip_loop(self, save_data: bool = True) -> None:
        self._cmd_queue.put(protocol.SkipLoop(save_data=save_data))

    # --- IPC event -> Qt signal bridging ---

    def _dispatch_event(self, event) -> None:
        if isinstance(event, protocol.WorkerReady):
            self.worker_ready.emit()
        elif isinstance(event, protocol.BlockStarted):
            self.block_started.emit(event.block_id, event.loop_info)
        elif isinstance(event, protocol.BlockFinished):
            self.block_finished.emit(event.block_id, event.status, event.kind)
        elif isinstance(event, protocol.Paused):
            self.paused.emit()
        elif isinstance(event, protocol.LogMessage):
            self.log_message.emit(event.text, event.level)
        elif isinstance(event, protocol.RunFinished):
            self.run_finished.emit(event.summary)
        elif isinstance(event, protocol.RunError):
            self.run_error.emit(event.block_id, event.message)
        elif isinstance(event, protocol.RunRecorded):
            self.run_recorded.emit(event.block_id, dict(event.info), tuple(event.loop_info))
        elif isinstance(event, protocol.LoopFinished):
            self.loop_finished.emit(event.loop_id, tuple(event.loop_info))
        else:
            raise TypeError(f"unhandled worker event type: {type(event)!r}")
