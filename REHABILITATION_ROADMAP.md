# Rehabilitation Roadmap: sans_sequencer

This roadmap specifies a prioritized sequence of independently implementable, verified development tasks to rehabilitate `sans_sequencer`. In accordance with `REHABILITATION.md`, all implementation tasks require explicit authorization before beginning execution on dedicated Git branches.

---

## Milestone 1: Packaging and Test Baseline (Prerequisite Phase)

### Task 1.1: Standardized Packaging & Environment Configuration
- **Objective**: Create `pyproject.toml` (PEP 517/518/621) and update `.gitignore` so the application can be cleanly installed in editable mode (`pip install -e .`) and packaged reliably.
- **Affected Components**: Root configuration (`pyproject.toml`, `.gitignore`).
- **Dependencies & Prerequisites**: None.
- **Acceptance Criteria**:
  - `sans_sequencer` installs via `pip install -e .` in a clean environment.
  - `python -c "import sans_sequencer"` succeeds without setting `PYTHONPATH`.
  - CLI entry point `sans_sequencer = sans_sequencer.__main__:main` is functional.
  - Build, cache, and test artifacts are properly ignored by `.gitignore`.
- **Verification Strategy**: Clean virtual environment install test, CLI execution smoke test.
- **Complexity**: Low | **Risk Reduction**: High

---

### Task 1.2: Test Infrastructure & Fixture Framework
- **Objective**: Configure `pytest` and establish isolated test fixtures in `tests/` for sequences, samples, mock drivers, and temporary recovery directories.
- **Affected Components**: `tests/`, `pytest.ini` / `pyproject.toml`.
- **Dependencies & Prerequisites**: Task 1.1.
- **Acceptance Criteria**:
  - `pytest` executes from project root with standard flags (`pytest -v`).
  - Common test fixtures available: sample sequences, mock DAE/genie states, temporary recovery directories.
- **Verification Strategy**: `pytest` runs and discovers test harness without warnings or errors.
- **Complexity**: Low | **Risk Reduction**: High

---

### Task 1.3: Characterization Tests for Core Models & Block Tree Traversal
- **Objective**: Establish regression test baseline for `models.py` and `blocktree.py` capturing current observable behavior.
- **Affected Components**: `models.py`, `blocktree.py`, `tests/test_models.py`, `tests/test_blocktree.py`.
- **Dependencies & Prerequisites**: Task 1.2.
- **Acceptance Criteria**:
  - Tests verify step flattening (`iter_steps`) with nested loops, repeat counts, and empty loops.
  - Tests verify `assign_meas_ids` condition partitioning across sample UUIDs, temperatures, and instrument setup blocks.
  - Tests verify `Sample` normalization, rack assignment, and duration immutability.
- **Verification Strategy**: Automated unit test execution (`pytest tests/test_models.py tests/test_blocktree.py`).
- **Complexity**: Medium | **Risk Reduction**: High

---

### Task 1.4: Characterization Tests for Schema Serialization & Migrations
- **Objective**: Verify JSON save/load roundtrips and backwards compatibility across schemas v1 through v7.
- **Affected Components**: `sequence_io.py`, `tests/test_sequence_io.py`, test data fixtures.
- **Dependencies & Prerequisites**: Task 1.2.
- **Acceptance Criteria**:
  - Synthetic v1, v2, v3, v4, v5, v6 JSON payloads deserialize into valid v7 `Sequence` instances without data loss.
  - Saving a `Sequence` produces valid schema v7 JSON that deserializes identically.
- **Verification Strategy**: Roundtrip property-based and snapshot tests.
- **Complexity**: Medium | **Risk Reduction**: High

---

### Task 1.5: Characterization Tests for Spreadsheet Ingestion
- **Objective**: Validate spreadsheet ingestion pipeline using the shipped example Excel files (`example_samples.xlsx`, `example_samples2.xlsx`) and CSV test cases.
- **Affected Components**: `importer.py`, `tests/test_importer.py`.
- **Dependencies & Prerequisites**: Task 1.2.
- **Acceptance Criteria**:
  - Both example spreadsheets load with expected sample counts, paired SANS/TRANS runs, and background UUID matching.
  - Error and warning conditions (duplicate rack positions, missing units, unsupported combined runs) are asserted.
- **Verification Strategy**: Snapshot comparison of imported sample pools against known fixture expectations.
- **Complexity**: Medium | **Risk Reduction**: High

---

### Task 1.6: Characterization Tests for Script Generation & Dry-Run Trace
- **Objective**: Validate `render_script` output against expected `genie_python` syntax and verify `block_to_calls` translations.
- **Affected Components**: `scriptgen.py`, `drivers/mock.py`, `tests/test_scriptgen.py`.
- **Dependencies & Prerequisites**: Task 1.3.
- **Acceptance Criteria**:
  - Generated scripts compile under `compile(script, "<test>", "exec")` without syntax errors.
  - Emitted `do_sans`, `do_trans`, `g.cset`, and `g.waitfor_time` calls match expected golden templates.
- **Verification Strategy**: Syntax compilation check and AST comparison against reference scripts.
- **Complexity**: Medium | **Risk Reduction**: High

---

## Milestone 2: Defect Remediation & Platform Hardening

### Task 2.1: Fix Windows Process Inspection & Crash Recovery (TD-02, TD-03)
- **Objective**: Replace the Unix-specific `/proc` filesystem check and unsafe `os.kill(pid, 0)` in `recovery.py` with cross-platform process queries.
- **Affected Components**: `recovery.py`, `tests/test_recovery.py`.
- **Dependencies & Prerequisites**: Milestone 1.
- **Acceptance Criteria**:
  - `worker_running(pid)` accurately distinguishes live Python worker processes from non-existent or reused PIDs on Windows and Linux.
  - `pid_alive(pid)` does not raise `KeyboardInterrupt` on Windows.
  - Recovery checkpoint and autosave restoration succeed without false positives on Windows.
- **Verification Strategy**: Multi-platform unit tests using spawned subprocesses and simulated dead PIDs.
- **Complexity**: Medium | **Risk Reduction**: Critical

---

### Task 2.2: Validate Wait Durations and Fix Script Generation (TD-05)
- **Objective**: Prevent `WaitBlock` from accepting `DurationUnit.UAMPS` and fix `scriptgen.py` so it never generates invalid `g.waitfor_time(uamps=...)`.
- **Affected Components**: `models.py`, `sequence_io.py`, `scriptgen.py`, `ui/block_dialogs.py`, `tests/test_scriptgen.py`.
- **Dependencies & Prerequisites**: Milestone 1.
- **Acceptance Criteria**:
  - Attempting to instantiate a `WaitBlock` with unit `UAMPS` raises `ValueError`.
  - UI wait dialog permits only `SECONDS` and `MINUTES`.
  - Script generation emits only valid `g.waitfor_time(seconds=...)` or `g.waitfor_time(minutes=...)`.
- **Verification Strategy**: Unit tests asserting exception on invalid duration and verifying rendered output.
- **Complexity**: Low | **Risk Reduction**: High

---

### Task 2.3: Sandbox / Validate Instrument Setup Custom Commands (TD-04)
- **Objective**: Remove unrestricted `exec()` in `GenieDriver` or enforce strict whitelist parsing to eliminate arbitrary code execution vulnerabilities.
- **Affected Components**: `drivers/genie.py`, `models.py`, `tests/test_genie_driver.py`.
- **Dependencies & Prerequisites**: Milestone 1.
- **Acceptance Criteria**:
  - Commands are validated against an allowed function whitelist (e.g. `set_lrange`, `set_aperture`, `change_sample_par`).
  - Dangerous built-ins (`import`, `open`, `__subclasses__`, `os.system`) are rejected prior to execution.
- **Verification Strategy**: Security test suite attempting code injection and verifying rejection.
- **Complexity**: Medium | **Risk Reduction**: High

---

### Task 2.4: Execution Engine & Worker Subprocess Integration Testing
- **Objective**: Verify IPC communication between GUI `ProcessExecutionEngine` and `worker/runner.py` using `MockDriver`.
- **Affected Components**: `executor.py`, `worker/protocol.py`, `worker/runner.py`, `tests/test_execution.py`.
- **Dependencies & Prerequisites**: Milestone 1.
- **Acceptance Criteria**:
  - Worker starts, executes sequence to completion, and delivers status signals (`block_started`, `block_finished`, `run_finished`).
  - Pause, Resume, Abort, Skip Step, and Skip Loop commands execute cooperatively without deadlocks.
  - Live sequence modifications mid-run (`UpdateSequence`) update execution flow dynamically.
- **Verification Strategy**: Headless integration tests using `pytest-qt` or QCoreApplication event loop runner.
- **Complexity**: High | **Risk Reduction**: High

---

## Milestone 3: Instrument Profile Validation & Scientific Rigor

### Task 3.1: Instrument Profile Review and Validation (TD-07)
- **Objective**: Confirm placeholder parameters in `instruments/*.yaml` (LARMOR, SANS2D, ZOOM, LOQ) with ISIS instrument scientists.
- **Affected Components**: `instruments/*.yaml`, `instruments/base.py`, `tests/test_instruments.py`.
- **Dependencies & Prerequisites**: Human scientific review input.
- **Acceptance Criteria**:
  - Accurate EPICS temperature setpoint blocks, sample changer positions, and DAE modes recorded in YAML files.
  - Disclaimers removed or replaced with verified calibration dates.
- **Verification Strategy**: Schema validation and profile consistency tests.
- **Complexity**: Low (technical) / Medium (coordination) | **Risk Reduction**: High

---

### Task 3.2: Dynamic Loop Temperature and Measurement ID Resolution (TD-08)
- **Objective**: Enhance `assign_meas_ids` and worker execution so loop iterations with dynamic temperatures receive scientifically correct, distinct `MEAS:ID` values.
- **Affected Components**: `blocktree.py`, `worker/runner.py`, `scriptgen.py`, `tests/test_meas_ids.py`.
- **Dependencies & Prerequisites**: Scientific specification input on Mantid autoreduction requirements.
- **Acceptance Criteria**:
  - When temperature varies across loop iterations, each thermal cycle is distinguishable downstream.
- **Verification Strategy**: Unit tests with complex thermal cycle sequences.
- **Complexity**: Medium | **Risk Reduction**: Medium

---

## Milestone 4: Architectural Decoupling & Sustainable Engineering

### Task 4.1: Decouple SequenceTreeModel from In-Place Tree Mutation (TD-10)
- **Objective**: Introduce transactional state management or command pattern in `ui/sequence_model.py` to prevent corrupting `sequence.blocks` during failed drag-drop operations.
- **Affected Components**: `ui/sequence_model.py`, `tests/test_sequence_model.py`.
- **Dependencies & Prerequisites**: Milestone 1, Milestone 2.
- **Acceptance Criteria**:
  - Drag-and-drop operations are executed against a staging structure before committing to domain models.
  - Model rollbacks on validation errors.
- **Verification Strategy**: GUI model unit tests exercising invalid drops and error handling.
- **Complexity**: Medium | **Risk Reduction**: Medium

---

### Task 4.2: Architectural Scope Resolution for Reduction and Scientific Placeholders (TD-11)
- **Objective**: Define clear boundaries for `reduction/` and `scientific/` directories: either integrate lightweight Mantid bridges/data validation or remove unused placeholders to eliminate developer confusion.
- **Affected Components**: `reduction/`, `scientific/`, `docs/`, `ARCHITECTURE.md`.
- **Dependencies & Prerequisites**: Architectural and scientific decision from stakeholders.
- **Acceptance Criteria**:
  - Clear documentation of whether reduction/analysis is strictly external (Mantid) or in-scope.
- **Verification Strategy**: Documentation review and alignment check.
- **Complexity**: Low | **Risk Reduction**: Low

---

### Task 4.3: Continuous Integration (CI) and Linting Pipeline
- **Objective**: Establish automated CI workflows (e.g. GitHub Actions) running linters (`ruff` / `flake8`, `mypy`) and `pytest` across Windows and Linux runners.
- **Affected Components**: `.github/workflows/ci.yml` (or Jenkinsfile), configuration files.
- **Dependencies & Prerequisites**: Milestone 1.
- **Acceptance Criteria**:
  - CI triggers on push and pull requests, running test suites and reporting coverage.
- **Verification Strategy**: Trigger CI run and verify passing status.
- **Complexity**: Low | **Risk Reduction**: High
