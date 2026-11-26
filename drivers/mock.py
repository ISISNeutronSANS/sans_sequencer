"""Mock driver used for dry-run, dev, and all non-instrument tests."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Tuple

from ..models import Duration, DurationUnit, SetupConfig, position_name, temperature_block_for
from .base import InstrumentDriver, ShouldAbort

CallRecord = Tuple[str, Tuple[Any, ...]]

_POLL_INTERVAL_SECONDS = 0.1


def _duration_to_seconds(duration: Duration) -> float:
    if duration.unit == DurationUnit.SECONDS:
        return duration.value
    if duration.unit == DurationUnit.MINUTES:
        return duration.value * 60.0
    if duration.unit == DurationUnit.UAMPS:
        # No real beam-current integration in the mock; treat 1 uamp-hour as
        # 1 wall-clock second so timing-sensitive tests stay fast.
        return duration.value
    raise ValueError(f"unhandled duration unit: {duration.unit!r}")


@dataclass
class MockDriver(InstrumentDriver):
    """Logs what it would do and records every call for test assertions.

    `sleep_scale` controls how much of the (scaled-down) wait is actually
    slept in wall-clock time — 0.0 (the default) makes waits instant, which
    is what unit tests want; a small positive value is useful for visually
    pacing a dry-run in the UI.
    """

    log: Callable[[str], None] = print
    sleep_scale: float = 0.0
    call_trace: List[CallRecord] = field(default_factory=list)
    setup: SetupConfig = field(default_factory=SetupConfig)
    abandoned: bool = False  # GUI gone: the simulated run is "left counting"

    def do_setup(self, config: SetupConfig, should_abort: ShouldAbort) -> None:
        self.setup = config
        self.call_trace.append(("do_setup", (config,)))
        self.log(f"would run instrument setup for {config.instrument_name!r}")

    def set_sample(self, rack: str, position: str, should_abort: ShouldAbort) -> None:
        self.call_trace.append(("set_sample", (rack, position)))
        name = position_name(self.setup, rack, position)
        self.log(f"would move sample changer to {name!r}  # rack {rack} position {position}")

    def set_temperature(self, rack: str, value: float, should_abort: ShouldAbort) -> None:
        self.call_trace.append(("set_temperature", (rack, value)))
        self.log(f"would call cset({temperature_block_for(self.setup, rack)!r}, {value!r})  # rack {rack}")

    def run_sans(self, duration: Duration, title: str, should_abort: ShouldAbort) -> None:
        self.call_trace.append(("run_sans", (duration, title)))
        self.log(f"would begin SANS run {title!r} for {duration.value} {duration.unit.value}")
        self._simulate_run("SANS", duration, title, should_abort)

    def run_trans(self, duration: Duration, title: str, should_abort: ShouldAbort) -> None:
        self.call_trace.append(("run_trans", (duration, title)))
        self.log(f"would begin TRANS run {title!r} for {duration.value} {duration.unit.value}")
        self._simulate_run("TRANS", duration, title, should_abort)

    def run_sans_trans(self, duration: Duration, title: str, should_abort: ShouldAbort) -> None:
        self.call_trace.append(("run_sans_trans", (duration, title)))
        self.log(f"would begin SANS/TRANS run {title!r} for {duration.value} {duration.unit.value} (beamstop monitor)")
        self._simulate_run("SANS/TRANS", duration, title, should_abort)

    def wait_for(self, duration: Duration, should_abort: ShouldAbort) -> None:
        self.call_trace.append(("wait_for", (duration,)))
        self.log(f"would call waitfor({duration.value} {duration.unit.value})")
        self._simulate_wait(duration, should_abort)

    def _simulate_run(self, mode: str, duration: Duration, title: str, should_abort: ShouldAbort) -> None:
        self._notify_run({
            "run_number": None,  # dry run: no DAE run
            "title": title,
            "mode": mode,
            "duration": {"value": duration.value, "unit": duration.unit.value},
        })
        self._simulate_wait(duration, should_abort)
        if not self.abandoned:
            self._notify_run(None)

    def adopt_run(self, info: Dict[str, Any], should_abort: ShouldAbort) -> None:
        self.call_trace.append(("adopt_run", (info,)))
        d = info.get("duration") or {}
        duration = Duration(float(d.get("value", 1)), DurationUnit(d.get("unit", "seconds")))
        self.log(f"would wait for the run {info.get('title', '')!r} begun before the restart to finish, then end it")
        self._notify_run(dict(info))
        self._simulate_wait(duration, should_abort)
        if not self.abandoned:
            self._notify_run(None)

    def on_abandon(self) -> None:
        self.call_trace.append(("on_abandon", ()))
        self.abandoned = True

    def _simulate_wait(self, duration: Duration, should_abort: ShouldAbort) -> None:
        if self.sleep_scale <= 0:
            return
        remaining = _duration_to_seconds(duration) * self.sleep_scale
        while remaining > 0:
            if should_abort():
                self.log("wait interrupted")
                return
            chunk = min(_POLL_INTERVAL_SECONDS, remaining)
            time.sleep(chunk)
            remaining -= chunk
