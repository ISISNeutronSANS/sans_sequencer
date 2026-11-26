"""Dialogs for starting part-way through a sequence and for crash recovery."""
from __future__ import annotations

from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import recovery
from ..models import LoopBlock, Sequence
from ..recovery import StartPoint
from .formatting import count_runs, format_setpoints

Describe = Callable[[str], Optional[str]]


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color: palette(mid);")
    return label


def describe_loops(sequence: Sequence, loop_iterations: Dict[str, int], block_id: str) -> str:
    """'outer loop 2/5, inner loop 1/3' for the loops enclosing a step."""
    loops = recovery.enclosing_loops(sequence.blocks, block_id)
    if not loops:
        return ""
    names = ["loop"] if len(loops) == 1 else ["outer loop"] + ["inner loop"] * (len(loops) - 1)
    return ", ".join(
        f"{name} iteration {loop_iterations.get(loop.id, 0) + 1}/{loop.repeat_count}" for name, loop in zip(names, loops)
    )


class StartFromDialog(QDialog):
    """Choose the loop iteration(s) to start a step in (and dry / live when idle)."""

    def __init__(
        self,
        parent,
        sequence: Sequence,
        block_id: str,
        describe: Describe,
        current_iterations: Optional[Dict[str, int]] = None,
        paused_run: bool = False,
        live_available: Tuple[bool, str] = (False, ""),
    ) -> None:
        super().__init__(parent)
        self.sequence = sequence
        self.block_id = block_id
        self.paused_run = paused_run
        self.setWindowTitle("Continue from here" if paused_run else "Start from here")
        current_iterations = current_iterations or {}

        block = next((b for b in (recovery.find_path(sequence.blocks, block_id) or [])[-1:]), None)
        if isinstance(block, LoopBlock):
            what = f"the start of loop “Repeat × {block.repeat_count}”"
        else:
            what = describe(block_id) or "the selected step"
        header = QLabel(f"<b>{'Continue' if paused_run else 'Start'} at:</b> {what}")
        header.setWordWrap(True)

        self._spins: List[Tuple[LoopBlock, QSpinBox]] = []
        form = QFormLayout()
        loops = recovery.enclosing_loops(sequence.blocks, block_id)
        for depth, loop in enumerate(loops):
            spin = QSpinBox()
            spin.setRange(1, loop.repeat_count)
            spin.setValue(min(current_iterations.get(loop.id, 0) + 1, loop.repeat_count))
            spin.setSuffix(f" of {loop.repeat_count}")
            spin.valueChanged.connect(self._update)
            if loop is block:
                label = "Iteration of this loop"
            else:
                label = "Outer loop iteration" if depth == 0 and len(loops) > 1 else (
                    "Loop iteration" if len(loops) == 1 else f"Loop level {depth + 1} iteration")
            form.addRow(label, spin)
            self._spins.append((loop, spin))
        if not loops:
            form.addRow(_note("This step is not inside a loop."))

        self.apply_temperatures = QCheckBox()
        self.apply_temperatures.setChecked(not paused_run)
        self.temperature_note = _note("")
        self.summary = QLabel()
        self.summary.setWordWrap(True)

        self.mode_dry = QRadioButton("Dry run (mock driver, nothing sent to the instrument)")
        self.mode_live = QRadioButton("Live run")
        live_ok, live_tip = live_available
        self.mode_live.setEnabled(live_ok)
        self.mode_live.setToolTip(live_tip)
        self.mode_dry.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.mode_dry)
        group.addButton(self.mode_live)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Continue from here" if paused_run else "Start")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(header)
        layout.addLayout(form)
        layout.addWidget(self.apply_temperatures)
        layout.addWidget(self.temperature_note)
        layout.addWidget(self.summary)
        if not paused_run:
            layout.addWidget(self.mode_dry)
            layout.addWidget(self.mode_live)
        else:
            layout.addWidget(_note(
                "The paused run continues from this point when you press Resume. A DAE run counting in the "
                "current step is ended first (its data is saved)."
            ))
        layout.addWidget(self.buttons)
        self.setMinimumWidth(520)
        self._update()
        self.adjustSize()

    def start_point(self) -> StartPoint:
        return StartPoint(self.block_id, {loop.id: spin.value() - 1 for loop, spin in self._spins})

    def setpoints(self) -> Dict[str, float]:
        return recovery.setpoints_before(self.sequence.blocks, self.start_point())

    def apply_setpoints(self) -> Dict[str, float]:
        return self.setpoints() if self.apply_temperatures.isChecked() else {}

    def mode(self) -> str:
        return "genie" if self.mode_live.isChecked() else "mock"

    def _update(self, *_args) -> None:
        start = self.start_point()
        setpoints = self.setpoints()
        if setpoints:
            self.apply_temperatures.setText("First set the rack temperatures in effect at this point")
            self.apply_temperatures.setEnabled(True)
            self.temperature_note.setText(
                f"{format_setpoints(setpoints)} — set without an equilibration wait, because the Temperature "
                "steps before the start point are skipped."
            )
        else:
            self.apply_temperatures.setText("No Temperature step comes before this point")
            self.apply_temperatures.setEnabled(False)
            self.temperature_note.setText("")
        self.temperature_note.setVisible(bool(setpoints))
        problem = recovery.validate_start(self.sequence.blocks, start)
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(problem is None)
        if problem:
            self.summary.setText(f"<span style='color:#c62828'>Cannot start here: {problem}.</span>")
            return
        before = recovery.runs_before(self.sequence, start)
        total = count_runs(self.sequence)
        self.summary.setText(
            f"{before} run{'s' if before != 1 else ''} before this point will not be measured; "
            f"{max(total - before, 0)} run{'s' if total - before != 1 else ''} from here on."
        )


class RecoveryDialog(QDialog):
    """Offer to continue a run the sequencer was doing when it stopped unexpectedly."""

    RESUME, CHOOSE, OPEN, DISCARD = "resume", "choose", "open", "discard"

    def __init__(
        self,
        parent,
        checkpoint: dict,
        sequence: Sequence,
        start: Optional[StartPoint],
        why: str,
        describe: Describe,
        auto_seconds: Optional[int] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Recover interrupted run")
        self.choice = self.OPEN
        self._remaining = auto_seconds or 0

        mode = "LIVE run" if checkpoint.get("mode") == "genie" else "dry run"
        when = datetime.fromtimestamp(checkpoint.get("updated_at") or checkpoint.get("started_at") or 0)
        state = checkpoint.get("state", "running")
        reason = {
            "interrupted": "the sequencer window closed unexpectedly (crash)",
            "error": f"it stopped with an error: {checkpoint.get('error') or 'unknown'}",
            "running": "the sequencer stopped unexpectedly (crash)",
            "paused": "the sequencer stopped unexpectedly while the run was paused",
        }.get(state, state)
        lines = [
            f"A {mode} on <b>{checkpoint.get('instrument') or '?'}</b> did not finish: {reason}.",
            f"Last saved {when:%d %b %H:%M:%S}"
            + (f" — {checkpoint.get('document_path')}" if checkpoint.get("document_path") else ""),
        ]
        if start is not None:
            loops = describe_loops(sequence, start.loop_iterations, start.block_id)
            lines.append(
                f"<br><b>Continue at:</b> {describe(start.block_id) or 'step'}"
                + (f" ({loops})" if loops else "") + f"<br><i>{why}</i>"
            )
        else:
            lines.append(f"<br><b>Nothing to continue automatically:</b> {why}.")
        active = checkpoint.get("active_run")
        if active and checkpoint.get("mode") == "genie":
            lines.append(
                f"<br>DAE run <b>{active.get('run_number')}</b> (“{active.get('title', '')}”) was counting. "
                "Before continuing, the sequencer checks that it is still running and then lets it reach its "
                "target instead of measuring again."
            )
        text = QLabel("<br>".join(lines))
        text.setWordWrap(True)
        text.setTextFormat(Qt.RichText)

        self.countdown = QLabel()
        self.countdown.setStyleSheet("font-weight: bold; color: #b26a00;")
        self.countdown.setVisible(bool(auto_seconds) and start is not None)

        resume = QPushButton("Continue the run")
        resume.setEnabled(start is not None)
        choose = QPushButton("Choose start point…")
        open_only = QPushButton("Just open the sequence")
        discard = QPushButton("Discard")
        discard.setToolTip("Forget the interrupted run (the sequence is still opened)")
        for button, choice in ((resume, self.RESUME), (choose, self.CHOOSE), (open_only, self.OPEN), (discard, self.DISCARD)):
            button.clicked.connect(lambda _=False, c=choice: self._choose(c))
        resume.setDefault(start is not None)
        box = QDialogButtonBox()
        for button in (resume, choose, open_only, discard):
            box.addButton(button, QDialogButtonBox.ActionRole)

        layout = QVBoxLayout(self)
        layout.addWidget(text)
        layout.addWidget(self.countdown)
        layout.addWidget(box)
        self.resize(620, self.sizeHint().height())

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        if auto_seconds and start is not None:
            self._show_countdown()
            self._timer.start()

    def _show_countdown(self) -> None:
        self.countdown.setText(
            f"Continuing automatically in {self._remaining} s — choose another option to stop this."
        )

    def _tick(self) -> None:
        self._remaining -= 1
        if self._remaining <= 0:
            self._timer.stop()
            self._choose(self.RESUME)
            return
        self._show_countdown()

    def _choose(self, choice: str) -> None:
        self._timer.stop()
        self.choice = choice
        self.accept()

    def reject(self) -> None:
        self._timer.stop()
        self.choice = self.OPEN
        super().reject()


AGAIN, NEXT, CHOOSE, CANCEL = "again", "next", "choose", "cancel"


def ask_after_failed_check(parent: QWidget, message: str, step: str, has_next: bool) -> str:
    """The run that was counting is not running any more: what now?"""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Critical)
    box.setWindowTitle("Interrupted run not found")
    box.setText(f"Cannot simply continue: {message}")
    box.setInformativeText(
        f"Step: {step}\n\n"
        "Measure the step again from the start, count it as finished and continue with the next step, "
        "or choose where to continue.\n\nA live run needs the DAE in SETUP: if another run is counting, "
        "end it on the instrument first."
    )
    again = box.addButton("Measure this step again", QMessageBox.AcceptRole)
    nxt = box.addButton("Continue with the next step", QMessageBox.AcceptRole)
    nxt.setEnabled(has_next)
    choose = box.addButton("Choose start point…", QMessageBox.ActionRole)
    cancel = box.addButton("Do nothing now", QMessageBox.RejectRole)
    box.setDefaultButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    return {again: AGAIN, nxt: NEXT, choose: CHOOSE}.get(clicked, CANCEL)
