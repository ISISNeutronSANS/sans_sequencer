"""Run controls + log view. Talks only to ProcessExecutionEngine's Qt signals/commands."""
from __future__ import annotations

import importlib.util
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import recovery
from ..models import Sequence
from ..recovery import StartPoint
from ..worker.runner import SETUP_BLOCK_ID
from ..drivers import instrument_scripts
from ..drivers.genie_common import genie_available, genie_instrument_name
from ..instruments.base import load_profile
from .formatting import count_runs, describe_estimate

# label -> MockDriver sleep_scale (fraction of real counting time actually waited)
DRY_RUN_PACES = [
    ("Instant", 0.0),
    ("1/100 real time", 0.01),
    ("1/10 real time", 0.1),
    ("Real time", 1.0),
]
DEFAULT_PACE_INDEX = 1

_LEVEL_COLOURS = {"warning": QColor("#b26a00"), "error": QColor("#c62828")}


def genie_driver_available() -> bool:
    """The live driver module exists and genie_python is importable."""
    try:
        driver = importlib.util.find_spec("sans_sequencer.drivers.genie") is not None
    except (ImportError, ValueError):
        driver = False
    return driver and genie_available()


class ExecutionPanel(QWidget):
    run_started = Signal(str, bool)  # driver mode, continuing (started part-way / recovered)
    run_stopped = Signal(str)  # final status
    worker_crashed = Signal()  # the worker process died during a run
    block_started = Signal(str, tuple)
    block_finished = Signal(str, str)
    # True once the worker has actually paused (sequence may then be edited),
    # False when resume/abort is requested.
    paused_changed = Signal(bool)

    def __init__(
        self,
        engine,
        sequence_provider: Callable[[], Sequence],
        describe_block: Callable[[str], Optional[str]],
        validate: Callable[[str], Optional[str]],  # mode ("mock" | "genie") -> problem or None
        parent=None,
        document_path: Callable[[], Optional[str]] = lambda: None,
        scripts_path: Callable[[], Optional[str]] = lambda: None,  # InstrumentScripts folder
        # Called before a run starts (mode, interactive): extra driver options,
        # or None to cancel the start (the autoreduction pre-run check).
        preflight: Callable[[str, bool], Optional[dict]] = lambda mode, interactive: {},
        default_dir: Callable[[], str] = lambda: "",  # default folder for saving the run log
    ) -> None:
        super().__init__(parent)
        self._engine = engine
        self._sequence_provider = sequence_provider
        self._describe_block = describe_block
        self._validate = validate
        self._worker_ready = False
        self._running = False
        self._paused = False
        self._mode: Optional[str] = None
        self._in_loop = False
        self._counts: Dict[str, int] = {}
        self._document_path = document_path
        self._scripts_path = scripts_path
        self._preflight = preflight
        self._default_dir = default_dir
        self.last_run_id: Optional[str] = None
        self.current_run_id: Optional[str] = None
        # A worker that dies mid-run (crash) never sends RunFinished: watch for it.
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(1000)
        self._watchdog.timeout.connect(self._check_worker)

        self.dry_run_button = QPushButton("\u25b6 Dry run")
        self.dry_run_button.setToolTip("Run the sequence against the mock driver: nothing is sent to the instrument")
        self.dry_run_button.clicked.connect(lambda: self.start_run("mock"))
        self.pace = QComboBox()
        for label, _scale in DRY_RUN_PACES:
            self.pace.addItem(label)
        self.pace.setCurrentIndex(DEFAULT_PACE_INDEX)
        self.pace.setToolTip("How fast the dry run simulates counting time (\u00b5A\u00b7h are simulated as 1 s each)")

        self.live_button = QPushButton("\u25b6 Live run\u2026")
        self.live_button.clicked.connect(lambda: self.start_run("genie"))

        self.pause_button = QPushButton("Pause")
        self.pause_button.setToolTip(
            "Pause the run. While paused you can add, remove and reorder steps and edit samples; "
            "the changes are applied when you resume."
        )
        self.pause_button.clicked.connect(self._toggle_pause)
        self.skip_step_button = QPushButton("Skip step")
        self.skip_step_button.setToolTip(
            "Stop the current step and continue with the next one (asks whether to save or discard data)"
        )
        self.skip_step_button.clicked.connect(self._skip_step)
        self.skip_loop_button = QPushButton("Skip loop")
        self.skip_loop_button.setToolTip(
            "Stop the remaining iterations of the innermost active loop (asks whether to save or discard data)"
        )
        self.skip_loop_button.clicked.connect(self._skip_loop)
        self.abort_button = QPushButton("Abort")
        self.abort_button.setToolTip(
            "Stop the sequence (asks whether to save or discard data from the current run)"
        )
        self.abort_button.setStyleSheet("QPushButton:enabled { color: #c62828; font-weight: bold; }")
        self.abort_button.clicked.connect(self._abort)

        controls = QHBoxLayout()
        controls.addWidget(self.dry_run_button)
        controls.addWidget(self.pace)
        controls.addWidget(self.live_button)
        controls.addSpacing(16)
        controls.addWidget(self.pause_button)
        controls.addWidget(self.skip_step_button)
        controls.addWidget(self.skip_loop_button)
        controls.addWidget(self.abort_button)
        controls.addStretch(1)

        self.status_label = QLabel("Starting worker process\u2026")
        font = self.status_label.font()
        font.setBold(True)
        self.status_label.setFont(font)
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setFormat("%v / %m runs")
        self.progress.setMaximumWidth(260)
        status_row = QHBoxLayout()
        status_row.addWidget(self.status_label, 1)
        status_row.addWidget(self.progress)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(20000)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.Monospace)
        self.log_view.setFont(mono)

        self.clear_log_button = QPushButton("Clear log")
        self.clear_log_button.clicked.connect(self.log_view.clear)
        self.save_log_button = QPushButton("Save log\u2026")
        self.save_log_button.clicked.connect(self._save_log)
        log_buttons = QHBoxLayout()
        log_buttons.addStretch(1)
        log_buttons.addWidget(self.clear_log_button)
        log_buttons.addWidget(self.save_log_button)

        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addLayout(status_row)
        layout.addWidget(self.log_view, 1)
        layout.addLayout(log_buttons)

        engine.worker_ready.connect(self._on_worker_ready)
        engine.block_started.connect(self._on_block_started)
        engine.block_finished.connect(self._on_block_finished)
        engine.paused.connect(self._on_paused)
        engine.log_message.connect(self.append_log)
        engine.run_finished.connect(self._on_run_finished)
        engine.run_error.connect(self._on_run_error)
        self._update_buttons()

    # -------------------------------------------------------------- properties

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def worker_ready(self) -> bool:
        return self._worker_ready

    @property
    def mode(self) -> Optional[str]:
        return self._mode

    # ----------------------------------------------------------------- running

    def start_run(
        self,
        mode: str,
        confirm: bool = True,
        start: Optional[StartPoint] = None,
        apply_setpoints: Optional[dict] = None,
        adopt_run: Optional[dict] = None,
        start_paused: bool = False,
        initial_statuses: Optional[dict] = None,
        note: str = "",
    ) -> bool:
        """Start a run, optionally part-way (`start`) or continuing after a crash
        (`adopt_run`: the DAE run still counting for the step at `start`)."""
        if self._running or not self._worker_ready:
            return False
        problem = self._validate(mode)
        sequence = self._sequence_provider()
        if not problem and start is not None:
            problem = recovery.validate_start(sequence.blocks, start)
            problem = f"Cannot start there: {problem}." if problem else None
        if problem:
            QMessageBox.warning(self, "Cannot run sequence", problem)
            return False
        options: dict = {}
        if mode == "mock":
            options["sleep_scale"] = DRY_RUN_PACES[self.pace.currentIndex()][1]
        else:
            options["instrument"] = sequence.setup.instrument_name
            options["scripts_path"] = self._scripts_path() or ""
            if confirm and not self._confirm_live(sequence, start, adopt_run):
                return False
        extra = self._preflight(mode, confirm)
        if extra is None:
            return False
        options.update(extra)

        self._running = True
        self._paused = False
        self._mode = mode
        self._in_loop = False
        self._counts = {"completed": 0, "skipped": 0, "aborted": 0}
        self.current_run_id = str(uuid.uuid4())
        total = count_runs(sequence)
        before = recovery.runs_before(sequence, start)
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(min(before, max(total, 1)))
        label = "DRY RUN" if mode == "mock" else "LIVE RUN"
        where = ""
        if start is not None:
            where = f", from step {self._describe_block(start.block_id) or '?'}"
            if before:
                where += f" ({before} earlier run{'s' if before != 1 else ''} not measured)"
        self.append_log(f"=== {label} started{where}: {describe_estimate(sequence)} ===", "info")
        if note:
            self.append_log(note, "warning")
        self.status_label.setText(f"{label}: starting\u2026")
        self._update_buttons()
        self.run_started.emit(mode, start is not None)
        self._engine.run_sequence(
            sequence, mode, options,
            start=start,
            apply_setpoints=dict(apply_setpoints or {}),
            adopt_run=dict(adopt_run) if adopt_run else None,
            start_paused=start_paused,
            checkpoint_path=str(recovery.checkpoint_path()),
            document_path=self._document_path(),
            initial_statuses=dict(initial_statuses or {}),
            run_id=self.current_run_id,
        )
        if hasattr(self._engine, "is_alive"):
            self._watchdog.start()
        return True

    def jump_to(self, start: StartPoint, apply_setpoints: Optional[dict] = None) -> None:
        """While paused: continue from another step / loop iteration on resume."""
        if not (self._running and self._paused):
            return
        self.push_sequence_update()
        self._engine.jump_to(start, apply_setpoints)
        self.append_log(f"Will continue from {self._describe_block(start.block_id) or 'the chosen step'} on resume", "warning")

    def _check_worker(self) -> None:
        if not self._running:
            self._watchdog.stop()
            return
        if getattr(self._engine, "is_alive", True):
            return
        self._watchdog.stop()
        code = getattr(self._engine, "exitcode", None)
        self.append_log(f"ERROR: the worker process stopped unexpectedly (exit code {code})", "error")
        self._worker_ready = False
        self._on_run_finished({"status": "crashed"})
        self.status_label.setText("Worker process crashed \u2014 restarting it\u2026")
        self.worker_crashed.emit()

    def _confirm_live(self, sequence: Sequence, start: Optional[StartPoint] = None,
                      adopt_run: Optional[dict] = None) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Start live run")
        where = ""
        if start is not None:
            where = f"<br>Starting at: <b>{self._describe_block(start.block_id) or 'selected step'}</b>"
        if adopt_run:
            where += (f"<br>DAE run {adopt_run.get('run_number')} (still counting) is continued to its target "
                      "and ended first.")
        box.setText(
            f"This will drive <b>{sequence.setup.instrument_name}</b> through genie_python.<br>"
            f"{describe_estimate(sequence)}{where}"
        )
        box.setInformativeText(
            "The DAE must be in SETUP. Each run is set up by the instrument scripts' do_sans() / do_trans() "
            "(DAE mode, monitors, aperture, sample position, thickness) and then counted; pausing the "
            "sequence pauses the DAE run, and Skip/Abort ask whether to save the data so far (end run) "
            "or discard it (abort run).\n\n"
            "Make sure the sample environment and sample changer are ready. Start the live run now?"
        )
        start = box.addButton("Start live run", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec()
        return box.clickedButton() is start

    def _toggle_pause(self) -> None:
        if not self._running:
            return
        if self._paused:
            problem = self._validate(self._mode or "mock")
            if problem:
                QMessageBox.warning(self, "Cannot resume with this sequence", problem)
                return
            self.push_sequence_update()
            self._engine.resume()
            self._paused = False
            self.paused_changed.emit(False)
            self.append_log("Resume requested", "info")
            self.status_label.setText(self._status_prefix() + "resuming\u2026")
        else:
            self._engine.pause()
            self.append_log("Pause requested (takes effect at the next safe point)", "info")
            self.status_label.setText(self._status_prefix() + "pausing\u2026")
        self._update_buttons()

    def push_sequence_update(self) -> None:
        """Send the current (possibly edited) sequence to the running worker."""
        if not self._running:
            return
        sequence = self._sequence_provider()
        self._engine.update_sequence(sequence)
        # Runs already finished + runs still in the edited sequence is only an
        # approximation (loops partly done), so never let the bar shrink below
        # what has been completed.
        self.progress.setMaximum(max(self.progress.value(), count_runs(sequence), 1))

    def _ask_save_data(self, title: str, text: str) -> Optional[bool]:
        """Ask whether to save data from the current run: True=end (save), False=abort (discard), None=cancel."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(title)
        box.setText(text)
        box.setInformativeText(
            "Yes ends data collection so the data collected so far is saved.\n"
            "No aborts data collection so the data is discarded and not saved."
        )
        save_btn = box.addButton("Yes \u2014 save data (end run)", QMessageBox.YesRole)
        discard_btn = box.addButton("No \u2014 discard data (abort run)", QMessageBox.NoRole)
        cancel_btn = box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(cancel_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save_btn:
            return True
        if clicked is discard_btn:
            return False
        return None

    def _skip_step(self) -> None:
        if not self._running:
            return
        save_data = self._ask_save_data(
            "Skip step",
            "Skip the current step? Should the data collected so far be saved?",
        )
        if save_data is None:
            return
        self._engine.skip_step(save_data=save_data)
        detail = "saving data / ending run" if save_data else "discarding data / aborting run"
        self.append_log(f"Skip step requested ({detail})", "warning")

    def _skip_loop(self) -> None:
        if not self._running:
            return
        save_data = self._ask_save_data(
            "Skip loop",
            "Skip the remaining iterations of the current loop? Should the data collected so far be saved?",
        )
        if save_data is None:
            return
        self._engine.skip_loop(save_data=save_data)
        detail = "saving data / ending run" if save_data else "discarding data / aborting run"
        self.append_log(f"Skip loop requested ({detail})", "warning")

    def _abort(self) -> None:
        if not self._running:
            return
        save_data = self._ask_save_data(
            "Abort run",
            "Abort the sequence and stop issuing further commands? Should the data collected so far be saved?",
        )
        if save_data is None:
            return
        self._engine.abort(save_data=save_data)
        if self._paused:
            self._engine.resume()  # let the worker leave its pause loop and notice the abort
            self._paused = False
            self.paused_changed.emit(False)
        detail = "saving data / ending run" if save_data else "discarding data / aborting run"
        self.append_log(f"Abort requested ({detail})", "error")
        self.status_label.setText(self._status_prefix() + "aborting\u2026")

    def abort_for_shutdown(self) -> None:
        if self._running:
            self._engine.abort()
            self._engine.resume()

    # ------------------------------------------------------------ engine events

    def _status_prefix(self) -> str:
        return "DRY RUN: " if self._mode == "mock" else "LIVE RUN: "

    def _on_worker_ready(self) -> None:
        self._worker_ready = True
        self.status_label.setText("Idle")
        self.append_log("Worker process ready", "info")
        self._update_buttons()

    def _on_block_started(self, block_id: str, loop_info: tuple) -> None:
        self.block_started.emit(block_id, loop_info)
        self._in_loop = bool(loop_info)
        if block_id == SETUP_BLOCK_ID:
            text = "instrument setup"
        else:
            text = self._describe_block(block_id) or "step"
            if loop_info:
                loops = ", ".join(f"loop {i + 1}/{n}" for _id, i, n in loop_info)
                text += f"  ({loops})"
        if not self._paused:
            self.status_label.setText(self._status_prefix() + text)
        self._update_buttons()

    def _on_block_finished(self, block_id: str, status: str, kind: str = "run") -> None:
        self.block_finished.emit(block_id, status)
        if kind != "run":
            return
        self._counts[status] = self._counts.get(status, 0) + 1
        if status != "done":  # runs of done samples were never counted in the total
            self.progress.setValue(min(self.progress.value() + 1, self.progress.maximum()))

    def _on_paused(self) -> None:
        self._paused = True
        self.status_label.setText(self._status_prefix() + "PAUSED \u2014 sequence can be edited")
        self.append_log("Paused: the sequence can now be edited; changes apply on resume", "warning")
        self._update_buttons()
        self.paused_changed.emit(True)

    def _on_run_finished(self, summary: dict) -> None:
        if not self._running:
            return  # e.g. the RunFinished of a worker already reported as crashed
        self._watchdog.stop()
        self.last_run_id = summary.get("run_id")
        status = summary.get("status", "unknown")
        counts = ", ".join(f"{v} {k}" for k, v in self._counts.items() if v)
        self.append_log(f"=== Run finished: {status}{(' (' + counts + ')') if counts else ''} ===",
                        "error" if status in ("aborted", "error", "crashed", "interrupted") else "info")
        if status == "error":
            self.append_log("The run can be continued from where it stopped: File \u2192 Recover interrupted run\u2026",
                            "warning")
        self.status_label.setText(f"Finished: {status}")
        if status == "completed":
            self.progress.setValue(self.progress.maximum())
        self._running = False
        was_paused, self._paused = self._paused, False
        self._in_loop = False
        self._update_buttons()
        if was_paused:
            self.paused_changed.emit(False)
        self.run_stopped.emit(status)

    def _on_run_error(self, block_id, message: str) -> None:
        self.append_log(f"ERROR: {message}", "error")

    # ---------------------------------------------------------------- logging

    def append_log(self, text: str, level: str = "info") -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        cursor = self.log_view.textCursor()
        cursor.movePosition(QTextCursor.End)
        fmt = QTextCharFormat()
        if level in _LEVEL_COLOURS:
            fmt.setForeground(_LEVEL_COLOURS[level])
        if not self.log_view.document().isEmpty():
            cursor.insertBlock()
        cursor.insertText(f"{stamp}  {text}", fmt)
        self.log_view.setTextCursor(cursor)
        self.log_view.ensureCursorVisible()

    def _save_log(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save run log",
            str(Path(self._default_dir() or ".") / f"sans_run_{datetime.now():%Y%m%d_%H%M%S}.log"),
            "Log files (*.log *.txt)",
        )
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log_view.toPlainText() + "\n")

    def live_status(self):
        return self._live_status()

    def _live_status(self):
        if not genie_driver_available():
            return False, "genie_python is not installed in this Python environment (activate the 'genie' conda env)"
        instrument = self._sequence_provider().setup.instrument_name
        name = genie_instrument_name(instrument)
        if not name:
            return False, f"No live genie_python connection is configured for {instrument or 'this instrument'}"
        profile = load_profile(instrument)
        problem = instrument_scripts.check(self._scripts_path(), profile.scripts_module if profile else "")
        if problem:
            return False, f"Live runs use the ISIS instrument scripts, but {problem}"
        return True, f"Run on {name} via genie_python (asks for confirmation)"

    def refresh_live_availability(self) -> None:
        self._update_buttons()

    def _update_buttons(self) -> None:
        idle = self._worker_ready and not self._running
        self.dry_run_button.setEnabled(idle)
        self.pace.setEnabled(idle)
        live_ok, live_tip = self._live_status()
        self.live_button.setEnabled(idle and live_ok)
        self.live_button.setToolTip(live_tip)
        self.pause_button.setEnabled(self._running)
        self.pause_button.setText("Resume" if self._paused else "Pause")
        self.skip_step_button.setEnabled(self._running)
        self.skip_loop_button.setEnabled(self._running and self._in_loop)
        self.abort_button.setEnabled(self._running)