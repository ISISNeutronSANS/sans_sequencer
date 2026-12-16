"""Live genie_python driver for the ISIS SANS instruments (LARMOR, SANS2D, ZOOM).

Data collection goes through the ISIS InstrumentScripts SANS module of the
instrument (instrument/<name>/sans.py, see drivers/instrument_scripts.py), the
same do_sans() / do_trans() used in hand-written instrument scripts.

What it does for each sequence call
-----------------------------------
do_setup         connects (g.set_instrument(<NDX name>, import_instrument_init=False)),
                 makes genie raise exceptions instead of printing them, checks that
                 the DAE is in SETUP and that every block the sequence needs exists,
                 and imports the instrument scripts. Changes nothing.
instrument_setup an Instrument setup step: DAE modes / aperture / default thickness
                 for the following runs; sample geometry -> change_sample_par;
                 extra commands run in the instrument-scripts namespace.
set_temperature  cset(<rack's setpoint block>, value). Equilibration is the
                 sequence's own Wait / equilibration time.
run_sans/_trans/_sans_trans
                 do_sans() / do_trans() *without a time*: the instrument scripts set
                 the instrument up for the run (transmission monitor in/out, DAE
                 tables for the DAE mode, aperture, title, sample-changer move,
                 thickness, extra block moves) but do not count. The driver then
                 starts the run with the scripts' own begin (obj._begin, which
                 honours custom begins of e.g. polarised modes), counts until the
                 requested time (DAE:RUNDURATION, so paused time is not counted) or
                 uamp-hours, and ends it with obj._end().
wait_for         plain wall-clock wait, then logs the rack temperature readbacks.
adopt_run        crash recovery: the run begun before the crash is still counting
                 (do_setup checked its run number); wait for its target, then end it.

Pause / Skip / Abort
--------------------
genie's own waitfor_* calls cannot be interrupted, so counting is a short
polling loop that calls `should_abort()`:
  * pausing the sequence pauses the DAE run that is counting (on_pause), and
    resuming the sequence resumes it (on_resume);
  * Skip step / Skip loop / Abort either end the current run early (saving the
    data counted so far) or abort it (discarding the data via g.abort()),
    depending on `self.discard_run`; a run is never left counting
    (on_run_finished stops it if anything went wrong) -- except when the GUI
    has crashed (on_abandon): then the run is deliberately left counting so the
    restarted sequencer can pick it up without losing beam time.
DAE modes whose instrument script has its own waitfor (e.g. polsans, which
flips the spin state while counting) are counted by that waitfor instead; it
cannot be interrupted, so pause / skip / abort take effect when it returns.
The do_sans / do_trans setup itself (moves, DAE table changes) is not
interruptible either.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional

from ..instruments.base import default_setup_block, load_profile
from ..models import Duration, DurationUnit, RunType, SetupConfig, position_name, rack_names
from ..recovery import COUNTING_STATES
from ..scriptgen import TIME_KEYWORD, format_call, full_title, measure_call
from . import genie_common, instrument_scripts
from .base import InstrumentDriver, ShouldAbort

_POLL_SECONDS = 0.5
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
        scripts_path: str = "",
        scripts: Any = None,  # an already imported instrument SANS module (tests)
        poll_seconds: float = _POLL_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        **_ignored: Any,
    ) -> None:
        if not instrument:
            raise GenieDriverError("no instrument selected for the live driver")
        self.log = log
        self.instrument = instrument
        self.g = genie if genie is not None else genie_common.load_genie()
        self.scripts_path = scripts_path
        self.scripts = scripts
        self.poll_seconds = poll_seconds
        self._sleep = sleep
        self._clock = clock
        self.setup = SetupConfig()
        self.settings: Dict[str, Any] = default_setup_block(instrument).settings()
        self.config: Optional[genie_common.InstrumentConfig] = None
        self._rack_blocks: Dict[str, str] = {}  # rack -> canonical setpoint block name
        self._rack_readbacks: Dict[str, str] = {}  # rack -> readback block name
        self._setpoints: Dict[str, float] = {}  # rack -> last requested temperature
        self._in_run = False
        self._paused_by_us = False

    # ------------------------------------------------------------- helpers

    @property
    def obj(self):
        """The instrument-scripts instrument object (Larmor(), Sans2d(), Zoom())."""
        return getattr(self.scripts, "obj", None)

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
        if self.config.positions:
            self.log(f"sample changer: {len(self.config.positions)} named positions")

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
        self._load_scripts()

    def _load_scripts(self) -> None:
        profile = load_profile(self.instrument)
        module = profile.scripts_module if profile else f"instrument.{self.instrument.lower()}.sans"
        if self.scripts is None:
            path = instrument_scripts.find_scripts_path(self.scripts_path)
            try:
                self.scripts = instrument_scripts.load(path, module)
            except Exception as exc:
                raise GenieDriverError(f"could not load the instrument scripts ({module}): {exc}") from exc
            self.log(f"instrument scripts: {module} from {path}")
        if self.obj is None:
            raise GenieDriverError(f"{module} has no instrument object")
        self.log(f"DAE modes: {', '.join(self.obj.enumerate_dae())}")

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

    # ------------------------------------------------------- instrument setup

    def instrument_setup(self, settings: Dict[str, Any], should_abort: ShouldAbort, apply: bool = True) -> None:
        modes = set(self.obj.enumerate_dae()) if self.obj is not None else set()
        for key in ("sans_dae", "trans_dae", "sans_trans_dae"):
            mode = settings.get(key)
            if mode and modes and mode not in modes:
                raise GenieDriverError(
                    f"DAE mode {mode!r} is not defined for {self.instrument} (setup_dae_{mode}); "
                    f"available: {', '.join(sorted(modes))}"
                )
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
            if value in (None, ""):
                continue
            text = value if par == "Geometry" else f"{float(value):g}"
            self.log(f"change_sample_par({par!r}, {text!r})")
            self.g.change_sample_par(par, text)
        commands = [c.strip() for c in settings.get("commands") or [] if c.strip()]
        if commands:
            namespace = dict(vars(self.scripts)) if self.scripts is not None else {}
            namespace.setdefault("g", self.g)
            for command in commands:
                if should_abort():
                    return
                self.log(f"running {command}")
                exec(compile(command, "<instrument setup>", "exec"), namespace)  # noqa: S102 (instrument commands)

    # ---------------------------------------------------------- temperature

    def set_temperature(self, rack: str, value: float, should_abort: ShouldAbort) -> None:
        block = self._rack_blocks.get(rack)
        if not block:
            raise GenieDriverError(f"no temperature block configured for rack {rack}")
        self.log(f"rack {rack}: cset({block!r}, {value:g})")
        self.g.cset(block, value)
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

    def run_sans(self, rack, position, duration, title, thickness, sample_uuid="", meas_id="",
                 background_uuid="", should_abort=lambda: False) -> None:
        self._count(RunType.SANS, rack, position, duration, title, thickness, sample_uuid, meas_id,
                    background_uuid, should_abort)

    def run_trans(self, rack, position, duration, title, thickness, sample_uuid="", meas_id="",
                  background_uuid="", should_abort=lambda: False) -> None:
        self._count(RunType.TRANS, rack, position, duration, title, thickness, sample_uuid, meas_id,
                    background_uuid, should_abort)

    def run_sans_trans(self, rack, position, duration, title, thickness, sample_uuid="", meas_id="",
                       background_uuid="", should_abort=lambda: False) -> None:
        """SANS + transmission in one run via the beamstop transmission monitor."""
        self._count(RunType.SANS_TRANS, rack, position, duration, title, thickness, sample_uuid, meas_id,
                    background_uuid, should_abort)

    def _count(self, run_type: RunType, rack: str, position: str, duration: Duration, title: str,
               thickness: Optional[float], sample_uuid: str, meas_id: str, background_uuid: str,
               should_abort: ShouldAbort) -> None:
        target = position_name(self.setup, rack, position)
        if self.check_positions([target]):
            raise GenieDriverError(f"{target!r} (rack {rack} position {position}) is not a sample-changer position")
        title = full_title(title, self._setpoints.get(rack))
        if sample_uuid:
            self.log(f"change_sample_par('ID', {str(sample_uuid)!r})")
            self.g.change_sample_par("ID", str(sample_uuid))
        if meas_id:
            self.log(f"change_sample_par('MEAS:ID', {str(meas_id)!r})")
            self.g.change_sample_par("MEAS:ID", str(meas_id))
        self.log(f"change_sample_par('MEAS:SUBID', {str(background_uuid or '')!r})")
        self.g.change_sample_par("MEAS:SUBID", str(background_uuid or ""))
        function, kwargs = measure_call(
            run_type, title, target, None, thickness, self.settings,
            self.setup.run_mode_blocks.get(run_type.value),
        )
        # no time given: the instrument scripts set the run up but do not count
        self.log(f"{format_call(function, kwargs)}  # set up for {run_type.value}")
        getattr(self.scripts, function)(**kwargs)
        if should_abort():
            self.discard_run = False
            self.log("run not started (interrupted)")
            return
        self.discard_run = False
        self.log(f"begin {run_type.value} run {self.g.get_title()!r} for {duration.value:g} {duration.unit.value}")
        self.obj._begin()
        self._in_run = True
        interrupted = False
        save_data = True
        try:
            self._wait_for_runstate(_COUNTING_STATES, _BEGIN_TIMEOUT_SECONDS, "start counting")
            self._notify_run({
                "run_number": self._run_number(),
                "title": title,
                "mode": run_type.value,
                "dae_mode": getattr(self.obj, "_dae_mode", None),
                "duration": {"value": duration.value, "unit": duration.unit.value},
            })
            interrupted = self._count_until(duration, should_abort)
        finally:
            save_data = not (interrupted and self.discard_run)
            self.discard_run = False
            self._end_run(save_data=save_data)
        if interrupted:
            self.log("run ended early (data so far saved)" if save_data else "run aborted (data not saved)")

    def adopt_run(self, info: Dict[str, Any], should_abort: ShouldAbort) -> None:
        d = info.get("duration") or {}
        duration = Duration(float(d["value"]), DurationUnit(d["unit"]))
        state = self._runstate()
        if state not in COUNTING_STATES:
            raise GenieDriverError(f"run {info.get('run_number')} is no longer running ({state})")
        if self.obj is not None and info.get("dae_mode"):
            # so obj._end() / custom waitfor match the mode the run was begun in
            self.obj._dae_mode = info["dae_mode"]
        self._in_run = True
        self._paused_by_us = False
        self.discard_run = False
        self._notify_run(dict(info))
        interrupted = False
        save_data = True
        try:
            if state in ("PAUSED", "PAUSING"):
                self.log("resuming the DAE run, which was paused when the sequencer stopped")
                self.g.resume()
            self.log(
                f"run {info.get('run_number')}: counting to {duration.value:g} {duration.unit.value} "
                f"(so far {self._counted(duration):.4g})"
            )
            interrupted = self._count_until(duration, should_abort)
        finally:
            save_data = not (interrupted and self.discard_run)
            self.discard_run = False
            self._end_run(save_data=save_data)
        if interrupted:
            self.log("run ended early (data so far saved)" if save_data else "run aborted (data not saved)")

    def _custom_waitfor(self) -> bool:
        mode = getattr(self.obj, "_dae_mode", None)
        return bool(mode) and hasattr(self.obj, f"_waitfor_{mode}")

    def _count_until(self, duration: Duration, should_abort: ShouldAbort) -> bool:
        """Count to the target; True if cut short by pause-abort/skip."""
        if self._custom_waitfor():
            self.log(f"DAE mode {self.obj._dae_mode!r} counts with its own waitfor "
                     "(pause / skip / abort take effect when it returns)")
            self.obj._waitfor(**{TIME_KEYWORD[duration.unit]: duration.value})
            return False
        return self._wait_for_counts(duration, should_abort)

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

    def _end_run(self, save_data: bool = True) -> None:
        if not self._in_run:
            return
        self._in_run = False
        self._paused_by_us = False
        self.last_run_stats = self._run_stats() if save_data else None
        if save_data:
            self.log("end run")
            if self.obj is not None:
                self.obj._end()  # the instrument scripts' end (custom per DAE mode where defined)
            else:
                self.g.end()
        else:
            self.log("abort run (data not saved)")
            if self.obj is not None and hasattr(self.obj, "_abort"):
                self.obj._abort()
            else:
                self.g.abort()
        self._notify_run(None)

    def _run_stats(self) -> Dict[str, Any]:
        """End-of-run values for the journal, read just before the run is ended."""
        stats: Dict[str, Any] = {"instrument": self.instrument}

        def attempt(key: str, read: Callable[[], Any]) -> None:
            try:
                value = read()
            except Exception:
                return
            if value not in (None, ""):
                stats[key] = value

        attempt("dae_title", self.g.get_title)
        attempt("rb_number", self.g.get_rb)
        attempt("uamps", lambda: float(self.g.get_uamps()))
        attempt("duration_seconds", lambda: float(genie_common.read_pv(self.g, "DAE:RUNDURATION")))
        attempt("users", lambda: (self.g.get_dashboard() or {}).get("user"))
        if "users" not in stats:
            attempt("users", lambda: genie_common.read_pv(self.g, "ED:SURNAME"))
        for key, value in list(stats.items()):
            if isinstance(value, bytes):
                stats[key] = value.decode("utf-8", errors="replace")
        return stats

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
            save_data = not self.discard_run
            self.discard_run = False
            action = "ending" if save_data else "aborting"
            self.log(f"sequence {status}: {action} the run in progress")
            try:
                self._end_run(save_data=save_data)
            except Exception as exc:
                self.log(f"could not stop the run: {exc}")
