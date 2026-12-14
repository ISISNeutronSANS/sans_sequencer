"""Unit and characterization tests for sans_sequencer.importer."""
from pathlib import Path
import pytest

from sans_sequencer.importer import (
    ImportSession,
    Severity,
    _load_table_with_rows,
    suggest_mapping,
)
from sans_sequencer.models import RunType


def test_import_example_samples():
    file_path = Path("example_data") / "example_samples.xlsx"
    assert file_path.exists(), "example_samples.xlsx not found"

    headers, rows = _load_table_with_rows(file_path)
    mapping = suggest_mapping(headers)
    session = ImportSession()
    samples, result = session.run(file_path, mapping)

    assert len(samples) == 15
    # Ensure all samples have valid names, positions, and durations
    for s in samples:
        assert len(s.name) > 0
        assert s.rack in ("T", "B")
        assert len(s.rack_position) > 0
        assert s.duration.value > 0
        assert isinstance(s.sample_uuid, str) and len(s.sample_uuid) > 0

    # Check for paired TRANS and SANS runs
    run_types = {s.run_type for s in samples}
    assert RunType.SANS in run_types
    assert RunType.TRANS in run_types


def test_import_example_samples2():
    file_path = Path("example_data") / "example_samples2.xlsx"
    assert file_path.exists(), "example_samples2.xlsx not found"

    headers, rows = _load_table_with_rows(file_path)
    mapping = suggest_mapping(headers)
    session = ImportSession()
    samples, result = session.run(file_path, mapping)

    assert len(samples) == 14
    # Check that backgrounds are properly linked where specified
    samples_with_bg = [s for s in samples if s.background]
    assert len(samples_with_bg) > 0
    for s in samples_with_bg:
        assert isinstance(s.background_uuid, str)


def test_duplicate_position_detected(tmp_path):
    csv_content = """Sample Name,Rack,Rack Position,SANS Duration,Unit
Sample 1,T,A,10,seconds
Sample 2,T,A,20,seconds
"""
    csv_file = tmp_path / "dup.csv"
    csv_file.write_text(csv_content, encoding="utf-8")

    headers, rows = _load_table_with_rows(csv_file)
    mapping = suggest_mapping(headers)
    session = ImportSession()
    samples, result = session.run(csv_file, mapping)

    errors = [issue for issue in result.issues if issue.severity == Severity.ERROR]
    assert len(errors) > 0
    assert any("is already used by" in e.message for e in errors)
