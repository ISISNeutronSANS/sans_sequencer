"""Background thread that owns the GUI process's (read-only) genie_python connection.

genie_python keeps per-thread channel-access state, so every GUI-side genie
call happens on this one thread: periodic status polling for the banner and
on-demand configuration discovery for the "Check instrument" dialog. Results
come back as Qt signals. Nothing here writes to the instrument.
"""
from __future__ import annotations

import queue
from typing import Optional

from PySide6.QtCore import QThread, Signal

from ..drivers import genie_common
from ..drivers.genie_common import InstrumentStatus

POLL_SECONDS = 3.0


class InstrumentService(QThread):
    status_changed = Signal(object)  # InstrumentStatus, or None when not monitoring
    config_discovered = Signal(object)  # genie_common.InstrumentConfig
    discovery_failed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._commands: "queue.Queue[tuple]" = queue.Queue()
        self._instrument = ""
        self._connected_to = ""
        self._g = None
        self._stop = False

    # ------------------------------------------------- called from the GUI thread

    def set_instrument(self, instrument: str) -> None:
        self._commands.put(("instrument", instrument or ""))

    def request_discovery(self) -> None:
        self._commands.put(("discover",))

    def request_poll(self) -> None:
        self._commands.put(("poll",))

    def stop(self) -> None:
        self._stop = True
        self._commands.put(("stop",))
        self.wait(5000)

    # ------------------------------------------------------- service thread

    def run(self) -> None:
        while not self._stop:
            try:
                command = self._commands.get(timeout=POLL_SECONDS)
            except queue.Empty:
                command = ("poll",)
            kind = command[0]
            if kind == "stop":
                return
            if kind == "instrument":
                self._instrument = command[1]
                self._connected_to = ""
                self._poll()
            elif kind == "discover":
                self._discover()
            elif kind == "poll":
                self._poll()

    def _genie(self):
        if self._g is None:
            self._g = genie_common.load_genie()
        return self._g

    def _ensure_connected(self) -> Optional[str]:
        """Connect to the selected instrument; returns an error message or None."""
        if not genie_common.genie_instrument_name(self._instrument):
            return f"no live connection configured for {self._instrument or 'this instrument'}"
        if self._connected_to == self._instrument:
            return None
        try:
            genie_common.connect(self._genie(), self._instrument)
        except Exception as exc:
            return f"could not connect: {exc}"
        self._connected_to = self._instrument
        return None

    def _poll(self) -> None:
        if not self._instrument or not genie_common.genie_instrument_name(self._instrument):
            self.status_changed.emit(None)
            return
        if not genie_common.genie_available():
            status = InstrumentStatus(self._instrument, error="genie_python is not installed")
            self.status_changed.emit(status)
            return
        problem = self._ensure_connected()
        if problem:
            self.status_changed.emit(InstrumentStatus(self._instrument, error=problem))
            return
        try:
            status = genie_common.read_status(self._genie(), self._instrument)
        except Exception as exc:
            status = InstrumentStatus(self._instrument, error=str(exc))
        self.status_changed.emit(status)

    def _discover(self) -> None:
        if not genie_common.genie_available():
            self.discovery_failed.emit("genie_python is not installed in this Python environment")
            return
        problem = self._ensure_connected()
        if problem:
            self.discovery_failed.emit(problem)
            return
        try:
            config = genie_common.discover(self._genie(), self._instrument)
            genie_common.read_channel_values(self._genie(), config)
        except Exception as exc:
            self.discovery_failed.emit(f"could not read the {self._instrument} configuration: {exc}")
            return
        self.config_discovered.emit(config)
