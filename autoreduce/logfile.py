"""The reduction log: a runnable Python script repeating every reduction request.

<log folder>/reduction_log_<sequence>.py
    Appended to as requests are submitted. Running it sends all the requests
    again (edit them, or set OVERRIDES, e.g. a corrected user file, first):

        python reduction_log_<sequence>.py               # resubmit everything
        python reduction_log_<sequence>.py --print       # only show the requests
        python reduction_log_<sequence>.py --wait        # wait for each reduction
        python reduction_log_<sequence>.py --server URL  # another reducer
        python reduction_log_<sequence>.py --only 123456 # requests for these sample runs

<log folder>/reduction_log_<sequence>.jsonl
    Structured events (runs recorded, requests submitted, status changes) used
    to pick up the bookkeeping again when a run is continued / recovered.
"""
from __future__ import annotations

import json
import os
import pprint
import re
import threading
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional

_HEADER = '''#!/usr/bin/env python3
"""Autoreduction requests sent by sans_sequencer for {document}.

Each reduce(...) call below is one request, as it was sent to the
SANSAutoReducer. Run this file to send them all again, e.g. after correcting
a run number, the user file or the can. Usage:

    python {script}                 # resubmit every request
    python {script} --print         # only print the requests
    python {script} --wait          # wait for each reduction to finish
    python {script} --server URL    # use another reducer server
    python {script} --only RUN ...  # only requests for these sample runs

Added data files are given as "XXXXXX-add" (e.g. LARMOR00123456-add.nxs):
the reducer looks for them in its raw data folder.
"""
import json
import sys
import time
import urllib.request

SERVER_URL = {server!r}
WAIT = False  # True: wait for each reduction before sending the next
# Applied to every request, e.g. {{"user_file": "/path/to/corrected_mask.toml"}}
OVERRIDES = {{}}

_args = sys.argv[1:]
PRINT_ONLY = "--print" in _args
WAIT = WAIT or "--wait" in _args
if "--server" in _args:
    SERVER_URL = _args[_args.index("--server") + 1]
ONLY = set(_args[_args.index("--only") + 1:]) if "--only" in _args else None


def _call(method, path, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(SERVER_URL.rstrip("/") + path, data=data, method=method,
                                     headers={{"Content-Type": "application/json"}})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8") or "{{}}")


def reduce(**payload):
    """Send one reduction request (a new job id is assigned by the reducer)."""
    payload.pop("job_id", None)
    payload.update(OVERRIDES)
    if ONLY is not None and str(payload.get("sample_run")) not in ONLY:
        return None
    if PRINT_ONLY:
        print(json.dumps(payload, indent=2))
        return None
    payload["wait"] = False
    job = _call("POST", "/reduce", payload)
    print(f"submitted sample run {{payload.get('sample_run')}} -> job {{job.get('job_id')}}")
    while WAIT and job.get("status") in ("queued", "running"):
        time.sleep(5)
        job = _call("GET", "/jobs/" + str(job["job_id"]))
    if WAIT:
        print(f"  {{job.get('status')}}: {{job.get('error') or job.get('output_files')}}")
    return job

'''


def safe_stem(text: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", (text or "").strip()).strip("._")
    return stem or "untitled"


class ReductionLog:
    """Append-only replay script + JSONL event log (thread safe)."""

    def __init__(self, folder: str, document_stem: str, server_url: str) -> None:
        stem = safe_stem(document_stem)
        self.folder = folder
        self.script_path = os.path.join(folder, f"reduction_log_{stem}.py")
        self.events_path = os.path.join(folder, f"reduction_log_{stem}.jsonl")
        self.server_url = server_url
        self.document = document_stem or "an untitled sequence"
        self._lock = threading.Lock()

    # ------------------------------------------------------------ writing

    def _ensure_script(self) -> None:
        os.makedirs(self.folder, exist_ok=True)
        if not os.path.exists(self.script_path) or os.path.getsize(self.script_path) == 0:
            with open(self.script_path, "w", encoding="utf-8") as handle:
                handle.write(_HEADER.format(document=self.document, script=os.path.basename(self.script_path),
                                            server=self.server_url))

    def _append_script(self, text: str) -> None:
        with self._lock:
            self._ensure_script()
            with open(self.script_path, "a", encoding="utf-8") as handle:
                handle.write(text)

    def event(self, kind: str, **data: Any) -> None:
        record = dict(data, event=kind, at=datetime.now().isoformat(timespec="seconds"))
        with self._lock:
            os.makedirs(self.folder, exist_ok=True)
            with open(self.events_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, default=str) + "\n")

    def session_start(self, mode: str, continuing: bool, settings: Dict[str, Any]) -> None:
        self.event("session_start", mode=mode, continuing=continuing, settings=settings)
        when = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        what = "continued" if continuing else "started"
        self._append_script(f"\n# ===== {when}: sequence {what} ({mode}) =====\n")

    def submitted(self, item_key: str, label: str, job_id: str, request: Dict[str, Any], notes: List[str],
                  expected: List[str], submitted_at: float) -> None:
        self.event("submitted", key=item_key, job_id=job_id, request=request, expected=expected,
                   submitted_at=submitted_at)
        when = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lines = [f"\n# {when}  {label}  (job {job_id})"]
        lines += [f"#   note: {note}" for note in notes]
        body = pprint.pformat(request, indent=4, width=100, sort_dicts=False)
        lines.append(f"reduce(**{body})")
        self._append_script("\n".join(lines) + "\n")

    def status(self, item_key: str, job_id: str, state: str, message: str = "", output_files: Optional[List[str]] = None) -> None:
        self.event("status", key=item_key, job_id=job_id, state=state, message=message, output_files=output_files or [])
        when = datetime.now().strftime("%H:%M:%S")
        extra = f": {message}" if message else ""
        self._append_script(f"# {when}  job {job_id} {state}{extra}\n")

    # ------------------------------------------------------------ reading

    def events_since_session(self) -> List[Dict[str, Any]]:
        """Events of the latest session (from the last non-continuing start)."""
        events = list(self._read_events())
        start = 0
        for index, event in enumerate(events):
            if event.get("event") == "session_start" and not event.get("continuing"):
                start = index
        return events[start:]

    def _read_events(self) -> Iterator[Dict[str, Any]]:
        try:
            with open(self.events_path, encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        yield json.loads(line)
                    except ValueError:
                        continue
        except OSError:
            return
