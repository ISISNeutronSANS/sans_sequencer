"""Small dialogs to create / edit SampleEnvironmentBlock and WaitBlock values."""
from __future__ import annotations

from typing import Dict, Optional, Sequence, Tuple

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
    QVBoxLayout,
    QWidget,
)

from ..models import DEFAULT_RACKS, Duration, DurationUnit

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
        layout.addWidget(note)
        layout.addWidget(self._buttons)
        self._update_ok()

    def _update_ok(self, *_args) -> None:
        self._buttons.button(QDialogButtonBox.Ok).setEnabled(any(c.isChecked() for c, _s in self._rows.values()))

    def values(self) -> Tuple[Dict[str, float], Optional[Duration]]:
        setpoints = {rack: spin.value() for rack, (check, spin) in self._rows.items() if check.isChecked()}
        return setpoints, self.equilibration.duration()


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
