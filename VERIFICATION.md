# Verification and Characterisation Strategy: sans_sequencer

## 1. Overview and Strategy

Prior to this rehabilitation effort, `sans_sequencer` possessed **0 automated tests**. In accordance with `REHABILITATION.md` Phase 3, an automated verification baseline must be established before making any structural or functional modifications to production code.

The verification strategy proceeds in three tiers:
1. **Packaging and Test Harness Setup**: Configure `pytest` and package metadata (`pyproject.toml`) to enable reproducible local and CI test execution.
2. **Characterisation Tests**: Capture existing, observed behavior of pure modules (`models.py`, `blocktree.py`, `sequence_io.py`, `importer.py`, `scriptgen.py`, `drivers/mock.py`) to guard against unintended regressions.
3. **Scientific Invariant and Boundary Tests**: Verify physical invariants, unit constraints, sample changer mappings, and metadata tagging rules defined in `SPECIFICATION.md`.

---

## 2. Test Suite Structure

The test suite is organized under `tests/` with modular responsibilities:

```
tests/
├── conftest.py                   # Shared pytest fixtures (sequences, samples, mock configs)
├── test_models.py                # Duration, Sample, Block hierarchy, SetupConfig invariants
├── test_blocktree.py             # iter_steps, iter_blocks, temperature_in_effect, assign_meas_ids
├── test_sequence_io.py           # Serialization, deserialization, schemas v1-v7 migration
├── test_importer.py              # Spreadsheet parsing, column mapping, sample expansion, UUIDs
├── test_scriptgen.py             # Genie script rendering, DriverCallSpec translation, title formatting
├── test_recovery.py              # Checkpoint persistence, start points, cross-platform PID check
├── test_mock_driver.py           # MockDriver call tracing, step simulation, sleep scaling
├── test_worker_protocol.py       # IPC message serialization and protocol contracts
└── test_security.py              # Custom instrument command validation and whitelist enforcement
```

---

## 3. Test Fixtures and Reference Datasets

### 3.1 Domain Fixtures (`conftest.py`)
- `sample_pool`: Standard pool of physical samples containing:
  - `Empty Cell` (Rack T, slot A, TRANS, 2 min)
  - `Water` (Rack T, slot B, SANS, 5 min, background=Empty Cell)
  - `Sample A` (Rack T, slot C, SANS 10 uamps & TRANS 60 s)
  - `Sample B` (Rack B, slot A, SANS 10 uamps & TRANS 60 s, thickness 2.0 mm)
- `default_larmor_setup`: `SetupConfig` pre-populated with verified LARMOR defaults.
- `temp_recovery_dir`: Temporary directory (`tmp_path`) isolated via environment variable `SANS_SEQUENCER_RECOVERY_DIR`.

### 3.2 Reference Data Files
- `example_data/example_samples.xlsx`: Valid dual-rack sample sheet with paired runs.
- `example_data/example_samples2.xlsx`: Extended sample sheet with background references.
- `tests/fixtures/schemas/`: Synthetic JSON sequence fixtures for schema versions v1 through v6.

---

## 4. Test Catalog and Acceptance Invariants

### 4.1 Models & Block Tree (`test_models.py`, `test_blocktree.py`)
- **T-MOD-01**: `Duration` with value $\le 0$ raises `ValueError`.
- **T-MOD-02**: `WaitBlock` with `DurationUnit.UAMPS` raises `ValueError`.
- **T-TREE-01**: `iter_steps` expands nested `LoopBlock` nodes depth-first and yields exact iteration counts ($N_1 \times N_2 \dots$).
- **T-TREE-02**: `iter_steps` skips steps marked `done=True` without halting sequence traversal.
- **T-TREE-03**: `assign_meas_ids` assigns the same `MEAS:ID` to SANS and TRANS runs of the same physical sample under identical conditions.
- **T-TREE-04 (User Mandate 2)**: `assign_meas_ids` assigns unique `MEAS:ID` values across repeat iterations of a loop.

### 4.2 Sequence Serialization & Migration (`test_sequence_io.py`)
- **T-IO-01**: Schema v7 roundtrip preserves all sample attributes, blocks, and setup configurations.
- **T-IO-02**: Legacy v1 JSON (per-sample temperature, flat blocks) migrates cleanly to v7 with top-level `InstrumentSetupBlock` and `SampleEnvironmentBlock`.
- **T-IO-03**: Legacy v3/v4 rack names (`"1"` $\rightarrow$ `"T"`, `"2"` $\rightarrow$ `"B"`) migrate correctly to row-based naming.
- **T-IO-04**: Missing UUIDs in older schema files are automatically generated as valid $UUIDv4$.

### 4.3 Ingestion Pipeline (`test_importer.py`)
- **T-IMP-01**: `example_samples.xlsx` loads cleanly; verifies 15 samples imported with matched positions and durations.
- **T-IMP-02**: Single-row sample with both TRANS and SANS durations expands into distinct `RunType.TRANS` and `RunType.SANS` sample objects sharing the same `sample_uuid`.
- **T-IMP-03**: Duplicate rack slot assignment raises validation `Severity.ERROR`.
- **T-IMP-04**: Background names are matched to target sample UUIDs.

### 4.4 Script Generation (`test_scriptgen.py`)
- **T-GEN-01**: `render_script` produces syntactically valid Python code verifiable via `compile(script, "<test>", "exec")`.
- **T-GEN-02**: Generated scripts include `from instrument.larmor import *` and correct `do_sans` / `do_trans` invocations.
- **T-GEN-03**: Emitted `title` matches `{sample_name}_{background_name} {temp}C`.
- **T-GEN-04**: Journal parameters `ID`, `MEAS:ID`, and `MEAS:SUBID` are set immediately before run calls.

### 4.5 Recovery & Process Liveness (`test_recovery.py`)
- **T-REC-01**: `worker_running(pid)` returns `True` for live worker process, `False` for terminated process on both Windows and Linux.
- **T-REC-02**: `pid_alive(os.getpid())` does not raise `KeyboardInterrupt` on Windows.
- **T-REC-03**: `run_checkpoint.json` writes atomically and survives simulated process interruptions.
- **T-REC-04**: `resume_point()` correctly determines whether to retry an interrupted step or advance to the next step.

### 4.6 Command Security (`test_security.py`)
- **T-SEC-01**: Whitelisted instrument commands (`set_lrange('0.9-13.25')`, `set_aperture('MEDIUM')`) pass validation.
- **T-SEC-02**: Prohibited constructs (`__import__`, `open`, `eval`, `os.system`) are intercepted and rejected.

---

## 5. Execution Instructions

Once packaging (Milestone 1, Task 1.1) is complete, the test suite is executed via:

```bash
# Run all automated tests
pytest -v

# Run targeted test suites
pytest -v tests/test_models.py tests/test_blocktree.py
pytest -v tests/test_sequence_io.py tests/test_importer.py
pytest -v tests/test_scriptgen.py tests/test_recovery.py

# Run with test coverage report
pytest --cov=sans_sequencer --cov-report=term-missing
```
