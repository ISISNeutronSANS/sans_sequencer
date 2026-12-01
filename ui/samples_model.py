"""Table model over the Sequence's sample pool. Drag source for the sequence editor."""
from __future__ import annotations

from collections import Counter
import re
from typing import Callable, List, Optional

from PySide6.QtCore import QAbstractTableModel, QMimeData, QModelIndex, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont

from ..models import Duration, DurationUnit, RunType, Sample, Sequence, normalize_rack
from .formatting import UNIT_LABELS, format_number
from .sequence_model import SAMPLE_MIME, encode_ids

COL_NAME, COL_RACK, COL_POSITION, COL_VALUE, COL_UNIT, COL_TYPE, COL_THICK, COL_BACKGROUND, COL_SAMPLE_ID, COL_BG_UUID, COL_USED = range(11)
HEADERS = ["Name", "Rack", "Position", "Duration", "Unit", "Type", "Thick (mm)", "Background", "Sample ID", "Background ID", "Used"]
_LABEL_TO_UNIT = {label: unit for unit, label in UNIT_LABELS.items()}

# Role giving a value to sort by (numbers as numbers, run types in measurement order).
SORT_ROLE = Qt.UserRole + 1
_TYPE_ORDER = {RunType.TRANS: 0, RunType.SANS: 1, RunType.SANS_TRANS: 2}
_UNIT_ORDER = {DurationUnit.SECONDS: 0, DurationUnit.MINUTES: 1, DurationUnit.UAMPS: 2}


def _natural(text: str):
    """'10B' after '9B': digit runs compare as numbers."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part.lower()) for part in re.findall(r"\d+|\D+", text)]


class SamplesTableModel(QAbstractTableModel):
    changed = Signal()  # a sample's details were edited / added / removed

    def __init__(self, sequence: Optional[Sequence] = None, parent=None) -> None:
        super().__init__(parent)
        self._sequence = sequence or Sequence()
        self._ids: List[str] = list(self._sequence.samples)
        self._usage_provider: Callable[[], Counter] = Counter
        self._usage: Counter = Counter()
        self._locked = False

    # ------------------------------------------------------------------ binding

    def set_sequence(self, sequence: Sequence) -> None:
        self.beginResetModel()
        self._sequence = sequence
        self._ids = list(sequence.samples)
        self._usage = self._usage_provider()
        self.endResetModel()

    def set_usage_provider(self, provider: Callable[[], Counter]) -> None:
        self._usage_provider = provider
        self.refresh_usage()

    def refresh(self) -> None:
        """Re-read every cell."""
        if self._ids:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._ids) - 1, len(HEADERS) - 1))

    def refresh_usage(self) -> None:
        self._usage = self._usage_provider()
        if self._ids:
            self.dataChanged.emit(self.index(0, COL_USED), self.index(len(self._ids) - 1, COL_USED))

    def set_locked(self, locked: bool) -> None:
        self._locked = locked

    def sample_at(self, row: int) -> Optional[Sample]:
        if 0 <= row < len(self._ids):
            return self._sequence.samples.get(self._ids[row])
        return None

    def sample_ids_for_rows(self, rows: List[int]) -> List[str]:
        """Sample ids for model rows, in the order given (duplicates dropped)."""
        seen = set()
        ids = []
        for r in rows:
            if 0 <= r < len(self._ids) and r not in seen:
                seen.add(r)
                ids.append(self._ids[r])
        return ids

    def row_for_sample(self, sample_id: str) -> int:
        try:
            return self._ids.index(sample_id)
        except ValueError:
            return -1

    # ------------------------------------------------------------- pool edits

    def add_samples(self, samples: List[Sample]) -> None:
        if not samples:
            return
        first = len(self._ids)
        self.beginInsertRows(QModelIndex(), first, first + len(samples) - 1)
        for sample in samples:
            self._sequence.add_sample(sample)
            self._ids.append(sample.id)
        self.endInsertRows()
        self.changed.emit()

    def remove_samples(self, sample_ids: List[str]) -> None:
        for sample_id in sample_ids:
            row = self.row_for_sample(sample_id)
            if row < 0:
                continue
            self.beginRemoveRows(QModelIndex(), row, row)
            del self._ids[row]
            self._sequence.samples.pop(sample_id, None)
            self.endRemoveRows()
        self.refresh_usage()
        self.changed.emit()

    # ------------------------------------------------------------- Qt model API

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._ids)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(HEADERS)

    def headerData(self, section: int, orientation, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal:
            return HEADERS[section] if 0 <= section < len(HEADERS) else None
        return str(section + 1)

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.NoItemFlags
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled
        if index.column() not in (COL_USED, COL_SAMPLE_ID) and not self._locked:
            flags |= Qt.ItemIsEditable
        return flags

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        sample = self.sample_at(index.row()) if index.isValid() else None
        if sample is None:
            return None
        col = index.column()
        if role == SORT_ROLE:
            return self._sort_key(sample, col, index.row())
        if role in (Qt.DisplayRole, Qt.EditRole):
            if col == COL_NAME:
                return sample.name
            if col == COL_RACK:
                return sample.rack
            if col == COL_POSITION:
                return sample.rack_position
            if col == COL_VALUE:
                return format_number(sample.duration.value)
            if col == COL_UNIT:
                return UNIT_LABELS[sample.duration.unit]
            if col == COL_TYPE:
                return sample.run_type.value
            if col == COL_THICK:
                return "" if sample.thickness is None else format_number(sample.thickness)
            if col == COL_BACKGROUND:
                return sample.background
            if col == COL_SAMPLE_ID:
                return sample.sample_uuid
            if col == COL_BG_UUID:
                return sample.background_uuid
            if col == COL_USED:
                count = self._usage.get(sample.id, 0)
                return f"\u00d7{count}" if count else ""
        if role == Qt.TextAlignmentRole and col in (COL_RACK, COL_POSITION, COL_VALUE, COL_THICK, COL_USED):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.FontRole and col == COL_USED and self._usage.get(sample.id, 0) > 1:
            font = QFont()
            font.setBold(True)
            return font
        if role == Qt.ForegroundRole and col == COL_USED and self._usage.get(sample.id, 0) > 1:
            return QBrush(QColor("#b26a00"))
        if role == Qt.ToolTipRole:
            if col == COL_THICK:
                return ("Sample thickness in mm, recorded in the run journal (do_sans/do_trans thickness).\n"
                        "Blank: the default thickness of the Instrument setup step.")
            if col == COL_RACK:
                return (
                    "Sample rack holding this sample. Each rack has its own temperature control:\n"
                    "the sample is measured at its rack's setpoint (set by Temperature steps)."
                )
            if col == COL_BACKGROUND:
                return (
                    "Background sample name to subtract from SANS scattering.\n"
                    "Included in the run title as {sample}_{background}."
                )
            if col == COL_SAMPLE_ID:
                return (
                    f"Sample ID (UUID): {sample.sample_uuid}\n"
                    "Written to ISIS sample parameters via g.change_sample_par('ID', ...).\n"
                    "Shared by TRANS and SANS runs of the same physical sample."
                )
            if col == COL_BG_UUID:
                return (
                    f"Background UUID (MEAS:SUBID): {sample.background_uuid or '<none>'}\n"
                    "Written to ISIS sample parameters via g.change_sample_par('MEAS:SUBID', ...).\n"
                    "Double-click to edit."
                )
            count = self._usage.get(sample.id, 0)
            usage = f"Used {count} time{'s' if count != 1 else ''} in the sequence" if count else "Not yet used in the sequence"
            row_note = f"\nImported from spreadsheet row {sample.source_row + 2}" if sample.source_row is not None else ""
            return (
                f"Rack {sample.rack}, position {sample.rack_position}\n"
                f"Background: {sample.background or '<none>'}\n"
                f"Sample ID: {sample.sample_uuid}\n"
                f"Background ID: {sample.background_uuid or '<none>'}\n"
                f"{usage}{row_note}\nDrag into the sequence to add a run."
            )
        return None

    def _sort_key(self, sample: Sample, col: int, row: int):
        if col == COL_NAME:
            return (sample.name.lower(), row)
        if col == COL_RACK:
            return (sample.rack, _natural(sample.rack_position))
        if col == COL_POSITION:
            return (_natural(sample.rack_position), sample.rack)
        if col == COL_VALUE:
            return (_UNIT_ORDER[sample.duration.unit], sample.duration.value)
        if col == COL_UNIT:
            return (_UNIT_ORDER[sample.duration.unit], row)
        if col == COL_TYPE:
            return (_TYPE_ORDER[sample.run_type], row)
        if col == COL_THICK:
            return (sample.thickness is None, sample.thickness or 0.0)
        if col == COL_BACKGROUND:
            return (sample.background.lower(), row)
        if col == COL_SAMPLE_ID:
            return (sample.sample_uuid, row)
        if col == COL_BG_UUID:
            return (sample.background_uuid, row)
        if col == COL_USED:
            return (self._usage.get(sample.id, 0), row)
        return (row,)

    def setData(self, index: QModelIndex, value, role=Qt.EditRole) -> bool:
        sample = self.sample_at(index.row()) if index.isValid() else None
        if sample is None:
            return False
        col = index.column()
        if role != Qt.EditRole or self._locked:
            return False
        text = str(value).strip() if value is not None else ""
        try:
            if col == COL_NAME:
                if not text:
                    return False
                sample.name = text
            elif col == COL_RACK:
                if not text:
                    return False
                sample.rack = normalize_rack(text)
            elif col == COL_POSITION:
                if not text:
                    return False
                sample.rack_position = text
            elif col == COL_VALUE:
                sample.duration = Duration(float(text), sample.duration.unit)
            elif col == COL_UNIT:
                unit = _LABEL_TO_UNIT.get(text) or DurationUnit(text)
                sample.duration = Duration(sample.duration.value, unit)
            elif col == COL_TYPE:
                sample.run_type = RunType(text.upper())
            elif col == COL_THICK:
                value = float(text) if text else None
                if value is not None and value <= 0:
                    return False
                sample.thickness = value
            elif col == COL_BACKGROUND:
                sample.background = text
            elif col == COL_BG_UUID:
                sample.background_uuid = text
            else:
                return False
        except ValueError:
            return False
        self.dataChanged.emit(index, index)
        self.changed.emit()
        return True

    # ------------------------------------------------------------ drag source

    def mimeTypes(self) -> List[str]:
        return [SAMPLE_MIME]

    def mimeData(self, indexes) -> QMimeData:
        mime = QMimeData()
        mime.setData(SAMPLE_MIME, encode_ids(self.sample_ids_for_rows([i.row() for i in indexes])))
        return mime

    def supportedDragActions(self):
        return Qt.CopyAction