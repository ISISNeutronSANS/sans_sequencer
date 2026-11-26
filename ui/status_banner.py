"""Instrument status banner, modelled on the ISIS web dashboard's top bar.

"LARMOR is RUNNING" on a run-state colour, the dashboard banner values
(e.g. run number, shutter), the configuration, title, users and the six
dashboard table values. Colours follow the dashboard, with:
green = running, red = paused, light blue = setup, orange = waiting.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ..drivers.genie_common import UNREACHABLE, InstrumentStatus

# run state -> (background, text colour)
RUNSTATE_COLOURS = {
    "RUNNING": ("#90EE90", "black"),
    "BEGINNING": ("#90EE90", "black"),
    "ENDING": ("#90EE90", "black"),
    "RESUMING": ("#14532d", "white"),
    "PAUSED": ("#ef4444", "white"),
    "PAUSING": ("#7f1d1d", "white"),
    "WAITING": ("#FFA500", "black"),
    "PROCESSING": ("#FFFF00", "black"),
    "VETOING": ("#FFFF00", "black"),
    "SETUP": ("#ADD8E6", "black"),
}
_UNKNOWN_COLOURS = ("#F08080", "black")  # any other state, or unreachable (as the dashboard)
_NOT_MONITORED = ("#d0d0d0", "black")
_STALE_SECONDS = 15


def runstate_colours(runstate: str):
    return RUNSTATE_COLOURS.get(runstate, _UNKNOWN_COLOURS)


class _Cell(QWidget):
    """'Label: value' pair like a dashboard table cell."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.label = QLabel()
        self.label.setStyleSheet("font-weight: bold;")
        self.value = QLabel()
        self.value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.value.setWordWrap(True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.label)
        layout.addWidget(self.value, 1)

    def set(self, label: str, value: str) -> None:
        self.label.setText(label.strip())
        self.value.setText(value if value else "—")
        self.setVisible(bool(label.strip() or value))


class StatusBanner(QFrame):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("statusBanner")
        self.setFrameShape(QFrame.StyledPanel)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self._last_update: Optional[datetime] = None

        # coloured run-state strip
        self.strip = QFrame()
        self.strip.setObjectName("runstateStrip")
        self.headline = QLabel("No instrument selected")
        self.headline.setAlignment(Qt.AlignCenter)
        font = self.headline.font()
        font.setPointSizeF(font.pointSizeF() * 1.35)
        font.setBold(True)
        self.headline.setFont(font)
        self.banner_cells = [QLabel() for _ in range(3)]
        banner_row = QHBoxLayout()
        for cell in self.banner_cells:
            cell.setAlignment(Qt.AlignCenter)
            banner_row.addWidget(cell, 1)
        strip_layout = QVBoxLayout(self.strip)
        strip_layout.setContentsMargins(8, 4, 8, 4)
        strip_layout.setSpacing(1)
        strip_layout.addWidget(self.headline)
        strip_layout.addLayout(banner_row)

        # details under the strip
        self.config_label = QLabel()
        self.config_label.setAlignment(Qt.AlignCenter)
        self.config_label.setStyleSheet("font-weight: bold;")
        self.title_cell, self.users_cell = _Cell(), _Cell()
        self.table_cells = [_Cell() for _ in range(6)]
        grid = QGridLayout()
        grid.setContentsMargins(8, 0, 8, 4)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(1)
        grid.addWidget(self.title_cell, 0, 0)
        grid.addWidget(self.users_cell, 1, 0)
        for i, cell in enumerate(self.table_cells):  # dashboard order: column 1 rows 1-3, column 2 rows 1-3
            grid.addWidget(cell, i % 3, 1 + i // 3)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        self.updated_label = QLabel()
        self.updated_label.setStyleSheet("color: palette(mid); font-size: 8pt;")
        self.updated_label.setAlignment(Qt.AlignRight)

        self.details = QWidget()
        details_layout = QVBoxLayout(self.details)
        details_layout.setContentsMargins(0, 2, 0, 0)
        details_layout.setSpacing(2)
        details_layout.addWidget(self.config_label)
        details_layout.addLayout(grid)
        details_layout.addWidget(self.updated_label)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.strip)
        layout.addWidget(self.details)

        self._stale_timer = QTimer(self)
        self._stale_timer.timeout.connect(self._check_stale)
        self._stale_timer.start(5000)
        self.show_status(None, "")

    # ------------------------------------------------------------------ API

    def show_status(self, status: Optional[InstrumentStatus], instrument: str = "") -> None:
        if status is None:
            name = instrument.upper() if instrument else ""
            text = f"{name}: no live connection configured" if name else "No instrument selected"
            self._paint(_NOT_MONITORED, text)
            self.details.setVisible(False)
            for cell in self.banner_cells:
                cell.setText("")
            return
        self._last_update = datetime.now()
        name = status.instrument.upper()
        if not status.reachable:
            self._paint(_UNKNOWN_COLOURS, f"{name} is {UNREACHABLE}")
            self.banner_cells[1].setText(status.error)
            self.banner_cells[0].setText("")
            self.banner_cells[2].setText("")
            self.details.setVisible(False)
            return
        self._paint(runstate_colours(status.runstate), f"{name} is {status.runstate}")
        for cell, (label, value) in zip(self.banner_cells, status.banner or [("", "")] * 3):
            cell.setText(f"{label} {value}".strip())
        self.config_label.setText(f"Config: {status.config or 'UNKNOWN'}")
        self.title_cell.set("Title", status.title or "Unknown")
        self.users_cell.set("Users", status.users or "Unknown")
        for cell, (label, value) in zip(self.table_cells, status.table):
            cell.set(label, value)
        self.updated_label.setText(f"updated {self._last_update:%H:%M:%S}")
        self.details.setVisible(True)

    @property
    def runstate_text(self) -> str:
        return self.headline.text()

    # -------------------------------------------------------------- internals

    def _paint(self, colours, text: str) -> None:
        background, foreground = colours
        self.strip.setStyleSheet(
            f"#runstateStrip {{ background: {background}; border-top-left-radius: 6px; "
            f"border-top-right-radius: 6px; }} #runstateStrip QLabel {{ color: {foreground}; }}"
        )
        self.headline.setText(text)

    def _check_stale(self) -> None:
        if self._last_update is None or not self.details.isVisible():
            return
        age = (datetime.now() - self._last_update).total_seconds()
        if age > _STALE_SECONDS:
            self.updated_label.setText(f"no update for {int(age)} s (last {self._last_update:%H:%M:%S})")
