"""Abstract instrument driver. Only drivers/genie*.py import genie_python."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, Optional

from ..models import Duration, SetupConfig

ShouldAbort = Callable[[], bool]


class InstrumentDriver(ABC):
    """Every long-running method takes a `should_abort` poll point.

    genie_python's waitfor_time/waitfor_uamps block with no native interrupt,
    so a real implementation must chunk long waits into short polls of
    `should_abort` to keep abort/pause/skip responsive. Mock implementations
    can honor this trivially.

    Crash recovery: the worker sets `run_listener`, which the driver calls
    with a dict describing each DAE run when it has begun counting
    (run_number, title, mode, duration {value, unit}) and with None once it
    has ended, so the checkpoint always knows which run is counting.
    `expected_run` is set (before do_setup) when the sequence continues after
    a crash while that run is still counting: do_setup must then accept the
    running DAE (and check it is that run), and the first step calls
    adopt_run instead of measuring again.
    """

    run_listener: Optional[Callable[[Optional[Dict[str, Any]]], None]] = None
    expected_run: Optional[Dict[str, Any]] = None
    # Set by the worker when Skip / Abort was requested with save_data=False:
    # the driver aborts the in-progress DAE run (discarding data) instead of
    # ending it. Reset once the run stops.
    discard_run: bool = False
    # Set by the driver just before it reports a saved run as ended
    # (run_listener(None)): end-of-run values for the run journal -- any of
    # dae_title, users, rb_number, uamps (good uA.h), duration_seconds, instrument.
    last_run_stats: Optional[Dict[str, Any]] = None

    def _notify_run(self, info: Optional[Dict[str, Any]]) -> None:
        listener = self.run_listener
        if listener is not None:
            listener(info)

    @abstractmethod
    def do_setup(self, config: SetupConfig, should_abort: ShouldAbort) -> None: ...

    @abstractmethod
    def instrument_setup(self, settings: Dict[str, Any], should_abort: ShouldAbort, apply: bool = True) -> None:
        """An Instrument setup step (InstrumentSetupBlock.settings()): DAE modes,
        aperture and default thickness for the runs that follow; sample geometry
        and extra commands are applied straight away (unless apply=False, which
        only records the settings -- used when continuing a run after a crash)."""

    @abstractmethod
    def set_temperature(self, rack: str, value: float, should_abort: ShouldAbort) -> None:
        """Set the temperature of one sample rack. The genie_python block for
        each rack is in config.rack_temperature_blocks (given to do_setup)."""

    # Each run: move the sample changer to `position` of `rack`, set sample
    # ID / MEAS:ID, set the instrument up for the run type (do_sans / do_trans)
    # and count.
    @abstractmethod
    def run_sans(self, rack: str, position: str, duration: Duration, title: str,
                 thickness: Optional[float], sample_uuid: str = "", meas_id: str = "",
                 background_uuid: str = "", should_abort: ShouldAbort = lambda: False) -> None: ...

    @abstractmethod
    def run_trans(self, rack: str, position: str, duration: Duration, title: str,
                  thickness: Optional[float], sample_uuid: str = "", meas_id: str = "",
                  background_uuid: str = "", should_abort: ShouldAbort = lambda: False) -> None: ...

    @abstractmethod
    def run_sans_trans(self, rack: str, position: str, duration: Duration, title: str,
                       thickness: Optional[float], sample_uuid: str = "", meas_id: str = "",
                       background_uuid: str = "", should_abort: ShouldAbort = lambda: False) -> None:
        """One run recording SANS and transmission (beamstop transmission monitor)."""

    @abstractmethod
    def wait_for(self, duration: Duration, should_abort: ShouldAbort) -> None: ...

    # ---- optional hooks (called by the worker; default: nothing to do)

    def on_pause(self) -> None:
        """The sequence has just been paused (e.g. pause the DAE run in progress)."""

    def on_resume(self) -> None:
        """The sequence is about to continue after a pause."""

    def on_run_finished(self, status: str) -> None:
        """The sequence ended ("completed" | "aborted" | "error"): leave the instrument tidy."""

    def on_abandon(self) -> None:
        """The GUI has gone (crash): stop, but leave a counting DAE run counting
        so the restarted sequencer can adopt it."""

    def adopt_run(self, info: Dict[str, Any], should_abort: ShouldAbort) -> None:
        """Wait for a run begun before a crash (`info` as given to run_listener)
        to reach its target, then end it."""
        raise NotImplementedError(f"{type(self).__name__} cannot continue a run after a restart")
