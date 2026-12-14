# Technical Debt and Defect Analysis: sans_sequencer

This document catalogs technical debt, architectural risks, platform defects, and security vulnerabilities identified during the Phase 1 read-only audit of `sans_sequencer`.

---

## 1. Summary of Identified Findings

| ID | Issue Description | Affected Files | Severity | Confidence | Type |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **TD-01** | Total absence of automated tests across entire repository | `tests/`, repository-wide | **CRITICAL** | HIGH | FACT |
| **TD-02** | Linux `/proc` filesystem hardcoded in Windows recovery check | `recovery.py:125-131` | **HIGH** | HIGH | FACT |
| **TD-03** | `os.kill(pid, 0)` raises `KeyboardInterrupt` on Windows self-check | `recovery.py:112-121` | **HIGH** | HIGH | FACT |
| **TD-04** | Arbitrary code execution via `exec()` in instrument setup | `drivers/genie.py:280-282` | **HIGH** | HIGH | FACT |
| **TD-05** | Invalid `genie_python` script generation for `WaitBlock(uamps)` | `scriptgen.py:176`, `models.py:150` | **HIGH** | HIGH | FACT |
| **TD-06** | Missing packaging metadata (`pyproject.toml`, `setup.py`) | Root directory | **HIGH** | HIGH | FACT |
| **TD-07** | Instrument profiles contain unconfirmed placeholder parameters | `instruments/*.yaml` | **MEDIUM** | HIGH | FACT |
| **TD-08** | Loop iteration temperature changes break static `MEAS:ID` assignment | `blocktree.py:101-144` | **MEDIUM** | MEDIUM | INFERENCE |
| **TD-09** | Non-deterministic background UUID resolution for duplicate sample names | `importer.py:460-490` | **MEDIUM** | MEDIUM | INFERENCE |
| **TD-10** | Direct domain tree mutation in GUI model without transaction/rollback | `ui/sequence_model.py:1-819` | **MEDIUM** | HIGH | FACT |
| **TD-11** | Empty placeholder directories with orphaned `AGENTS.md` | `reduction/`, `scientific/`, `docs/`, `gui/` | **LOW** | HIGH | FACT |
| **TD-12** | Incomplete `.gitignore` lacking testing, coverage, and build entries | `.gitignore` | **LOW** | HIGH | FACT |

---

## 2. Detailed Findings and Recommendations

### TD-01: Total Absence of Automated Testing
- **Description**: The repository contains exactly zero automated test files (`tests/` contains only `AGENTS.md`). There are no unit tests, integration tests, characterization tests, or UI tests.
- **Evidence**: `tests/` directory listing; search for `test_*.py` returns 0 files.
- **Severity**: **CRITICAL** | **Confidence**: HIGH (FACT)
- **Impact**: Any modification, refactoring, or bug fix risks silent regression. Correctness cannot be proven.
- **Recommended Action**:
  - Establish a `pytest` test suite under `tests/`.
  - Create characterization test suites for models, blocktree traversal, sequence serialization/deserialization (v1..v7), spreadsheet import, and script generation.
- **Required Verification**: `pytest` passes with 100% success and high code coverage across core components.

---

### TD-02: Hardcoded Linux `/proc` Filesystem in Process Recovery
- **Description**: `recovery.py` attempts to inspect `/proc/{pid}/cmdline` to verify whether an orphaned worker process is still alive and running Python multiprocessing.
- **Evidence**: `recovery.py:125-131`:
  ```python
  def worker_running(pid: Optional[int]) -> bool:
      if not pid_alive(pid):
          return False
      cmdline = Path(f"/proc/{int(pid)}/cmdline")
      if cmdline.exists():
          try:
              return b"multiprocessing" in cmdline.read_bytes()
          except OSError:
              return True
      return True
  ```
- **Severity**: **HIGH** | **Confidence**: HIGH (FACT)
- **Impact**: On Windows (the operating system used by ISIS beamline instrument PCs and developers), `/proc` never exists. The check silently falls back to `return True` if `pid_alive(pid)` is true. If a previous PID has been reused by any arbitrary Windows system process, the sequencer erroneously reports that the old worker is still active and blocks auto-recovery.
- **Recommended Action**:
  - Implement a cross-platform process verification helper using `psutil` or Windows native API (`ctypes.windll.kernel32.OpenProcess` with query rights), or inspect process name.
- **Required Verification**: Unit test verifying worker liveness detection on Windows and Linux without relying on `/proc`.

---

### TD-03: `os.kill(pid, 0)` Behavior on Windows
- **Description**: `pid_alive(pid)` uses `os.kill(int(pid), 0)`. On Windows, Python's runtime handling of signal 0 against the current process sends a signal that raises `KeyboardInterrupt` in Python 3.14.
- **Evidence**: `recovery.py:112-121`:
  ```python
  def pid_alive(pid: Optional[int]) -> bool:
      if not pid:
          return False
      try:
          os.kill(int(pid), 0)
      except ProcessLookupError:
          return False
      except PermissionError:
          return True
      except (OSError, ValueError):
          return False
      return True
  ```
- **Severity**: **HIGH** | **Confidence**: HIGH (FACT)
- **Impact**: Potential unexpected crash or unhandled `KeyboardInterrupt` if `pid_alive` is evaluated against the current process or child process during shutdown checks.
- **Recommended Action**: Replace raw `os.kill(pid, 0)` on Windows with a robust process query.
- **Required Verification**: Test checking process liveness for own PID, child PID, and non-existent PID on Windows without raising `KeyboardInterrupt`.

---

### TD-04: Arbitrary Code Execution via `exec()` in Instrument Setup
- **Description**: Custom commands specified in `InstrumentSetupBlock` are directly executed using Python's `exec()` function within `GenieDriver`.
- **Evidence**: `drivers/genie.py:280-282`:
  ```python
  for command in commands:
      if should_abort():
          return
      self.log(f"running {command}")
      exec(compile(command, "<instrument setup>", "exec"), namespace)  # noqa: S102 (instrument commands)
  ```
- **Severity**: **HIGH** | **Confidence**: HIGH (FACT)
- **Impact**: Allows arbitrary code execution. An exported or shared sequence file (`.sansseq.json`) containing malicious commands would execute arbitrary code upon starting a run.
- **Recommended Action**:
  - Whitelist allowed instrument script commands (e.g. `set_lrange`, `set_aperture`, `change_sample_par`).
  - Parse and validate commands using AST parsing before execution.
- **Required Verification**: Unit tests asserting that disallowed or dangerous commands are rejected before execution.

---

### TD-05: Invalid `genie_python` Script Generation for Wait Duration
- **Description**: `scriptgen.py` formats wait durations using `g.waitfor_time(uamps=...)` if a `WaitBlock` has unit `UAMPS`.
- **Evidence**: `scriptgen.py:176`:
  ```python
  def _waitfor(duration: Duration) -> str:
      return f"g.waitfor_time({TIME_KEYWORD[duration.unit]}={_number(duration.value)!r})"
  ```
  In `models.py:DurationUnit`, `UAMPS` has keyword `"uamps"`. In `drivers/genie.py:290-291`, `wait_for` explicitly raises `GenieDriverError("a wait must be in seconds or minutes, not uamp-hours")`.
- **Severity**: **HIGH** | **Confidence**: HIGH (FACT)
- **Impact**: Generated scripts containing `WaitBlock` with unit `UAMPS` will raise `TypeError` or runtime errors on ISIS instruments when evaluated in `genie_python` because `waitfor_time` does not accept `uamps`.
- **Recommended Action**:
  - In `models.py`, disallow `DurationUnit.UAMPS` in `WaitBlock.__init__` and validate in `sequence_io.py`.
  - In `scriptgen.py`, raise a descriptive error or assert duration unit validity.
- **Required Verification**: Test verifying that wait blocks reject `UAMPS` and script renderer raises an error if an invalid unit is encountered.

---

### TD-06: Missing Packaging Metadata
- **Description**: The repository lacks standard Python packaging files (`pyproject.toml`, `setup.py`, `requirements.txt`).
- **Evidence**: Root directory listing contains no packaging manifests.
- **Severity**: **HIGH** | **Confidence**: HIGH (FACT)
- **Impact**: The package cannot be installed via `pip install -e .`. Imports fail unless `PYTHONPATH` includes the parent directory.
- **Recommended Action**: Add modern `pyproject.toml` (PEP 517/518 / PEP 621) specifying dependencies, entry points, and build backend (`setuptools` or `flit_core`).
- **Required Verification**: Clean installation via `pip install -e .` followed by `python -c "import sans_sequencer"`.

---

### TD-07: Placeholder Instrument Configurations
- **Description**: All instrument profiles (`instruments/*.yaml`) contain explicit disclaimer headers noting that temperature ranges, block names, and aperture values are placeholders.
- **Evidence**: `instruments/larmor.yaml:1`, `instruments/sans2d.yaml:1`, `instruments/zoom.yaml:1`, `instruments/loq.yaml:1`.
- **Severity**: **MEDIUM** | **Confidence**: HIGH (FACT)
- **Impact**: Running against real instrument hardware could command incorrect block names or out-of-range temperatures.
- **Recommended Action**: Review and confirm configurations with ISIS instrument scientists (LARMOR, SANS2D, ZOOM, LOQ).
- **Required Verification**: Match configured block names with ISIS IBEX block configurations.

---

### TD-08: Static Measurement ID Assignment Across Dynamic Loop Temperatures
- **Description**: `assign_meas_ids` iterates over `iter_blocks(blocks)` without loop unrolling (`blocktree.py:101`).
- **Evidence**: `blocktree.py:101-144`.
- **Severity**: **MEDIUM** | **Confidence**: MEDIUM (INFERENCE)
- **Impact**: If a loop contains temperature changes (e.g. heating and cooling thermal cycling), all iterations of a `SampleBlock` inside that loop share the same static `meas_id` assigned to the block instance, preventing downstream Mantid reduction from distinguishing separate thermal cycles.
- **Recommended Action**: Clarify scientific requirement for loop-scoped `MEAS:ID`s. If loop iterations require distinct IDs, evaluate `meas_id` dynamically during step execution (`iter_steps`) rather than mutating static block state.
- **Required Verification**: Test suite checking `meas_id` assignment for loops with temperature steps.

---

### TD-09: Background UUID Matching Ambiguity
- **Description**: When importing spreadsheets with background sample names, matching is done by string equality across sample names.
- **Evidence**: `importer.py:460-490`.
- **Severity**: **MEDIUM** | **Confidence**: MEDIUM (INFERENCE)
- **Impact**: If multiple samples have the same name (e.g. multiple empty cells at different temperatures or slots), background resolution selects an arbitrary match.
- **Recommended Action**: Match by both name and position/rack or prompt user during import wizard.
- **Required Verification**: Unit test with duplicate sample names verifying resolution logic.

---

### TD-10: Direct Domain Tree Mutation in GUI Model
- **Description**: `SequenceTreeModel` (`ui/sequence_model.py`) directly mutates `sequence.blocks` in-place during drag-and-drop and row editing without an undo stack or transactional rollback.
- **Evidence**: `ui/sequence_model.py:200-350`.
- **Severity**: **MEDIUM** | **Confidence**: HIGH (FACT)
- **Impact**: An unhandled exception during a drag-drop operation or model update can leave `sequence.blocks` in an inconsistent or partially mutated state.
- **Recommended Action**: Decouple model edits with immutable snapshotting or an explicit command/undo pattern.
- **Required Verification**: UI model unit tests verifying state consistency during interrupted drag-drop actions.

---

### TD-11: Empty Placeholder Directories
- **Description**: The directories `reduction/`, `scientific/`, `docs/`, `gui/` contain only `AGENTS.md` and no actual code.
- **Evidence**: Repository glob search.
- **Severity**: **LOW** | **Confidence**: HIGH (FACT)
- **Impact**: Creates confusion regarding the architectural scope of the application.
- **Recommended Action**: Document the intended scope of these directories in `ARCHITECTURE.md` or remove/populate them during rehabilitation.
- **Required Verification**: Documentation consistency check.

---

### TD-12: Minimal `.gitignore`
- **Description**: `.gitignore` contains only `__pycache__`.
- **Evidence**: `.gitignore:1`.
- **Severity**: **LOW** | **Confidence**: HIGH (FACT)
- **Impact**: Untracked files like `.pytest_cache`, `.coverage`, `dist/`, `build/`, `*.egg-info` can be accidentally committed.
- **Recommended Action**: Update `.gitignore` with standard Python rules.
- **Required Verification**: `git status` check with build and test artifacts present.
