"""Decide which reductions to request, and with which runs, as runs are recorded.

Pure bookkeeping (no I/O, no threads) so it can be tested directly; the
manager (autoreduce/manager.py) drives it and talks to the reducer.

For each SANS (or SANS/TRANS) run recorded by the sequence, a ReductionItem is
made. Its request needs:

* the sample transmission: the run itself for SANS/TRANS, otherwise a TRANS run
  of the same physical sample (same MEAS:ID, else same temperature, else -- once
  nothing better can arrive -- the latest);
* the direct beam: a given run, the TRANS run of a sample in the sequence, or
  none;
* the can, from the sample's background: measured in this sequence (its SANS
  and TRANS runs, chosen like the sample transmission), else the can runs given
  for that background name in the settings (run number or XXXXXX-add), else the
  item is blocked. With no background at all no can is subtracted.

Transmission and direct beam runs are optional: when one cannot be found (and
none is still to be measured) the reduction is requested without it -- the
reducer then applies no transmission correction -- and a warning is logged
(ReductionItem.warnings).

While the sequence runs ("strict"), an item whose transmission / can at the
same temperature is still to be measured waits for it; at the end of the run
the best available run is taken.

Loops with reduce_mode "add" collect the runs of a step over all iterations
and request one reduction of the added runs when the loop finishes;
"cumulative" requests the reduction of the runs so far after each iteration.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence as Seq, Set, Tuple

from ..blocktree import iter_blocks, temperature_in_effect
from ..models import LoopBlock, RunType, Sample, SampleBlock, Sequence
from .config import DIRECT_DEFAULT, DIRECT_RUN, DIRECT_SAMPLE, AutoReduceSettings, normalize_run_spec, run_spec_problem

LoopInfo = Tuple[Tuple[str, int, int], ...]

SANS_TYPES = frozenset({RunType.SANS.value, RunType.SANS_TRANS.value})
TRANS_TYPES = frozenset({RunType.TRANS.value, RunType.SANS_TRANS.value})

# Item states
COLLECTING = "collecting"  # add group: still gathering runs
WAITING = "waiting"  # a run it needs is still to be measured
BLOCKED = "blocked"  # needs the user (settings / confirmation)
READY = "ready"  # will be submitted once the submit delay has passed
SUBMITTED = "submitted"
RUNNING = "running"
COMPLETED = "completed"
UNVERIFIED = "unverified"  # reducer says done but the output file was not found
FAILED = "failed"
SIMULATED = "simulated"  # dry run: shown, not sent
CUMULATIVE_GROUP = "cumulative-group"  # hidden collector of a cumulative loop's runs
PENDING_STATES = frozenset({COLLECTING, WAITING, BLOCKED, READY})
ACTIVE_STATES = frozenset({SUBMITTED, RUNNING})
DONE_STATES = frozenset({COMPLETED, UNVERIFIED, FAILED, SIMULATED})

# Output file name tag of the reducer's strategies (its default output_prefix).
STRATEGY_TAGS = {
    "standard_1d": "1D",
    "2d_q": "2D",
    "mock_1d": "mock_1D",
    "mock_2d": "mock_2D",
    "wavelength_overlap": "wav",
    "anisotropic_sectors": "phi",
}
# Strategies writing several files named "<prefix>_*" instead of "<prefix>.h5".
MULTI_OUTPUT_STRATEGIES = frozenset({"wavelength_overlap", "anisotropic_sectors"})


def strategy_tag(strategy: str) -> str:
    return STRATEGY_TAGS.get(strategy, strategy or "reduced")


def loop_path_text(loop_info: Iterable[Tuple[Any, ...]]) -> str:
    return ";".join(f"{entry[0]}:{entry[1]}" for entry in loop_info)


@dataclass
class RunRecord:
    """A SANS / TRANS run that has been measured, with what was known about it."""

    run_number: str
    block_id: str
    sample_id: str
    sample_uuid: str
    name: str
    run_type: str  # RunType value
    meas_id: str = ""
    temperature: Optional[float] = None
    background: str = ""
    background_uuid: str = ""
    loop_info: LoopInfo = ()
    title: str = ""
    time: float = 0.0
    seq: int = 0

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["loop_info"] = [list(entry) for entry in self.loop_info]
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RunRecord":
        values = dict(data)
        values["loop_info"] = tuple(tuple(entry) for entry in values.get("loop_info") or ())
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in values.items() if k in known})


@dataclass
class ReductionItem:
    key: str
    block_id: str
    sample_name: str
    kind: str  # "each" | "add" | "cumulative" (| CUMULATIVE_GROUP)
    records: List[RunRecord] = field(default_factory=list)  # the sample SANS runs (added if > 1)
    loop_id: str = ""  # add group: the loop whose iterations are added
    outer_path: str = ""  # add group: iterations of the loops around it
    state: str = WAITING
    reason: str = ""
    notes: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)  # reduced, but e.g. without transmission correction
    request: Optional[Dict[str, Any]] = None
    ready_at: float = 0.0
    job_id: str = ""
    submitted_at: float = 0.0
    expected_dir: str = ""  # local folder the output appears in
    expected_names: List[str] = field(default_factory=list)  # file names (or "<prefix>_*" patterns)
    output_files: List[str] = field(default_factory=list)
    server_status: str = ""
    server_done_at: float = 0.0
    last_size: int = -1
    message: str = ""
    attempts: int = 0  # automatic resubmissions after "file not found" failures
    @property
    def runs(self) -> List[str]:
        return [r.run_number for r in self.records]

    @property
    def label(self) -> str:
        runs = self.runs
        if len(runs) > 1:
            return f"{self.sample_name} runs {runs[0]}..{runs[-1]} ({len(runs)} added)"
        return f"{self.sample_name} run {runs[0]}" if runs else self.sample_name


@dataclass
class _Pick:
    record: Optional[RunRecord] = None
    spec: str = ""  # a run given by hand (external can)
    state: str = "ok"  # ok | wait | blocked
    reason: str = ""
    note: str = ""


@dataclass
class PreflightRow:
    sample_id: str
    name: str
    run_type: str
    transmission: str
    background: str
    problem: str = ""  # blocks reduction of this sample
    needs_default_can: bool = False


@dataclass
class PreflightReport:
    rows: List[PreflightRow] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)  # autoreduction cannot run at all
    warnings: List[str] = field(default_factory=list)
    direct_beam: str = ""
    needs_direct_confirm: bool = False
    default_can_samples: List[str] = field(default_factory=list)

    @property
    def needs_can_confirm(self) -> bool:
        return bool(self.default_can_samples)


class Planner:
    def __init__(self, sequence: Sequence, settings: AutoReduceSettings, instrument: str = "") -> None:
        self.settings = settings
        self.instrument = (instrument or sequence.setup.instrument_name or "SANS").strip().upper()
        self.records: List[RunRecord] = []
        self.items: Dict[str, ReductionItem] = {}
        self.final = False
        self._seq = 0
        self.update_sequence(sequence)

    # ------------------------------------------------------------ context

    def update_sequence(self, sequence: Sequence) -> None:
        self.sequence = sequence
        self._blocks: Dict[str, Any] = {b.id: b for b in iter_blocks(sequence.blocks)}
        self._temps = temperature_in_effect(sequence.blocks, sequence.samples)
        self._parents: Dict[str, LoopBlock] = {}
        for block in self._blocks.values():
            if isinstance(block, LoopBlock):
                for child in block.children:
                    self._parents[child.id] = block

    def update_settings(self, settings: AutoReduceSettings) -> None:
        self.settings = settings

    def make_record(self, block_id: Optional[str], info: Dict[str, Any], loop_info: Seq, time: float) -> Optional[RunRecord]:
        """Snapshot of a recorded run, or None if it is not a sample run we know."""
        run = normalize_run_spec(info.get("run_number"))
        block = self._blocks.get(block_id or "")
        if not run or not isinstance(block, SampleBlock):
            return None
        sample = self.sequence.samples.get(block.sample_id)
        if sample is None:
            return None
        run_type = str(info.get("mode") or sample.run_type.value)
        self._seq += 1
        return RunRecord(
            run_number=run, block_id=block.id, sample_id=sample.id, sample_uuid=sample.sample_uuid,
            name=sample.name, run_type=run_type, meas_id=block.meas_id, temperature=self._temps.get(block.id),
            background=sample.background, background_uuid=sample.background_uuid,
            loop_info=tuple(tuple(entry) for entry in loop_info), title=str(info.get("title") or ""),
            time=time, seq=self._seq,
        )

    # ------------------------------------------------------------ events

    def add_record(self, record: RunRecord) -> List[ReductionItem]:
        """A run has been measured: returns the items created or changed."""
        self._seq = max(self._seq, record.seq)
        self.records.append(record)
        changed: List[ReductionItem] = []
        if record.run_type in SANS_TYPES:
            changed.extend(self._place(record))
        # A new TRANS / can / direct beam run may complete waiting items.
        changed.extend(self.reresolve(states=(WAITING,), now=record.time))
        return _unique(changed)

    def loop_finished(self, loop_id: str, outer_info: Seq, now: float) -> List[ReductionItem]:
        outer = loop_path_text(outer_info)
        changed = []
        for item in self.items.values():
            if item.state == COLLECTING and item.loop_id == loop_id and item.outer_path == outer:
                changed.append(item)
        for item in changed:
            self._close_group(item, now)
        return changed

    def finish(self, now: float) -> List[ReductionItem]:
        """The run has ended: close add groups and resolve with what there is."""
        self.final = True
        changed = []
        for item in list(self.items.values()):
            if item.state == COLLECTING:
                self._close_group(item, now)
                changed.append(item)
            elif item.state == WAITING:
                self._resolve(item, now)
                changed.append(item)
        return changed

    def _close_group(self, item: ReductionItem, now: float) -> None:
        if item.kind == CUMULATIVE_GROUP:
            # its runs have been reduced after every iteration already
            self.items.pop(item.key, None)
            item.state = COMPLETED
        else:
            self._resolve(item, now)

    def reresolve(self, states: Iterable[str] = (WAITING, BLOCKED), now: float = 0.0) -> List[ReductionItem]:
        changed = []
        wanted = set(states)
        for item in self.items.values():
            if item.state in wanted:
                before = (item.state, item.reason, item.request)
                self._resolve(item, now, keep_ready_at=True)
                if (item.state, item.reason, item.request) != before:
                    changed.append(item)
        return changed

    def items_for_block(self, block_id: str) -> List[ReductionItem]:
        return [item for item in self.items.values() if item.block_id == block_id and item.kind != CUMULATIVE_GROUP]

    # ------------------------------------------------------------ grouping

    def _add_loop(self, loop_info: LoopInfo) -> Tuple[Optional[LoopBlock], int]:
        """Outermost enclosing loop whose runs are added, and its index in loop_info."""
        for index, entry in enumerate(loop_info):
            loop = self._blocks.get(entry[0])
            if isinstance(loop, LoopBlock) and loop.reduce_mode != "each":
                return loop, index
        return None, -1

    def _place(self, record: RunRecord) -> List[ReductionItem]:
        loop, index = self._add_loop(record.loop_info)
        if loop is None:
            key = f"{record.block_id}|{loop_path_text(record.loop_info)}"
            item = self._new_item(key, record, "each")
            item.records = [record]
            self._resolve(item, record.time)
            return [item]
        outer = loop_path_text(record.loop_info[:index])
        group_key = f"{record.block_id}|{outer}|add:{loop.id}"
        group = self.items.get(group_key)
        if group is None or group.state not in (COLLECTING,):
            kind = "add" if loop.reduce_mode == "add" else CUMULATIVE_GROUP
            group = self._new_item(group_key, record, kind, replace_pending=False)
            group.loop_id, group.outer_path = loop.id, outer
            group.state, group.reason = COLLECTING, "adding the runs of the loop"
        group.records.append(record)
        if loop.reduce_mode == "add":
            group.reason = f"adding runs ({len(group.records)} so far); reduced when the loop ends"
            return [group]
        # cumulative: reduce the runs so far now, keep collecting
        cum = self._new_item(f"{group_key}|cum:{len(group.records)}", record, "cumulative")
        cum.records = list(group.records)
        self._resolve(cum, record.time)
        group.reason = f"cumulative: {len(group.records)} runs so far"
        return [group, cum]

    def _new_item(self, key: str, record: RunRecord, kind: str, replace_pending: bool = True) -> ReductionItem:
        old = self.items.get(key)
        if old is not None and not (replace_pending and old.state in PENDING_STATES):
            n = 2
            while f"{key}#{n}" in self.items:
                n += 1
            key = f"{key}#{n}"
        item = ReductionItem(key=key, block_id=record.block_id, sample_name=record.name, kind=kind)
        self.items[key] = item
        return item

    # ------------------------------------------------------------ resolution

    def _resolve(self, item: ReductionItem, now: float, keep_ready_at: bool = False) -> None:
        """Work out item.request (state READY) or why it cannot be made yet."""
        if not item.records:
            return
        strict = not self.final
        first = item.records[0]
        latest = item.records[-1]
        notes: List[str] = []
        warnings: List[str] = []
        problems: List[Tuple[str, str]] = []  # (state, reason)

        # --- sample transmission (optional)
        sample_trans: Optional[str] = None
        if first.run_type == RunType.SANS_TRANS.value:
            sample_trans = first.run_number
        else:
            pick = self._choose({first.sample_uuid}, TRANS_TYPES, first.temperature, first.meas_id, strict,
                                f"transmission run of {first.name}")
            if pick.record is not None:
                sample_trans = pick.record.run_number
            _collect(pick, notes, problems, optional=True)

        # --- direct beam (optional)
        direct: Optional[str] = None
        source = self.settings.direct_beam_source
        if source == DIRECT_RUN and self.settings.direct_beam_run.strip():
            problem = run_spec_problem(self.settings.direct_beam_run, "direct beam run")
            if problem:
                problems.append((BLOCKED, problem))
            else:
                direct = normalize_run_spec(self.settings.direct_beam_run)
        elif source == DIRECT_SAMPLE:
            pick = self._choose_direct(strict)
            if pick.record is not None:
                direct = pick.record.run_number
            _collect(pick, notes, problems, optional=True)

        if not sample_trans and not direct:
            warnings.append("no transmission or direct beam run: no sample transmission correction")
        elif not sample_trans:
            warnings.append(f"no transmission run of {first.name}: no sample transmission correction")
        elif not direct:
            warnings.append("no direct beam run: no transmission correction")

        # --- can (background)
        can_run: Optional[str] = None
        can_trans: Optional[str] = None
        if first.background or first.background_uuid:
            pick_sans, pick_trans = self._choose_can(first, strict)
            _collect(pick_sans, notes, problems)
            _collect(pick_trans, notes, problems, optional=True)
            can_run = pick_sans.record.run_number if pick_sans.record else (pick_sans.spec or None)
            can_trans = pick_trans.record.run_number if pick_trans.record else (pick_trans.spec or None)
            if can_run and not can_trans:
                warnings.append(f"no can transmission run ({first.background or 'background'}): "
                                "no can transmission correction")
        else:
            notes.append("no background: no can subtracted")

        item.notes = notes
        item.warnings = warnings if not problems else []
        if problems:
            waiting = [reason for state, reason in problems if state == WAITING]
            blocked = [reason for state, reason in problems if state == BLOCKED]
            item.state = BLOCKED if blocked else WAITING
            item.reason = "; ".join(blocked or waiting)
            item.request = None
            return

        tag = strategy_tag(self.settings.strategy)
        runs = item.runs
        prefix = f"{self.instrument}_{runs[0]}_{tag}" if len(runs) == 1 else f"{self.instrument}_{runs[0]}_add{len(runs)}_{tag}"
        request: Dict[str, Any] = {"sample_run": runs[0], "sample_trans": sample_trans}
        if direct is not None:
            request["sample_direct"] = direct
        if can_run:
            request["can_run"] = can_run
            if can_trans:
                request["can_trans"] = can_trans
            if direct is not None:
                request["can_direct"] = direct
        request["strategy"] = self.settings.strategy or None
        if self.settings.user_file.strip():
            request["user_file"] = self.settings.user_file.strip()
        request["output_dir"] = self.settings.output_dir.strip()
        request["output_prefix"] = prefix
        if len(runs) > 1:
            request["extra_params"] = {"add_runs": {"sample": list(runs)}}
        request = {k: v for k, v in request.items() if v not in (None, "")}

        item.request = request
        item.state = READY
        item.reason = "; ".join(warnings + notes)
        if not (keep_ready_at and item.ready_at):
            item.ready_at = max(now, latest.time) + self.settings.submit_delay_seconds
        item.expected_dir = runs[0] if runs[0].upper().startswith(self.instrument) else f"{self.instrument}_{runs[0]}"
        if self.settings.strategy in MULTI_OUTPUT_STRATEGIES:
            item.expected_names = [f"{prefix}_*.h5", f"{prefix}_*.nxs"]
        else:
            item.expected_names = [f"{prefix}.h5", f"{prefix}.nxs"]

    def _recorded_blocks(self) -> Set[str]:
        return {r.block_id for r in self.records}

    def _planned(self, uuids: Set[str], types: frozenset) -> List[Tuple[str, Optional[float]]]:
        """SampleBlocks still to run (not done, not yet recorded) for these samples / run types."""
        recorded = self._recorded_blocks()
        result = []
        for block in self._blocks.values():
            if isinstance(block, SampleBlock) and not block.done and block.id not in recorded:
                sample = self.sequence.samples.get(block.sample_id)
                if sample is not None and sample.sample_uuid in uuids and sample.run_type.value in types:
                    result.append((block.id, self._temps.get(block.id)))
        return result

    def _choose(self, uuids: Set[str], types: frozenset, temperature: Optional[float], meas_id: str,
                strict: bool, what: str) -> _Pick:
        records = [r for r in self.records if r.sample_uuid in uuids and r.run_type in types]
        same = [r for r in records if meas_id and r.meas_id == meas_id]
        if same:
            return _Pick(same[-1])
        same = [r for r in records if r.temperature == temperature]
        if same:
            return _Pick(same[-1])
        planned = self._planned(uuids, types)
        if strict and any(t == temperature for _, t in planned):
            return _Pick(state=WAITING, reason=f"waiting for the {what} at this temperature")
        if records:
            return _Pick(records[-1], note=f"{what} {records[-1].run_number} is from another temperature")
        if strict and planned:
            return _Pick(state=WAITING, reason=f"waiting for the {what}")
        return _Pick(state=BLOCKED, reason=f"no {what} has been measured")

    def _choose_direct(self, strict: bool) -> _Pick:
        uuid = self.settings.direct_beam_sample_uuid
        records = [r for r in self.records if uuid and r.sample_uuid == uuid and r.run_type in TRANS_TYPES]
        if records:
            return _Pick(records[-1])
        name = self._sample_name_for_uuid(uuid) or "the direct beam sample"
        if strict and self._planned({uuid}, TRANS_TYPES):
            return _Pick(state=WAITING, reason=f"waiting for the direct beam ({name} TRANS)")
        return _Pick(state=BLOCKED, reason=f"no direct beam run: {name} has not been measured (TRANS)")

    def _sample_name_for_uuid(self, uuid: str) -> str:
        for sample in self.sequence.samples.values():
            if uuid and sample.sample_uuid == uuid:
                return sample.name
        return ""

    def background_samples(self, name: str, uuid: str) -> List[Sample]:
        """Pool samples that are this background (by UUID, else by name)."""
        samples = list(self.sequence.samples.values())
        found = [s for s in samples if uuid and s.sample_uuid == uuid]
        if not found and name:
            lowered = name.strip().lower()
            found = [s for s in samples if s.name.strip().lower() == lowered]
        return found

    def background_in_sequence(self, name: str, uuid: str) -> Tuple[bool, Set[str]]:
        """Whether the background has (or had) both SANS and TRANS runs in this sequence."""
        uuids = {s.sample_uuid for s in self.background_samples(name, uuid)}
        if not uuids:
            return False, uuids
        types: Set[str] = set()
        for block in self._blocks.values():
            if isinstance(block, SampleBlock):
                sample = self.sequence.samples.get(block.sample_id)
                if sample is not None and sample.sample_uuid in uuids:
                    types.add(sample.run_type.value)
        types.update(r.run_type for r in self.records if r.sample_uuid in uuids)
        has_sans = bool(types & SANS_TYPES)
        has_trans = bool(types & TRANS_TYPES)
        return has_sans and has_trans, uuids

    def _choose_can(self, record: RunRecord, strict: bool) -> Tuple[_Pick, _Pick]:
        label = record.background or "background"
        in_seq, uuids = self.background_in_sequence(record.background, record.background_uuid)
        spec = self.settings.background_spec(record.background)
        if in_seq:
            sans = self._choose(uuids, SANS_TYPES, record.temperature, "", strict, f"can run ({label})")
            if sans.record is not None:
                if sans.record.run_type == RunType.SANS_TRANS.value:
                    return sans, _Pick(sans.record)
                trans = self._choose(uuids, frozenset({RunType.TRANS.value}), record.temperature,
                                     sans.record.meas_id, strict, f"can transmission run ({label})")
                if trans.state == BLOCKED and spec is not None and spec.can_trans:
                    trans = _Pick(spec=spec.can_trans, note=f"can transmission from the settings for {label}")
                return sans, trans
            if sans.state == WAITING or spec is None:
                return sans, _Pick()
        if spec is not None:
            if not spec.can_trans:
                return _Pick(spec=spec.can_sans), _Pick(state=BLOCKED, reason=f"no can transmission run given for background {label!r}")
            return _Pick(spec=spec.can_sans), _Pick(spec=spec.can_trans)
        return (_Pick(state=BLOCKED, reason=f"background {label!r} is not measured in this sequence: "
                                            "give its can runs in the autoreduction settings"), _Pick())

    # ------------------------------------------------------------ pre-flight

    def preflight(self) -> PreflightReport:
        """What will (and will not) be reducible, before the sequence starts."""
        report = PreflightReport()
        s = self.settings
        if not s.output_dir.strip():
            report.errors.append("No output folder is set for the reduced data.")
        if not s.server_url.strip():
            report.errors.append("No reducer server URL is set.")
        if s.direct_beam_source == DIRECT_RUN and s.direct_beam_run.strip():
            problem = run_spec_problem(s.direct_beam_run, "Direct beam run")
            report.direct_beam = f"run {normalize_run_spec(s.direct_beam_run) or '?'}"
            if problem:
                report.errors.append(problem + ".")
        elif s.direct_beam_source == DIRECT_SAMPLE:
            name = self._sample_name_for_uuid(s.direct_beam_sample_uuid)
            report.direct_beam = f"TRANS run of {name or '?'}"
            if not name:
                report.warnings.append("The direct beam sample is not in the sample list: no transmission "
                                       "corrections will be applied.")
            elif not self._planned({s.direct_beam_sample_uuid}, TRANS_TYPES) and not any(
                    r.sample_uuid == s.direct_beam_sample_uuid for r in self.records):
                report.warnings.append(f"The direct beam sample {name} has no TRANS step in the sequence: "
                                       "no transmission corrections will be applied.")
        else:
            report.direct_beam = "none"
            report.warnings.append("No direct beam run is given: reductions are requested without "
                                   "transmission corrections.")

        seen: Set[str] = set()
        no_trans: List[str] = []
        for block in self._blocks.values():
            if not isinstance(block, SampleBlock) or block.sample_id in seen:
                continue
            sample = self.sequence.samples.get(block.sample_id)
            if sample is None or sample.run_type.value not in SANS_TYPES:
                continue
            seen.add(sample.id)
            row = PreflightRow(sample.id, sample.name, sample.run_type.value, "", "")
            if sample.run_type == RunType.SANS_TRANS:
                row.transmission = "own run (SANS/TRANS)"
            elif self._planned({sample.sample_uuid}, TRANS_TYPES) or any(
                    r.sample_uuid == sample.sample_uuid and r.run_type in TRANS_TYPES for r in self.records):
                row.transmission = "TRANS step in sequence"
            else:
                row.transmission = "none: no transmission correction"
                no_trans.append(sample.name)
            if sample.background or sample.background_uuid:
                label = sample.background or "(unnamed)"
                in_seq, _ = self.background_in_sequence(sample.background, sample.background_uuid)
                spec = s.background_spec(sample.background)
                if in_seq:
                    row.background = f"{label}: measured in sequence"
                elif spec is not None:
                    row.background = f"{label}: can {spec.can_sans}, trans {spec.can_trans or 'none'}"
                else:
                    row.background = f"{label}: NOT FOUND"
                    row.problem = _join(row.problem, f"set the can runs for background {label} in the settings")
            else:
                row.background = "none: no can subtracted"
            report.rows.append(row)
        if not report.rows:
            report.warnings.append("The sequence has no SANS runs to reduce.")
        if no_trans:
            report.warnings.append("No transmission run for " + ", ".join(no_trans)
                                   + ": reduced without sample transmission correction.")
        return report


def _collect(pick: _Pick, notes: List[str], problems: List[Tuple[str, str]], optional: bool = False) -> None:
    """optional: a run that cannot be found (BLOCKED) is done without (the caller warns);
    one still to be measured is still waited for."""
    if pick.state == BLOCKED and optional:
        return
    if pick.state != "ok":
        problems.append((pick.state, pick.reason))
    elif pick.note:
        notes.append(pick.note)


def _join(a: str, b: str) -> str:
    return f"{a}; {b}" if a else b


def _unique(items: List[ReductionItem]) -> List[ReductionItem]:
    seen: Set[str] = set()
    result = []
    for item in items:
        if item.key not in seen:
            seen.add(item.key)
            result.append(item)
    return result
