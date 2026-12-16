"""Minimal stdlib HTTP client for the SANSAutoReducer IPC server.

API (sans_auto_reducer/ipc/server.py):
  GET  /health        -> {status, instrument, strategies, active_jobs}
  POST /reduce        -> 202 {job_id, status: "queued", ...} (with wait=false)
  GET  /jobs/<job_id> -> {job_id, status: queued|running|completed|failed,
                          output_files, message, error, metadata}
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Dict, Optional


class ReducerError(Exception):
    """The reducer could not be reached or rejected the request."""


class UnknownJob(ReducerError):
    """The reducer does not know the job (e.g. it was restarted)."""


class ReducerClient:
    def __init__(self, base_url: str, timeout: float = 10.0) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.timeout = timeout

    def _call(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not self.base_url:
            raise ReducerError("no reducer server URL is set")
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path, data=data, method=method, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8") or "{}"
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8") or "{}")
            except Exception:
                detail = {}
            message = detail.get("error") or detail.get("message") or exc.reason
            if exc.code == 404 and path.startswith("/jobs/"):
                raise UnknownJob(str(message)) from exc
            raise ReducerError(f"HTTP {exc.code}: {message}") from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ReducerError(f"cannot reach the reducer at {self.base_url}: {reason}") from exc
        try:
            result = json.loads(body)
        except ValueError as exc:
            raise ReducerError(f"invalid reply from the reducer: {body[:200]!r}") from exc
        return result if isinstance(result, dict) else {"result": result}

    def health(self) -> Dict[str, Any]:
        return self._call("GET", "/health")

    def submit(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Queue a reduction without waiting for it (returns the queued job)."""
        return self._call("POST", "/reduce", dict(payload, wait=False))

    def job(self, job_id: str) -> Dict[str, Any]:
        return self._call("GET", f"/jobs/{job_id}")
