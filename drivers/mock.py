"""Mock driver used for dry-run, dev, and all non-instrument tests."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..instruments.base import default_setup_block
from ..models import Duration, DurationUnit, RunType, SetupConfig, position_name, temperature_block_for
from ..scriptgen import format_call, full_title, measure_call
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
    settings: Dict[str, Any] = field(default_factory=dict)
    setpoints: Dict[str, float] = field(default_factory=dict)
    # Dry runs have no DAE run numbers; set this to number the simulated runs
    # (first_run_number, +1, ...) so that autoreduction can be exercised.
    first_run_number: Optional[int] = None
    _next_run: Optional[int] = field(default=None, repr=False)

    def _fake_run_number(self) -> Optional[int]:
        if self.first_run_number is None:
            return None
        if self._next_run is None:
            self._next_run = int(self.first_run_number)
        number, self._next_run = self._next_run, self._next_run + 1
        return number

    def do_setup(self, config: SetupConfig, should_abort: ShouldAbort) -> None:
        self.setup = config
        self.settings = default_setup_block(config.instrument_name).settings()
        self.call_trace.append(("do_setup", (config,)))
        self.log(f"would connect to {config.instrument_name!r} and load its instrument scripts")

    def instrument_setup(self, settings: Dict[str, Any], should_abort: ShouldAbort, apply: bool = True) -> None:
        self.call_trace.append(("instrument_setup", (settings, apply)))
        self.settings = dict(settings)
        self.log(
            f"instrument setup: SANS dae {settings.get('sans_dae')!r}, TRANS dae {settings.get('trans_dae')!r}"
            + (f", aperture {settings['aperture']!r}" if settings.get("aperture") else "")
            + f", default thickness {settings.get('thickness', 1):g} mm"
        )
        if not apply:
            return
        for par in ("Geometry", "Width", "Height"):
            value = settings.get(par.lower())
            self.log(f"would call change_sample_par({par!r}, {value if par == 'Geometry' else format(value, 'g')!r})")
        for command in settings.get("commands") or []:
            self.log(f"would run {command.strip()}")

    def set_temperature(self, rack: str, value: float, should_abort: ShouldAbort) -> None:
        self.call_trace.append(("set_temperature", (rack, value)))
        self.setpoints[rack] = value
        self.log(f"would call cset({temperature_block_for(self.setup, rack)!r}, {value!r})  # rack {rack}")

    def run_sans(self, rack, position, duration, title, thickness, sample_uuid="", meas_id="",
                 background_uuid="", should_abort=lambda: False) -> None:
        self._run(RunType.SANS, rack, position, duration, title, thickness, sample_uuid, meas_id,
                  background_uuid, should_abort)

    def run_trans(self, rack, position, duration, title, thickness, sample_uuid="", meas_id="",
                  background_uuid="", should_abort=lambda: False) -> None:
        self._run(RunType.TRANS, rack, position, duration, title, thickness, sample_uuid, meas_id,
                  background_uuid, should_abort)

    def run_sans_trans(self, rack, position, duration, title, thickness, sample_uuid="", meas_id="",
                       background_uuid="", should_abort=lambda: False) -> None:
        self._run(RunType.SANS_TRANS, rack, position, duration, title, thickness, sample_uuid, meas_id,
                  background_uuid, should_abort)

    def _run(self, run_type: RunType, rack: str, position: str, duration: Duration, title: str,
             thickness: Optional[float], sample_uuid: str, meas_id: str, background_uuid: str,
             should_abort: ShouldAbort) -> None:
        self.call_trace.append(
            (f"run_{run_type.name.lower()}", (rack, position, duration, title, thickness, sample_uuid, meas_id, background_uuid))
        )
        title = full_title(title, self.setpoints.get(rack))
        if sample_uuid:
            self.log(f"would call change_sample_par('ID', {str(sample_uuid)!r})")
        if meas_id:
            self.log(f"would call change_sample_par('MEAS:ID', {str(meas_id)!r})")
        self.log(f"would call change_sample_par('MEAS:SUBID', {str(background_uuid or '')!r})")
        function, kwargs = measure_call(
            run_type, title, position_name(self.setup, rack, position), duration, thickness,
            self.settings or default_setup_block(self.setup.instrument_name).settings(),
            self.setup.run_mode_blocks.get(run_type.value),
        )
        note = "  # beamstop transmission monitor" if run_type == RunType.SANS_TRANS else ""
        self.log(f"would call {format_call(function, kwargs)}{note}")
        self.discard_run = False
        self._notify_run({
            "run_number": self._fake_run_number(),  # dry run: no DAE run (None unless numbering is on)
            "title": title,
            "mode": run_type.value,
            "dae_mode": kwargs.get("dae"),
            "duration": {"value": duration.value, "unit": duration.unit.value},
        })
        interrupted = self._simulate_wait(duration, should_abort)
        save_data = not (interrupted and self.discard_run)
        self.discard_run = False
        if interrupted:
            if save_data:
                self.log("would call g.end()  # run ended early (data saved)")
            else:
                self.log("would call g.abort()  # run aborted (data not saved)")
        if not self.abandoned:
            self.last_run_stats = self._run_stats(duration) if save_data else None
            self._notify_run(None)

    def adopt_run(self, info: Dict[str, Any], should_abort: ShouldAbort) -> None:
        self.call_trace.append(("adopt_run", (info,)))
        d = info.get("duration") or {}
        duration = Duration(float(d.get("value", 1)), DurationUnit(d.get("unit", "seconds")))
        self.log(f"would wait for the run {info.get('title', '')!r} begun before the restart to finish, then end it")
        self.discard_run = False
        self._notify_run(dict(info))
        interrupted = self._simulate_wait(duration, should_abort)
        save_data = not (interrupted and self.discard_run)
        self.discard_run = False
        if interrupted:
            if save_data:
                self.log("would call g.end()  # run ended early (data saved)")
            else:
                self.log("would call g.abort()  # run aborted (data not saved)")
        if not self.abandoned:
            self.last_run_stats = self._run_stats(duration) if save_data else None
            self._notify_run(None)

    def _run_stats(self, duration: Duration) -> Dict[str, Any]:
        """Simulated end-of-run values for the journal (dry runs)."""
        seconds = _duration_to_seconds(duration)
        return {
            "instrument": self.setup.instrument_name or "",
            "users": "dry run",
            "rb_number": "0",
            "duration_seconds": seconds,
            "uamps": duration.value if duration.unit == DurationUnit.UAMPS else seconds * 40.0 / 3600.0,
        }

    def on_abandon(self) -> None:
        self.call_trace.append(("on_abandon", ()))
        self.abandoned = True

    def wait_for(self, duration: Duration, should_abort: ShouldAbort) -> None:
        self.call_trace.append(("wait_for", (duration,)))
        self.log(f"would call waitfor({duration.value} {duration.unit.value})")
        self._simulate_wait(duration, should_abort)

    def _simulate_wait(self, duration: Duration, should_abort: ShouldAbort) -> bool:
        if self.sleep_scale <= 0:
            return bool(should_abort())
        remaining = _duration_to_seconds(duration) * self.sleep_scale
        while remaining > 0:
            if should_abort():
                self.log("wait interrupted")
                return True
            chunk = min(_POLL_INTERVAL_SECONDS, remaining)
            time.sleep(chunk)
            remaining -= chunk
        return False
