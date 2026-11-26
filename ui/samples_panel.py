"""Sample pool panel: table of imported/hand-added samples, the drag source for the editor."""
from __future__ import annotations

from typing import Callable, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..models import DEFAULT_RACKS, Duration, DurationUnit, RunType, Sample
from .delegates import ComboDelegate
from .formatting import UNIT_LABELS
from .samples_model import COL_NAME, COL_RACK, COL_TYPE, COL_UNIT, SamplesTableModel


class SamplesPanel(QWidget):
    import_requested = Signal()
    add_to_sequence_requested = Signal(list)  # sample ids
    remove_requested = Signal(list)  # sample ids

    def __init__(
        self,
        model: SamplesTableModel,
        parent=None,
        racks: Callable[[], List[str]] = lambda: list(DEFAULT_RACKS),
    ) -> None:
        super().__init__(parent)
        self.model = model
        self._racks = racks

        self.view = QTableView()
        self.view.setModel(model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.view.setDragEnabled(True)
        self.view.setDragDropMode(QAbstractItemView.DragOnly)
        self.view.setDefaultDropAction(Qt.CopyAction)
        self.view.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.view.setAlternatingRowColors(True)
        self.view.verticalHeader().setDefaultSectionSize(22)
        header = self.view.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        self.view.setItemDelegateForColumn(COL_UNIT, ComboDelegate(list(UNIT_LABELS.values()), self.view))
        self.view.setItemDelegateForColumn(COL_TYPE, ComboDelegate([t.value for t in RunType], self.view))
        self.view.setItemDelegateForColumn(COL_RACK, ComboDelegate(self._racks, self.view))
        self.view.selectionModel().selectionChanged.connect(self._update_buttons)

        self.import_button = QPushButton("Import spreadsheet\u2026")
        self.import_button.clicked.connect(self.import_requested.emit)
        self.add_button = QPushButton("New sample")
        self.add_button.setToolTip("Add a blank sample to the pool, then edit it in place")
        self.add_button.clicked.connect(self._add_blank_sample)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(lambda: self.remove_requested.emit(self.selected_sample_ids()))
        self.to_sequence_button = QPushButton("Add to sequence \u2192")
        self.to_sequence_button.setToolTip("Append the selected samples to the end of the sequence (or drag them)")
        self.to_sequence_button.clicked.connect(
            lambda: self.add_to_sequence_requested.emit(self.selected_sample_ids())
        )

        buttons = QHBoxLayout()
        buttons.addWidget(self.import_button)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)
        buttons.addWidget(self.to_sequence_button)

        hint = QLabel(
            "Drag samples into the sequence. Double-click a cell to edit. The Rack column decides which "
            "rack temperature applies to the sample."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: palette(mid);")

        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.view, 1)
        layout.addWidget(hint)
        self._locked = False
        self._update_buttons()

    def selected_sample_ids(self) -> List[str]:
        rows = [i.row() for i in self.view.selectionModel().selectedRows()]
        return self.model.sample_ids_for_rows(rows)

    def set_locked(self, locked: bool, import_locked: bool | None = None) -> None:
        """Lock pool edits (the Done checkbox always stays usable).

        `import_locked` defaults to `locked`; a paused run unlocks editing but
        keeps spreadsheet import (which can replace the pool) disabled.
        """
        self._locked = locked
        self.model.set_locked(locked)
        self.view.setDragEnabled(not locked)
        self.import_button.setEnabled(not (locked if import_locked is None else import_locked))
        self.add_button.setEnabled(not locked)
        self._update_buttons()

    def _update_buttons(self, *_args) -> None:
        has_selection = bool(self.view.selectionModel().selectedRows())
        self.remove_button.setEnabled(has_selection and not self._locked)
        self.to_sequence_button.setEnabled(has_selection and not self._locked)

    def _add_blank_sample(self) -> None:
        n = self.model.rowCount() + 1
        sample = Sample(
            name=f"New sample {n}",
            rack=self._racks()[0],
            rack_position=str(n),
            duration=Duration(10, DurationUnit.MINUTES),
            run_type=RunType.SANS,
        )
        self.model.add_samples([sample])
        row = self.model.row_for_sample(sample.id)
        idx = self.model.index(row, COL_NAME)
        self.view.setCurrentIndex(idx)
        self.view.edit(idx)