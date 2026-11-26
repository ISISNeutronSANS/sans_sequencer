"""Preview / copy / save the generated genie_python script."""
from __future__ import annotations

from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)


class ScriptDialog(QDialog):
    def __init__(self, script_text: str, suggested_name: str = "sans_sequence.py", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Generated genie_python script")
        self.resize(820, 640)
        self._suggested_name = suggested_name
        self.saved_path = ""

        note = QLabel("Review the script before running it on the instrument. Edits here are not saved back to the sequence.")
        note.setWordWrap(True)
        self.editor = QPlainTextEdit(script_text)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.Monospace)
        self.editor.setFont(mono)
        self.editor.setLineWrapMode(QPlainTextEdit.NoWrap)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        copy_button = QPushButton("Copy")
        copy_button.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.editor.toPlainText()))
        save_button = QPushButton("Save as\u2026")
        save_button.clicked.connect(self._save)
        buttons.addButton(copy_button, QDialogButtonBox.ActionRole)
        buttons.addButton(save_button, QDialogButtonBox.ActionRole)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(note)
        layout.addWidget(self.editor, 1)
        layout.addWidget(buttons)

    def _save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save script", self._suggested_name, "Python (*.py)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.editor.toPlainText())
        except OSError as exc:
            QMessageBox.critical(self, "Save failed", str(exc))
            return
        self.saved_path = path