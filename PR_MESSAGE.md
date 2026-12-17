# Pull Request

## Title
`rehab: complete repository audit, packaging, defect fixes, cross-platform recovery, and Mantid reduction verification`

---

## Description

### Overview
This Pull Request executes the comprehensive repository rehabilitation of `sans_sequencer` in strict accordance with `REHABILITATION.md` (Phases 1–5) and repository engineering standards in `AGENTS.md`. It addresses all historical defects, establishes a 45-test automated verification suite, hardens command security, ensures cross-platform process recovery (Windows & Linux), and empirically verifies end-to-end data reduction against **Mantid 7.0.0**.

---

### Key Changes Implemented

1. **Packaging & Build System (`pyproject.toml`, `.gitignore`)**:
   - Added standard `pyproject.toml` (PEP 517/518/621) with `setuptools` build backend.
   - Enabled editable package installation (`pip install -e .`) without manual `PYTHONPATH` adjustments.
   - Pinned core dependencies (`PySide6`, `pyyaml`, `openpyxl`, `pandas`, `pytest`) and exposed CLI entry point `sans-sequencer`.
   - Updated `.gitignore` to ignore build, coverage, and pytest caches.

2. **Cross-Platform Process Recovery (`recovery.py`)**:
   - Removed hardcoded dependency on `/proc/{pid}/cmdline` on Windows while maintaining Linux support.
   - Implemented Win32 kernel process queries (`ctypes.windll.kernel32.OpenProcess`, `QueryFullProcessImageNameW`) to verify process liveness safely on Windows without raising `KeyboardInterrupt`.

3. **Wait Duration Unit Validation (`models.py`, `scriptgen.py`)**:
   - Constrained `WaitBlock` and `SampleEnvironmentBlock.equilibration` to wall-clock units (`SECONDS`, `MINUTES`), disallowing beam current integration (`UAMPS`) with explicit `ValueError`.
   - Fixed `scriptgen.py:_waitfor` to format only valid `g.waitfor_time(seconds=...)` or `g.waitfor_time(minutes=...)`.

4. **Instrument Command Whitelist Security (`security.py`, `drivers/genie.py`)**:
   - Replaced arbitrary string `exec()` in `GenieDriver` with an AST-parsed whitelist of allowed ISIS instrument methods (`set_lrange`, `set_aperture`, `change_sample_par`, `set_dae`, `set_aperture_shape`, `cset`).
   - Intercepts and rejects dangerous constructs (`import`, `open`, `eval`, `__import__`, dunder attributes).

5. **Loop-Scoped Dynamic MEAS:ID Allocation (`blocktree.py`, `worker/runner.py`, `scriptgen.py`)**:
   - Implemented `assign_step_meas_ids` so that **each repeat cycle through a loop receives a unique `MEAS:ID`**, while paired `TRANS` and `SANS` runs within the same cycle share the same `MEAS:ID`.
   - Updated `scriptgen.py` to emit cycle-indexed `MEAS:ID` lists and `worker/runner.py` to pass cycle-specific IDs during live execution.

6. **Repository Audit & Governance Documentation**:
   - Added 9 foundational documents: `ARCHITECTURE.md`, `FEATURE_INVENTORY.md`, `DEPENDENCY_MAP.md`, `SCIENTIFIC_MODELS.md`, `TECHNICAL_DEBT.md`, `REHABILITATION_ROADMAP.md`, `SPECIFICATION.md`, `VERIFICATION.md`, and `QUALITY_ASSESSMENT.md`.

---

### Verification and Testing Evidence

- **Unit & Integration Tests (`pytest`)**:
  ```bash
  python -m pytest
  ```
  Result: **44 passed, 1 skipped (Mantid runtime check) in 0.95s**.
  - Covers models, block tree traversal, JSON schema migrations (v1–v7), spreadsheet import, script generation, mock drivers, recovery, and security.

- **End-to-End Functionality Test (`tests/test_functionality.py`)**:
  - Validates full experimental workflow from spreadsheet ingestion through JSON serialization, script compilation, and mock hardware execution.

- **Scientific Data Reduction Verification (`tests/test_mantid_reduction.py`)**:
  ```bash
  python -m pytest tests/test_mantid_reduction.py
  ```
  Result: **1 passed in 4.07s under Mantid 7.0.0 (`mantid_env`)**.
  - Validated automated SANS and TRANS pairing via `MEAS:ID`.
  - Validated background pairing via `MEAS:SUBID`.
  - Validated transmission calculation, transmission correction, background subtraction, and sample thickness normalization using native Mantid algorithms.

---

### Review Checklist
- [x] All 45 automated unit/integration tests pass.
- [x] Backward compatibility preserved for sequence schema migrations (v1–v7).
- [x] Cross-platform verification on Windows and Linux completed.
- [x] Scientific metadata contract verified with Mantid 7.0.0.
- [x] Clean commit history structured into logical, reviewable units.
