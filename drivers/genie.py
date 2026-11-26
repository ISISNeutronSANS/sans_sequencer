"""Live genie_python driver for the ISIS SANS instruments (LARMOR, SANS2D, ZOOM).

What it does for each sequence call
-----------------------------------
do_setup         connects (g.set_instrument(<NDX name>, import_instrument_init=False)),
                 makes genie raise exceptions instead of printing them, reads the
                 current configuration and checks that the DAE is in SETUP and that
                 every block the sequence needs exists. Changes nothing.
set_sample       cset(<sample changer block>, <position name>) and waits for the
                 lookup to report that position with all motion stopped.
set_temperature  cset(<rack's setpoint block>, value). Equilibration is the
                 sequence's own Wait / equilibration time.
run_sans/_trans/_sans_trans
                 optional mode blocks (run_mode_blocks), change_title, begin, count
                 until the requested time (DAE:RUNDURATION, so paused time is not
                 counted) or uamp-hours (g.get_uamps), then end.
wait_for         plain wall-clock wait, then logs the rack temperature readbacks.
adopt_run        crash recovery: the run begun before the crash is still counting
                 (do_setup checked its run number); wait for its target, then end it.

Pause / Skip / Abort
--------------------
genie's own waitfor_* calls cannot be interrupted, so every wait here is a
short polling loop that calls `should_abort()`:
  * pausing the sequence pauses the DAE run that is counting (on_pause), and
    resuming the sequence resumes it (on_resume);
  * Skip step / Skip loop / Abort end the current run early with g.end(), so
    the data counted so far is saved; a run is never left counting
    (on_run_finished ends it if anything went wrong) -- except when the GUI
    has crashed (on_abandon): then the run is deliberately left counting so
    the restarted sequencer can pick it up without losing beam time.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional

from ..models import Duration, DurationUnit, SetupConfig, position_name, rack_names
from ..recovery import COUNTING_STATES
from . import genie_common
from .base import InstrumentDriver, ShouldAbort

_POLL_SECONDS = 0.5
_MOVE_TIMEOUT_SECONDS = 600.0
_BEGIN_TIMEOUT_SECONDS = 120.0
_COUNTING_STATES = ("RUNNING", "WAITING", "VETOING", "PAUSED", "PAUSING", "RESUMING")  # after begin()


class GenieDriverError(RuntimeError):
    pass


class GenieDriver(InstrumentDriver):
    def __init__(
        self,
        log: Callable[[str], None] = print,
        instrument: str = "",
        genie: Any = None,
        poll_seconds: float = _POLL_SECONDS,
        move_timeout: float = _MOVE_TIMEOUT_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        **_ignored: Any,
    ) -> None:
        if not instrument:
            raise GenieDriverError("no instrument selected for the live driver")
        self.log = log
        self.instrument = instrument
        self.g = genie if genie is not None else genie_common.load_genie()
        self.poll_seconds = poll_seconds
        self.move_timeout = move_timeout
        self._sleep = sleep
        self._clock = clock
        self.setup = SetupConfig()
        self.config: Optional[genie_common.InstrumentConfig] = None
        self._sample_changer = ""
        self._rack_blocks: Dict[str, str] = {}  # rack -> canonical setpoint block name
        self._rack_readbacks: Dict[str, str] = {}  # rack -> readback block name
        self._setpoints: Dict[str, float] = {}  # rack -> last requested temperature
        self._current_rack: Optional[str] = None
        self._in_run = False
        self._paused_by_us = False

    # ------------------------------------------------------------- helpers

    def _cset(self, block: str, value: Any) -> None:
        self.g.cset(block, value)

    def _block_value(self, block: str) -> Any:
        try:
            return self.g.cget(block).get("value")
        except Exception:
            return None

    def _runstate(self) -> str:
        return str(self.g.get_runstate() or "")

    def _canonical(self, block: str, purpose: str) -> str:
        info = self.config.find_block(block) if self.config else None
        if info is None:
            raise GenieDriverError(
                f"{purpose} block {block!r} is not in the current {self.instrument} configuration "
                f"({self.config.config_name if self.config else '?'})"
            )
        return info.name

    # --------------------------------------------------------------- setup

    def do_setup(self, config: SetupConfig, should_abort: ShouldAbort) -> None:
        self.setup = config
        pv_name = genie_common.connect(self.g, self.instrument)
        try:
            self.g.toggle.exceptions_raised(True)  # otherwise genie prints errors and carries on
        except AttributeError:
            pass
        self.log(f"connected to {pv_name}")

        state = self._runstate()
        if self.expected_run:
            self._check_expected_run(state)
        elif state != "SETUP":
            raise GenieDriverError(
                f"{self.instrument} is {state or 'not responding'}: a live sequence can only start when the "
                "DAE is in SETUP (end or abort the current run first)"
            )
        self.config = genie_common.discover(self.g, self.instrument)
        self.log(f"configuration {self.config.config_name!r}, {len(self.config.blocks)} blocks")

        changer = config.rack_init_options.get("sample_changer_block") or self.config.sample_changer_block
        if not changer:
            raise GenieDriverError("no sample changer block configured or found in the configuration")
        self._sample_changer = self._canonical(str(changer), "sample changer")
        if self.config.positions:
            self.log(f"sample changer {self._sample_changer!r}: {len(self.config.positions)} named positions")

        readbacks = {c.setpoint: c.readback for c in self.config.channels}
        for rack in rack_names(config):
            block = config.rack_temperature_blocks.get(rack)
            if not block:
                continue
            name = self._canonical(str(block), f"rack {rack} temperature")
            self._rack_blocks[rack] = name
            if readbacks.get(name):
                self._rack_readbacks[rack] = readbacks[name]
            self.log(f"rack {rack}: setpoint {name!r}, readback {self._rack_readbacks.get(rack) or 'none'!r}")

        for mode, blocks in (config.run_mode_blocks or {}).items():
            for block in blocks:
                self._canonical(block, f"{mode} mode")
        if any(v not in ("", None, 1) for v in config.dae_settings.values()):
            self.log("note: DAE settings from the setup panel are not applied automatically", )

    def _run_number(self) -> Optional[int]:
        try:
            return int(str(self.g.get_runnumber()).strip())
        except Exception:
            return None

    def _check_expected_run(self, state: str) -> None:
        expected = self.expected_run or {}
        number = expected.get("run_number")
        if state not in COUNTING_STATES:
            raise GenieDriverError(
                f"run {number} that was counting before the restart is no longer running ({self.instrument} is "
                f"{state or 'not responding'})"
            )
        current = self._run_number()
        if number is None or current != int(number):
            raise GenieDriverError(
                f"{self.instrument} is counting run {current}, not run {number} that this sequence began"
            )
        self.log(f"run {current} begun before the restart is still {state}")

    def check_positions(self, names) -> list:
        """Position names not known to the sample changer (empty if no list is available)."""
        known = set(self.config.positions) if self.config else set()
        return [n for n in names if known and n not in known]

    # ------------------------------------------------------- sample changer

    def set_sample(self, rack: str, position: str, should_abort: ShouldAbort) -> None:
        target = position_name(self.setup, rack, position)
        unknown = self.check_positions([target])
        if unknown:
            raise GenieDriverError(
                f"{target!r} (rack {rack} position {position}) is not a position of {self._sample_changer!r}"
            )
        self._current_rack = rack
        self.log(f"moving sample changer to {target!r} (rack {rack} position {position})")
        self._cset(self._sample_changer, target)
        self._wait_for_position(target, should_abort)

    def _wait_for_position(self, target: str, should_abort: ShouldAbort) -> None:
        deadline = self._clock() + self.move_timeout
        settled = 0
        while True:
            if should_abort():
                self.log("sample move interrupted (motion is not stopped automatically)")
                return
            moving = genie_common.read_pv(self.g, "CS:MOT:MOVING", 0)
            at_target = str(self._block_value(self._sample_changer)).strip() == target
            settled = settled + 1 if (at_target and not moving) else 0
            if settled >= 2:  # two consecutive polls: at the position and nothing moving
                return
            if self._clock() > deadline:
                raise GenieDriverError(f"sample changer did not reach {target!r} within {self.move_timeout:.0f} s")
            self._sleep(self.poll_seconds)

    # ---------------------------------------------------------- temperature

    def set_temperature(self, rack: str, value: float, should_abort: ShouldAbort) -> None:
        block = self._rack_blocks.get(rack)
        if not block:
            raise GenieDriverError(f"no temperature block configured for rack {rack}")
        self.log(f"rack {rack}: cset({block!r}, {value:g})")
        self._cset(block, value)
        self._setpoints[rack] = value

    def _log_readbacks(self) -> None:
        parts = []
        for rack, block in self._rack_readbacks.items():
            if rack in self._setpoints:
                value = self._block_value(block)
                parts.append(f"rack {rack} {block}={value if value is not None else '?'} (SP {self._setpoints[rack]:g})")
        if parts:
            self.log("temperatures: " + ", ".join(parts))

    def wait_for(self, duration: Duration, should_abort: ShouldAbort) -> None:
        if duration.unit == DurationUnit.UAMPS:
            raise GenieDriverError("a wait must be in seconds or minutes, not uamp-hours")
        seconds = duration.value * (60.0 if duration.unit == DurationUnit.MINUTES else 1.0)
        end = self._clock() + seconds
        while self._clock() < end:
            if should_abort():
                self.log("wait interrupted")
                return
            self._sleep(min(self.poll_seconds, max(end - self._clock(), 0.0)))
        self._log_readbacks()

    # ---------------------------------------------------------------- runs

    def run_sans(self, duration: Duration, title: str, should_abort: ShouldAbort) -> None:
        self._count("SANS", duration, title, should_abort)

    def run_trans(self, duration: Duration, title: str, should_abort: ShouldAbort) -> None:
        self._count("TRANS", duration, title, should_abort)

    def run_sans_trans(self, duration: Duration, title: str, should_abort: ShouldAbort) -> None:
        """SANS + transmission in one run via the beamstop transmission monitor."""
        self._count("SANS/TRANS", duration, title, should_abort)

    def _full_title(self, title: str) -> str:
        rack = self._current_rack
        if rack is not None and rack in self._setpoints:
            return f"{title} {self._setpoints[rack]:g}C"
        return title

    def _count(self, mode: str, duration: Duration, title: str, should_abort: ShouldAbort) -> None:
        for block, value in (self.setup.run_mode_blocks.get(mode) or {}).items():
            self.log(f"{mode} mode: cset({block!r}, {value!r})")
            self._cset(block, value)
            self._wait_for_motion(should_abort)
        if should_abort():
            return
        full_title = self._full_title(title)
        self.g.change_title(full_title)
        self.log(f"begin {mode} run {full_title!r} for {duration.value:g} {duration.unit.value}")
        self.g.begin()
        self._in_run = True
        try:
            self._wait_for_runstate(_COUNTING_STATES, _BEGIN_TIMEOUT_SECONDS, "start counting")
            self._notify_run({
                "run_number": self._run_number(),
                "title": full_title,
                "mode": mode,
                "duration": {"value": duration.value, "unit": duration.unit.value},
            })
            interrupted = self._wait_for_counts(duration, should_abort)
        finally:
            self._end_run()
        if interrupted:
            self.log("run ended early (data so far saved)")

    def adopt_run(self, info: Dict[str, Any], should_abort: ShouldAbort) -> None:
        d = info.get("duration") or {}
        duration = Duration(float(d["value"]), DurationUnit(d["unit"]))
        state = self._runstate()
        if state not in COUNTING_STATES:
            raise GenieDriverError(f"run {info.get('run_number')} is no longer running ({state})")
        self._in_run = True
        self._paused_by_us = False
        self._notify_run(dict(info))
        try:
            if state in ("PAUSED", "PAUSING"):
                self.log("resuming the DAE run, which was paused when the sequencer stopped")
                self.g.resume()
            self.log(
                f"run {info.get('run_number')}: counting to {duration.value:g} {duration.unit.value} "
                f"(so far {self._counted(duration):.4g})"
            )
            interrupted = self._wait_for_counts(duration, should_abort)
        finally:
            self._end_run()
        if interrupted:
            self.log("run ended early (data so far saved)")

    def _wait_for_motion(self, should_abort: ShouldAbort) -> None:
        deadline = self._clock() + self.move_timeout
        while genie_common.read_pv(self.g, "CS:MOT:MOVING", 0):
            if should_abort() or self._clock() > deadline:
                return
            self._sleep(self.poll_seconds)

    def _wait_for_runstate(self, states, timeout: float, what: str) -> None:
        deadline = self._clock() + timeout
        while self._runstate() not in states:
            if self._clock() > deadline:
                raise GenieDriverError(f"DAE did not {what} within {timeout:.0f} s (state {self._runstate()})")
            self._sleep(self.poll_seconds)

    def _counted(self, duration: Duration) -> float:
        if duration.unit == DurationUnit.UAMPS:
            return float(self.g.get_uamps() or 0.0)
        seconds = float(genie_common.read_pv(self.g, "DAE:RUNDURATION", 0.0) or 0.0)
        return seconds / 60.0 if duration.unit == DurationUnit.MINUTES else seconds

    def _wait_for_counts(self, duration: Duration, should_abort: ShouldAbort) -> bool:
        """Count until reached; True if interrupted by skip/abort."""
        while self._counted(duration) < duration.value:
            if should_abort():
                return True
            self._sleep(self.poll_seconds)
        return False

    def _end_run(self) -> None:
        if not self._in_run:
            return
        self._in_run = False
        self._paused_by_us = False
        self.log("end run")
        self.g.end()
        self._notify_run(None)

    # -------------------------------------------------------------- hooks

    def on_pause(self) -> None:
        if self._in_run and self._runstate() in ("RUNNING", "WAITING", "VETOING"):
            self.log("pausing the DAE run")
            self.g.pause()
            self._paused_by_us = True

    def on_resume(self) -> None:
        if self._in_run and self._paused_by_us:
            self.log("resuming the DAE run")
            self.g.resume()
            self._paused_by_us = False

    def on_abandon(self) -> None:
        if self._in_run:
            self.log("sequencer GUI has gone: leaving the DAE run counting for the restarted sequencer")
        self._in_run = False  # so nothing below ends it
        self._paused_by_us = False

    def on_run_finished(self, status: str) -> None:
        if self._in_run:
            self.log(f"sequence {status}: ending the run in progress")
            try:
                self._end_run()
            except Exception as exc:
                self.log(f"could not end the run: {exc}")
