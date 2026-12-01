"""Small dialogs to create / edit Temperature, Wait and Instrument setup steps."""
from __future__ import annotations

import ast
from typing import Dict, List, Optional, Sequence, Tuple

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..models import DEFAULT_RACKS, SAMPLE_GEOMETRIES, Duration, DurationUnit, InstrumentSetupBlock

# Waits are wall-clock only: a uamp-hour "wait" would depend on beam current.
_WAIT_UNITS = [(DurationUnit.MINUTES, "min"), (DurationUnit.SECONDS, "s")]
_DEFAULT_TEMPERATURE_RANGE = (-273.0, 1000.0)


class _DurationEditor(QWidget):
    def __init__(self, duration: Optional[Duration], allow_zero: bool, parent=None) -> None:
        super().__init__(parent)
        self.value = QDoubleSpinBox()
        self.value.setDecimals(1)
        self.value.setRange(0.0 if allow_zero else 0.1, 100000.0)
        self.value.setSingleStep(1.0)
        self.unit = QComboBox()
        for unit, label in _WAIT_UNITS:
            self.unit.addItem(label, unit)
        if duration is not None:
            self.value.setValue(duration.value)
            pos = self.unit.findData(duration.unit)
            self.unit.setCurrentIndex(max(pos, 0))
        else:
            self.value.setValue(0.0 if allow_zero else 1.0)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.value, 1)
        layout.addWidget(self.unit)

    def duration(self) -> Optional[Duration]:
        if self.value.value() <= 0:
            return None
        return Duration(self.value.value(), self.unit.currentData())


class EnvironmentDialog(QDialog):
    """Per-rack temperature setpoints + optional equilibration wait.

    Each rack has its own row: tick it to change that rack's setpoint in this
    step; unticked racks keep whatever setpoint they already have.
    """

    def __init__(
        self,
        parent=None,
        racks: Sequence[str] = DEFAULT_RACKS,
        setpoints: Optional[Dict[str, float]] = None,
        equilibration: Optional[Duration] = Duration(5, DurationUnit.MINUTES),
        temperature_range: Optional[Tuple[float, float]] = None,
        title: str = "Temperature",
        new_meas_id: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        lo, hi = temperature_range or _DEFAULT_TEMPERATURE_RANGE
        new_block = setpoints is None
        setpoints = dict(setpoints or {})
        # keep racks referenced by an existing block even if no longer configured
        all_racks = list(racks) + [r for r in setpoints if r not in racks]

        self._rows: Dict[str, Tuple[QCheckBox, QDoubleSpinBox]] = {}
        grid = QGridLayout()
        grid.addWidget(QLabel("<b>Change</b>"), 0, 0)
        grid.addWidget(QLabel("<b>Setpoint</b>"), 0, 1)
        for i, rack in enumerate(all_racks, start=1):
            check = QCheckBox(f"Rack {rack}")
            spin = QDoubleSpinBox()
            spin.setDecimals(2)
            spin.setRange(lo, hi)
            spin.setSuffix(" \u00b0C")
            spin.setValue(min(max(setpoints.get(rack, 25.0), lo), hi))
            check.setChecked(rack in setpoints or new_block)
            spin.setEnabled(check.isChecked())
            check.toggled.connect(spin.setEnabled)
            check.toggled.connect(self._update_ok)
            grid.addWidget(check, i, 0)
            grid.addWidget(spin, i, 1)
            self._rows[rack] = (check, spin)

        self.equilibration = _DurationEditor(equilibration, allow_zero=True)
        form = QFormLayout()
        form.addRow("Equilibration time", self.equilibration)
        self.new_meas_id_check = QCheckBox(
            "Allocate new MEAS:ID if returning to a previous temperature (e.g. on cooling)"
        )
        self.new_meas_id_check.setChecked(bool(new_meas_id))
        self.new_meas_id_check.setToolTip(
            "Checked (default): changing to a previously visited temperature allocates a new MEAS:ID.\n"
            "Unchecked: forces reuse of the MEAS:ID from the earlier visit to the same temperature."
        )
        note = QLabel(
            "Each rack has its own temperature control. Tick the racks whose setpoint this step changes; "
            "unticked racks keep their current setpoint. Samples are measured at the setpoint of the rack "
            "they sit in. After setting, the sequence waits the equilibration time (0 = no wait)."
            + (f"<br>Instrument range: {lo:g} to {hi:g} \u00b0C." if temperature_range else "")
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(mid);")
        self._buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(grid)
        layout.addLayout(form)
        layout.addWidget(self.new_meas_id_check)
        layout.addWidget(note)
        layout.addWidget(self._buttons)
        self._update_ok()

    def _update_ok(self, *_args) -> None:
        self._buttons.button(QDialogButtonBox.Ok).setEnabled(any(c.isChecked() for c, _s in self._rows.values()))

    def values(self) -> Tuple[Dict[str, float], Optional[Duration]]:
        setpoints = {rack: spin.value() for rack, (check, spin) in self._rows.items() if check.isChecked()}
        return setpoints, self.equilibration.duration()

    def new_meas_id(self) -> bool:
        return self.new_meas_id_check.isChecked()


class WaitDialog(QDialog):
    def __init__(self, parent=None, duration: Optional[Duration] = None, title: str = "Wait") -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.duration_editor = _DurationEditor(duration or Duration(5, DurationUnit.MINUTES), allow_zero=False)
        form = QFormLayout()
        form.addRow("Wait for", self.duration_editor)
        note = QLabel("A pause in the sequence, e.g. extra equilibration time. Nothing is sent to the instrument.")
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(mid);")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)

    def duration(self) -> Duration:
        return self.duration_editor.duration()


def _combo(choices: List[str], current: str, editable: bool = True, blank: str = "") -> QComboBox:
    combo = QComboBox()
    combo.setEditable(editable)
    if blank:
        combo.addItem(blank, "")
    for choice in choices:
        combo.addItem(choice, choice)
    pos = combo.findData(current)
    if pos < 0 and current:  # a value not in the list (e.g. a mode of another instrument)
        combo.addItem(current, current)
        pos = combo.count() - 1
    combo.setCurrentIndex(max(pos, 0))
    return combo


def _combo_value(combo: QComboBox) -> str:
    text = combo.currentText().strip()
    pos = combo.findText(text)
    return (combo.itemData(pos) or "") if pos >= 0 else text


class InstrumentSetupDialog(QDialog):
    """Edit an Instrument setup step: the settings the instrument scripts'
    do_sans / do_trans use for the runs that follow."""

    def __init__(
        self,
        parent=None,
        block: Optional[InstrumentSetupBlock] = None,
        instrument: str = "",
        dae_modes: Sequence[str] = (),
        apertures: Sequence[str] = (),
        beamstop_transmission_monitor: bool = False,
        title: str = "Instrument setup",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        block = block or InstrumentSetupBlock()
        modes = list(dae_modes) or ["event", "histogram", "transmission"]

        self.sans_dae = _combo(modes, block.sans_dae)
        self.trans_dae = _combo(modes, block.trans_dae)
        self.sans_trans_dae = _combo(modes, block.sans_trans_dae, blank="same as SANS")
        self.aperture = _combo(list(apertures), block.aperture, editable=False, blank="unchanged")
        self.aperture.setEnabled(bool(apertures) or bool(block.aperture))
        self.geometry = _combo(list(SAMPLE_GEOMETRIES), block.geometry)

        def spin(value: float, lo: float, hi: float, suffix: str = " mm") -> QDoubleSpinBox:
            box = QDoubleSpinBox()
            box.setDecimals(2)
            box.setRange(lo, hi)
            box.setSuffix(suffix)
            box.setValue(value)
            return box

        self.width = spin(block.width, 0.0, 100.0)
        self.height = spin(block.height, 0.0, 100.0)
        # a disc is given by its diameter, written as both width and height
        self.diameter = spin(block.width, 0.0, 100.0)
        self.thickness = spin(block.thickness, 0.01, 100.0)
        self.commands = QPlainTextEdit("\n".join(block.commands))
        self.commands.setPlaceholderText("e.g.  set_lrange('0.9-13.25')")
        self.commands.setMaximumHeight(90)

        form = QFormLayout()
        form.addRow("SANS DAE mode", self.sans_dae)
        form.addRow("TRANS DAE mode", self.trans_dae)
        if beamstop_transmission_monitor:
            form.addRow("SANS/TRANS DAE mode", self.sans_trans_dae)
        form.addRow("Aperture", self.aperture)
        form.addRow("Sample geometry", self.geometry)
        form.addRow("Sample width", self.width)
        form.addRow("Sample height", self.height)
        form.addRow("Sample diameter", self.diameter)
        self._form = form
        self.geometry.currentTextChanged.connect(self._update_geometry)
        form.addRow("Default thickness", self.thickness)
        form.addRow("Extra commands", self.commands)

        source = f"{instrument.lower() or '<instrument>'}/sans.py"
        note = QLabel(
            f"Runs are set up by the ISIS instrument scripts (instrument/{source}): do_sans / do_trans "
            "select the DAE tables for the DAE mode (setup_dae_&lt;mode&gt;), move the transmission monitor "
            "in or out and set the aperture, title, sample position and thickness. These settings apply to "
            "every run after this step, until the next Instrument setup step.<br>"
            "Geometry, width and height are written to the journal (change_sample_par); for a disc the "
            "diameter is written as both width and height. The default "
            "thickness is used for samples without one in the pool. Extra commands (one per line) are "
            "instrument-script calls run once, in order, when this step is reached."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(mid);")
        self.error = QLabel()
        self.error.setStyleSheet("color: #c62828;")
        self.error.setWordWrap(True)
        self._buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._buttons.accepted.connect(self._accept)
        self._buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(self.error)
        layout.addWidget(self._buttons)
        self.setMinimumWidth(560)
        self._update_geometry()

    def is_disc(self) -> bool:
        return _combo_value(self.geometry).strip().lower() == "disc"

    def _update_geometry(self, *_args) -> None:
        disc = self.is_disc()
        if disc and not self._form.isRowVisible(self.diameter):
            self.diameter.setValue(self.width.value())  # switching to Disc: start from the width
        self._form.setRowVisible(self.width, not disc)
        self._form.setRowVisible(self.height, not disc)
        self._form.setRowVisible(self.diameter, disc)

    def _commands(self) -> List[str]:
        return [line.rstrip() for line in self.commands.toPlainText().splitlines() if line.strip()]

    def _accept(self) -> None:
        for i, line in enumerate(self._commands(), start=1):
            try:
                ast.parse(line.strip())
            except SyntaxError as exc:
                self.error.setText(f"Extra command line {i} is not valid Python: {exc.msg}")
                return
        if not _combo_value(self.sans_dae) or not _combo_value(self.trans_dae):
            self.error.setText("Choose a SANS and a TRANS DAE mode.")
            return
        self.accept()

    def values(self) -> Dict[str, object]:
        """Keyword arguments for InstrumentSetupBlock / its attributes."""
        return {
            "sans_dae": _combo_value(self.sans_dae),
            "trans_dae": _combo_value(self.trans_dae),
            "sans_trans_dae": _combo_value(self.sans_trans_dae),
            "aperture": _combo_value(self.aperture),
            "geometry": _combo_value(self.geometry),
            # a disc's diameter is its width and its height in the journal
            "width": self.diameter.value() if self.is_disc() else self.width.value(),
            "height": self.diameter.value() if self.is_disc() else self.height.value(),
            "thickness": self.thickness.value(),
            "commands": self._commands(),
        }
