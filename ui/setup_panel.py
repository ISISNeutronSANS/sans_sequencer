"""Fixed instrument-setup form bound to Sequence.setup (not part of the reorderable tree)."""
from __future__ import annotations

from typing import Any, Dict, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..drivers.genie_common import genie_instrument_name
from ..instruments.base import InstrumentProfile, available_instruments, default_setup, load_profile
from ..models import SetupConfig

# DAE set-up is done by the instrument scripts (do_sans / do_trans with the DAE
# modes of the sequence's Instrument setup step), so it has no section here.
_SECTIONS = (
    ("detector_distances", "Detector"),
    ("rack_init_options", "Sample rack"),
    ("rack_temperature_blocks", "Rack temperature control (genie_python setpoint block per rack)"),
    ("rack_position_formats", "Sample changer position name per rack ({position} = slot)"),
)
_PER_RACK_SECTIONS = ("rack_temperature_blocks", "rack_position_formats")


def _coerce(text: str, template: Any) -> Any:
    """Keep the profile default's type where the text allows it."""
    text = text.strip()
    if isinstance(template, bool):
        return text.lower() in ("1", "true", "yes", "on")
    if isinstance(template, int):
        try:
            return int(text)
        except ValueError:
            return text
    if isinstance(template, float):
        try:
            return float(text)
        except ValueError:
            return text
    return text


def _label(key: str) -> str:
    return key.replace("_", " ").capitalize()


class SetupPanel(QWidget):
    changed = Signal()
    instrument_changed = Signal(str)
    check_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._config = SetupConfig()
        self._editors: Dict[str, Dict[str, QLineEdit]] = {}
        self._templates: Dict[str, Dict[str, Any]] = {}
        self._building = False

        self._instrument = QComboBox()
        self._instrument.addItem("\u2014 select instrument \u2014", "")
        for name in available_instruments():
            self._instrument.addItem(name, name)
        self._instrument.currentIndexChanged.connect(self._on_instrument_selected)

        self._profile_note = QLabel()
        self._profile_note.setWordWrap(True)
        self._profile_note.setStyleSheet("color: palette(mid);")

        self.check_button = QPushButton("Check instrument\u2026")
        self.check_button.setToolTip(
            "Read the instrument's current configuration (read-only): available sample-environment "
            "blocks and sample-changer positions, and link the racks to them"
        )
        self.check_button.clicked.connect(self.check_requested.emit)
        instrument_row = QHBoxLayout()
        instrument_row.addWidget(self._instrument, 1)
        instrument_row.addWidget(self.check_button)

        top = QFormLayout()
        top.addRow("Instrument", instrument_row)
        top.addRow("", self._profile_note)

        self._sections_host = QWidget()
        self._sections_layout = QVBoxLayout(self._sections_host)
        self._sections_layout.setContentsMargins(0, 0, 0, 0)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self._sections_host)
        layout.addStretch(1)

    # ----------------------------------------------------------------- binding

    def set_config(self, config: SetupConfig) -> None:
        self._config = config
        self._building = True
        idx = self._instrument.findData(config.instrument_name.upper()) if config.instrument_name else 0
        self._instrument.setCurrentIndex(max(idx, 0))
        self._building = False
        self._rebuild_sections(load_profile(config.instrument_name))
        self._update_check_button()

    def refresh(self) -> None:
        """Re-read the form from the bound config (after it was changed elsewhere)."""
        self._rebuild_sections(load_profile(self._config.instrument_name))

    def _update_check_button(self) -> None:
        live = bool(genie_instrument_name(self._config.instrument_name))
        self.check_button.setEnabled(live)
        if not live:
            self.check_button.setToolTip("No live genie_python connection is configured for this instrument")

    def set_locked(self, locked: bool) -> None:
        self.setEnabled(not locked)

    @property
    def profile(self) -> Optional[InstrumentProfile]:
        return load_profile(self._config.instrument_name)

    # ----------------------------------------------------------------- events

    def _on_instrument_selected(self, _index: int) -> None:
        if self._building:
            return
        name = self._instrument.currentData() or ""
        self._config.instrument_name = name
        profile = load_profile(name)
        # switching instrument resets every setup field to that instrument's defaults
        defaults = default_setup(name)
        for attr in ("detector_distances", "rack_init_options", "rack_temperature_blocks",
                     "rack_position_formats", "run_mode_blocks"):
            setattr(self._config, attr, getattr(defaults, attr))
        self._rebuild_sections(profile)
        self._update_check_button()
        self.instrument_changed.emit(name)
        self.changed.emit()

    def _rebuild_sections(self, profile: Optional[InstrumentProfile]) -> None:
        while self._sections_layout.count():
            item = self._sections_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._editors.clear()
        self._templates.clear()

        if profile is None:
            self._profile_note.setText("Choose the instrument this sequence will run on.")
            return
        notes = [profile.description] if profile.description else []
        if profile.temperature_range:
            lo, hi = profile.temperature_range
            notes.append(f"Temperature range {lo:g} to {hi:g} \u00b0C")
        self._profile_note.setText(" \u00b7 ".join(notes))

        for attr, title in _SECTIONS:
            values: Dict[str, Any] = getattr(self._config, attr)
            template = dict(getattr(profile, attr))
            for key, value in values.items():
                template.setdefault(key, value)
            if not template:
                continue
            box = QGroupBox(title)
            form = QFormLayout(box)
            self._editors[attr] = {}
            self._templates[attr] = template
            for key, default in template.items():
                current = values.get(key, default)
                values.setdefault(key, current)
                edit = QLineEdit("" if current is None else str(current))
                edit.setObjectName(f"{attr}.{key}")
                edit.editingFinished.connect(lambda a=attr, k=key: self._on_field_edited(a, k))
                label = f"Rack {key}" if attr in _PER_RACK_SECTIONS else _label(key)
                form.addRow(label, edit)
                self._editors[attr][key] = edit
            self._sections_layout.addWidget(box)

    def _on_field_edited(self, attr: str, key: str) -> None:
        edit = self._editors[attr][key]
        new_value = _coerce(edit.text(), self._templates[attr].get(key))
        values = getattr(self._config, attr)
        if values.get(key) != new_value:
            values[key] = new_value
            self.changed.emit()