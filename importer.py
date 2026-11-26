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
    "notes",
)
ALL_FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS
DURATION_FIELDS = {"trans": ("trans_duration", "trans_unit"), "sans": ("sans_duration", "sans_unit")}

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
    path = Path(path)
    if path.suffix.lower() == ".csv":
        return _load_csv(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        return _load_xlsx(path)
    raise ValueError(f"unsupported spreadsheet format: {path.suffix!r}")


def _to_table(rows: List[List[str]]) -> RawTable:
    # drop trailing empty columns (e.g. formatted but unused) and empty rows
    width = max((max((i + 1 for i, v in enumerate(r) if str(v).strip()), default=0) for r in rows), default=0)
    if not rows or width == 0:
        return [], []
    headers = _unique_headers([str(v) for v in (rows[0] + [""] * width)[:width]])
    data = []
    for row in rows[1:]:
        cells = [str(v).strip() for v in (row + [""] * width)[:width]]
        if any(cells):
            data.append(dict(zip(headers, cells)))
    return headers, data


def _load_csv(path: Path) -> RawTable:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return _to_table([list(r) for r in csv.reader(f)])


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _load_xlsx(path: Path) -> RawTable:
    import openpyxl

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheet = workbook.active
    rows = [[_cell_text(v) for v in row] for row in sheet.iter_rows(values_only=True)]
    workbook.close()
    return _to_table(rows)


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
    pick("notes", lambda n: n.startswith(("note", "comment", "description", "remark")))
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

    def run(self, path: str | Path, mapping: ColumnMapping) -> Tuple[List[Sample], ValidationResult]:
        headers, raw_rows = load_table(path)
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
        validator = RowValidator(self.racks, self.beamstop_transmission_monitor, mapping)

        samples: List[Sample] = []
        for row_index, raw_row in enumerate(raw_rows):
            normalized = normalize_row(raw_row, mapping)
            if not any(normalized.values()):
                continue  # skip fully blank rows
            samples.extend(validator.validate_row(row_index, normalized, result))

        _check_duplicate_positions(samples, result)
        error_rows = {i.row_index for i in result.issues if i.severity == Severity.ERROR}
        samples = [s for s in samples if s.source_row not in error_rows]
        return samples, result


def summarize(samples: List[Sample]) -> str:
    """'7 samples → 14 runs (7 TRANS, 7 SANS)'."""
    rows = len({s.source_row for s in samples})
    counts = {t: sum(1 for s in samples if s.run_type == t) for t in RunType}
    parts = ", ".join(f"{n} {t.value}" for t, n in counts.items() if n)
    return f"{rows} sample{'s' if rows != 1 else ''} → {len(samples)} run{'s' if len(samples) != 1 else ''} ({parts})"
