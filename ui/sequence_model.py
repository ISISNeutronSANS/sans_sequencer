"""QAbstractItemModel wrapping the Block tree of a Sequence directly.

The model *is* the editor's source of truth: every structural edit (drag-drop
reorder/renest, wrap-in-loop, delete, ...) mutates `sequence.blocks` in place
through this class so the view, script generation and execution always agree.

Drag-and-drop contract:
  * BLOCK_MIME  -- internal move of existing blocks (JSON list of block ids).
  * SAMPLE_MIME -- external drop from the samples pool (JSON list of sample
    ids); each becomes a new SampleBlock (copy semantics, pool is unchanged).
  * Only LoopBlock rows (and the root) accept drops *onto* them; dropping onto
    any other row (sample run, sample environment, wait) inserts before it.
Moves are performed entirely inside dropMimeData(); removeRows() is
deliberately not implemented so QAbstractItemView's post-move "remove source
rows" step is a no-op.
"""
from __future__ import annotations

import copy
import json
import uuid
from collections import Counter
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Tuple

from PySide6.QtCore import QAbstractItemModel, QByteArray, QMimeData, QModelIndex, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont

from ..blocktree import assign_meas_ids, iter_blocks, temperature_in_effect
from ..models import (REDUCE_MODES, Block, Duration, InstrumentSetupBlock, LoopBlock, SampleBlock, SampleEnvironmentBlock,
                      Sequence, WaitBlock)
from ..scriptgen import run_title
from .formatting import DONE_COLOUR, format_duration, format_number, format_setpoints, format_temperature

BLOCK_MIME = "application/x-sans-sequencer-block-ids"
SAMPLE_MIME = "application/x-sans-sequencer-sample-ids"

COL_STEP, COL_TYPE, COL_POSITION, COL_TEMP, COL_DURATION, COL_SAMPLE_ID, COL_MEAS_ID, COL_BG_UUID, COL_STATUS, COL_REDUCE = range(10)
HEADERS = ["Step", "Type", "Rack / pos", "Temp (\u00b0C)", "Duration", "Sample ID", "Meas ID", "Background ID", "Status",
           "Reduction"]
_REDUCE_MODE_LABELS = {"add": "  [add runs]", "cumulative": "  [cumulative add]"}

# Autoreduction status of a SampleBlock: (text, tooltip, colour) or None.
ReductionProvider = Callable[[str], Optional[Tuple[str, str, str]]]

_CURRENT_BG = QColor("#ffd966")
_CURRENT_LOOP_BG = QColor("#fff2cc")
_ENV_COLOUR = QColor("#1565c0")
_WAIT_COLOUR = QColor("#6a1b9a")
_SETUP_COLOUR = QColor("#00695c")
_INHERITED_COLOUR = QColor("#8a8a8a")
_STATUS_COLOURS = {
    "completed": QColor("#2e7d32"),
    "skipped": QColor("#8a8a8a"),
    "aborted": QColor("#c62828"),
    "done": QColor(DONE_COLOUR),
    "interrupted": QColor("#e65100"),
}


def is_checked(value) -> bool:
    """CheckStateRole values arrive as a Qt.CheckState or a plain int."""
    return getattr(value, "value", value) == Qt.Checked.value


def encode_ids(ids: Iterable[str]) -> QByteArray:
    return QByteArray(json.dumps(list(ids)).encode("utf-8"))


def decode_ids(data: QByteArray) -> List[str]:
    try:
        value = json.loads(bytes(data).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return []
    return [str(v) for v in value] if isinstance(value, list) else []


class SequenceTreeModel(QAbstractItemModel):
    changed = Signal()  # any user edit to the block tree
    done_changed = Signal(str)  # SampleBlock id whose "done" flag was toggled
    blocks_inserted = Signal(list)  # block ids newly placed (moved/added), for re-selection

    def __init__(self, sequence: Optional[Sequence] = None, parent=None) -> None:
        super().__init__(parent)
        self._sequence = sequence or Sequence()
        self._parent_of: Dict[str, Optional[LoopBlock]] = {}
        self._locked = False
        self._current_block_id: Optional[str] = None
        self._current_loops: Dict[str, Tuple[int, int]] = {}  # loop id -> (iteration, count)
        self._run_active = False  # False: _current_loops shows where the last run stopped
        self._status: Dict[str, str] = {}
        self._temperatures: Dict[str, Optional[float]] = {}
        self._reduction: Optional[ReductionProvider] = None
        self._rebuild_parents()

    # ------------------------------------------------------------------ binding

    @property
    def sequence(self) -> Sequence:
        return self._sequence

    def set_sequence(self, sequence: Sequence) -> None:
        self.beginResetModel()
        self._sequence = sequence
        self._status.clear()
        self._current_block_id = None
        self._current_loops.clear()
        self._rebuild_parents()
        self._temperatures = temperature_in_effect(sequence.blocks, sequence.samples)
        assign_meas_ids(sequence.blocks, sequence.samples)
        self.endResetModel()

    def set_locked(self, locked: bool) -> None:
        """While a run is in progress the tree is read-only (no drag/drop/edit)."""
        self._locked = locked
        self._emit_all_changed()

    @property
    def locked(self) -> bool:
        return self._locked

    # ---------------------------------------------------------------- tree utils

    def _rebuild_parents(self) -> None:
        self._parent_of = {}

        def walk(blocks: List[Block], parent: Optional[LoopBlock]) -> None:
            for block in blocks:
                self._parent_of[block.id] = parent
                if isinstance(block, LoopBlock):
                    walk(block.children, block)

        walk(self._sequence.blocks, None)

    def _children(self, parent: Optional[Block]) -> List[Block]:
        if parent is None:
            return self._sequence.blocks
        if isinstance(parent, LoopBlock):
            return parent.children
        return []

    @staticmethod
    def _position(blocks: List[Block], block: Block) -> int:
        for i, candidate in enumerate(blocks):
            if candidate is block:
                return i
        raise ValueError("block not found in its parent list")

    def iter_blocks(self) -> Iterator[Block]:
        def walk(blocks: List[Block]) -> Iterator[Block]:
            for block in blocks:
                yield block
                if isinstance(block, LoopBlock):
                    yield from walk(block.children)

        return walk(self._sequence.blocks)

    def find_block(self, block_id: str) -> Optional[Block]:
        for block in self.iter_blocks():
            if block.id == block_id:
                return block
        return None

    def parent_block(self, block: Block) -> Optional[LoopBlock]:
        return self._parent_of.get(block.id)

    def _ancestors(self, block: Block) -> List[LoopBlock]:
        result = []
        parent = self._parent_of.get(block.id)
        while parent is not None:
            result.append(parent)
            parent = self._parent_of.get(parent.id)
        return result

    def block_from_index(self, index: QModelIndex) -> Optional[Block]:
        if not index.isValid():
            return None
        return index.internalPointer()

    def index_for_block(self, block: Optional[Block], column: int = 0) -> QModelIndex:
        if block is None:
            return QModelIndex()
        siblings = self._children(self._parent_of.get(block.id))
        return self.createIndex(self._position(siblings, block), column, block)

    def _topmost(self, block_ids: Iterable[str]) -> List[Block]:
        """Resolve ids to blocks in tree order, dropping any whose ancestor is also included."""
        wanted = set(block_ids)
        result: List[Block] = []

        def walk(blocks: List[Block]) -> None:
            for block in blocks:
                if block.id in wanted:
                    result.append(block)
                elif isinstance(block, LoopBlock):
                    walk(block.children)

        walk(self._sequence.blocks)
        return result

    def usage_counts(self) -> Counter:
        return Counter(b.sample_id for b in self.iter_blocks() if isinstance(b, SampleBlock))

    # ------------------------------------------------------------- Qt model API

    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:
        if column < 0 or column >= len(HEADERS):
            return QModelIndex()
        siblings = self._children(self.block_from_index(parent))
        if 0 <= row < len(siblings):
            return self.createIndex(row, column, siblings[row])
        return QModelIndex()

    def parent(self, index: QModelIndex = None):  # type: ignore[override]
        if index is None:  # plain QObject.parent() call
            return super().parent()
        block = self.block_from_index(index)
        if block is None:
            return QModelIndex()
        return self.index_for_block(self._parent_of.get(block.id))

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid() and parent.column() != 0:
            return 0
        return len(self._children(self.block_from_index(parent)))

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(HEADERS)

    def headerData(self, section: int, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and 0 <= section < len(HEADERS):
            return HEADERS[section]
        return None

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemIsDropEnabled if not self._locked else Qt.NoItemFlags
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        block = self.block_from_index(index)
        if isinstance(block, SampleBlock) and index.column() == COL_STEP:
            flags |= Qt.ItemIsUserCheckable  # "done" stays toggleable while running
        if self._locked:
            return flags
        flags |= Qt.ItemIsDragEnabled
        if isinstance(block, LoopBlock):
            flags |= Qt.ItemIsDropEnabled
            if index.column() == COL_STEP:
                flags |= Qt.ItemIsEditable
        return flags

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        block = self.block_from_index(index)
        if block is None:
            return None
        col = index.column()
        if isinstance(block, LoopBlock):
            return self._loop_data(block, col, role)
        if isinstance(block, SampleEnvironmentBlock):
            return self._environment_data(block, col, role)
        if isinstance(block, WaitBlock):
            return self._wait_data(block, col, role)
        if isinstance(block, InstrumentSetupBlock):
            return self._setup_data(block, col, role)
        return self._sample_data(block, col, role)

    def _run_state_data(self, block: Block, col: int, role):
        """Highlighting / status shared by every leaf row (None = not handled)."""
        is_current = block.id == self._current_block_id
        status = self._status.get(block.id)
        if role == Qt.DisplayRole and col == COL_STATUS:
            return "running\u2026" if is_current else (status or "")
        if role == Qt.BackgroundRole and is_current:
            return QBrush(_CURRENT_BG)
        if role == Qt.ForegroundRole:
            if is_current:
                return QBrush(QColor("black"))
            if col == COL_STATUS and status in _STATUS_COLOURS:
                return QBrush(_STATUS_COLOURS[status])
            if status == "skipped":
                return QBrush(_STATUS_COLOURS["skipped"])
        if role == Qt.FontRole and is_current:
            font = QFont()
            font.setBold(True)
            return font
        return None

    def _environment_data(self, block: SampleEnvironmentBlock, col: int, role):
        if role == Qt.DisplayRole:
            if col == COL_STEP:
                eq = f", equilibrate {format_duration(block.equilibration)}" if block.equilibration else ""
                reuse = " [reuse MEAS:ID]" if not block.new_meas_id else ""
                return f"Temperature: {format_setpoints(block.setpoints)}{eq}{reuse}"
            if col == COL_TYPE:
                return "ENV"
            if col == COL_POSITION:
                return ", ".join(block.setpoints)
            if col == COL_TEMP:
                return " / ".join(format_number(v) for v in block.setpoints.values())
            if col == COL_DURATION:
                return format_duration(block.equilibration) if block.equilibration else ""
        if role == Qt.ToolTipRole:
            meas_note = (
                "Returning to a previous temperature (e.g. on cooling) allocates a new MEAS:ID."
                if block.new_meas_id
                else "Returning to a previous temperature reuses the earlier MEAS:ID for that temperature."
            )
            return (
                "Sample environment: sets the temperature of the listed racks (other racks keep their "
                "setpoint) for every following step until the next Temperature step, then waits the "
                f"equilibration time.\n{meas_note}\nDouble-click to edit."
            )
        state = self._run_state_data(block, col, role)
        if state is not None:
            return state
        if role == Qt.ForegroundRole:
            return QBrush(_ENV_COLOUR)
        return None

    @staticmethod
    def describe_setup(block: InstrumentSetupBlock) -> str:
        parts = [f"SANS {block.sans_dae}", f"TRANS {block.trans_dae}"]
        if block.sans_trans_dae:
            parts.append(f"SANS/TRANS {block.sans_trans_dae}")
        if block.aperture:
            parts.append(f"aperture {block.aperture}")
        parts.append(f"{block.geometry} {block.describe_size()}")
        parts.append(f"thickness {block.thickness:g} mm")
        if block.commands:
            parts.append(f"{len(block.commands)} command{'s' if len(block.commands) != 1 else ''}")
        return " \u00b7 ".join(parts)

    def _setup_data(self, block: InstrumentSetupBlock, col: int, role):
        if role == Qt.DisplayRole:
            if col == COL_STEP:
                return f"Instrument setup: {self.describe_setup(block)}"
            if col == COL_TYPE:
                return "SETUP"
        if role == Qt.ToolTipRole:
            commands = "".join(f"\n    {c}" for c in block.commands)
            return (
                "Instrument setup for the runs that follow (until the next Instrument setup step):\n"
                f"  do_sans(dae={block.sans_dae!r}), do_trans(dae={block.trans_dae!r})"
                + (f", SANS/TRANS dae={block.sans_trans_dae!r}" if block.sans_trans_dae else "")
                + f"\n  aperture: {block.aperture or 'unchanged'}"
                f"\n  sample: {block.geometry}, {block.describe_size()}, "
                f"default thickness {block.thickness:g} mm"
                + (f"\n  extra commands:{commands}" if commands else "")
                + "\nDouble-click to edit."
            )
        state = self._run_state_data(block, col, role)
        if state is not None:
            return state
        if role == Qt.ForegroundRole:
            return QBrush(_SETUP_COLOUR)
        if role == Qt.FontRole and col == COL_STEP:
            font = QFont()
            font.setBold(True)
            return font
        return None

    def _wait_data(self, block: WaitBlock, col: int, role):
        if role == Qt.DisplayRole:
            if col == COL_STEP:
                return f"Wait {format_duration(block.duration)}"
            if col == COL_TYPE:
                return "WAIT"
            if col == COL_DURATION:
                return format_duration(block.duration)
        if role == Qt.ToolTipRole:
            return "Pause (e.g. extra equilibration time); nothing is sent to the instrument.\nDouble-click to edit."
        state = self._run_state_data(block, col, role)
        if state is not None:
            return state
        if role == Qt.ForegroundRole:
            return QBrush(_WAIT_COLOUR)
        return None

    def _loop_data(self, block: LoopBlock, col: int, role):
        active = block.id in self._current_loops
        if role == Qt.DisplayRole:
            if col == COL_STEP:
                n = len(block.children)
                mode = _REDUCE_MODE_LABELS.get(getattr(block, "reduce_mode", "each"), "")
                return f"Repeat \u00d7 {block.repeat_count}   ({n} item{'s' if n != 1 else ''}){mode}"
            if col == COL_STATUS and active:
                iteration, _count = self._current_loops[block.id]
                prefix = "iteration" if self._run_active else "stopped in"
                return f"{prefix} {iteration + 1}/{block.repeat_count}"
            return None
        if role == Qt.EditRole and col == COL_STEP:
            return block.repeat_count
        if role == Qt.ToolTipRole:
            where = ""
            if active:
                iteration, _count = self._current_loops[block.id]
                where = (
                    f"\nThe run is in iteration {iteration + 1} of {block.repeat_count}."
                    if self._run_active else
                    f"\nThe last run stopped in iteration {iteration + 1} of {block.repeat_count}."
                )
            return (
                "Loop: double-click to change the repeat count; drop steps onto it to nest them.\n"
                "Right-click \u2192 \u201cStart from here\u2026\u201d to run (or continue) from a chosen iteration.\n"
                + {
                    "add": "Autoreduction: the SANS runs of each step are added over all iterations and reduced "
                           "once, when the loop ends.",
                    "cumulative": "Autoreduction: after every iteration the SANS runs of each step so far are "
                                  "added and reduced.",
                }.get(getattr(block, "reduce_mode", "each"), "Autoreduction: every run is reduced on its own.")
                + where
            )
        if role == Qt.FontRole and col == COL_STEP:
            font = QFont()
            font.setItalic(True)
            return font
        if role == Qt.BackgroundRole and active:
            return QBrush(_CURRENT_LOOP_BG)
        if role == Qt.ForegroundRole and active:
            return QBrush(QColor("black"))
        if role == Qt.FontRole and col == COL_STATUS and active:
            font = QFont()
            font.setBold(True)
            return font
        return None

    def _reduction_data(self, block: Block, role):
        if self._reduction is None or not isinstance(block, SampleBlock):
            return None
        try:
            info = self._reduction(block.id)
        except Exception:
            return None
        if not info:
            return None
        text, tooltip, colour = info
        if role == Qt.DisplayRole:
            return text
        if role == Qt.ToolTipRole:
            return tooltip
        if role == Qt.ForegroundRole and colour and block.id != self._current_block_id:
            return QBrush(QColor(colour))
        return None

    def _sample_data(self, block: SampleBlock, col: int, role):
        if col == COL_REDUCE and role in (Qt.DisplayRole, Qt.ToolTipRole, Qt.ForegroundRole):
            return self._reduction_data(block, role)
        sample = self._sequence.samples.get(block.sample_id)
        is_current = block.id == self._current_block_id
        status = self._status.get(block.id)
        temperature = self._temperatures.get(block.id)
        if role == Qt.CheckStateRole and col == COL_STEP:
            return Qt.Checked if block.done else Qt.Unchecked
        if role == Qt.DisplayRole:
            if sample is None:
                return "<missing sample>" if col == COL_STEP else None
            if col == COL_STEP:
                return run_title(sample)
            if col == COL_TYPE:
                return sample.run_type.value
            if col == COL_POSITION:
                return f"{sample.rack} / {sample.rack_position}"
            if col == COL_TEMP:
                return format_temperature(temperature)
            if col == COL_DURATION:
                return format_duration(sample.duration)
            if col == COL_SAMPLE_ID:
                return sample.sample_uuid
            if col == COL_MEAS_ID:
                return block.meas_id
            if col == COL_BG_UUID:
                return sample.background_uuid
            if col == COL_STATUS:
                if is_current:
                    return "running\u2026"
                return status or ("done \u2014 will skip" if block.done else "")
            return None
        if role == Qt.ToolTipRole and sample is not None:
            done_note = "\nMarked DONE: enough data collected here, this step will be skipped." if block.done else ""
            return (
                f"{run_title(sample)}\n{sample.run_type.value} at rack {sample.rack}, position {sample.rack_position}\n"
                f"Rack {sample.rack} temperature in effect: {format_temperature(temperature)} \u00b0C "
                f"(set by the Temperature step above)\n"
                f"Duration: {format_duration(sample.duration)}, thickness "
                f"{format_number(sample.thickness) + ' mm' if sample.thickness is not None else 'default (Instrument setup)'}\n"
                f"Background: {sample.background or '<none>'}\n"
                f"Sample ID (ID): {sample.sample_uuid}\n"
                f"Measurement ID (MEAS:ID): {block.meas_id}\n"
                f"Background ID (MEAS:SUBID): {sample.background_uuid or '<none>'}"
                f"{done_note}\n"
                "Tick the box once enough data has been collected for this step. Only this step is "
                "skipped; other steps measuring the same sample (e.g. at another temperature) still run."
            )
        if role == Qt.BackgroundRole and is_current:
            return QBrush(_CURRENT_BG)
        if role == Qt.ForegroundRole:
            if is_current:
                return QBrush(QColor("black"))
            if col == COL_STATUS and status in _STATUS_COLOURS:
                return QBrush(_STATUS_COLOURS[status])
            if block.done:
                return QBrush(QColor(DONE_COLOUR))
            if status == "skipped":
                return QBrush(_STATUS_COLOURS["skipped"])
            if col == COL_TEMP:
                return QBrush(_INHERITED_COLOUR)
        if role == Qt.FontRole:
            font = QFont()
            font.setBold(is_current)
            font.setItalic(block.done)
            return font
        return None

    def setData(self, index: QModelIndex, value, role=Qt.EditRole) -> bool:
        block = self.block_from_index(index)
        if isinstance(block, SampleBlock) and role == Qt.CheckStateRole and index.column() == COL_STEP:
            return self.set_step_done(block.id, is_checked(value))
        if self._locked or not isinstance(block, LoopBlock) or index.column() != COL_STEP or role != Qt.EditRole:
            return False
        try:
            count = int(value)
        except (TypeError, ValueError):
            return False
        if count < 1 or count == block.repeat_count:
            return False
        block.repeat_count = count
        self.dataChanged.emit(index, index.siblingAtColumn(COL_STATUS))
        self.changed.emit()
        return True

    # ------------------------------------------------------------ drag and drop

    def mimeTypes(self) -> List[str]:
        return [BLOCK_MIME, SAMPLE_MIME]

    def mimeData(self, indexes) -> QMimeData:
        picked = [self.block_from_index(i).id for i in indexes if i.isValid()]
        mime = QMimeData()
        mime.setData(BLOCK_MIME, encode_ids(b.id for b in self._topmost(picked)))
        return mime

    def supportedDragActions(self):
        return Qt.MoveAction

    def supportedDropActions(self):
        return Qt.MoveAction | Qt.CopyAction

    def _resolve_drop_target(self, row: int, parent: QModelIndex) -> Tuple[Optional[LoopBlock], int]:
        target = self.block_from_index(parent)
        if target is not None and not isinstance(target, LoopBlock):
            # dropped *onto* a leaf row: insert before it, in its parent
            row = parent.row()
            target = self._parent_of.get(target.id)
        siblings = self._children(target)
        if row < 0 or row > len(siblings):
            row = len(siblings)
        return target, row

    def _is_valid_move_target(self, blocks: List[Block], target: Optional[LoopBlock]) -> bool:
        if target is None:
            return True
        lineage = [target] + self._ancestors(target)
        return not any(moving is node for moving in blocks for node in lineage)

    def canDropMimeData(self, data: QMimeData, action, row: int, column: int, parent: QModelIndex) -> bool:
        if self._locked:
            return False
        if data.hasFormat(SAMPLE_MIME):
            return True
        if data.hasFormat(BLOCK_MIME):
            target, _row = self._resolve_drop_target(row, parent)
            blocks = self._topmost(decode_ids(data.data(BLOCK_MIME)))
            return bool(blocks) and self._is_valid_move_target(blocks, target)
        return False

    def dropMimeData(self, data: QMimeData, action, row: int, column: int, parent: QModelIndex) -> bool:
        if action == Qt.IgnoreAction:
            return True
        if not self.canDropMimeData(data, action, row, column, parent):
            return False
        target, row = self._resolve_drop_target(row, parent)
        if data.hasFormat(SAMPLE_MIME):
            return bool(self.append_samples(decode_ids(data.data(SAMPLE_MIME)), target, row))
        return self.move_blocks(decode_ids(data.data(BLOCK_MIME)), target, row)

    # ----------------------------------------------------------- edit operations

    def insert_blocks(
        self, blocks: List[Block], target: Optional[LoopBlock] = None, row: Optional[int] = None
    ) -> List[Block]:
        if self._locked or not blocks:
            return []
        siblings = self._children(target)
        if row is None or row < 0 or row > len(siblings):
            row = len(siblings)
        self.beginInsertRows(self.index_for_block(target), row, row + len(blocks) - 1)
        siblings[row:row] = blocks
        self._rebuild_parents()
        self.endInsertRows()
        self._after_edit(blocks)
        return blocks

    def append_samples(
        self, sample_ids: Iterable[str], target: Optional[LoopBlock] = None, row: Optional[int] = None
    ) -> List[Block]:
        blocks = [SampleBlock(s) for s in sample_ids if s in self._sequence.samples]
        return self.insert_blocks(blocks, target, row)

    def move_blocks(self, block_ids: Iterable[str], target: Optional[LoopBlock], row: int) -> bool:
        if self._locked:
            return False
        blocks = self._topmost(block_ids)
        if not blocks or not self._is_valid_move_target(blocks, target):
            return False
        destination = self._children(target)
        for block in blocks:
            source_parent = self._parent_of.get(block.id)
            source = self._children(source_parent)
            source_row = self._position(source, block)
            if source is destination and source_row < row:
                row -= 1
            self.beginRemoveRows(self.index_for_block(source_parent), source_row, source_row)
            source.pop(source_row)
            self.endRemoveRows()
            self.beginInsertRows(self.index_for_block(target), row, row)
            destination.insert(row, block)
            self._rebuild_parents()
            self.endInsertRows()
            row += 1
        self._after_edit(blocks)
        return True

    def remove_blocks(self, block_ids: Iterable[str]) -> int:
        if self._locked:
            return 0
        blocks = self._topmost(block_ids)
        for block in blocks:
            parent = self._parent_of.get(block.id)
            siblings = self._children(parent)
            row = self._position(siblings, block)
            self.beginRemoveRows(self.index_for_block(parent), row, row)
            siblings.pop(row)
            self.endRemoveRows()
            self._rebuild_parents()
        if blocks:
            self._emit_all_changed()
            self.changed.emit()
        return len(blocks)

    def add_environment(
        self,
        setpoints: Dict[str, float],
        equilibration: Optional[Duration] = None,
        target: Optional[LoopBlock] = None,
        row: Optional[int] = None,
        new_meas_id: bool = True,
    ) -> Optional[SampleEnvironmentBlock]:
        block = SampleEnvironmentBlock(setpoints, equilibration, new_meas_id=new_meas_id)
        return block if self.insert_blocks([block], target, row) else None

    def add_wait(
        self, duration: Duration, target: Optional[LoopBlock] = None, row: Optional[int] = None
    ) -> Optional[WaitBlock]:
        block = WaitBlock(duration)
        return block if self.insert_blocks([block], target, row) else None

    def add_instrument_setup(
        self, block: InstrumentSetupBlock, target: Optional[LoopBlock] = None, row: Optional[int] = None
    ) -> Optional[InstrumentSetupBlock]:
        return block if self.insert_blocks([block], target, row) else None

    def update_block(self, block_id: str, **attributes) -> bool:
        """Change fields of an environment / wait / setup block in place (keeps its id)."""
        block = self.find_block(block_id)
        if self._locked or not isinstance(block, (SampleEnvironmentBlock, WaitBlock, InstrumentSetupBlock)):
            return False
        for name, value in attributes.items():
            if not hasattr(block, name):
                raise AttributeError(f"{type(block).__name__} has no attribute {name!r}")
            setattr(block, name, value)
        self._emit_all_changed()  # temperatures in effect below it may change
        self.changed.emit()
        return True

    def set_step_done(self, block_id: str, done: bool) -> bool:
        """Mark one SampleBlock done (allowed even while a run is in progress)."""
        block = self.find_block(block_id)
        if not isinstance(block, SampleBlock) or block.done == done:
            return False
        block.done = done
        idx = self.index_for_block(block)
        self.dataChanged.emit(idx, idx.siblingAtColumn(COL_STATUS))
        self.changed.emit()
        self.done_changed.emit(block_id)
        return True

    def remove_sample_references(self, sample_id: str) -> int:
        ids = [b.id for b in self.iter_blocks() if isinstance(b, SampleBlock) and b.sample_id == sample_id]
        return self.remove_blocks(ids)

    def new_loop(
        self, target: Optional[LoopBlock] = None, row: Optional[int] = None, repeat_count: int = 2
    ) -> Optional[LoopBlock]:
        loop = LoopBlock(repeat_count=repeat_count)
        return loop if self.insert_blocks([loop], target, row) else None

    def wrap_in_loop(self, block_ids: Iterable[str], repeat_count: int = 2) -> Optional[LoopBlock]:
        """Wrap sibling blocks into a new loop placed where the first of them was."""
        blocks = self._topmost(block_ids)
        if self._locked or not blocks:
            return None
        parents = {id(self._parent_of.get(b.id)) for b in blocks}
        if len(parents) != 1:
            return None
        parent = self._parent_of.get(blocks[0].id)
        row = min(self._position(self._children(parent), b) for b in blocks)
        loop = LoopBlock(repeat_count=repeat_count)
        self.insert_blocks([loop], parent, row)
        self.move_blocks([b.id for b in blocks], loop, 0)
        self.blocks_inserted.emit([loop.id])
        return loop

    def unwrap_loop(self, loop_id: str) -> bool:
        loop = self.find_block(loop_id)
        if self._locked or not isinstance(loop, LoopBlock):
            return False
        parent = self._parent_of.get(loop.id)
        row = self._position(self._children(parent), loop)
        children = list(loop.children)
        if children:
            self.move_blocks([c.id for c in children], parent, row)
        self.remove_blocks([loop.id])
        if children:
            self.blocks_inserted.emit([c.id for c in children])
        return True

    def shift_block(self, block_id: str, delta: int) -> bool:
        """Move a block up (-1) or down (+1) among its siblings."""
        block = self.find_block(block_id)
        if self._locked or block is None:
            return False
        parent = self._parent_of.get(block.id)
        siblings = self._children(parent)
        row = self._position(siblings, block)
        new_row = row + delta
        if new_row < 0 or new_row >= len(siblings):
            return False
        return self.move_blocks([block.id], parent, new_row + (1 if delta > 0 else 0))

    def duplicate_blocks(self, block_ids: Iterable[str]) -> List[Block]:
        blocks = self._topmost(block_ids)
        if self._locked or not blocks:
            return []
        last = blocks[-1]
        parent = self._parent_of.get(last.id)
        row = self._position(self._children(parent), last) + 1
        return self.insert_blocks([self._clone(b) for b in blocks], parent, row)

    @staticmethod
    def _clone(block: Block) -> Block:
        clone = copy.deepcopy(block)

        def reassign(b: Block) -> None:
            b.id = str(uuid.uuid4())
            if isinstance(b, SampleBlock):
                b.done = False  # a duplicated step starts fresh
                b.meas_id = ""  # recomputed for its new position/conditions
            if isinstance(b, LoopBlock):
                for child in b.children:
                    reassign(child)

        reassign(clone)
        return clone

    def _after_edit(self, blocks: List[Block]) -> None:
        self._emit_all_changed()  # loop "(n items)" labels anywhere may have changed
        self.changed.emit()
        self.blocks_inserted.emit([b.id for b in blocks])

    # -------------------------------------------------------------- run status

    def clear_run_state(self) -> None:
        self._current_block_id = None
        self._current_loops.clear()
        self._status.clear()
        self._emit_all_changed()

    def set_run_active(self, active: bool) -> None:
        """While inactive, the loop rows keep showing where the last run stopped."""
        self._run_active = active
        self._emit_all_changed()

    def set_current_block(self, block_id: Optional[str], loop_info: Tuple = ()) -> None:
        self._current_block_id = block_id
        if block_id is not None or loop_info:
            self._current_loops = {loop_id: (iteration, count) for loop_id, iteration, count in loop_info}
        self._emit_all_changed()

    def clear_loop_position(self) -> None:
        """Forget which loop iterations the last run was in (e.g. it completed)."""
        self._current_loops.clear()
        self._emit_all_changed()

    def current_loop_iterations(self) -> Dict[str, int]:
        """Loop id -> 0-based iteration of the run in progress (or where it stopped)."""
        return {loop_id: it for loop_id, (it, _n) in self._current_loops.items()}

    def statuses(self) -> Dict[str, str]:
        return dict(self._status)

    def restore_run_state(self, statuses: Dict[str, str], loop_iterations: Dict[str, int],
                          stopped_block_id: Optional[str] = None) -> None:
        """Show a checkpointed run (after a crash): step statuses and the loop iterations."""
        self._status = dict(statuses)
        if stopped_block_id:  # (may have "completed" from an earlier loop iteration)
            self._status[stopped_block_id] = "interrupted"
        self._current_block_id = None
        self._run_active = False
        self._current_loops = {}
        for loop_id, it in loop_iterations.items():
            loop = self.find_block(loop_id)
            if isinstance(loop, LoopBlock):
                self._current_loops[loop_id] = (it, loop.repeat_count)
        self._emit_all_changed()

    def set_block_status(self, block_id: str, status: str) -> None:
        self._status[block_id] = status
        if self._current_block_id == block_id:
            self._current_block_id = None
        block = self.find_block(block_id)
        if block is not None:
            idx = self.index_for_block(block)
            self.dataChanged.emit(idx, idx.siblingAtColumn(COL_STATUS))

    # ------------------------------------------------------------ autoreduction

    def set_reduction_provider(self, provider: Optional[ReductionProvider]) -> None:
        self._reduction = provider
        self._emit_all_changed()

    def refresh_reduction(self, block_ids: Optional[Iterable[str]] = None) -> None:
        """Repaint the Reduction column of the given blocks (all blocks when None)."""
        if block_ids is None:
            block_ids = [b.id for b in iter_blocks(self._sequence.blocks)]
        for block_id in block_ids:
            block = self.find_block(block_id)
            if block is not None:
                idx = self.index_for_block(block, COL_REDUCE)
                if idx.isValid():
                    self.dataChanged.emit(idx, idx)

    def set_loop_reduce_mode(self, loop_id: str, mode: str) -> bool:
        block = self.find_block(loop_id)
        if self._locked or not isinstance(block, LoopBlock) or mode not in REDUCE_MODES or block.reduce_mode == mode:
            return False
        block.reduce_mode = mode
        idx = self.index_for_block(block)
        self.dataChanged.emit(idx, idx.siblingAtColumn(COL_REDUCE))
        self.changed.emit()
        return True

    def refresh(self) -> None:
        """Re-read sample details (e.g. after the pool was edited)."""
        self._emit_all_changed()

    def _emit_all_changed(self) -> None:
        self._temperatures = temperature_in_effect(self._sequence.blocks, self._sequence.samples)
        assign_meas_ids(self._sequence.blocks, self._sequence.samples)

        def walk(parent_index: QModelIndex) -> None:
            rows = self.rowCount(parent_index)
            if rows == 0:
                return
            self.dataChanged.emit(
                self.index(0, 0, parent_index), self.index(rows - 1, len(HEADERS) - 1, parent_index)
            )
            for r in range(rows):
                child = self.index(r, 0, parent_index)
                if isinstance(self.block_from_index(child), LoopBlock):
                    walk(child)

        walk(QModelIndex())