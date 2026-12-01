"""Spreadsheet import pipeline: load -> map columns -> normalize -> validate -> Sample list.

Spreadsheet format: ONE ROW PER PHYSICAL SAMPLE
-----------------------------------------------
    Sample Name | Rack | Rack Position | TRANS Duration | Unit | SANS Duration | Unit | Notes
    Sample A    | T    | E             | 5              | uamps| 15            | uamps| ...

Each row is expanded into the runs it implies:
  * TRANS and SANS durations given    -> a TRANS run and a SANS run;
  * only a SANS duration (TRANS blank)-> one combined SANS/TRANS run, which
    records transmission with the monitor on the beamstop (SANS2D, ZOOM);
    on an instrument without one this is flagged (no transmission measured);
  * only a TRANS duration             -> a TRANS run.
Racks are T (top changer row) and B (bottom row); "top"/"bottom" and the
older "1"/"2" are accepted. A unit column belongs to the duration column
just before it, so several columns may all be headed "Unit".

Headless and independently testable -- the ImportWizard UI is a thin caller
of ImportSession.run().
"""
from __future__ import annotations

import csv
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Sequence as SequenceType, Tuple

from .models import DEFAULT_RACKS, Duration, DurationUnit, RunType, Sample, normalize_rack

REQUIRED_FIELDS = ("name", "rack_position")
OPTIONAL_FIELDS = (
    "rack",
    "trans_duration",
    "trans_unit",
    "sans_duration",
    "sans_unit",
    "thickness",
    "background",
    "background_uuid",
    "notes",
    "sample_uuid",
)
ALL_FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS
DURATION_FIELDS = {"trans": ("trans_duration", "trans_unit"), "sans": ("sans_duration", "sans_unit")}
SAMPLE_UUID_HEADER = "Sample ID"
BACKGROUND_UUID_HEADER = "Background UUID"

RawTable = Tuple[List[str], List[Dict[str, str]]]  # (unique headers, rows keyed by them)

_UNIT_SYNONYMS = {
    "s": DurationUnit.SECONDS,
    "sec": DurationUnit.SECONDS,
    "secs": DurationUnit.SECONDS,
    "second": DurationUnit.SECONDS,
    "seconds": DurationUnit.SECONDS,
    "min": DurationUnit.MINUTES,
    "mins": DurationUnit.MINUTES,
    "minute": DurationUnit.MINUTES,
    "minutes": DurationUnit.MINUTES,
    "uamp": DurationUnit.UAMPS,
    "uamps": DurationUnit.UAMPS,
    "uamp-hours": DurationUnit.UAMPS,
    "uamp-hour": DurationUnit.UAMPS,
    "microamp-hours": DurationUnit.UAMPS,
    "microamphours": DurationUnit.UAMPS,
    "uah": DurationUnit.UAMPS,
    "µa·h": DurationUnit.UAMPS,
    "µah": DurationUnit.UAMPS,
}

# Temperature is not imported: it is set in the sequence editor with
# Temperature steps. A column that looks like one triggers a warning.
_TEMPERATURE_HEADER_HINTS = ("temperature", "temp", "setpoint")


def _normalize_header(header: str) -> str:
    return "".join(ch for ch in header.lower() if ch.isalnum())


class Severity(Enum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class ImportIssue:
    row_index: Optional[int]  # None for whole-table issues (e.g. missing mapping)
    field: str
    message: str
    severity: Severity


@dataclass
class ValidationResult:
    issues: List[ImportIssue] = field(default_factory=list)

    def add(self, row_index: Optional[int], field_name: str, message: str, severity: Severity) -> None:
        self.issues.append(ImportIssue(row_index, field_name, message, severity))

    @property
    def has_errors(self) -> bool:
        return any(issue.severity == Severity.ERROR for issue in self.issues)

    def errors_for_row(self, row_index: int) -> List[ImportIssue]:
        return [i for i in self.issues if i.row_index == row_index and i.severity == Severity.ERROR]


@dataclass
class ColumnMapping:
    """internal field name -> spreadsheet header it should read from (or None if unmapped)."""

    mapping: Dict[str, Optional[str]]

    def header_for(self, field_name: str) -> Optional[str]:
        return self.mapping.get(field_name)


# ------------------------------------------------------------------- loading


def _unique_headers(raw: List[str]) -> List[str]:
    """Make repeated headers distinct ('Unit', 'Unit (2)', ...) so columns stay separate."""
    seen: Dict[str, int] = {}
    result = []
    for i, header in enumerate(raw):
        header = header.strip() or f"Column {i + 1}"
        count = seen.get(header, 0) + 1
        seen[header] = count
        result.append(header if count == 1 else f"{header} ({count})")
    return result


def load_table(path: str | Path) -> RawTable:
    headers, indexed_rows = _load_table_with_rows(path)
    return headers, [row for _row_num, row in indexed_rows]


def _load_table_with_rows(path: str | Path) -> Tuple[List[str], List[Tuple[int, Dict[str, str]]]]:
    path = Path(path)
    if path.suffix.lower() == ".csv":
        return _load_csv_with_rows(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        return _load_xlsx_with_rows(path)
    raise ValueError(f"unsupported spreadsheet format: {path.suffix!r}")


def _to_table_with_rows(rows: List[List[str]]) -> Tuple[List[str], List[Tuple[int, Dict[str, str]]]]:
    # drop trailing empty columns (e.g. formatted but unused) and empty rows,
    # keeping each non-empty row's 0-based data row index (excel row - 2).
    width = max((max((i + 1 for i, v in enumerate(r) if str(v).strip()), default=0) for r in rows), default=0)
    if not rows or width == 0:
        return [], []
    headers = _unique_headers([str(v) for v in (rows[0] + [""] * width)[:width]])
    data: List[Tuple[int, Dict[str, str]]] = []
    for data_idx, row in enumerate(rows[1:]):
        cells = [str(v).strip() for v in (row + [""] * width)[:width]]
        if any(cells):
            data.append((data_idx, dict(zip(headers, cells))))
    return headers, data


def _load_csv_with_rows(path: Path) -> Tuple[List[str], List[Tuple[int, Dict[str, str]]]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return _to_table_with_rows([list(r) for r in csv.reader(f)])


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _load_xlsx_with_rows(path: Path) -> Tuple[List[str], List[Tuple[int, Dict[str, str]]]]:
    import openpyxl

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheet = workbook.active
    rows = [[_cell_text(v) for v in row] for row in sheet.iter_rows(values_only=True)]
    workbook.close()
    return _to_table_with_rows(rows)


# ------------------------------------------------------------------- mapping


def _is_name(n: str) -> bool:
    return n in ("name", "sample", "samplename", "label") or "samplename" in n


def _is_position(n: str) -> bool:
    return n in ("rackposition", "position", "pos", "slot", "rackslot") or "position" in n


def _is_rack(n: str) -> bool:
    return n in ("rack", "rackid", "rackno", "racknumber", "rackname", "row")


def _is_duration(n: str, kind: str) -> bool:
    """'TRANS Duration', 'trans time', 'SANS (uamps)', 'Transmission' ..."""
    if kind == "trans":
        if not n.startswith(("trans", "transmission")):
            return False
        rest = n[len("transmission"):] if n.startswith("transmission") else n[len("trans"):]
    else:
        if not n.startswith("sans") or n.startswith("sanstrans"):
            return False
        rest = n[len("sans"):]
    return rest == "" or rest.startswith(("dur", "time", "count", "length", "uamp", "min", "sec"))


def _is_unit(n: str) -> bool:
    return n.startswith("unit") or n.endswith("unit") or n.endswith("units")


def _is_sample_uuid(n: str) -> bool:
    return n in ("sampleid", "sampleuuid", "uuid", "id")


def _is_background_uuid(n: str) -> bool:
    return (
        n in ("backgrounduuid", "backgroundid", "bguuid", "bgid", "bkguuid", "bkgid", "meassubid", "subid")
        or ("background" in n and ("uuid" in n or "id" in n))
    )


def _is_background(n: str) -> bool:
    return (
        n in ("background", "bg", "bkg", "backgroundname", "backgroundtitle", "backgroundsample", "bkgname")
        or (n.startswith("background") and "uuid" not in n and "id" not in n)
    )


def suggest_mapping(headers: SequenceType[str]) -> ColumnMapping:
    norm = [_normalize_header(h) for h in headers]
    result: Dict[str, Optional[str]] = {f: None for f in ALL_FIELDS}
    used: set = set()

    def pick(field_name: str, test) -> Optional[int]:
        for i, n in enumerate(norm):
            if headers[i] not in used and test(n):
                result[field_name] = headers[i]
                used.add(headers[i])
                return i
        return None

    pick("name", _is_name)
    pick("rack_position", _is_position)
    pick("rack", _is_rack)
    for kind, (dur_field, unit_field) in DURATION_FIELDS.items():
        col = pick(dur_field, lambda n, k=kind: _is_duration(n, k))
        # an explicit "TRANS Unit" column, else the unit column right after the duration
        if pick(unit_field, lambda n, k=kind: _is_unit(n) and n.startswith(k)) is None and col is not None:
            nxt = col + 1
            if nxt < len(headers) and headers[nxt] not in used and _is_unit(norm[nxt]):
                result[unit_field] = headers[nxt]
                used.add(headers[nxt])
    pick("thickness", lambda n: n.startswith(("thick", "pathlength", "path length")))
    pick("background_uuid", _is_background_uuid)
    pick("background", _is_background)
    pick("notes", lambda n: n.startswith(("note", "comment", "description", "remark")))
    pick("sample_uuid", _is_sample_uuid)
    return ColumnMapping(mapping=result)


def normalize_row(raw_row: Dict[str, str], mapping: ColumnMapping) -> Dict[str, str]:
    normalized: Dict[str, str] = {}
    for internal_field in ALL_FIELDS:
        header = mapping.header_for(internal_field)
        normalized[internal_field] = raw_row.get(header, "").strip() if header else ""
    return normalized


def temperature_like_headers(headers: SequenceType[str]) -> List[str]:
    return [h for h in headers if any(hint in _normalize_header(h) for hint in _TEMPERATURE_HEADER_HINTS)]


def _unit_from_header(header: Optional[str]) -> Optional[DurationUnit]:
    """'SANS Duration (uamps)' -> UAMPS, used when there is no unit column/value."""
    if not header or "(" not in header:
        return None
    inside = header[header.index("(") + 1:].rstrip(") ").strip().lower()
    return _UNIT_SYNONYMS.get(inside)


# ---------------------------------------------------------------- validation


@dataclass
class RowValidator:
    racks: SequenceType[str] = DEFAULT_RACKS
    # instrument has a transmission monitor on the beamstop (None = unknown)
    beamstop_transmission_monitor: Optional[bool] = None
    mapping: ColumnMapping = field(default_factory=lambda: ColumnMapping({}))
    regenerate_uuids: bool = False

    def _duration(self, row_index: int, normalized: Dict[str, str], kind: str, result: ValidationResult):
        dur_field, unit_field = DURATION_FIELDS[kind]
        text = normalized.get(dur_field, "")
        if not text:
            return None
        label = kind.upper()
        try:
            value = float(text)
        except ValueError:
            result.add(row_index, dur_field, f"{label} duration is not a number: {text!r}", Severity.ERROR)
            return None
        if value <= 0:
            result.add(row_index, dur_field, f"{label} duration must be positive", Severity.ERROR)
            return None
        unit_text = normalized.get(unit_field, "")
        if unit_text:
            unit = _UNIT_SYNONYMS.get(unit_text.strip().lower())
            if unit is None:
                result.add(row_index, unit_field, f"unrecognized {label} unit {unit_text!r}", Severity.ERROR)
                return None
        else:
            unit = _unit_from_header(self.mapping.header_for(dur_field))
            if unit is None:
                result.add(row_index, unit_field, f"{label} duration {text} has no unit", Severity.ERROR)
                return None
        return Duration(value, unit)

    def validate_row(self, row_index: int, normalized: Dict[str, str], result: ValidationResult) -> List[Sample]:
        """Validate one spreadsheet row and expand it into its TRANS / SANS / SANS/TRANS runs."""
        for req_field in REQUIRED_FIELDS:
            if not normalized.get(req_field):
                result.add(row_index, req_field, f"missing required value for {req_field!r}", Severity.ERROR)

        racks = list(self.racks) or list(DEFAULT_RACKS)
        rack = racks[0]
        if normalized.get("rack"):
            rack = normalize_rack(normalized["rack"])
            if rack not in racks:
                result.add(
                    row_index, "rack",
                    f"unknown rack {normalized['rack']!r} (racks are {', '.join(racks)})", Severity.ERROR,
                )

        thickness: Optional[float] = None
        if normalized.get("thickness"):
            try:
                thickness = float(normalized["thickness"].lower().replace("mm", "").strip())
                if thickness <= 0:
                    raise ValueError
            except ValueError:
                result.add(row_index, "thickness", f"thickness {normalized['thickness']!r} is not a positive "
                           "number of mm", Severity.ERROR)

        trans = self._duration(row_index, normalized, "trans", result)
        sans = self._duration(row_index, normalized, "sans", result)
        if trans is None and sans is None and not result.errors_for_row(row_index):
            result.add(row_index, "sans_duration", "no TRANS or SANS duration given", Severity.ERROR)
        if result.errors_for_row(row_index):
            return []

        runs: List[Tuple[RunType, Duration]] = []
        if trans is not None:
            runs.append((RunType.TRANS, trans))
            if sans is not None:
                runs.append((RunType.SANS, sans))
        else:  # no TRANS time: transmission from the beamstop monitor during the SANS run
            runs.append((RunType.SANS_TRANS, sans))
            if self.beamstop_transmission_monitor is False:
                result.add(
                    row_index, "trans_duration",
                    "no TRANS time: imported as a SANS/TRANS run, but this instrument has no beamstop "
                    "transmission monitor (add a TRANS time, or change the type to SANS)",
                    Severity.WARNING,
                )
        existing_uuid = normalized.get("sample_uuid", "").strip()
        sample_uuid = existing_uuid if (existing_uuid and not self.regenerate_uuids) else str(uuid.uuid4())
        background = normalized.get("background", "").strip()
        background_uuid = normalized.get("background_uuid", "").strip()
        return [
            Sample(
                name=normalized["name"],
                rack=rack,
                rack_position=normalized["rack_position"],
                duration=duration,
                run_type=run_type,
                thickness=thickness,
                source_row=row_index,
                raw=dict(normalized),
                sample_uuid=sample_uuid,
                background=background,
                background_uuid=background_uuid,
            )
            for run_type, duration in runs
        ]


def _check_duplicate_positions(samples: List[Sample], result: ValidationResult) -> None:
    """A slot holds one sample: (rack, position) must not appear on two different rows."""
    seen: Dict[Tuple[str, str], int] = {}
    for sample in samples:
        key = (sample.rack, sample.rack_position)
        first = seen.setdefault(key, sample.source_row)
        if first != sample.source_row:
            result.add(
                sample.source_row,
                "rack_position",
                f"rack {sample.rack} position {sample.rack_position!r} is already used by "
                f"spreadsheet row {first + 2}",
                Severity.ERROR,
            )


@dataclass
class ImportSession:
    racks: Tuple[str, ...] = DEFAULT_RACKS
    beamstop_transmission_monitor: Optional[bool] = None
    instrument_name: str = ""

    def run(
        self,
        path: str | Path,
        mapping: ColumnMapping,
        regenerate_uuids: bool = False,
    ) -> Tuple[List[Sample], ValidationResult]:
        headers, indexed_rows = _load_table_with_rows(path)
        result = ValidationResult()
        for header in temperature_like_headers(headers):
            result.add(
                None, "temperature",
                f"column {header!r} ignored: set temperatures with Temperature steps in the sequence",
                Severity.WARNING,
            )
        if mapping.header_for("rack") is None and len(self.racks) > 1:
            result.add(
                None, "rack",
                f"no rack column mapped: every sample is placed in rack {self.racks[0]} "
                "(change it in the sample pool if needed)",
                Severity.WARNING,
            )
        if mapping.header_for("trans_duration") is None and mapping.header_for("sans_duration") is None:
            result.add(None, "sans_duration", "map at least a SANS or a TRANS duration column", Severity.ERROR)
            return [], result
        validator = RowValidator(self.racks, self.beamstop_transmission_monitor, mapping, regenerate_uuids)

        samples: List[Sample] = []
        for row_index, raw_row in indexed_rows:
            normalized = normalize_row(raw_row, mapping)
            if not any(normalized.values()):
                continue  # skip fully blank rows
            samples.extend(validator.validate_row(row_index, normalized, result))

        _check_duplicate_positions(samples, result)
        error_rows = {i.row_index for i in result.issues if i.severity == Severity.ERROR}
        samples = [s for s in samples if s.source_row not in error_rows]
        _resolve_background_uuids(samples, regenerate_uuids=regenerate_uuids)
        _warn_missing_background_uuids(samples, result)
        return samples, result


def _resolve_background_uuids(samples: List[Sample], regenerate_uuids: bool = False) -> None:
    """Fill in `background_uuid` from another sample in the same spreadsheet when
    `background` matches that sample's name (if blank, or when regenerating UUIDs)."""
    name_to_uuids: Dict[str, set[str]] = {}
    for s in samples:
        key = s.name.strip().lower()
        if key:
            name_to_uuids.setdefault(key, set()).add(s.sample_uuid)
    unique_by_name = {k: next(iter(v)) for k, v in name_to_uuids.items() if len(v) == 1}
    for s in samples:
        if not s.background:
            continue
        matched = unique_by_name.get(s.background.strip().lower())
        if matched and (not s.background_uuid or regenerate_uuids):
            s.background_uuid = matched


def _warn_missing_background_uuids(samples: List[Sample], result: ValidationResult) -> None:
    """Warn once per physical sample row that has no Background UUID (MEAS:SUBID)."""
    seen_rows: set = set()
    for s in samples:
        if s.source_row in seen_rows:
            continue
        seen_rows.add(s.source_row)
        if not s.background_uuid:
            if s.background:
                msg = (
                    f"no Background UUID supplied for background {s.background!r} — "
                    "consider adding a Background UUID (MEAS:SUBID)"
                )
            else:
                msg = "no Background UUID supplied — consider adding one (MEAS:SUBID) if a background is subtracted"
            result.add(s.source_row, "background_uuid", msg, Severity.WARNING)


def has_existing_uuids(raw_rows: SequenceType[Dict[str, str]], mapping: ColumnMapping) -> bool:
    """True if the mapped Sample ID column already has at least one non-empty value."""
    header = mapping.header_for("sample_uuid")
    if not header:
        return False
    return any(str(row.get(header, "")).strip() for row in raw_rows)


def all_rows_have_uuids(samples: SequenceType[Sample]) -> bool:
    """True if every imported sample already had a non-empty Sample ID in the spreadsheet."""
    return bool(samples) and all(bool(s.raw.get("sample_uuid", "").strip()) for s in samples)


def suggest_new_spreadsheet_path(path: str | Path) -> Path:
    """Suggest a non-clobbering sibling filename, e.g. samples_new_ids.xlsx."""
    src = Path(path)
    candidate = src.with_name(f"{src.stem}_new_ids{src.suffix}")
    counter = 2
    while candidate.exists():
        candidate = src.with_name(f"{src.stem}_new_ids_{counter}{src.suffix}")
        counter += 1
    return candidate


def write_sample_uuids(
    src_path: str | Path,
    dest_path: str | Path,
    samples: SequenceType[Sample],
    header_name: Optional[str] = None,
    bg_header_name: Optional[str] = None,
) -> int:
    """Write each imported sample's `sample_uuid` (and any `background_uuid`) back
    to the spreadsheet.

    Preserves the existing workbook/sheet structure and formatting (for .xlsx/.xlsm)
    or CSV rows. If `header_name` is already present in the header row, that column
    is updated; otherwise a new column headed `SAMPLE_UUID_HEADER` is appended.
    Returns the number of sample rows updated.
    """
    src = Path(src_path)
    dest = Path(dest_path)
    by_sheet_row: Dict[int, str] = {}
    bg_by_sheet_row: Dict[int, str] = {}
    for sample in samples:
        if sample.source_row is not None and sample.sample_uuid:
            sheet_row = sample.source_row + 2
            by_sheet_row[sheet_row] = sample.sample_uuid
            if sample.background_uuid:
                bg_by_sheet_row[sheet_row] = sample.background_uuid
    if not by_sheet_row:
        return 0
    suffix = src.suffix.lower()
    if suffix == ".csv":
        _write_csv_uuids(src, dest, by_sheet_row, header_name, bg_by_sheet_row, bg_header_name)
    elif suffix in (".xlsx", ".xlsm"):
        _write_xlsx_uuids(src, dest, by_sheet_row, header_name, bg_by_sheet_row, bg_header_name)
    else:
        raise ValueError(f"unsupported spreadsheet format: {src.suffix!r}")
    return len(by_sheet_row)


def _find_header_index(raw_headers: List[str], header_name: Optional[str]) -> Optional[int]:
    if not header_name:
        return None
    unique = _unique_headers(raw_headers)
    try:
        return unique.index(header_name)
    except ValueError:
        return None


def _write_csv_uuids(
    src: Path,
    dest: Path,
    by_sheet_row: Dict[int, str],
    header_name: Optional[str],
    bg_by_sheet_row: Optional[Dict[int, str]] = None,
    bg_header_name: Optional[str] = None,
) -> None:
    with src.open(newline="", encoding="utf-8-sig") as f:
        rows = [list(r) for r in csv.reader(f)]
    if not rows:
        return
    width = max((max((i + 1 for i, v in enumerate(r) if str(v).strip()), default=0) for r in rows), default=0)
    raw_headers = [str(v) for v in (rows[0] + [""] * width)[:width]]

    def ensure_column(name: Optional[str], default_name: str) -> int:
        nonlocal width, raw_headers
        idx = _find_header_index(raw_headers, name)
        if idx is None:
            idx = width
            width += 1
            raw_headers.append(default_name)
            while len(rows[0]) <= idx:
                rows[0].append("")
            rows[0][idx] = default_name
        return idx

    col_idx = ensure_column(header_name, SAMPLE_UUID_HEADER)
    for sheet_row, sample_uuid in by_sheet_row.items():
        row_idx = sheet_row - 1
        if 0 <= row_idx < len(rows):
            while len(rows[row_idx]) <= col_idx:
                rows[row_idx].append("")
            rows[row_idx][col_idx] = sample_uuid

    if bg_by_sheet_row:
        bg_col_idx = ensure_column(bg_header_name, BACKGROUND_UUID_HEADER)
        for sheet_row, bg_uuid in bg_by_sheet_row.items():
            row_idx = sheet_row - 1
            if 0 <= row_idx < len(rows):
                while len(rows[row_idx]) <= bg_col_idx:
                    rows[row_idx].append("")
                rows[row_idx][bg_col_idx] = bg_uuid

    with dest.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)


def _write_xlsx_uuids(
    src: Path,
    dest: Path,
    by_sheet_row: Dict[int, str],
    header_name: Optional[str],
    bg_by_sheet_row: Optional[Dict[int, str]] = None,
    bg_header_name: Optional[str] = None,
) -> None:
    import openpyxl

    workbook = openpyxl.load_workbook(src)
    sheet = workbook.active
    first_row = [
        _cell_text(sheet.cell(row=1, column=c).value)
        for c in range(1, sheet.max_column + 1)
    ]
    width = max((i + 1 for i, v in enumerate(first_row) if v.strip()), default=0)
    raw_headers = first_row[:width]

    def ensure_column(name: Optional[str], default_name: str) -> int:
        nonlocal width, raw_headers
        idx_0 = _find_header_index(raw_headers, name)
        if idx_0 is None:
            width += 1
            raw_headers.append(default_name)
            sheet.cell(row=1, column=width, value=default_name)
            return width
        return idx_0 + 1

    col_num = ensure_column(header_name, SAMPLE_UUID_HEADER)
    for sheet_row, sample_uuid in by_sheet_row.items():
        sheet.cell(row=sheet_row, column=col_num, value=sample_uuid)

    if bg_by_sheet_row:
        bg_col_num = ensure_column(bg_header_name, BACKGROUND_UUID_HEADER)
        for sheet_row, bg_uuid in bg_by_sheet_row.items():
            sheet.cell(row=sheet_row, column=bg_col_num, value=bg_uuid)

    workbook.save(dest)
    workbook.close()


def summarize(samples: List[Sample]) -> str:
    """'7 samples → 14 runs (7 TRANS, 7 SANS)'."""
    rows = len({s.source_row for s in samples})
    counts = {t: sum(1 for s in samples if s.run_type == t) for t in RunType}
    parts = ", ".join(f"{n} {t.value}" for t, n in counts.items() if n)
    return f"{rows} sample{'s' if rows != 1 else ''} → {len(samples)} run{'s' if len(samples) != 1 else ''} ({parts})"
