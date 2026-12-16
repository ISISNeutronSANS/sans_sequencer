"""Run journal: one line per saved DAE run, kept per sequence.

For every run whose data was saved the journal records

    Instrument | Run number | Title | Users | Start | End | Duration | Good uAh | RB number

and is written as three files in the journal folder (Application settings):

    <sequence>_journal.csv   machine-readable; the record the other two are built from
    <sequence>_journal.txt   aligned plain-text table (human readable)
    <sequence>_journal.pdf   the same table as a PDF (needs Qt; written by the GUI)

The text and PDF are rebuilt from the CSV after every run, so the sequencer can be
restarted (e.g. after a crash) and the journal simply carries on.
"""
from __future__ import annotations

import csv
import html
import re
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


@dataclass
class JournalEntry:
    instrument: str = ""
    run_number: str = ""
    title: str = ""
    users: str = ""
    start: str = ""  # local time, TIME_FORMAT
    end: str = ""
    duration: str = ""  # h:mm:ss counting time (paused time excluded)
    uamps: str = ""  # good uA.h
    rb_number: str = ""

    @classmethod
    def from_run_info(cls, info: Dict[str, Any], instrument: str = "") -> "JournalEntry":
        """Build an entry from a RunRecorded info dict (driver run info + end-of-run stats)."""
        return cls(
            instrument=str(info.get("instrument") or instrument or ""),
            run_number=_text(info.get("run_number")),
            title=_text(info.get("dae_title") or info.get("title")),
            users=_text(info.get("users")),
            start=format_time(info.get("began_at")),
            end=format_time(info.get("ended_at")),
            duration=format_seconds(info.get("duration_seconds")),
            uamps=_format_uamps(info.get("uamps")),
            rb_number=_text(info.get("rb_number")),
        )


COLUMNS = [f.name for f in fields(JournalEntry)]
HEADINGS = {
    "instrument": "Instrument",
    "run_number": "Run",
    "title": "Title",
    "users": "Users",
    "start": "Start",
    "end": "End",
    "duration": "Duration",
    "uamps": "Good uAh",
    "rb_number": "RB number",
}
_RIGHT_ALIGNED = {"run_number", "duration", "uamps", "rb_number"}


def _text(value: Any) -> str:
    return "" if value is None else " ".join(str(value).split())


def format_time(epoch: Any) -> str:
    try:
        return time.strftime(TIME_FORMAT, time.localtime(float(epoch)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def format_seconds(seconds: Any) -> str:
    try:
        total = int(round(float(seconds)))
    except (TypeError, ValueError):
        return ""
    if total < 0:
        return ""
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def _format_uamps(value: Any) -> str:
    try:
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return ""


def journal_stem(sequence_path: Optional[str]) -> str:
    """'<sequence name>_journal' ('untitled_<date>_journal' for an unsaved sequence)."""
    if sequence_path:
        name = Path(sequence_path).name.split(".")[0]
    else:
        name = f"untitled_{time.strftime('%Y%m%d')}"
    name = re.sub(r"[^\w\-]+", "_", name).strip("_") or "sequence"
    return f"{name}_journal"


class Journal:
    """The journal files of one sequence."""

    def __init__(self, folder: str | Path, sequence_path: Optional[str] = None) -> None:
        self.folder = Path(folder)
        self.sequence_path = sequence_path
        stem = journal_stem(sequence_path)
        self.csv_path = self.folder / f"{stem}.csv"
        self.txt_path = self.folder / f"{stem}.txt"
        self.pdf_path = self.folder / f"{stem}.pdf"

    @property
    def sequence_name(self) -> str:
        return Path(self.sequence_path).name if self.sequence_path else "unsaved sequence"

    # ------------------------------------------------------------ records
    def entries(self) -> List[JournalEntry]:
        if not self.csv_path.is_file():
            return []
        with self.csv_path.open(newline="", encoding="utf-8") as f:
            return [JournalEntry(**{k: row.get(k, "") or "" for k in COLUMNS}) for row in csv.DictReader(f)]

    def add(self, entry: JournalEntry, pdf: bool = True) -> List[Path]:
        """Append an entry and rebuild the text (and PDF) journal. Returns the files written."""
        self.folder.mkdir(parents=True, exist_ok=True)
        new_file = not self.csv_path.is_file()
        with self.csv_path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            if new_file:
                writer.writeheader()
            writer.writerow(asdict(entry))
        return self.rebuild(pdf=pdf)

    def rebuild(self, pdf: bool = True) -> List[Path]:
        entries = self.entries()
        self.txt_path.write_text(render_text(entries, self.sequence_name), encoding="utf-8")
        written = [self.csv_path, self.txt_path]
        if pdf:
            write_pdf(self.pdf_path, entries, self.sequence_name)
            written.append(self.pdf_path)
        return written


# ------------------------------------------------------------ rendering
def _rows(entries: Iterable[JournalEntry]) -> List[List[str]]:
    return [[getattr(e, c) for c in COLUMNS] for e in entries]


def render_text(entries: List[JournalEntry], sequence_name: str = "") -> str:
    rows = _rows(entries)
    head = [HEADINGS[c] for c in COLUMNS]
    widths = [max([len(head[i])] + [len(r[i]) for r in rows]) for i in range(len(COLUMNS))]

    def line(cells: List[str]) -> str:
        out = []
        for c, cell, w in zip(COLUMNS, cells, widths):
            out.append(cell.rjust(w) if c in _RIGHT_ALIGNED else cell.ljust(w))
        return "  ".join(out).rstrip()

    lines = [
        f"SANS Sequencer run journal - {sequence_name}".rstrip(" -"),
        f"Updated {time.strftime(TIME_FORMAT)}   ({len(rows)} run{'s' if len(rows) != 1 else ''})",
        "",
        line(head),
        "  ".join("-" * w for w in widths),
    ]
    lines += [line(r) for r in rows]
    return "\n".join(lines) + "\n"


def render_html(entries: List[JournalEntry], sequence_name: str = "") -> str:
    rows = _rows(entries)
    cell = 'style="padding:2px 6px; border-bottom:1px solid #bbb;"'
    head = "".join(f'<th align="left" {cell}>{html.escape(HEADINGS[c])}</th>' for c in COLUMNS)
    body = "".join(
        "<tr>" + "".join(
            f'<td {cell} align="{"right" if c in _RIGHT_ALIGNED else "left"}">{html.escape(v)}</td>'
            for c, v in zip(COLUMNS, r)
        ) + "</tr>"
        for r in rows
    )
    return (
        f'<h2>SANS Sequencer run journal</h2>'
        f'<p><b>Sequence:</b> {html.escape(sequence_name)}<br>'
        f'<b>Updated:</b> {time.strftime(TIME_FORMAT)} &nbsp; ({len(rows)} runs)</p>'
        f'<table cellspacing="0" style="font-size:8pt;"><tr>{head}</tr>{body}</table>'
    )


def write_pdf(path: Path, entries: List[JournalEntry], sequence_name: str = "") -> None:
    """Write the journal as an A4 landscape PDF using Qt (a QGuiApplication must exist)."""
    from PySide6.QtCore import QMarginsF
    from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter, QTextDocument

    writer = QPdfWriter(str(path))
    writer.setTitle(f"Run journal - {sequence_name}")
    writer.setCreator("SANS Sequencer")
    writer.setPageLayout(QPageLayout(
        QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Landscape,
        QMarginsF(12, 12, 12, 12), QPageLayout.Unit.Millimeter,
    ))
    doc = QTextDocument()
    doc.setHtml(render_html(entries, sequence_name))
    doc.print_(writer)
