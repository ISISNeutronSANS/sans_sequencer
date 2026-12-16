"""Autoreduction UI: settings dialog, pre-run check and the controller that
connects the sequencer's run events to the AutoReduceManager."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..autoreduce import planner as P
from ..autoreduce.client import ReducerClient, ReducerError
from ..autoreduce.config import (
    DEFAULT_STRATEGY, DIRECT_DEFAULT, DIRECT_RUN, DIRECT_SAMPLE, AutoReduceSettings, BackgroundSpec,
    normalize_run_spec, run_spec_problem)
from ..autoreduce.manager import AutoReduceManager
from ..autoreduce.planner import Planner, PreflightReport
from ..models import RunType, Sequence
from .file_filters import FILTER_OPTIONS, case_insensitive_filter

KNOWN_STRATEGIES = ["standard_1d", "2d_q", "wavelength_overlap", "anisotropic_sectors", "mock_1d", "mock_2d"]
_RED, _AMBER, _GREEN, _BLUE, _GREY = "#c62828", "#e65100", "#2e7d32", "#1565c0", "#8a8a8a"


def check_server(url: str, timeout: float = 3.0) -> Tuple[Optional[Dict[str, Any]], str]:
    try:
        return ReducerClient(url, timeout=timeout).health(), ""
    except ReducerError as exc:
        return None, str(exc)


def _folder_row(edit: QLineEdit, parent: QWidget, title: str, file_filter: Optional[str] = None) -> QWidget:
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(edit, 1)
    button = QPushButton("Browse\u2026")

    def browse() -> None:
        if file_filter:
            path, _ = QFileDialog.getOpenFileName(
                parent, title, edit.text(), case_insensitive_filter(file_filter), options=FILTER_OPTIONS
            )
        else:
            path = QFileDialog.getExistingDirectory(parent, title, edit.text())
        if path:
            edit.setText(path)

    button.clicked.connect(browse)
    layout.addWidget(button)
    return row


# =========================================================================
# settings


class AutoReduceSettingsDialog(QDialog):
    def __init__(self, settings: AutoReduceSettings, sequence: Sequence, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Autoreduction settings")
        self.resize(720, 680)
        self._original = settings
        self._sequence = sequence

        self.enabled = QCheckBox("Request reductions from the SANSAutoReducer while the sequence runs")
        self.enabled.setChecked(settings.enabled)

        # --- reducer
        self.server = QLineEdit(settings.server_url)
        test = QPushButton("Test connection")
        test.clicked.connect(self._test_connection)
        server_row = QWidget()
        sl = QHBoxLayout(server_row)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(self.server, 1)
        sl.addWidget(test)
        self.server_status = QLabel("")
        self.server_status.setWordWrap(True)
        self.strategy = QComboBox()
        self.strategy.setEditable(True)
        self.strategy.addItems(KNOWN_STRATEGIES)
        self.strategy.setCurrentText(settings.strategy or DEFAULT_STRATEGY)
        self.user_file = QLineEdit(settings.user_file)
        self.user_file.setPlaceholderText("blank: the reducer's default user (mask) file")
        self.output_dir = QLineEdit(settings.output_dir)
        self.output_dir.setPlaceholderText("folder the reducer writes to, as the reducer sees it (required)")
        self.local_dir = QLineEdit(settings.local_output_dir)
        self.local_dir.setPlaceholderText("blank: the same path")
        self.log_dir = QLineEdit(settings.log_dir)
        self.log_dir.setPlaceholderText("blank: the output folder (as seen from here)")

        reducer = QGroupBox("Reducer")
        form = QFormLayout(reducer)
        form.addRow("Server URL", server_row)
        form.addRow("", self.server_status)
        form.addRow("Strategy", self.strategy)
        form.addRow("User file", _folder_row(self.user_file, self, "User file", "User files (*.toml *.txt);;All (*)"))
        form.addRow("Output folder", _folder_row(self.output_dir, self, "Reduced data folder"))
        form.addRow("\u2026seen from here", _folder_row(self.local_dir, self, "Reduced data folder on this computer"))
        form.addRow("Reduction log folder", _folder_row(self.log_dir, self, "Reduction log folder"))

        # --- direct beam
        self.direct_source = QComboBox()
        self.direct_source.addItem("Run number (or XXXXXX-add)", DIRECT_RUN)
        self.direct_source.addItem("TRANS run of a sample in this sequence", DIRECT_SAMPLE)
        self.direct_source.addItem("None (no transmission correction; a warning is logged)", DIRECT_DEFAULT)
        self.direct_source.setCurrentIndex(max(0, self.direct_source.findData(settings.direct_beam_source)))
        self.direct_run = QLineEdit(settings.direct_beam_run)
        self.direct_run.setPlaceholderText("e.g. 100461 or 100461-add")
        self.direct_sample = QComboBox()
        seen: Set[str] = set()
        for sample in sequence.samples.values():
            if sample.run_type == RunType.TRANS and sample.sample_uuid not in seen:
                seen.add(sample.sample_uuid)
                self.direct_sample.addItem(sample.name, sample.sample_uuid)
        index = self.direct_sample.findData(settings.direct_beam_sample_uuid)
        if index >= 0:
            self.direct_sample.setCurrentIndex(index)
        direct = QGroupBox("Direct beam (sample and can transmissions)")
        dform = QFormLayout(direct)
        dform.addRow("Source", self.direct_source)
        dform.addRow("Run", self.direct_run)
        dform.addRow("Sample", self.direct_sample)
        self.direct_source.currentIndexChanged.connect(self._update_direct)
        self._update_direct()

        # --- backgrounds not measured in the sequence
        self.backgrounds = QTableWidget(0, 3)
        self.backgrounds.setHorizontalHeaderLabels(["Background name", "Can SANS run", "Can TRANS run"])
        self.backgrounds.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.backgrounds.verticalHeader().setVisible(False)
        self.backgrounds.setSelectionBehavior(QAbstractItemView.SelectRows)
        names = self._external_background_names()
        rows = dict(settings.backgrounds)
        for name in names:
            rows.setdefault(name, BackgroundSpec())
        for name, spec in rows.items():
            self._add_background_row(name, spec.can_sans, spec.can_trans, needed=name in names)
        add = QPushButton("Add")
        add.clicked.connect(lambda: self._add_background_row("", "", ""))
        remove = QPushButton("Remove")
        remove.clicked.connect(self._remove_background_rows)
        bg_buttons = QHBoxLayout()
        bg_buttons.addStretch(1)
        bg_buttons.addWidget(add)
        bg_buttons.addWidget(remove)
        bg = QGroupBox("Cans for backgrounds not measured in this sequence")
        bl = QVBoxLayout(bg)
        hint = QLabel("Backgrounds measured in the sequence are found automatically (by background ID, else name). "
                      "For others give the can runs: a run number, or an added file as XXXXXX-add "
                      "(found as e.g. LARMOR00123456-add.nxs in the reducer's raw data folder). "
                      "Rows in bold are needed by this sequence.")
        hint.setWordWrap(True)
        bl.addWidget(hint)
        bl.addWidget(self.backgrounds)
        bl.addLayout(bg_buttons)

        # --- timing / dry runs
        self.poll = QDoubleSpinBox()
        self.poll.setRange(1, 600)
        self.poll.setSuffix(" s")
        self.poll.setValue(settings.poll_seconds)
        self.delay = QDoubleSpinBox()
        self.delay.setRange(0, 3600)
        self.delay.setSuffix(" s")
        self.delay.setValue(settings.submit_delay_seconds)
        self.delay.setToolTip("Wait this long after a run ends before requesting its reduction (data file saved)")
        self.retry_attempts = QSpinBox()
        self.retry_attempts.setRange(0, 100)
        self.retry_attempts.setSuffix(" times")
        self.retry_attempts.setValue(settings.retry_missing_attempts)
        self.retry_attempts.setToolTip("How often a reduction that failed because a data file was not found is "
                                       "resubmitted automatically (0: never)")
        self.retry_wait = QDoubleSpinBox()
        self.retry_wait.setRange(5, 3600)
        self.retry_wait.setSuffix(" s")
        self.retry_wait.setValue(settings.retry_missing_seconds)
        self.timeout = QDoubleSpinBox()
        self.timeout.setRange(1, 24 * 60)
        self.timeout.setSuffix(" min")
        self.timeout.setValue(settings.timeout_seconds / 60.0)
        self.dry_first = QSpinBox()
        self.dry_first.setRange(1, 99999999)
        self.dry_first.setValue(settings.dry_run_first_run)
        self.dry_submit = QCheckBox("Send dry-run requests to the reducer (use a mock strategy)")
        self.dry_submit.setChecked(settings.submit_dry_runs)
        timing = QGroupBox("Timing and dry runs")
        tform = QFormLayout(timing)
        tform.addRow("Check for output every", self.poll)
        tform.addRow("Submit after run end", self.delay)
        tform.addRow("File not found: retry", self.retry_attempts)
        tform.addRow("File not found: retry every", self.retry_wait)
        tform.addRow("Give up after", self.timeout)
        tform.addRow("Dry runs numbered from", self.dry_first)
        tform.addRow("", self.dry_submit)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.enabled)
        layout.addWidget(reducer)
        layout.addWidget(direct)
        layout.addWidget(bg, 1)
        layout.addWidget(timing)
        layout.addWidget(buttons)
        self.result_settings: Optional[AutoReduceSettings] = None

    # ------------------------------------------------------------ helpers

    def _external_background_names(self) -> List[str]:
        planner = Planner(self._sequence, self._original)
        names: List[str] = []
        for sample in self._sequence.samples.values():
            if sample.background and sample.background not in names:
                in_seq, _ = planner.background_in_sequence(sample.background, sample.background_uuid)
                if not in_seq:
                    names.append(sample.background)
        return names

    def _add_background_row(self, name: str, can_sans: str, can_trans: str, needed: bool = False) -> None:
        row = self.backgrounds.rowCount()
        self.backgrounds.insertRow(row)
        for col, text in enumerate((name, can_sans, can_trans)):
            item = QTableWidgetItem(text)
            if needed and col == 0:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            self.backgrounds.setItem(row, col, item)

    def _remove_background_rows(self) -> None:
        for row in sorted({i.row() for i in self.backgrounds.selectedIndexes()}, reverse=True):
            self.backgrounds.removeRow(row)

    def _update_direct(self) -> None:
        source = self.direct_source.currentData()
        self.direct_run.setEnabled(source == DIRECT_RUN)
        self.direct_sample.setEnabled(source == DIRECT_SAMPLE)

    def _test_connection(self) -> None:
        health, error = check_server(self.server.text().strip())
        if health is None:
            self.server_status.setText(f"<span style='color:{_RED}'>{error}</span>")
            return
        strategies = [str(s) for s in health.get("strategies") or []]
        current = self.strategy.currentText()
        if strategies:
            self.strategy.clear()
            self.strategy.addItems(strategies)
            self.strategy.setCurrentText(current if current in strategies else strategies[0])
        self.server_status.setText(
            f"<span style='color:{_GREEN}'>Connected: instrument {health.get('instrument', '?')}, "
            f"{len(strategies)} strategies, {health.get('active_jobs', 0)} active jobs</span>")

    def _cell(self, row: int, col: int) -> str:
        item = self.backgrounds.item(row, col)
        return item.text().strip() if item is not None else ""

    def _accept(self) -> None:
        problems: List[str] = []
        s = AutoReduceSettings.from_dict(self._original.to_dict())
        s.enabled = self.enabled.isChecked()
        s.server_url = self.server.text().strip()
        s.strategy = self.strategy.currentText().strip() or DEFAULT_STRATEGY
        s.user_file = self.user_file.text().strip()
        s.output_dir = self.output_dir.text().strip()
        s.local_output_dir = self.local_dir.text().strip()
        s.log_dir = self.log_dir.text().strip()
        s.direct_beam_source = self.direct_source.currentData()
        s.direct_beam_run = normalize_run_spec(self.direct_run.text())
        s.direct_beam_sample_uuid = self.direct_sample.currentData() or ""
        if s.direct_beam_source == DIRECT_RUN:
            problem = run_spec_problem(self.direct_run.text(), "Direct beam run", required=False)
            if problem:
                problems.append(problem)
        if s.direct_beam_source == DIRECT_SAMPLE and not s.direct_beam_sample_uuid:
            problems.append("Choose the sample whose TRANS run is the direct beam")
        backgrounds: Dict[str, BackgroundSpec] = {}
        for row in range(self.backgrounds.rowCount()):
            name, can_sans, can_trans = (self._cell(row, c) for c in range(3))
            if not (name or can_sans or can_trans):
                continue
            if not name:
                problems.append(f"Background row {row + 1} has no name")
                continue
            if not can_sans and not can_trans:
                continue  # left blank: still unresolved
            for text, what, required in ((can_sans, "can SANS run", True), (can_trans, "can TRANS run", False)):
                problem = run_spec_problem(text, f"{name}: {what}", required=required)
                if problem:
                    problems.append(problem)
            backgrounds[name] = BackgroundSpec(normalize_run_spec(can_sans), normalize_run_spec(can_trans))
        s.backgrounds = backgrounds
        s.poll_seconds = self.poll.value()
        s.submit_delay_seconds = self.delay.value()
        s.retry_missing_attempts = self.retry_attempts.value()
        s.retry_missing_seconds = self.retry_wait.value()
        s.timeout_seconds = max(60.0, self.timeout.value() * 60.0)
        s.dry_run_first_run = self.dry_first.value()
        s.submit_dry_runs = self.dry_submit.isChecked()
        if s.enabled and not s.output_dir:
            problems.append("Set the output folder of the reduced data")
        if problems:
            QMessageBox.warning(self, "Autoreduction settings", "\n".join(problems))
            return
        o = self._original
        if (s.direct_beam_source, s.direct_beam_run, s.direct_beam_sample_uuid, s.server_url) != (
                o.direct_beam_source, o.direct_beam_run, o.direct_beam_sample_uuid, o.server_url):
            s.direct_beam_confirmed = False
        if ({k: v.to_dict() for k, v in s.backgrounds.items()}, s.server_url, s.user_file) != (
                {k: v.to_dict() for k, v in o.backgrounds.items()}, o.server_url, o.user_file):
            s.default_can_confirmed = False
        self.result_settings = s
        self.accept()


# =========================================================================
# pre-run check


class PreflightDialog(QDialog):
    """Shown before each interactive start while autoreduction is enabled."""

    START_WITH, START_WITHOUT = 1, 2

    def __init__(self, report: PreflightReport, health: Optional[Dict[str, Any]], health_error: str,
                 settings: AutoReduceSettings, instrument: str, simulate: bool, parent=None,
                 open_settings: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Autoreduction check")
        self.resize(820, 560)
        self.choice = 0
        self.wants_settings = False
        layout = QVBoxLayout(self)

        def label(html: str) -> QLabel:
            widget = QLabel(html)
            widget.setWordWrap(True)
            widget.setTextFormat(Qt.RichText)
            layout.addWidget(widget)
            return widget

        mode = "Dry run: requests are only shown" if simulate and not settings.submit_dry_runs else (
            "Dry run: requests ARE sent to the reducer" if simulate else "Live run")
        label(f"<b>{mode}.</b> Reductions are requested as runs end; the sequence never waits for them. "
              f"Output: <tt>{settings.output_dir or '?'}</tt>, strategy <tt>{settings.strategy}</tt>, user file "
              f"<tt>{settings.user_file or 'reducer default'}</tt>.")
        if health is not None:
            reducer_instrument = str(health.get("instrument") or "")
            text = f"<span style='color:{_GREEN}'>Reducer reachable</span> at {settings.server_url} " \
                   f"(instrument {reducer_instrument or '?'})."
            if reducer_instrument and instrument and reducer_instrument.upper() != instrument.upper():
                text += f" <span style='color:{_RED}'>The sequence is for {instrument}!</span>"
            strategies = health.get("strategies") or []
            if strategies and settings.strategy not in strategies:
                text += f" <span style='color:{_RED}'>It has no strategy '{settings.strategy}'.</span>"
            label(text)
        elif not (simulate and not settings.submit_dry_runs):
            label(f"<span style='color:{_AMBER}'>The reducer is not reachable ({health_error}). "
                  "Requests will be retried until it is.</span>")
        for error in report.errors:
            label(f"<span style='color:{_RED}'>\u2716 {error}</span>")
        for warning in report.warnings:
            label(f"<span style='color:{_AMBER}'>\u26a0 {warning}</span>")

        label(f"<b>Direct beam:</b> {report.direct_beam}")
        self.direct_box: Optional[QCheckBox] = None
        if report.needs_direct_confirm:
            self.direct_box = QCheckBox("I have checked the reducer's default direct beam run "
                                        "(default_sample_direct / default_can_direct in its settings)")
            layout.addWidget(self.direct_box)

        table = QTableWidget(len(report.rows), 4)
        table.setHorizontalHeaderLabels(["Sample", "Transmission", "Background / can", "Problem"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        for row, r in enumerate(report.rows):
            values = (f"{r.name} ({r.run_type})", r.transmission, r.background, r.problem)
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col == 3 and text:
                    item.setForeground(QColor(_RED))
                elif col in (1, 2) and text.startswith("none"):
                    item.setForeground(QColor(_AMBER))
                table.setItem(row, col, item)
        layout.addWidget(table, 1)

        self.can_box: Optional[QCheckBox] = None
        if report.needs_can_confirm:
            names = ", ".join(report.default_can_samples)
            self.can_box = QCheckBox(f"I have checked the reducer's default can for samples without a background: "
                                     f"{names}. (No can run is sent for them, so the reducer's own settings apply.) "
                                     "Unticked: these samples are not reduced.")
            self.can_box.setStyleSheet("QCheckBox { spacing: 6px; }")
            layout.addWidget(self.can_box)
        label("Problems shown in the table do not stop the sequence: those samples wait until the runs they need "
              "exist or the settings are corrected (Run \u2192 Retry waiting / failed reductions).")

        buttons = QHBoxLayout()
        if open_settings is not None:
            settings_button = QPushButton("Settings\u2026")
            settings_button.clicked.connect(self._open_settings)
            buttons.addWidget(settings_button)
        buttons.addStretch(1)
        self.start_with = QPushButton("Start with autoreduction")
        self.start_with.setDefault(True)
        self.start_with.clicked.connect(lambda: self._finish(self.START_WITH))
        start_without = QPushButton("Start without")
        start_without.clicked.connect(lambda: self._finish(self.START_WITHOUT))
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        for button in (self.start_with, start_without, cancel):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self._has_errors = bool(report.errors)
        if self.direct_box is not None:
            self.direct_box.toggled.connect(self._update)
        self._update()

    def _update(self) -> None:
        ok = not self._has_errors and (self.direct_box is None or self.direct_box.isChecked())
        self.start_with.setEnabled(ok)
        self.start_with.setToolTip("" if ok else "Fix the errors / confirm the default direct beam first")

    def _open_settings(self) -> None:
        self.wants_settings = True
        self.reject()

    def _finish(self, choice: int) -> None:
        self.choice = choice
        self.accept()

    @property
    def direct_confirmed(self) -> bool:
        return self.direct_box is not None and self.direct_box.isChecked()

    @property
    def can_confirmed(self) -> bool:
        return self.can_box is not None and self.can_box.isChecked()


# =========================================================================
# controller


_STATE_LOOK = {  # state -> (label, colour, priority: higher shows first)
    P.FAILED: ("\u2716 failed", _RED, 9),
    P.BLOCKED: ("\u26a0 needs input", _AMBER, 8),
    P.UNVERIFIED: ("? no output found", _AMBER, 7),
    P.RUNNING: ("\u23f3 reducing", _BLUE, 6),
    P.SUBMITTED: ("\u23f3 submitted", _BLUE, 5),
    P.READY: ("queued", _BLUE, 4),
    P.WAITING: ("waiting", _GREY, 3),
    P.COLLECTING: ("adding runs", _GREY, 2),
    P.SIMULATED: ("dry run", _GREY, 1),
    P.COMPLETED: ("\u2714 reduced", _GREEN, 0),
}


class AutoReduceController(QObject):
    """Owns the manager; lives in the GUI thread (manager callbacks are re-emitted as signals)."""

    _changed = Signal(object)  # set of block ids (from the manager thread)
    _logged = Signal(str, str)
    status_changed = Signal(object)  # set of block ids, in the GUI thread
    log = Signal(str, str)  # text, level

    def __init__(self, sequence_provider: Callable[[], Sequence], document_path: Callable[[], Optional[str]],
                 parent=None, manager: Optional[AutoReduceManager] = None) -> None:
        super().__init__(parent)
        self._sequence = sequence_provider
        self._document_path = document_path
        self._changed.connect(self.status_changed.emit, Qt.QueuedConnection)
        self._logged.connect(lambda text, level: self.log.emit(text, level), Qt.QueuedConnection)
        self.manager = manager or AutoReduceManager(
            on_change=lambda ids: self._changed.emit(set(ids)),
            on_log=lambda level, text: self._logged.emit(text, level),
        )
        self._armed: Optional[Dict[str, Any]] = None  # decided by the pre-run check
        self._told_inactive = False  # "not sent for reduction" logged once per sequence run
        self._parent_widget = parent

    # ------------------------------------------------------------ settings

    def settings(self) -> AutoReduceSettings:
        return AutoReduceSettings.from_dict(self._sequence().autoreduce)

    def store(self, settings: AutoReduceSettings) -> bool:
        """Save the settings into the sequence; True if they changed."""
        data = settings.to_dict()
        sequence = self._sequence()
        if data == sequence.autoreduce:
            return False
        sequence.autoreduce = data
        self.manager.update_settings(settings)
        return True

    def edit_settings(self, parent: QWidget) -> bool:
        dialog = AutoReduceSettingsDialog(self.settings(), self._sequence(), parent)
        if dialog.exec() != QDialog.Accepted or dialog.result_settings is None:
            return False
        changed = self.store(dialog.result_settings)
        if changed:
            retried = self.manager.retry()
            if retried:
                self.log.emit(f"Autoreduction settings changed: {retried} waiting reductions re-checked", "info")
        return changed

    # ------------------------------------------------------------ pre-run

    def preflight(self, mode: str, interactive: bool, parent: QWidget,
                  on_settings_changed: Callable[[], None] = lambda: None) -> Optional[dict]:
        """Extra driver options for the run, or None to cancel the start."""
        self._armed = None
        try:
            settings = self.settings()
        except Exception as exc:  # corrupt settings must not stop a run
            self.log.emit(f"Autoreduction settings unreadable, autoreduction off: {exc}", "error")
            return {}
        if not settings.enabled:
            self.log.emit("Autoreduction is off for this run (not enabled in the autoreduction settings)", "info")
            return {}
        sequence = self._sequence()
        simulate = mode == "mock"

        def check():
            needs_server = not simulate or settings.submit_dry_runs
            health, error = check_server(settings.server_url) if needs_server else (None, "")
            instrument = str((health or {}).get("instrument") or sequence.setup.instrument_name or "")
            return health, error, instrument, Planner(sequence, settings, instrument).preflight()

        health, error, instrument, report = check()
        if interactive:
            while True:
                dialog = PreflightDialog(report, health, error, settings, sequence.setup.instrument_name, simulate,
                                         parent, open_settings=lambda: None)
                dialog.exec()
                if dialog.wants_settings:
                    if self.edit_settings(parent):
                        on_settings_changed()
                    settings = self.settings()
                    if not settings.enabled:
                        return {}
                    health, error, instrument, report = check()
                    continue
                if dialog.choice == 0:
                    return None  # cancelled
                break
            if dialog.choice == PreflightDialog.START_WITHOUT:
                self.log.emit("Autoreduction is off for this run (chosen at the start)", "warning")
                return {}
            if report.needs_direct_confirm:
                settings.direct_beam_confirmed = dialog.direct_confirmed
            if report.needs_can_confirm:
                settings.default_can_confirmed = dialog.can_confirmed
            if self.store(settings):
                on_settings_changed()
        else:
            if report.errors:
                self.log.emit("Autoreduction off for this run: " + "; ".join(report.errors), "warning")
                return {}
            if report.needs_direct_confirm and not settings.direct_beam_confirmed:
                self.log.emit("Autoreduction off for this run: the reducer's default direct beam has not been "
                              "confirmed", "warning")
                return {}
            if report.needs_can_confirm and not settings.default_can_confirmed:
                self.log.emit("Autoreduction: samples without a background will not be reduced (the reducer's "
                              "default can has not been confirmed)", "warning")
        self._armed = {"settings": settings, "simulate": simulate, "instrument": instrument}
        if simulate:
            return {"first_run_number": settings.dry_run_first_run}
        return {}

    # ------------------------------------------------------------ run events

    def run_started(self, mode: str, continuing: bool) -> None:
        armed, self._armed = self._armed, None
        self._told_inactive = False
        if not armed:
            return
        path = self._document_path()
        stem = Path(path).stem if path else "untitled"
        try:
            self.manager.start_session(self._sequence(), armed["settings"], mode, armed["simulate"], stem,
                                       continuing=continuing, instrument=armed["instrument"])
        except Exception as exc:
            self.log.emit(f"Autoreduction could not start: {exc}", "error")

    def run_stopped(self, _status: str = "") -> None:
        self.manager.run_finished()

    def run_recorded(self, block_id, info: dict, loop_info: tuple) -> None:
        if not self.manager.active:
            if not getattr(self, "_told_inactive", False):
                self._told_inactive = True
                self.log.emit(f"Run {info.get('run_number')} not sent for reduction: autoreduction is not active "
                              "for this sequence run (disabled, or 'Start without' chosen at the start)", "info")
            return
        self.manager.update_sequence(self._sequence())
        self.manager.record_run(block_id, info, loop_info)

    def loop_finished(self, loop_id: str, outer_info: tuple) -> None:
        if not self.manager.active:
            return
        self.manager.update_sequence(self._sequence())
        self.manager.loop_finished(loop_id, outer_info)

    def retry(self) -> int:
        self.manager.update_settings(self.settings())
        return self.manager.retry()

    def log_folder(self) -> str:
        log = self.manager.log
        if log is not None:
            return log.folder
        return self.settings().log_folder

    def open_log_folder(self, parent: QWidget) -> None:
        folder = self.log_folder()
        if not folder or not os.path.isdir(folder):
            QMessageBox.information(parent, "Reduction log", "No reduction log folder yet (set the output / log "
                                    "folder in Run \u2192 Autoreduction settings, and run with autoreduction).")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def shutdown(self) -> None:
        self.manager.stop()

    # ------------------------------------------------------------ display

    def describe(self, block_id: str) -> Optional[Tuple[str, str, str]]:
        items = self.manager.items_for_block(block_id)
        if not items:
            return None
        worst = max(items, key=lambda i: _STATE_LOOK.get(i.state, ("", "", -1))[2])
        text, colour, _ = _STATE_LOOK.get(worst.state, (worst.state, _GREY, 0))
        if len(items) > 1:
            done = sum(1 for i in items if i.state == P.COMPLETED)
            text = f"{text} ({done}/{len(items)} reduced)"
        lines = []
        for item in items:
            label, _c, _p = _STATE_LOOK.get(item.state, (item.state, "", 0))
            line = f"{item.label}: {label.strip()}"
            detail = item.message or item.reason
            if detail:
                line += f" \u2014 {detail}"
            if item.output_files:
                line += f"\n    {item.output_files[0]}"
            if item.job_id and item.state in P.ACTIVE_STATES:
                line += f" (job {item.job_id})"
            lines.append(line)
        return text, "Autoreduction\n" + "\n".join(lines), colour
