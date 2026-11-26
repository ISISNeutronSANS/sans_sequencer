"""QWizard over importer.ImportSession: file -> column mapping -> validation -> commit."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWizard,
    QWizardPage,
)

from ..importer import (
    ALL_FIELDS,
    REQUIRED_FIELDS,
    ColumnMapping,
    ImportSession,
    Severity,
    ValidationResult,
    load_table,
    suggest_mapping,
    summarize,
)
from ..models import DEFAULT_RACKS, Sample

FIELD_LABELS = {
    "name": "Sample name",
    "rack": "Rack (T / B)",
    "rack_position": "Position in rack",
    "trans_duration": "TRANS duration",
    "trans_unit": "TRANS unit",
    "sans_duration": "SANS duration",
    "sans_unit": "SANS unit",
    "thickness": "Thickness (mm)",
    "notes": "Notes",
    "temperature": "Temperature",
}
_PREVIEW_ROWS = 15
_UNMAPPED = "\u2014 not mapped \u2014"


class _FilePage(QWizardPage):
    def __init__(self, wizard: "ImportWizard") -> None:
        super().__init__()
        self._wizard = wizard
        self.setTitle("Choose a spreadsheet")
        self.setSubTitle("CSV or Excel (.xlsx) with one row per sample and a header row.")
        self.path_edit = QLineEdit()
        self.path_edit.textChanged.connect(self.completeChanged)
        browse = QPushButton("Browse\u2026")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.path_edit, 1)
        row.addWidget(browse)
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        note = QLabel(
            "One row per sample: <b>Sample Name | Rack | Rack Position | TRANS Duration | Unit | "
            "SANS Duration | Unit | Notes</b>. Rack is T (top row) or B (bottom row); units are "
            "s / min / \u00b5A\u00b7h (uamps). Each row becomes a TRANS and a SANS run. "
            "<b>Leave the TRANS duration empty</b> for a combined SANS/TRANS run using the beamstop "
            "transmission monitor (SANS2D, ZOOM). Header names do not need to match exactly \u2014 "
            "you can map them on the next page.<br><br>"
            "Temperatures are not imported: each rack's temperature is set with Temperature steps in "
            "the sequence editor, and a sample is measured at the temperature of the rack it is in."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch(1)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Import samples", str(Path.cwd()), "Spreadsheets (*.csv *.xlsx *.xlsm);;All files (*)"
        )
        if path:
            self.path_edit.setText(path)

    def isComplete(self) -> bool:
        path = Path(self.path_edit.text().strip())
        return path.is_file() and path.suffix.lower() in (".csv", ".xlsx", ".xlsm")

    def validatePage(self) -> bool:
        path = self.path_edit.text().strip()
        try:
            headers, rows = load_table(path)
        except Exception as exc:  # malformed workbook, encoding problems, ...
            QMessageBox.critical(self, "Could not read spreadsheet", str(exc))
            return False
        if not headers or not rows:
            QMessageBox.warning(self, "Empty spreadsheet", "No header row or no data rows were found.")
            return False
        self._wizard.path = path
        self._wizard.headers = headers
        self._wizard.rows = rows
        return True


class _MappingPage(QWizardPage):
    def __init__(self, wizard: "ImportWizard") -> None:
        super().__init__()
        self._wizard = wizard
        self.setTitle("Map columns")
        self.setSubTitle("Check which spreadsheet column supplies each field. Required fields are marked *.")
        self.combos: Dict[str, QComboBox] = {}
        form = QFormLayout()
        for field in ALL_FIELDS:
            combo = QComboBox()
            combo.currentIndexChanged.connect(self.completeChanged)
            self.combos[field] = combo
            label = FIELD_LABELS[field] + (" *" if field in REQUIRED_FIELDS else "")
            form.addRow(label, combo)
        self.preview = QTableWidget()
        self.preview.setEditTriggers(QTableWidget.NoEditTriggers)
        self.preview.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(QLabel(f"Preview (first {_PREVIEW_ROWS} rows):"))
        layout.addWidget(self.preview, 1)

    def initializePage(self) -> None:
        headers = self._wizard.headers
        suggested = suggest_mapping(headers)
        for field, combo in self.combos.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(_UNMAPPED, None)
            for header in headers:
                combo.addItem(header, header)
            choice = suggested.header_for(field)
            combo.setCurrentIndex(combo.findData(choice) if choice else 0)
            combo.blockSignals(False)
        rows = self._wizard.rows[:_PREVIEW_ROWS]
        self.preview.clear()
        self.preview.setColumnCount(len(headers))
        self.preview.setHorizontalHeaderLabels(headers)
        self.preview.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, header in enumerate(headers):
                self.preview.setItem(r, c, QTableWidgetItem(row.get(header, "")))
        self.completeChanged.emit()

    def mapping(self) -> ColumnMapping:
        return ColumnMapping({field: combo.currentData() for field, combo in self.combos.items()})

    def isComplete(self) -> bool:
        has_duration = any(self.combos[f].currentData() for f in ("trans_duration", "sans_duration"))
        return has_duration and all(self.combos[f].currentData() for f in REQUIRED_FIELDS)

    def validatePage(self) -> bool:
        self._wizard.mapping = self.mapping()
        return True


class _ValidationPage(QWizardPage):
    def __init__(self, wizard: "ImportWizard") -> None:
        super().__init__()
        self._wizard = wizard
        self.setTitle("Check samples")
        self.setFinalPage(True)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.issues = QTableWidget(0, 4)
        self.issues.setHorizontalHeaderLabels(["Row", "Field", "Severity", "Problem"])
        self.issues.setEditTriggers(QTableWidget.NoEditTriggers)
        self.issues.verticalHeader().setVisible(False)
        header = self.issues.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setStretchLastSection(True)
        self.append_radio = QRadioButton("Add to the existing sample pool")
        self.replace_radio = QRadioButton("Replace the sample pool (clears the sequence)")
        self.append_radio.setChecked(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.summary)
        layout.addWidget(self.issues, 1)
        layout.addWidget(self.append_radio)
        layout.addWidget(self.replace_radio)

    def initializePage(self) -> None:
        wizard = self._wizard
        session = ImportSession(
            racks=wizard.racks,
            beamstop_transmission_monitor=wizard.beamstop_transmission_monitor,
            instrument_name=wizard.instrument_name,
        )
        samples, result = session.run(wizard.path, wizard.mapping)
        wizard.samples, wizard.validation = samples, result
        excluded = len({i.row_index for i in result.issues if i.severity == Severity.ERROR and i.row_index is not None})
        text = f"<b>{summarize(samples)}</b> ready to import." if samples else "<b>Nothing to import.</b>"
        if excluded:
            text += f" <span style='color:#c62828'><b>{excluded}</b> row{'s' if excluded != 1 else ''} excluded because of errors (listed below).</span>"
        self.summary.setText(text)
        self.issues.setRowCount(len(result.issues))
        for r, issue in enumerate(result.issues):
            row_label = "\u2014" if issue.row_index is None else str(issue.row_index + 2)  # +1 header, +1 one-based
            cells = [row_label, FIELD_LABELS.get(issue.field, issue.field), issue.severity.value, issue.message]
            for c, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if issue.severity == Severity.ERROR:
                    item.setForeground(QColor("#c62828"))
                self.issues.setItem(r, c, item)
        self.issues.setVisible(bool(result.issues))
        self.replace_radio.setVisible(wizard.has_existing_samples)
        self.append_radio.setVisible(wizard.has_existing_samples)
        self.completeChanged.emit()

    def isComplete(self) -> bool:
        return bool(self._wizard.samples)

    def validatePage(self) -> bool:
        self._wizard.replace_existing = self.replace_radio.isChecked() and self._wizard.has_existing_samples
        return True


class ImportWizard(QWizard):
    """After exec() == Accepted, read `samples` and `replace_existing`."""

    def __init__(
        self,
        parent=None,
        has_existing_samples: bool = False,
        racks: tuple = DEFAULT_RACKS,
        beamstop_transmission_monitor=None,
        instrument_name: str = "",
        initial_path: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Import samples")
        self.setWizardStyle(QWizard.ModernStyle)
        self.setOption(QWizard.NoBackButtonOnStartPage, True)
        self.resize(760, 560)
        self.has_existing_samples = has_existing_samples
        self.racks = tuple(racks)
        self.beamstop_transmission_monitor = beamstop_transmission_monitor
        self.instrument_name = instrument_name
        self.path = ""
        self.headers: List[str] = []
        self.rows: List[Dict[str, str]] = []
        self.mapping = ColumnMapping({})
        self.samples: List[Sample] = []
        self.validation = ValidationResult()
        self.replace_existing = False

        self.file_page = _FilePage(self)
        self.mapping_page = _MappingPage(self)
        self.validation_page = _ValidationPage(self)
        self.addPage(self.file_page)
        self.addPage(self.mapping_page)
        self.addPage(self.validation_page)
        if initial_path:
            self.file_page.path_edit.setText(initial_path)