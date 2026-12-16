"""Application settings dialog: data folder (journals, default for sequence files) and journal options."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

KEY_DATA_DIR = "data_dir"
KEY_JOURNAL = "journal_enabled"
KEY_JOURNAL_PDF = "journal_pdf"


class AppPreferences:
    """Typed access to the application settings kept in QSettings."""

    def __init__(self, settings: QSettings) -> None:
        self._s = settings

    @property
    def data_dir(self) -> str:
        return str(self._s.value(KEY_DATA_DIR, "") or "").strip()

    @data_dir.setter
    def data_dir(self, value: str) -> None:
        self._s.setValue(KEY_DATA_DIR, (value or "").strip())

    @property
    def journal_enabled(self) -> bool:
        return self._s.value(KEY_JOURNAL, True, type=bool)

    @journal_enabled.setter
    def journal_enabled(self, value: bool) -> None:
        self._s.setValue(KEY_JOURNAL, bool(value))

    @property
    def journal_pdf(self) -> bool:
        return self._s.value(KEY_JOURNAL_PDF, True, type=bool)

    @journal_pdf.setter
    def journal_pdf(self, value: bool) -> None:
        self._s.setValue(KEY_JOURNAL_PDF, bool(value))

    def usable_data_dir(self) -> str:
        """The data folder if it is set and exists (or can be created), else ''."""
        folder = self.data_dir
        if not folder:
            return ""
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError:
            return ""
        return folder


class AppSettingsDialog(QDialog):
    def __init__(self, prefs: AppPreferences, parent: QWidget = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Application settings")
        self.resize(620, 220)
        self._prefs = prefs

        intro = QLabel(
            "The data folder holds the run journal of each sequence (text and PDF) and is the "
            "default location for saving sequence files, generated scripts, run logs and "
            "imported spreadsheets."
        )
        intro.setWordWrap(True)

        self.data_dir_edit = QLineEdit(prefs.data_dir)
        self.data_dir_edit.setPlaceholderText("e.g. a folder in the experiment's RB directory")
        browse = QPushButton("Browse\u2026")
        browse.clicked.connect(self._browse)
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(self.data_dir_edit, 1)
        row_layout.addWidget(browse)

        self.journal_check = QCheckBox("Write a run journal for each sequence")
        self.journal_check.setChecked(prefs.journal_enabled)
        self.journal_check.setToolTip(
            "Instrument, run number, title, users, start / end time, duration, good \u00b5A\u00b7h and RB number "
            "of every saved run, in <sequence>_journal.txt / .csv"
        )
        self.pdf_check = QCheckBox("Also write the journal as a PDF")
        self.pdf_check.setChecked(prefs.journal_pdf)
        self.journal_check.toggled.connect(self.pdf_check.setEnabled)
        self.pdf_check.setEnabled(self.journal_check.isChecked())

        form = QFormLayout()
        form.addRow("Data folder", row)
        form.addRow("Journal", self.journal_check)
        form.addRow("", self.pdf_check)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addStretch(1)
        layout.addWidget(buttons)

    def _browse(self) -> None:
        start = self.data_dir_edit.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Data folder", start)
        if folder:
            self.data_dir_edit.setText(folder)

    def _accept(self) -> None:
        folder = self.data_dir_edit.text().strip()
        if folder:
            try:
                Path(folder).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                QMessageBox.warning(self, "Data folder", f"Cannot create {folder}:\n{exc}")
                return
        self._prefs.data_dir = folder
        self._prefs.journal_enabled = self.journal_check.isChecked()
        self._prefs.journal_pdf = self.pdf_check.isChecked()
        self.accept()
