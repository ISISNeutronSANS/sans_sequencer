"""QWizard over importer.ImportSession: file -> column mapping -> validation -> commit."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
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

from .file_filters import FILTER_OPTIONS, case_insensitive_filter
from ..importer import (
    ALL_FIELDS,
    REQUIRED_FIELDS,
    ColumnMapping,
    ImportSession,
    Severity,
    ValidationResult,
    all_rows_have_uuids,
    has_existing_uuids,
    load_table,
    suggest_mapping,
    suggest_new_spreadsheet_path,
    summarize,
    write_sample_uuids,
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
    "background": "Background",
    "background_uuid": "Background UUID",
    "notes": "Notes",
    "sample_uuid": "Sample ID (UUID)",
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
            self, "Import samples", self._wizard.default_dir or str(Path.cwd()),
            case_insensitive_filter("Spreadsheets (*.csv *.xlsx *.xlsm);;All files (*)"), options=FILTER_OPTIONS,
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

        # Sample UUID options: reuse vs create new, and save back to spreadsheet
        self.uuid_box = QGroupBox("Sample IDs (UUIDs)")
        uuid_layout = QVBoxLayout(self.uuid_box)
        self.uuid_status = QLabel()
        self.uuid_status.setWordWrap(True)
        self.regenerate_uuids_check = QCheckBox("Create new Sample IDs (UUIDs) instead of reusing existing ones")
        self.regenerate_uuids_check.toggled.connect(self._on_regenerate_toggled)
        self.regenerate_note = QLabel(
            "Existing Sample IDs will be replaced. Saving under a different filename is recommended "
            "(you can still choose the original file to overwrite it)."
        )
        self.regenerate_note.setWordWrap(True)
        self.regenerate_note.setStyleSheet("color: #b26a00;")
        self.regenerate_note.setVisible(False)

        self.write_back_check = QCheckBox("Save Sample IDs back to spreadsheet")
        self.write_back_check.toggled.connect(self._update_save_controls)
        self.save_path_edit = QLineEdit()
        self.save_path_edit.textChanged.connect(self.completeChanged)
        self.browse_save_button = QPushButton("Save as\u2026")
        self.browse_save_button.clicked.connect(self._browse_save_path)
        self.use_original_button = QPushButton("Use original")
        self.use_original_button.setToolTip("Overwrite the original spreadsheet file")
        self.use_original_button.clicked.connect(lambda: self.save_path_edit.setText(self._wizard.path))
        save_row = QHBoxLayout()
        save_row.addWidget(QLabel("File:"))
        save_row.addWidget(self.save_path_edit, 1)
        save_row.addWidget(self.browse_save_button)
        save_row.addWidget(self.use_original_button)

        uuid_layout.addWidget(self.uuid_status)
        uuid_layout.addWidget(self.regenerate_uuids_check)
        uuid_layout.addWidget(self.regenerate_note)
        uuid_layout.addWidget(self.write_back_check)
        uuid_layout.addLayout(save_row)

        layout = QVBoxLayout(self)
        layout.addWidget(self.summary)
        layout.addWidget(self.issues, 1)
        layout.addWidget(self.uuid_box)
        layout.addWidget(self.append_radio)
        layout.addWidget(self.replace_radio)
        self._has_existing = False

    def initializePage(self) -> None:
        wizard = self._wizard
        self._has_existing = has_existing_uuids(wizard.rows, wizard.mapping)
        self.regenerate_uuids_check.blockSignals(True)
        self.regenerate_uuids_check.setChecked(False)
        self.regenerate_uuids_check.setVisible(self._has_existing)
        self.regenerate_uuids_check.blockSignals(False)
        self.regenerate_note.setVisible(False)
        self._run_import()
        all_existing = self._has_existing and all_rows_have_uuids(wizard.samples)
        self.write_back_check.setChecked(bool(wizard.samples) and not all_existing)
        self.save_path_edit.setText(wizard.path)
        self._update_uuid_status()
        self._update_save_controls()
        self.replace_radio.setVisible(wizard.has_existing_samples)
        self.append_radio.setVisible(wizard.has_existing_samples)
        self.completeChanged.emit()

    def _run_import(self) -> None:
        wizard = self._wizard
        session = ImportSession(
            racks=wizard.racks,
            beamstop_transmission_monitor=wizard.beamstop_transmission_monitor,
            instrument_name=wizard.instrument_name,
        )
        samples, result = session.run(
            wizard.path, wizard.mapping, regenerate_uuids=self.regenerate_uuids_check.isChecked()
        )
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
        self.uuid_box.setVisible(bool(samples))

    def _update_uuid_status(self) -> None:
        if not self._wizard.samples:
            self.uuid_status.setText("")
            return
        if self._has_existing:
            if self.regenerate_uuids_check.isChecked():
                self.uuid_status.setText("New Sample IDs (UUIDs) will be generated for all imported samples.")
            elif all_rows_have_uuids(self._wizard.samples):
                self.uuid_status.setText("Existing Sample IDs found for all samples and will be reused.")
            else:
                self.uuid_status.setText(
                    "Existing Sample IDs will be reused; new UUIDs will be generated for rows without one."
                )
        else:
            self.uuid_status.setText("A unique Sample ID (UUID) will be assigned to each physical sample.")

    def _on_regenerate_toggled(self, checked: bool) -> None:
        self._run_import()
        self.regenerate_note.setVisible(checked)
        if checked:
            self.write_back_check.setChecked(True)
            self.save_path_edit.setText(str(suggest_new_spreadsheet_path(self._wizard.path)))
        else:
            all_existing = self._has_existing and all_rows_have_uuids(self._wizard.samples)
            self.write_back_check.setChecked(bool(self._wizard.samples) and not all_existing)
            self.save_path_edit.setText(self._wizard.path)
        self._update_uuid_status()
        self._update_save_controls()
        self.completeChanged.emit()

    def _update_save_controls(self, *_args) -> None:
        enabled = self.write_back_check.isChecked() and bool(self._wizard.samples)
        self.save_path_edit.setEnabled(enabled)
        self.browse_save_button.setEnabled(enabled)
        self.use_original_button.setVisible(self.regenerate_uuids_check.isChecked())
        self.use_original_button.setEnabled(enabled)
        self.completeChanged.emit()

    def _browse_save_path(self) -> None:
        current = self.save_path_edit.text().strip() or self._wizard.path
        suffix = Path(self._wizard.path).suffix.lower()
        filt = "CSV (*.csv);;All files (*)" if suffix == ".csv" else "Excel (*.xlsx *.xlsm);;All files (*)"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save spreadsheet with Sample IDs", current, case_insensitive_filter(filt), options=FILTER_OPTIONS
        )
        if path:
            self.save_path_edit.setText(path)

    def isComplete(self) -> bool:
        if not self._wizard.samples:
            return False
        if self.write_back_check.isChecked() and not self.save_path_edit.text().strip():
            return False
        return True

    def validatePage(self) -> bool:
        wizard = self._wizard
        wizard.replace_existing = self.replace_radio.isChecked() and wizard.has_existing_samples
        wizard.saved_uuids_path = ""
        missing_bg = []
        seen_rows = set()
        for sample in wizard.samples:
            if sample.source_row in seen_rows:
                continue
            seen_rows.add(sample.source_row)
            if not sample.background_uuid:
                missing_bg.append(sample.name)
        if missing_bg:
            listed = ", ".join(missing_bg[:6]) + ("\u2026" if len(missing_bg) > 6 else "")
            answer = QMessageBox.question(
                self,
                "Missing Background UUIDs",
                f"{len(missing_bg)} sample{'s' if len(missing_bg) != 1 else ''} "
                f"({listed}) {'have' if len(missing_bg) != 1 else 'has'} no Background UUID (MEAS:SUBID).\n\n"
                "Consider adding a Background UUID in the spreadsheet (or later in the sample pool).\n"
                "Continue with the import?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if answer != QMessageBox.Yes:
                return False
        if self.write_back_check.isChecked():
            dest = self.save_path_edit.text().strip()
            try:
                write_sample_uuids(
                    wizard.path,
                    dest,
                    wizard.samples,
                    header_name=wizard.mapping.header_for("sample_uuid"),
                    bg_header_name=wizard.mapping.header_for("background_uuid"),
                )
            except Exception as exc:
                QMessageBox.critical(
                    self,
                    "Could not save Sample IDs",
                    f"Failed to write Sample IDs to:\n{dest}\n\n{exc}\n\n"
                    "If the spreadsheet is open in Excel, close it or choose a different filename.",
                )
                return False
            wizard.saved_uuids_path = dest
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
        default_dir: str = "",
    ) -> None:
        super().__init__(parent)
        self.default_dir = default_dir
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
        self.saved_uuids_path = ""

        self.file_page = _FilePage(self)
        self.mapping_page = _MappingPage(self)
        self.validation_page = _ValidationPage(self)
        self.addPage(self.file_page)
        self.addPage(self.mapping_page)
        self.addPage(self.validation_page)
        if initial_path:
            self.file_page.path_edit.setText(initial_path)