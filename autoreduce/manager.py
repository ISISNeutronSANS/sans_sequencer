"""Runs the autoreduction alongside a sequence, without ever blocking it.

The GUI thread feeds it events (record_run, loop_finished, run_finished); a
background thread submits requests once their runs are saved and polls for
completion -- an item is complete when its output file has appeared in the
expected folder (the reducer's job status is used as a hint only, since the
reducer keeps jobs in memory). Callbacks are called from the background thread
(the Qt adapter re-emits them as signals).

Nothing here may raise into the sequencer: every entry point is guarded.
"""
from __future__ import annotations

import fnmatch
import os
import re
import threading
import time
import traceback
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence as Seq, Set, Tuple

from ..models import Sequence
from . import planner as P
from .client import ReducerClient, ReducerError, UnknownJob
from .config import AutoReduceSettings
from .logfile import ReductionLog
from .planner import Planner, ReductionItem, RunRecord

# The reducer said "completed" but no file appeared: give the file system this long.
SERVER_DONE_GRACE = 60.0
# Output files older than the submission (minus this) belong to an earlier reduction.
MTIME_SLACK = 2.0

ChangeCallback = Callable[[Set[str]], None]  # block ids whose reduction status changed
LogCallback = Callable[[str, str], None]  # (level "info"|"warning"|"error", text)


class AutoReduceManager:
    def __init__(self, on_change: Optional[ChangeCallback] = None, on_log: Optional[LogCallback] = None,
                 client_factory: Callable[[str], Any] = ReducerClient, clock: Callable[[], float] = time.time) -> None:
        self.on_change = on_change or (lambda ids: None)
        self.on_log = on_log or (lambda level, text: None)
        self.client_factory = client_factory
        self.clock = clock
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.planner: Optional[Planner] = None
        self.settings: Optional[AutoReduceSettings] = None
        self.client: Any = None
        self.log: Optional[ReductionLog] = None
        self.simulate = False
        self.logging = False  # requests are really sent, so they are written to the replay log
        self.active = False  # a session is attached to the running sequence

    # ------------------------------------------------------------ lifecycle

    def start_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="autoreduce", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def start_session(self, sequence: Sequence, settings: AutoReduceSettings, mode: str, simulate: bool,
                      document_stem: str, continuing: bool = False, instrument: str = "") -> None:
        """Attach to a starting run. Keeps polling reductions still in progress
        from an earlier session; replays the event log when continuing."""
        with self._lock:
            old = self.planner
            self.settings = settings
            self.simulate = simulate
            self.logging = not simulate or settings.submit_dry_runs
            if simulate:
                document_stem = f"{document_stem or 'untitled'}_dryrun"  # never mixed with the live log
            self.client = self.client_factory(settings.server_url)
            self.planner = Planner(sequence, settings, instrument)
            self.log = ReductionLog(settings.log_folder or os.getcwd(), document_stem, settings.server_url)
            self.active = True
            restored = 0
            if continuing and self.logging:
                restored = self._restore()
            if old is not None:
                for item in old.items.values():
                    if item.state in P.ACTIVE_STATES and item.key not in self.planner.items:
                        self.planner.items[item.key] = item
            if self.logging:
                self.log.session_start(mode, continuing, settings.to_dict())
        self._emit_log("info", f"Autoreduction on ({'dry run' if simulate else 'reducer ' + settings.server_url}); "
                               f"log: {self.log.script_path if self.logging else 'none (requests are not sent)'}"
                       + (f"; restored {restored} reductions from the log" if restored else ""))
        self._changed(self._all_block_ids())
        self.start_thread()
        self._wake.set()

    def update_sequence(self, sequence: Sequence) -> None:
        with self._lock:
            if self.planner is not None:
                self.planner.update_sequence(sequence)

    def update_settings(self, settings: AutoReduceSettings) -> None:
        with self._lock:
            self.settings = settings
            if self.planner is not None:
                self.planner.update_settings(settings)
                self.client = self.client_factory(settings.server_url)

    # ------------------------------------------------------------ events (GUI thread)

    def record_run(self, block_id: Optional[str], info: Dict[str, Any], loop_info: Seq) -> None:
        changed: List[ReductionItem] = []
        record = None
        with self._guard("record a run"), self._lock:
            if self.planner is None or not self.active:
                return
            record = self.planner.make_record(block_id, info, loop_info, self.clock())
            if record is None:
                self._emit_log("warning", f"Run {info.get('run_number')} not sent for reduction: it could not be "
                                          "matched to a sample step of the sequence")
                return
            if self.log is not None and self.logging:
                self.log.event("record", record=record.to_dict())
            changed = self.planner.add_record(record)
        if record is not None:
            self._report(changed)
            self._wake.set()

    def loop_finished(self, loop_id: str, outer_info: Seq) -> None:
        changed: List[ReductionItem] = []
        with self._guard("finish a loop"), self._lock:
            if self.planner is None or not self.active:
                return
            if self.log is not None and self.logging:
                self.log.event("loop_finished", loop_id=loop_id, outer=[list(e) for e in outer_info])
            changed = self.planner.loop_finished(loop_id, outer_info, self.clock())
        self._report(changed)
        self._wake.set()

    def run_finished(self) -> None:
        """The sequence has stopped: reduce what can be reduced; keep polling."""
        changed: List[ReductionItem] = []
        with self._guard("finish the run"), self._lock:
            if self.planner is None or not self.active:
                return
            changed = self.planner.finish(self.clock())
            self.active = False
        self._report(changed)
        self._wake.set()

    def retry(self) -> int:
        """Re-resolve waiting / blocked items (e.g. after changing the settings) and
        resubmit failed ones (e.g. a data file that was not yet on the archive)."""
        changed: List[ReductionItem] = []
        resubmitted: List[ReductionItem] = []
        with self._guard("retry"), self._lock:
            if self.planner is None:
                return 0
            changed = self.planner.reresolve((P.WAITING, P.BLOCKED), self.clock())
            now = self.clock()
            for item in self.planner.items.values():
                if item.state in (P.FAILED, P.UNVERIFIED) and item.request is not None:
                    self._requeue(item, now, "resubmitted by hand")
                    item.attempts = 0
                    resubmitted.append(item)
        for item in resubmitted:
            self._emit_log("info", f"Reduction of {item.label} will be resubmitted")
        self._report(changed + resubmitted)
        self._wake.set()
        return len(changed) + len(resubmitted)

    def _requeue(self, item: ReductionItem, ready_at: float, message: str) -> None:
        """Back to READY: submitted again (as a new job) at ready_at. Caller holds the lock."""
        item.state, item.ready_at, item.message = P.READY, ready_at, message
        item.job_id, item.server_status, item.server_done_at = "", "", 0.0
        item.last_size, item.output_files = -1, []
        if self.log is not None and self.logging:
            self._safe(lambda: self.log.status(item.key, "", P.READY, message, []))

    # ------------------------------------------------------------ queries

    def items_for_block(self, block_id: str) -> List[ReductionItem]:
        with self._lock:
            return list(self.planner.items_for_block(block_id)) if self.planner else []

    def all_items(self) -> List[ReductionItem]:
        with self._lock:
            return list(self.planner.items.values()) if self.planner else []

    # ------------------------------------------------------------ worker thread

    def _loop(self) -> None:
        while not self._stop.is_set():
            delay = 5.0
            try:
                delay = self.tick()
            except Exception:  # never let the thread die
                self._emit_log("error", "autoreduction poll failed:\n" + traceback.format_exc())
            self._wake.wait(timeout=max(0.2, delay))
            self._wake.clear()

    def tick(self) -> float:
        """Submit due items and poll active ones; returns seconds until the next tick."""
        with self._lock:
            if self.planner is None or self.settings is None:
                return 5.0
            now = self.clock()
            poll = self.settings.poll_seconds
            due = [i for i in self.planner.items.values() if i.state == P.READY and i.ready_at <= now]
            active = [i for i in self.planner.items.values() if i.state in P.ACTIVE_STATES]
            waits = [i.ready_at - now for i in self.planner.items.values() if i.state == P.READY and i.ready_at > now]
            client, log, simulate, settings = self.client, self.log, self.simulate, self.settings
        changed: Set[str] = set()
        for item in due:
            if self._submit(item, client, log, simulate, settings):
                changed.add(item.block_id)
        for item in active:
            if self._poll(item, client, log, settings):
                changed.add(item.block_id)
        if changed:
            self._changed(changed)
        return min([poll] + waits)

    def _submit(self, item: ReductionItem, client: Any, log: Optional[ReductionLog], simulate: bool,
                settings: AutoReduceSettings) -> bool:
        with self._lock:
            if item.state != P.READY or item.request is None:
                return False
            job_id = "seq" + uuid.uuid4().hex[:10]
            request = dict(item.request, job_id=job_id)
            item.state = P.SUBMITTED  # claimed: not submitted twice
        if simulate and not settings.submit_dry_runs:
            with self._lock:
                item.state, item.job_id, item.message = P.SIMULATED, job_id, "dry run: not sent"
            self._emit_log("info", f"Dry run: would request reduction of {item.label}: {_call_text(item.request)}")
            self._warn(item)
            return True
        try:
            reply = client.submit(request)
        except ReducerError as exc:
            with self._lock:
                item.state = P.READY  # try again at the next poll
                item.ready_at = self.clock() + settings.poll_seconds
                item.message = str(exc)
            self._emit_log("warning", f"Reduction of {item.label} not submitted, will retry: {exc}")
            return True
        with self._lock:
            item.job_id = str(reply.get("job_id") or job_id)
            item.submitted_at = self.clock()
            item.server_status = str(reply.get("status") or "queued")
            item.message = ""
        if log is not None and self.logging:
            self._safe(lambda: log.submitted(item.key, item.label, item.job_id, item.request or {}, item.warnings + item.notes,
                                             item.expected_names, item.submitted_at))
        self._emit_log("info", f"Reduction of {item.label} submitted (job {item.job_id})")
        self._warn(item)
        return True

    def _warn(self, item: ReductionItem) -> None:
        if item.warnings:
            self._emit_log("warning", f"Reduction of {item.label}: " + "; ".join(item.warnings))

    def _poll(self, item: ReductionItem, client: Any, log: Optional[ReductionLog], settings: AutoReduceSettings) -> bool:
        now = self.clock()
        files, size = self._find_output(item, settings)
        status, error = "", ""
        if item.job_id and client is not None:
            try:
                job = client.job(item.job_id)
                status = str(job.get("status") or "")
                error = str(job.get("error") or job.get("message") or "")
            except UnknownJob:
                status = "unknown"
            except ReducerError:
                status = ""  # unreachable: rely on the file
        new_state, message = item.state, item.message
        if status and status != item.server_status:
            item.server_status = status
            if status == "completed" and not item.server_done_at:
                item.server_done_at = now
        if status == "running" and item.state == P.SUBMITTED:
            new_state = P.RUNNING
        if files and size > 0 and (status == "completed" or size == item.last_size):
            new_state, message = P.COMPLETED, ""
        elif status == "failed" and _missing_file(error) and item.attempts < settings.retry_missing_attempts:
            # the data file is probably not on the archive yet: try again later
            with self._lock:
                item.attempts += 1
                message = (f"{error} -- retry {item.attempts}/{settings.retry_missing_attempts} "
                           f"in {settings.retry_missing_seconds:.0f} s")
                self._requeue(item, now + settings.retry_missing_seconds, message)
            self._emit_log("warning", f"Reduction of {item.label} failed (data file not found?): {message}")
            return True
        elif status == "failed":
            new_state, message = P.FAILED, error or "the reducer reported a failure"
        elif status == "completed" and now - item.server_done_at > SERVER_DONE_GRACE:
            new_state = P.UNVERIFIED
            message = f"the reducer reports completion but no output was found in {self._local_folder(item, settings)}"
        elif now - item.submitted_at > settings.timeout_seconds:
            new_state, message = P.FAILED, f"no output after {settings.timeout_seconds / 60:.0f} minutes"
        item.last_size = size
        if (new_state, message) == (item.state, item.message):
            return False
        with self._lock:
            item.state, item.message = new_state, message
            if new_state == P.COMPLETED:
                item.output_files = files
        if new_state in P.DONE_STATES:
            level = "info" if new_state == P.COMPLETED else ("warning" if new_state == P.UNVERIFIED else "error")
            detail = files[0] if new_state == P.COMPLETED and files else message
            self._emit_log(level, f"Reduction of {item.label} {new_state}: {detail}")
            if log is not None and self.logging:
                self._safe(lambda: log.status(item.key, item.job_id, new_state, message, item.output_files))
        return True

    def _local_folder(self, item: ReductionItem, settings: AutoReduceSettings) -> str:
        return os.path.join(settings.local_dir, item.expected_dir)

    def _find_output(self, item: ReductionItem, settings: AutoReduceSettings) -> Tuple[List[str], int]:
        folder = self._local_folder(item, settings)
        try:
            names = os.listdir(folder)
        except OSError:
            return [], 0
        found, total = [], 0
        for name in sorted(names):
            if not any(fnmatch.fnmatchcase(name, pattern) for pattern in item.expected_names):
                continue
            path = os.path.join(folder, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            if stat.st_mtime >= item.submitted_at - MTIME_SLACK:
                found.append(path)
                total += stat.st_size
        return found, total

    # ------------------------------------------------------------ restore

    def _restore(self) -> int:
        """Rebuild records and item states from the event log (continuing a run)."""
        assert self.planner is not None and self.log is not None
        count = 0
        for event in self.log.events_since_session():
            kind = event.get("event")
            if kind == "record":
                try:
                    self.planner.add_record(RunRecord.from_dict(event.get("record") or {}))
                except Exception:
                    continue
            elif kind == "loop_finished":
                self.planner.loop_finished(str(event.get("loop_id")), [tuple(e) for e in event.get("outer") or ()], 0.0)
            elif kind == "submitted":
                item = self.planner.items.get(str(event.get("key")))
                if item is not None:
                    item.state, item.job_id = P.SUBMITTED, str(event.get("job_id") or "")
                    item.request = event.get("request") or item.request
                    item.expected_names = list(event.get("expected") or item.expected_names)
                    item.submitted_at = float(event.get("submitted_at") or 0.0)
                    count += 1
            elif kind == "status":
                item = self.planner.items.get(str(event.get("key")))
                if item is not None:
                    item.state = str(event.get("state") or item.state)
                    item.message = str(event.get("message") or "")
                    item.output_files = list(event.get("output_files") or [])
        # items made ready by the replay are submitted now (their runs exist)
        now = self.clock()
        for item in self.planner.items.values():
            if item.state == P.READY:
                item.ready_at = min(item.ready_at, now)
        return count

    # ------------------------------------------------------------ helpers

    def _all_block_ids(self) -> Set[str]:
        with self._lock:
            return {i.block_id for i in self.planner.items.values()} if self.planner else set()

    def _report(self, items: Iterable[ReductionItem]) -> None:
        items = list(items)
        for item in items:
            if item.state == P.BLOCKED:
                self._emit_log("warning", f"Reduction of {item.label} cannot be requested: {item.reason}")
            elif item.state == P.WAITING:
                self._emit_log("info", f"Reduction of {item.label} on hold: {item.reason}")
        if items:
            self._changed({i.block_id for i in items})

    def _changed(self, block_ids: Set[str]) -> None:
        self._safe(lambda: self.on_change(set(block_ids)))

    def _emit_log(self, level: str, text: str) -> None:
        try:
            self.on_log(level, text)
        except Exception:
            pass

    def _safe(self, fn: Callable[[], Any]) -> None:
        try:
            fn()
        except Exception as exc:
            self._emit_log("error", f"autoreduction: {exc}")

    class _Guard:
        def __init__(self, manager: "AutoReduceManager", what: str) -> None:
            self.manager, self.what = manager, what

        def __enter__(self) -> None:
            return None

        def __exit__(self, exc_type, exc, tb) -> bool:
            if exc is not None:
                self.manager._emit_log("error", f"autoreduction failed to {self.what}: {exc}\n"
                                       + "".join(traceback.format_exception(exc_type, exc, tb)))
            return True  # swallow: never disturb the sequence

    def _guard(self, what: str) -> "_Guard":
        return AutoReduceManager._Guard(self, what)


def _call_text(request: Optional[Dict[str, Any]]) -> str:
    return "reduce(" + ", ".join(f"{k}={v!r}" for k, v in (request or {}).items()) + ")"


_MISSING_FILE = re.compile(r"could not resolve|not found|no such file|unable to find|cannot find|can't find|"
                           r"does not exist|could not find|filenotfound", re.IGNORECASE)


def _missing_file(error: str) -> bool:
    """Whether a reducer error looks like a data file that is not there (yet)."""
    return bool(_MISSING_FILE.search(error or ""))
