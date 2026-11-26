"""Item delegates: combo boxes for enum columns and a spin box for loop repeat counts."""
from __future__ import annotations

from typing import Callable, List, Union

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QSpinBox, QStyledItemDelegate

MAX_REPEAT_COUNT = 9999


class ComboDelegate(QStyledItemDelegate):
    """`choices` is a list, or a callable returning one (re-read on every edit)."""

    def __init__(self, choices: Union[List[str], Callable[[], List[str]]], parent=None) -> None:
        super().__init__(parent)
        self._choices = choices

    def createEditor(self, parent, option, index):
        combo = QComboBox(parent)
        combo.addItems(self._choices() if callable(self._choices) else self._choices)
        return combo

    def setEditorData(self, editor: QComboBox, index) -> None:
        current = index.data(Qt.EditRole)
        pos = editor.findText(str(current))
        editor.setCurrentIndex(max(pos, 0))

    def setModelData(self, editor: QComboBox, model, index) -> None:
        model.setData(index, editor.currentText(), Qt.EditRole)


class RepeatCountDelegate(QStyledItemDelegate):
    """Spin box editor for LoopBlock repeat counts (>= 1)."""

    def createEditor(self, parent, option, index):
        spin = QSpinBox(parent)
        spin.setRange(1, MAX_REPEAT_COUNT)
        spin.setPrefix("Repeat \u00d7 ")
        return spin

    def setEditorData(self, editor: QSpinBox, index) -> None:
        value = index.data(Qt.EditRole)
        editor.setValue(int(value) if value else 1)

    def setModelData(self, editor: QSpinBox, model, index) -> None:
        editor.interpretText()
        model.setData(index, editor.value(), Qt.EditRole)