""""Check instrument" dialog: read the live configuration and link racks to it.

Shows the instrument's current configuration (read-only, via the
InstrumentService thread): the sample-environment setpoint channels with
their readbacks and current values, every other sample-environment block,
and the sample changer with its named positions. Each rack can then be
linked to a temperature setpoint block and a sample-changer position
template, and applied to the sequence's setup.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..drivers.genie_common import InstrumentConfig
from ..models import SetupConfig, position_name, rack_names
from .status_banner import runstate_colours

_NONE = "— none —"


def _fmt(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.4g}"
    return str(value)


def _table(headers: List[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.verticalHeader().setVisible(False)
    table.setAlternatingRowColors(True)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    header.setStretchLastSection(True)
    return table


class InstrumentDialog(QDialog):
    def __init__(self, service, setup: SetupConfig, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Check instrument — {setup.instrument_name}")
        self.resize(980, 640)
        self._service = service
        self._setup = setup
        self.config: Optional[InstrumentConfig] = None
        self.applied = False

        self.status = QLabel("Reading the current configuration…")
        self.status.setWordWrap(True)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self._refresh)
        top = QHBoxLayout()
        top.addWidget(self.status, 1)
        top.addWidget(self.refresh_button)

        # --- tabs: settable channels / all SE blocks / sample changer
        self.channels_table = _table(
            ["Setpoint block", "Readback block", "Device", "Group", "Setpoint", "Readback", "Units", "Connected"]
        )
        self.blocks_table = _table(["Block", "Role", "Device", "Group", "PV"])
        self.positions_label = QLabel()
        self.positions_label.setWordWrap(True)
        self.positions_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        positions_page = QWidget()
        QVBoxLayout(positions_page).addWidget(self.positions_label, 1, Qt.AlignTop)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.channels_table, "Sample environment setpoints")
        self.tabs.addTab(self.blocks_table, "All sample environment blocks")
        self.tabs.addTab(positions_page, "Sample changer positions")

        # --- rack links
        self.links_box = QGroupBox("Link racks to this configuration")
        links = QFormLayout(self.links_box)
        self.changer_combo = QComboBox()
        self.changer_combo.setEditable(True)
        links.addRow("Sample changer block", self.changer_combo)
        self._rack_rows: Dict[str, tuple] = {}
        for rack in rack_names(setup):
            combo = QComboBox()
            combo.setEditable(True)
            template = QLineEdit(str(setup.rack_position_formats.get(rack, "{position}")))
            template.setToolTip("Sample-changer position name; {position} is the sample's slot, e.g. A or 3W")
            preview = QLabel()
            template.textChanged.connect(self._update_previews)
            row = QHBoxLayout()
            row.addWidget(QLabel("temperature setpoint"))
            row.addWidget(combo, 2)
            row.addSpacing(12)
            row.addWidget(QLabel("position name"))
            row.addWidget(template, 1)
            row.addWidget(preview, 1)
            links.addRow(f"Rack {rack}", row)
            self._rack_rows[rack] = (combo, template, preview)
        self.links_box.setEnabled(False)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.apply_button = buttons.addButton("Apply to setup", QDialogButtonBox.AcceptRole)
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self._apply)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self.links_box)
        layout.addWidget(buttons)

        service.config_discovered.connect(self._on_config)
        service.discovery_failed.connect(self._on_failed)
        self._refresh()

    # ------------------------------------------------------------- discovery

    def _refresh(self) -> None:
        self.refresh_button.setEnabled(False)
        self.status.setText("Reading the current configuration (read-only)…")
        self._service.request_discovery()

    def _on_failed(self, message: str) -> None:
        self.refresh_button.setEnabled(True)
        self.status.setText(f"<span style='color:#c62828'><b>Could not read the instrument:</b> {message}</span>")

    def _on_config(self, config: InstrumentConfig) -> None:
        if config.instrument.upper() != self._setup.instrument_name.upper():
            return
        self.config = config
        self.refresh_button.setEnabled(True)
        background, foreground = runstate_colours(config.runstate)
        settable = len(config.channels)
        self.status.setText(
            f"<b>{config.instrument}</b> "
            f"<span style='background:{background}; color:{foreground}; padding:2px 6px'>&nbsp;{config.runstate}&nbsp;</span>"
            f" · configuration <b>{config.config_name}</b> · {len(config.blocks)} blocks, "
            f"{settable} settable sample-environment channel{'s' if settable != 1 else ''}"
        )
        self._fill_channels(config)
        self._fill_blocks(config)
        self._fill_positions(config)
        self._fill_links(config)

    def _fill_channels(self, config: InstrumentConfig) -> None:
        table = self.channels_table
        table.setRowCount(len(config.channels))
        for r, ch in enumerate(config.channels):
            values = [ch.setpoint, ch.readback or "—", f"{ch.device} ({ch.description})", ch.group or "—",
                      _fmt(ch.setpoint_value), _fmt(ch.readback_value), ch.units, "yes" if ch.connected else "NO"]
            for c, value in enumerate(values):
                item = QTableWidgetItem(value)
                if not ch.connected:
                    item.setForeground(QColor("#c62828"))
                table.setItem(r, c, item)

    def _fill_blocks(self, config: InstrumentConfig) -> None:
        blocks = config.se_blocks
        table = self.blocks_table
        table.setRowCount(len(blocks))
        for r, b in enumerate(blocks):
            for c, value in enumerate([b.name, b.role, f"{b.device} ({b.description})", b.group or "—", b.pv]):
                table.setItem(r, c, QTableWidgetItem(value))

    def _fill_positions(self, config: InstrumentConfig) -> None:
        if not config.sample_changer_block:
            self.positions_label.setText("No sample changer block found in this configuration.")
            return
        text = (
            f"<b>{config.sample_changer_block}</b>: {len(config.positions)} named positions"
            + ("<br>Suggested racks: " + ", ".join(f"rack {r} → {t}" for r, t in config.suggested_rack_formats.items())
               if config.suggested_rack_formats else "")
            + "<br><br>" + " ".join(config.positions)
        )
        self.positions_label.setText(text)

    def _fill_links(self, config: InstrumentConfig) -> None:
        choices = [ch.setpoint for ch in config.channels]
        changer_now = str(self._setup.rack_init_options.get("sample_changer_block") or config.sample_changer_block)
        self.changer_combo.clear()
        self.changer_combo.addItems([b.name for b in config.blocks if ":LKUP:" in b.pv.upper()] or [changer_now])
        self.changer_combo.setCurrentText(config.find_block(changer_now).name if config.find_block(changer_now) else changer_now)
        for rack, (combo, template, _preview) in self._rack_rows.items():
            current = str(self._setup.rack_temperature_blocks.get(rack) or "")
            combo.clear()
            combo.addItem(_NONE)
            combo.addItems(choices)
            match = config.find_block(current) if current else None
            if match is not None:
                combo.setCurrentText(match.name)
            elif current:
                combo.addItem(current)  # keep what the setup has, flagged by the preview
                combo.setCurrentText(current)
            if not template.text().strip() and config.suggested_rack_formats.get(rack):
                template.setText(config.suggested_rack_formats[rack])
        self.links_box.setEnabled(True)
        self.apply_button.setEnabled(True)
        self._update_previews()

    def _update_previews(self, *_args) -> None:
        positions = set(self.config.positions) if self.config else set()
        for rack, (combo, template, preview) in self._rack_rows.items():
            setup = SetupConfig(rack_position_formats={rack: template.text().strip() or "{position}"})
            try:
                example = position_name(setup, rack, "A")
            except (KeyError, IndexError, ValueError):
                preview.setText("<span style='color:#c62828'>invalid template</span>")
                continue
            ok = not positions or example in positions
            colour = "#2e7d32" if ok else "#c62828"
            note = "" if ok else " (not a known position)"
            preview.setText(f"<span style='color:{colour}'>slot A → {example}{note}</span>")

    # ------------------------------------------------------------------ apply

    def _apply(self) -> None:
        for rack, (combo, template, _preview) in self._rack_rows.items():
            block = combo.currentText().strip()
            if block and block != _NONE:
                self._setup.rack_temperature_blocks[rack] = block
            self._setup.rack_position_formats[rack] = template.text().strip() or "{position}"
        changer = self.changer_combo.currentText().strip()
        if changer:
            self._setup.rack_init_options["sample_changer_block"] = changer
        self.applied = True
        self.accept()
