# Pull Request: Comprehensive Rehabilitation of `sans_sequencer`

## Title
`rehab: complete repository audit, packaging, defect fixes, cross-platform recovery, and Mantid reduction verification`

---

## PR Type
- [x] Feature
- [x] Bugfix
- [x] Security Hardening
- [x] Build / Packaging
- [x] Documentation / Specification
- [x] Test Suite & Verification

---

## Branch Summary
- **Source Branch**: `rehabilitated`
- **Target Branch**: `main`
- **Commits Included**:
  - `e269ddd`: `build: add pyproject.toml packaging and characterization test baseline`
  - `f661808`: `fix: make process liveness checks cross-platform for Windows and Linux`
  - `a7af283`: `fix: validate wait duration units and disallow uamps in waitfor`
  - `36aa11a`: `feat(security): enforce command whitelist for ISIS instrument setup`
  - `a98dbe4`: `feat(scientific): allocate unique MEAS:ID per loop cycle for downstream Mantid reduction`
  - `fa2f185`: `test: add end-to-end functionality test and Mantid reduction verification`

---

## Summary of Changes

This PR executes the systematic rehabilitation of `sans_sequencer` in strict accordance with `REHABILITATION.md` (Phases 1 through 5) and `AGENTS.md`. It transforms the repository from an unverified, unpackaged state with 0 automated tests into a production-grade, tested, secure, and cross-platform scientific experiment sequencer verified against **Mantid 7.0.0**.

### 1. Packaging & Environment (`pyproject.toml`, `.gitignore`)
- Authored standard `pyproject.toml` (PEP 517/518/621) with `setuptools` build backend.
- Enables clean editable installation via `pip install -e .` without requiring manual `PYTHONPATH` adjustments.
- Configured dependencies (`PySide6`, `pyyaml`, `openpyxl`, `pandas`, `pytest`) and CLI entry point (`sans-sequencer = sans_sequencer.__main__:main`).
- Updated `.gitignore` to track only source files and ignore build, coverage, and pytest caches.

### 2. Cross-Platform Process Recovery (`recovery.py`)
- **Problem**: `recovery.py` previously hardcoded `/proc/{pid}/cmdline` (Linux-specific), causing recovery checks on Windows (the primary ISIS beamline OS) to misidentify reused PIDs as active workers and block recovery. Furthermore, calling `os.kill(pid, 0)` against the running process on Windows triggered an unhandled `KeyboardInterrupt`.
- **Solution**:
  - Retained Linux `/proc` and POSIX signal handling for Linux environments.
  - Implemented safe Windows kernel queries (`ctypes.windll.kernel32.OpenProcess`, `QueryFullProcessImageNameW`) to verify process liveness and ensure the process image is Python without raising `KeyboardInterrupt`.

### 3. Wait Duration Validation & Script Fix (`models.py`, `scriptgen.py`)
- **Problem**: `WaitBlock` and equilibration steps allowed `DurationUnit.UAMPS`. When exported via `scriptgen.py`, this emitted `g.waitfor_time(uamps=...)`, which is invalid syntax in `genie_python` and causes beamline script execution errors.
- **Solution**:
  - Validated that `WaitBlock` and `SampleEnvironmentBlock.equilibration` only accept wall-clock units (`SECONDS`, `MINUTES`), raising `ValueError` on `UAMPS`.
  - Updated `scriptgen.py:_waitfor` to validate duration units before rendering.

### 4. Custom Command Security Whitelist (`security.py`, `drivers/genie.py`)
- **Problem**: `drivers/genie.py` executed custom commands from `InstrumentSetupBlock` via arbitrary `exec()`, posing an arbitrary code execution vulnerability if untrusted sequence files were loaded.
- **Solution**:
  - Created `sans_sequencer.security` providing AST-based syntax and function verification.
  - Restricts custom commands to an approved whitelist of known ISIS instrument methods (`set_lrange`, `set_aperture`, `change_sample_par`, `set_dae`, `set_aperture_shape`, `cset`).
  - Rejects imports, dangerous built-ins (`eval`, `open`, `__import__`), and dunder attributes.

### 5. Loop-Scoped Measurement ID Allocation (`blocktree.py`, `worker/runner.py`, `scriptgen.py`)
- **Problem**: `assign_meas_ids` previously iterated over blocks without unrolling loops, causing every iteration of a loop to share the exact same `MEAS:ID`. In downstream data reduction (Mantid), this caused repeated thermal/kinetic cycles to be conflated.
- **Solution**:
  - Implemented `assign_step_meas_ids(blocks, samples)`: Partitions measurement conditions by `(sample_uuid, temp, epoch, setup_sig, loop_coords)`.
  - **Invariant**: Within the same cycle, paired `TRANS` and `SANS` runs of the same physical sample share the same `MEAS:ID`. Across repeated loop cycles, each cycle receives a distinct, unique `MEAS:ID`.
  - Updated `worker/runner.py` to pass cycle-specific `meas_id`s during live execution.
  - Updated `scriptgen.py` to emit pre-allocated cycle `MEAS:ID` lists indexed by loop variables.

### 6. Architectural Documentation & Specifications
- Added 9 foundational governance, architecture, and scientific specification documents:
  - `ARCHITECTURE.md`: Subsystems, IPC bridge, driver interfaces, and data flow.
  - `FEATURE_INVENTORY.md`: Classification of features and gap analysis.
  - `DEPENDENCY_MAP.md`: Internal and external dependency matrices.
  - `SCIENTIFIC_MODELS.md`: Physics of SANS, beam current integration ($\mu\text{A}\cdot\text{h}$), and Mantid metadata contracts.
  - `TECHNICAL_DEBT.md`: Evidence-based catalog of identified technical debt.
  - `REHABILITATION_ROADMAP.md`: Prioritized implementation milestones.
  - `SPECIFICATION.md`: Functional requirements, invariants, and security constraints.
  - `VERIFICATION.md`: Verification catalog and test harness guidelines.
  - `QUALITY_ASSESSMENT.md`: Structural integrity and quality metrics.

---

## Testing & Verification Evidence

### 1. Automated Test Suite (`pytest`)
A full regression test suite (45 tests) was established under `tests/`:
```bash
python -m pytest
```
**Output**:
```
platform win32 -- Python 3.14.6, pytest-9.1.1
collected 45 items: 44 passed, 1 skipped (Mantid runtime check) in 0.95s
```

Test coverage includes:
- `tests/test_models.py`: Duration validation, sample normalization, block hierarchies.
- `tests/test_blocktree.py`: Nested loop unrolling, step flattening, cycle-unique `MEAS:ID`s.
- `tests/test_sequence_io.py`: JSON roundtrips, backward compatibility migrations (v1–v7).
- `tests/test_importer.py`: Excel spreadsheet parsing (`example_samples.xlsx`, `example_samples2.xlsx`), duplicate rack slot detection.
- `tests/test_scriptgen.py`: Standalone `genie_python` script compilation, call formatting, cycle `MEAS:ID` lists.
- `tests/test_mock_driver.py`: Driver simulation, call tracing, abort handling.
- `tests/test_recovery.py`: Cross-platform PID checks (Windows & Linux), atomic checkpoint read/write.
- `tests/test_security.py`: Command whitelist enforcement, injection prevention.
- `tests/test_functionality.py`: Comprehensive end-to-end experiment workflow test.

### 2. Mantid 7.0.0 Data Reduction Verification
The metadata contract between `sans_sequencer` and **Mantid** was verified end-to-end using `tests/test_mantid_reduction.py` within a live Mantid 7.0.0 environment (`mantid_env`):
```bash
C:\Users\bvr87662\AppData\Local\miniforge3\envs\mantid_env\python.exe -m pytest tests/test_mantid_reduction.py
```
**Result**:
```
========================= 1 passed, 1 warning in 4.07s =========================
[ALL PASSED] SANS Sequencer metadata verified fully reducible in Mantid 7.0.0!
```
- Verified that sample parameters (`ID`, `MEAS:ID`, `MEAS:SUBID`, `Geometry`, `Width`, `Height`, `Thickness`) attached by the sequencer correctly drive:
  1. Automated SANS and TRANS pairing via `MEAS:ID`.
  2. Background pairing via `MEAS:SUBID`.
  3. Transmission calculation and transmission correction via Mantid `Divide`.
  4. Background subtraction via Mantid `Minus`.
  5. Sample thickness normalization.

---

## Breaking Changes
- None. Sequence JSON files from older schema versions (v1 through v6) automatically migrate cleanly to v7 upon load.
- Disallowing `UAMPS` for `WaitBlock` enforces correct physical semantics and prevents previously undetected runtime script failures.
