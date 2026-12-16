"""Sequence editor: drag-and-drop QTreeView over SequenceTreeModel plus editing actions."""
from __future__ import annotations

from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import QItemSelection, QItemSelectionModel, Qt, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMenu,
    QToolBar,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from ..models import DEFAULT_RACKS, InstrumentSetupBlock, LoopBlock, SampleBlock, SampleEnvironmentBlock, WaitBlock
from .block_dialogs import EnvironmentDialog, InstrumentSetupDialog, WaitDialog
from .delegates import RepeatCountDelegate
from .formatting import describe_estimate
from .sequence_model import COL_BG_UUID, COL_MEAS_ID, COL_REDUCE, COL_SAMPLE_ID, COL_STEP, COL_STATUS, SequenceTreeModel


class SequenceEditor(QWidget):
    message = Signal(str)  # short status-bar feedback
    start_from_requested = Signal(str)  # block id: run / continue from this step
    setup_accepted = Signal(dict)  # values of an Instrument setup step just added / edited

    def __init__(
        self,
        model: SequenceTreeModel,
        parent=None,
        temperature_range: Callable[[], Optional[Tuple[float, float]]] = lambda: None,
        racks: Callable[[], List[str]] = lambda: list(DEFAULT_RACKS),
        setup_dialog_options: Callable[[], dict] = lambda: {},
        new_setup_block: Callable[[], InstrumentSetupBlock] = InstrumentSetupBlock,
    ) -> None:
        super().__init__(parent)
        self.model = model
        self._temperature_range = temperature_range
        self._racks = racks
        self._setup_dialog_options = setup_dialog_options  # instrument, dae_modes, apertures, ...
        self._new_setup_block = new_setup_block

        self.view = QTreeView()
        self.view.setModel(model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.view.setDragEnabled(True)
        self.view.setAcceptDrops(True)
        self.view.setDropIndicatorShown(True)
        self.view.setDragDropMode(QAbstractItemView.DragDrop)
        self.view.setDefaultDropAction(Qt.MoveAction)
        self.view.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.view.setAlternatingRowColors(True)
        self.view.setUniformRowHeights(True)
        self.view.setAnimated(True)
        self.view.setItemDelegateForColumn(COL_STEP, RepeatCountDelegate(self.view))
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._show_context_menu)
        self.view.doubleClicked.connect(self._on_double_clicked)
        header = self.view.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(COL_STEP, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_SAMPLE_ID, QHeaderView.Interactive)
        header.resizeSection(COL_SAMPLE_ID, 150)
        header.setSectionResizeMode(COL_MEAS_ID, QHeaderView.Interactive)
        header.resizeSection(COL_MEAS_ID, 150)
        header.setSectionResizeMode(COL_BG_UUID, QHeaderView.Interactive)
        header.resizeSection(COL_BG_UUID, 150)
        header.setSectionResizeMode(COL_STATUS, QHeaderView.Interactive)
        header.resizeSection(COL_STATUS, 110)
        header.setSectionResizeMode(COL_REDUCE, QHeaderView.Interactive)
        header.resizeSection(COL_REDUCE, 130)
        self.view.setColumnHidden(COL_SAMPLE_ID, True)
        self.view.setColumnHidden(COL_MEAS_ID, True)
        self.view.setColumnHidden(COL_BG_UUID, True)

        self.empty_hint = QLabel(
            "Drag samples here from the sample pool, or use \u201cAdd to sequence\u201d. The sequence starts with "
            "an Instrument setup step (DAE modes, aperture, sample geometry): double-click it to edit.\n"
            "Use \u201cNew loop\u201d / \u201cWrap in loop\u201d to repeat a group of runs, "
            "\u201cTemperature\u201d to set rack temperatures and \u201cWait\u201d to add a pause. "
            "Tick a sample step once it has enough data to skip its remaining repeats."
        )
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.empty_hint.setStyleSheet("color: palette(mid); padding: 12px;")

        self.summary = QLabel()
        self.summary.setStyleSheet("color: palette(mid);")

        self.paused_banner = QLabel(
            "Run paused \u2014 you can add, remove and reorder steps. Changes are sent to the run when you press "
            "Resume; new steps after the current position will run, steps added above it will not (inside a "
            "loop they run from the next iteration)."
        )
        self.paused_banner.setWordWrap(True)
        self.paused_banner.setStyleSheet(
            "background: #fff2cc; color: black; border: 1px solid #e0b000; padding: 4px;"
        )
        self.paused_banner.setVisible(False)

        self._build_actions()
        self.toolbar = QToolBar()
        self.toolbar.setToolButtonStyle(Qt.ToolButtonTextOnly)
        for action in self._edit_actions:
            if action is None:
                self.toolbar.addSeparator()
            else:
                self.toolbar.addAction(action)

        layout = QVBoxLayout(self)
        layout.addWidget(self.toolbar)
        layout.addWidget(self.paused_banner)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.empty_hint)
        layout.addWidget(self.summary)

        model.changed.connect(self._on_model_changed)
        model.modelReset.connect(self._on_model_changed)
        model.blocks_inserted.connect(self._select_blocks)
        self.view.selectionModel().selectionChanged.connect(self._update_actions)
        self._on_model_changed()

    # --------------------------------------------------------------- actions

    def _build_actions(self) -> None:
        def make(text: str, slot, shortcut=None, tip: str = "") -> QAction:
            action = QAction(text, self)
            action.triggered.connect(slot)
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
                action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            action.setToolTip(tip or text)
            self.addAction(action)
            return action

        self.add_env_action = make(
            "Temperature\u2026", self.add_environment, "Ctrl+T",
            "Add a temperature step: set one or more rack temperatures, then wait to equilibrate",
        )
        self.add_wait_action = make("Wait\u2026", self.add_wait, "Ctrl+W", "Add a pause (e.g. extra equilibration time)")
        self.add_setup_action = make(
            "Instrument setup\u2026", self.add_instrument_setup, tip="Add an Instrument setup step: DAE modes, "
            "aperture and sample geometry for the runs after it (do_sans / do_trans settings)",
        )
        self.new_loop_action = make("New loop", self.new_loop, tip="Add an empty repeat loop")
        self.wrap_action = make("Wrap in loop", self.wrap_selection, "Ctrl+L", "Put the selected steps inside a new loop")
        self.unwrap_action = make("Unwrap loop", self.unwrap_selection, tip="Replace the selected loop by its contents")
        self.reduce_mode_action = make(
            "Loop autoreduction\u2026", self.choose_reduce_mode,
            tip="How the SANS runs inside the selected loop are autoreduced: each run on its own, added over all "
                "iterations (reduced when the loop ends), or added cumulatively after every iteration",
        )
        self.up_action = make("Move up", lambda: self.shift_selection(-1), "Ctrl+Up")
        self.down_action = make("Move down", lambda: self.shift_selection(1), "Ctrl+Down")
        self.duplicate_action = make("Duplicate", self.duplicate_selection, "Ctrl+D")
        self.delete_action = make("Delete", self.delete_selection, QKeySequence.Delete)
        self.expand_action = make("Expand all", self.view.expandAll)
        self.start_from_action = make(
            "Start from here\u2026", self._request_start_from, "Ctrl+R",
            "Run the sequence from the selected step, choosing the loop iteration(s) to start in. "
            "While a run is paused: continue from here instead (sets the current loop number).",
        )
        self._start_from_allowed = True
        self._edit_actions: List[Optional[QAction]] = [
            self.add_setup_action,
            self.add_env_action,
            self.add_wait_action,
            None,
            self.new_loop_action,
            self.wrap_action,
            self.unwrap_action,
            self.reduce_mode_action,
            None,
            self.up_action,
            self.down_action,
            self.duplicate_action,
            self.delete_action,
            None,
            self.expand_action,
            None,
            self.start_from_action,
        ]

    def selected_block_ids(self) -> List[str]:
        ids = []
        for index in self.view.selectionModel().selectedRows(COL_STEP):
            block = self.model.block_from_index(index)
            if block is not None:
                ids.append(block.id)
        return ids

    def _current_block(self):
        return self.model.block_from_index(self.view.currentIndex())

    def _insertion_point(self):
        """(parent loop, row) just after the current block, or the end of the sequence."""
        current = self._current_block()
        if current is None:
            return None, None
        return self.model.parent_block(current), self.model.index_for_block(current).row() + 1

    def new_loop(self) -> None:
        parent, row = self._insertion_point()
        loop = self.model.new_loop(parent, row)
        if loop is not None:
            self.view.edit(self.model.index_for_block(loop))

    def set_ids_visible(self, visible: bool) -> None:
        self.view.setColumnHidden(COL_SAMPLE_ID, not visible)
        self.view.setColumnHidden(COL_MEAS_ID, not visible)
        self.view.setColumnHidden(COL_BG_UUID, not visible)

    def add_environment(self) -> None:
        if self.model.locked:
            return
        dialog = EnvironmentDialog(self, racks=self._racks(), temperature_range=self._temperature_range())
        if dialog.exec() != EnvironmentDialog.Accepted:
            return
        setpoints, equilibration = dialog.values()
        parent, row = self._insertion_point()
        self.model.add_environment(setpoints, equilibration, parent, row, new_meas_id=dialog.new_meas_id())

    def add_wait(self) -> None:
        if self.model.locked:
            return
        dialog = WaitDialog(self)
        if dialog.exec() != WaitDialog.Accepted:
            return
        parent, row = self._insertion_point()
        self.model.add_wait(dialog.duration(), parent, row)

    def add_instrument_setup(self) -> None:
        if self.model.locked:
            return
        dialog = InstrumentSetupDialog(self, self._new_setup_block(), **self._setup_dialog_options())
        if dialog.exec() != InstrumentSetupDialog.Accepted:
            return
        parent, row = self._insertion_point()
        self.model.add_instrument_setup(InstrumentSetupBlock(**dialog.values()), parent, row)
        self.setup_accepted.emit(dialog.values())

    def edit_block(self, block) -> None:
        if self.model.locked:
            self.message.emit("Pause the run to edit the sequence")
            return
        if isinstance(block, InstrumentSetupBlock):
            dialog = InstrumentSetupDialog(self, block, title="Edit instrument setup", **self._setup_dialog_options())
            if dialog.exec() == InstrumentSetupDialog.Accepted:
                self.model.update_block(block.id, **dialog.values())
                self.setup_accepted.emit(dialog.values())
            return
        if isinstance(block, SampleEnvironmentBlock):
            dialog = EnvironmentDialog(
                self,
                self._racks(),
                block.setpoints,
                block.equilibration,
                self._temperature_range(),
                "Edit temperature",
                new_meas_id=block.new_meas_id,
            )
            if dialog.exec() == EnvironmentDialog.Accepted:
                setpoints, equilibration = dialog.values()
                self.model.update_block(
                    block.id, setpoints=setpoints, equilibration=equilibration, new_meas_id=dialog.new_meas_id()
                )
        elif isinstance(block, WaitBlock):
            dialog = WaitDialog(self, block.duration, "Edit wait")
            if dialog.exec() == WaitDialog.Accepted:
                self.model.update_block(block.id, duration=dialog.duration())

    def _on_double_clicked(self, index) -> None:
        block = self.model.block_from_index(index)
        if isinstance(block, (SampleEnvironmentBlock, WaitBlock, InstrumentSetupBlock)):
            self.edit_block(block)

    def wrap_selection(self) -> None:
        ids = self.selected_block_ids()
        if not ids:
            return
        loop = self.model.wrap_in_loop(ids)
        if loop is None:
            self.message.emit("Wrap in loop needs steps that share the same parent")
            return
        self.view.expand(self.model.index_for_block(loop))

    def unwrap_selection(self) -> None:
        current = self._current_block()
        if isinstance(current, LoopBlock):
            self.model.unwrap_loop(current.id)

    _REDUCE_CHOICES = (
        ("each", "Reduce every run on its own"),
        ("add", "Add the runs of each step over all iterations; reduce once when the loop ends"),
        ("cumulative", "Add the runs so far and reduce after every iteration"),
    )

    def choose_reduce_mode(self) -> None:
        current = self._current_block()
        if not isinstance(current, LoopBlock) or self.model.locked:
            return
        labels = [label for _mode, label in self._REDUCE_CHOICES]
        modes = [mode for mode, _label in self._REDUCE_CHOICES]
        index = modes.index(current.reduce_mode) if current.reduce_mode in modes else 0
        label, ok = QInputDialog.getItem(
            self, "Loop autoreduction",
            "How should the SANS runs inside this loop be autoreduced?\n"
            "(Added runs need the reducer's add-runs support; the outermost adding loop decides.)",
            labels, index, False,
        )
        if ok and label in labels:
            mode = modes[labels.index(label)]
            if self.model.set_loop_reduce_mode(current.id, mode):
                self.message.emit(f"Loop autoreduction: {label.lower()}")

    def shift_selection(self, delta: int) -> None:
        current = self._current_block()
        if current is not None and self.model.shift_block(current.id, delta):
            self._select_blocks([current.id])

    def duplicate_selection(self) -> None:
        self.model.duplicate_blocks(self.selected_block_ids())

    def delete_selection(self) -> None:
        count = self.model.remove_blocks(self.selected_block_ids())
        if count:
            self.message.emit(f"Removed {count} item{'s' if count != 1 else ''} from the sequence")

    def _request_start_from(self) -> None:
        current = self._current_block()
        if current is not None and self.start_from_action.isEnabled():
            self.start_from_requested.emit(current.id)

    def set_start_from_allowed(self, allowed: bool) -> None:
        """Idle or paused: yes; running (not paused): no."""
        self._start_from_allowed = allowed
        self._update_actions()

    def _show_context_menu(self, pos) -> None:
        menu = QMenu(self)
        index = self.view.indexAt(pos)
        if index.isValid():
            self.view.setCurrentIndex(index)
        for action in self._edit_actions:
            if action is None:
                menu.addSeparator()
            else:
                menu.addAction(action)
        menu.exec(self.view.viewport().mapToGlobal(pos))

    # --------------------------------------------------------------- state

    def set_paused_editing(self, active: bool) -> None:
        self.paused_banner.setVisible(active)

    def set_locked(self, locked: bool) -> None:
        self.model.set_locked(locked)
        self.view.setDragEnabled(not locked)
        self.view.setAcceptDrops(not locked)
        self._update_actions()

    def set_current_block(self, block_id: Optional[str], loop_info=()) -> None:
        self.model.set_current_block(block_id, loop_info)
        block = self.model.find_block(block_id) if block_id else None
        if block is not None:
            index = self.model.index_for_block(block)
            parent = index.parent()
            while parent.isValid():
                self.view.expand(parent)
                parent = parent.parent()
            self.view.scrollTo(index)

    def _select_blocks(self, block_ids: list) -> None:
        selection = QItemSelection()
        last = None
        for block_id in block_ids:
            block = self.model.find_block(block_id)
            if block is None:
                continue
            index = self.model.index_for_block(block)
            parent = index.parent()
            if parent.isValid():
                self.view.expand(parent)
            selection.select(index, index.siblingAtColumn(self.model.columnCount() - 1))
            last = index
        if last is None:
            return
        flags = QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows
        self.view.selectionModel().select(selection, flags)
        self.view.selectionModel().setCurrentIndex(last, QItemSelectionModel.NoUpdate)
        self.view.scrollTo(last)

    def _on_model_changed(self, *_args) -> None:
        has_blocks = bool(self.model.sequence.blocks)
        self.empty_hint.setVisible(not any(isinstance(b, SampleBlock) for b in self.model.iter_blocks()))
        self.summary.setText(describe_estimate(self.model.sequence) if has_blocks else "")
        self._update_actions()

    def _update_actions(self, *_args) -> None:
        locked = self.model.locked
        ids = self.selected_block_ids()
        current = self._current_block()
        for action in (self.new_loop_action, self.add_env_action, self.add_wait_action, self.add_setup_action):
            action.setEnabled(not locked)
        for action in (self.wrap_action, self.duplicate_action, self.delete_action):
            action.setEnabled(bool(ids) and not locked)
        for action in (self.up_action, self.down_action):
            action.setEnabled(current is not None and not locked)
        self.unwrap_action.setEnabled(isinstance(current, LoopBlock) and not locked)
        self.reduce_mode_action.setEnabled(isinstance(current, LoopBlock) and not locked)
        self.start_from_action.setEnabled(current is not None and self._start_from_allowed)