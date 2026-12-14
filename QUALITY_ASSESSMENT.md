# Architectural and Quality Assessment: sans_sequencer

## 1. Executive Summary

This assessment evaluates the structural integrity, engineering quality, scientific validity, and maintainability of `sans_sequencer` against the recovered requirements (`SPECIFICATION.md`) and the verification strategy (`VERIFICATION.md`).

Overall, the codebase demonstrates strong architectural vision:
- Effective process isolation using Python multiprocessing (`spawn`).
- Clean composite tree modeling for experiment steps.
- Thoughtful crash recovery and run adoption logic designed for beamline realities.
- Multi-schema JSON migration capabilities (v1 through v7).

However, the repository suffers from critical operational and testing liabilities:
- Complete lack of automated tests (0 test files).
- Missing packaging manifests (`pyproject.toml`).
- Platform incompatibilities on Windows (`/proc` check and signal 0 behavior).
- Security vulnerability in custom instrument setup command execution (`exec()`).
- Scientific ambiguity regarding loop-scoped thermal cycle measurement IDs (`MEAS:ID`).

---

## 2. Structural Integrity, Coupling, and Cohesion

### 2.1 Cohesion Analysis
- **Domain Layer (`models.py`, `blocktree.py`)**: **High Cohesion**. Pure data classes and traversal functions cleanly separated from UI and hardware drivers.
- **Worker Subsystem (`worker/runner.py`)**: **High Cohesion**. Owns the child process lifecycle, IPC queue drain, and step execution.
- **Script Generation (`scriptgen.py`)**: **High Cohesion**. Focused strictly on rendering `genie_python` script representations and translating blocks to `DriverCallSpec`.
- **UI Tree Model (`ui/sequence_model.py`)**: **Low Cohesion / High Coupling**. Mixes Qt presentation logic, item delegates, MIME drag-and-drop parsing, and direct in-place mutation of the domain block tree.

### 2.2 Coupling Analysis
- **Driver Abstraction (`drivers/`)**: Well decoupled via the `InstrumentDriver` ABC and `factory.py`. `GenieDriver` is imported lazily, enabling offline simulation and unit testing via `MockDriver`.
- **Process Isolation Boundary (`executor.py` $\leftrightarrow$ `worker/runner.py`)**: Strictly decoupled across standard IPC queues using plain dataclasses (`worker/protocol.py`).
- **Persistence (`sequence_io.py`)**: Decoupled from Qt; relies strictly on standard library `json` and `models.py`.

---

## 3. Adherence to Component Instructions in `AGENTS.md`

| Component Scope | Applicable Guide | Assessment & Evidence |
| :--- | :--- | :--- |
| **Root Guidelines** | `AGENTS.md` | **Partial Non-Compliance**: Mandates establishing verification before implementation. The repository had 0 tests prior to this audit. |
| **GUI & Interactive Workflows** | `gui/AGENTS.md` | **Compliant**: UI avoids duplicating business logic; maintains explicit unit labels and numerical formatting; non-blocking worker isolation ensures UI responsiveness. |
| **Data Reduction** | `reduction/AGENTS.md` | **Scope Clarified**: Guidelines mandate preserving raw inputs and calibration metadata. User clarified that data reduction is strictly delegated to external Mantid software. |
| **Scientific Algorithms** | `scientific/AGENTS.md` | **Compliant**: Governed by `SPECIFICATION.md`. Units and physical conventions ($\mu\text{A}\cdot\text{h}$, $mm$, $^\circ\text{C}$) are consistent. |
| **Tests & Fixtures** | `tests/AGENTS.md` | **Non-Compliant (Historical)**: Mandates small, deterministic, isolated fixtures. Historical code had 0 test files. Addressed by Phase 3 `VERIFICATION.md`. |

---

## 4. Scientific Validity and Reproducibility

### 4.1 Neutron Beam Current Integration ($\mu\text{A}\cdot\text{h}$)
- The use of integrated beam current ($uamps$, $\mu\text{A}\cdot\text{h}$) as a first-class citizen alongside wall-clock time is scientifically sound and essential for spallation sources where proton beam delivery fluctuates.
- Separation of wall-clock duration and uamp-hours in time estimation (`formatting.py`) correctly avoids guessing accelerator performance.

### 4.2 Metadata Provenance for Mantid Reduction
- Emitting three persistent UUIDs (`sample_uuid`, `meas_id`, `background_uuid`) directly into the EPICS DAE journal (`ID`, `MEAS:ID`, `MEAS:SUBID`) provides complete scientific provenance.
- In accordance with the user's decision, **each cycle through a loop must receive a unique `MEAS:ID`** so that repeated measurements are not conflated during downstream reduction.

---

## 5. Security and Safety Posture

### 5.1 Arbitrary Code Execution Risk (`TD-04`)
- `drivers/genie.py:280-282` evaluates raw strings via `exec()`.
- **Verdict**: Unacceptable security risk. User explicitly confirmed commands must be restricted to an AST-validated whitelist of known ISIS methods (`set_lrange`, `set_aperture`, `change_sample_par`, `set_dae`).

### 5.2 Beamline Equipment Protection
- Checking that the DAE is in `SETUP` state before beginning a sequence prevents corrupting active manual runs.
- Polling `should_abort()` every 0.5 s during hardware waits ensures responsive emergency stopping.

---

## 6. Component-by-Component Disposition

| Subsystem | Existing Quality | Disposition | Justification |
| :--- | :--- | :--- | :--- |
| `models.py` | High | **RETAIN** | Clean domain dataclasses and enums. Disallow `uamps` in `WaitBlock`. |
| `blocktree.py` | High | **REFACTOR** | Enhance `assign_meas_ids` to allocate distinct `MEAS:ID`s per loop cycle. |
| `sequence_io.py` | High | **RETAIN** | Robust v1..v7 migrations. Add characterization test fixtures. |
| `scriptgen.py` | Medium | **REFACTOR** | Fix wait formatting bug; prevent emitting `g.waitfor_time(uamps=...)`. |
| `recovery.py` | Medium | **REFACTOR** | Implement cross-platform liveness query supporting Linux (`/proc`) and Windows. |
| `importer.py` | High | **RETAIN** | Comprehensive header fuzzy-matching and sample expansion. Add unit tests. |
| `drivers/mock.py` | High | **RETAIN** | Excellent mock tracing for headless verification. |
| `drivers/genie.py` | Medium | **REFACTOR** | Secure custom commands with whitelist; retain IBEX DAE polling logic. |
| `worker/runner.py` | High | **RETAIN** | Robust dynamic live tree walk. Add concurrency integration tests. |
| `ui/*` | Medium | **RETAIN** | Functional PySide6 implementation; decouple model in Phase 4. |
| `reduction/` & `scientific/` | N/A | **DOCUMENT** | Retain as documented boundaries; reduction delegated to Mantid. |
| Packaging & Root | Deficient | **INTRODUCE** | Author `pyproject.toml`, standard `.gitignore`, and `pytest` suite. |
