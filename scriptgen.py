"""Turn a Sequence into either (a) driver calls, or (b) a genie_python script.

Live execution and script generation both turn leaf blocks into calls via
block_to_calls, and both describe a measurement with measure_call(), so the
two can't silently diverge. Generated scripts follow the ISIS instrument
script style (cf. example_data/Labradoodle.py): `from instrument.<name> import *`
and one do_sans() / do_trans() call per run.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .blocktree import Step, assign_meas_ids, assign_step_meas_ids, iter_steps
from .instruments.base import default_setup_block, load_profile
from .models import (
    Block,
    Duration,
    DurationUnit,
    InstrumentSetupBlock,
    LoopBlock,
    RunType,
    Sample,
    SampleBlock,
    SampleEnvironmentBlock,
    SetupConfig,
    WaitBlock,
    position_name,
    temperature_block_for,
)

# do_sans / do_trans timing keyword for each duration unit
TIME_KEYWORD = {DurationUnit.SECONDS: "seconds", DurationUnit.MINUTES: "minutes", DurationUnit.UAMPS: "uamps"}
SCRIPTS_PATH_ON_INSTRUMENT = r"c:\instrument\scripts"


@dataclass(frozen=True)
class DriverCallSpec:
    method: str
    args: Tuple[Any, ...]


def setup_calls(setup: SetupConfig) -> List[DriverCallSpec]:
    return [DriverCallSpec(method="do_setup", args=(setup,))]


_RUN_METHOD = {RunType.SANS: "run_sans", RunType.TRANS: "run_trans", RunType.SANS_TRANS: "run_sans_trans"}
RUN_TYPE_OF_METHOD = {method: run_type for run_type, method in _RUN_METHOD.items()}


def block_to_calls(
    block: Block, samples: Dict[str, Sample], meas_id: Optional[str] = None
) -> List[DriverCallSpec]:
    """Driver calls for one leaf block. A step marked done produces no calls."""
    if isinstance(block, SampleBlock):
        if block.done:
            return []
        sample = samples[block.sample_id]
        id_to_use = meas_id if meas_id is not None else block.meas_id
        return [DriverCallSpec(
            method=_RUN_METHOD[sample.run_type],
            args=(
                sample.rack,
                sample.rack_position,
                sample.duration,
                run_title(sample),
                sample.thickness,
                sample.sample_uuid,
                id_to_use,
                sample.background_uuid,
            ),
        )]
    if isinstance(block, SampleEnvironmentBlock):
        calls = [
            DriverCallSpec(method="set_temperature", args=(rack, value))
            for rack, value in block.setpoints.items()
        ]
        if block.equilibration is not None:
            calls.append(DriverCallSpec(method="wait_for", args=(block.equilibration,)))
        return calls
    if isinstance(block, WaitBlock):
        return [DriverCallSpec(method="wait_for", args=(block.duration,))]
    if isinstance(block, InstrumentSetupBlock):
        return [DriverCallSpec(method="instrument_setup", args=(block.settings(),))]
    raise TypeError(f"not a leaf block: {type(block)!r}")


def run_title(sample: Sample) -> str:
    """Base run title in `{sample}_{background}` form (keeps `{}_{}` when no
    background is supplied). The instrument scripts append _SANS / _TRANS; the
    rack temperature in effect is added before that (see full_title)."""
    return f"{{{sample.name}}}_{{{sample.background}}}"


def full_title(title: str, temperature: Optional[float]) -> str:
    return f"{title} {temperature:g}C" if temperature is not None else title


def _number(value: float) -> Any:
    return int(value) if float(value).is_integer() else value


def measure_call(
    run_type: RunType,
    title: str,
    pos: str,
    duration: Optional[Duration],
    thickness: Optional[float],
    settings: Dict[str, Any],
    mode_blocks: Optional[Dict[str, Any]] = None,
) -> Tuple[str, Dict[str, Any]]:
    """(function, keyword arguments) of the do_sans / do_trans call for a run.

    duration None = no timing keyword: do_sans/do_trans then set the
    instrument up (monitors, DAE tables, aperture, title, sample position,
    thickness) without counting -- how the live driver uses them.
    Blocks in `mode_blocks` become keyword arguments, which the instrument
    scripts move before the run (e.g. a monitor block).
    """
    function = "do_trans" if run_type == RunType.TRANS else "do_sans"
    kwargs: Dict[str, Any] = {"title": title, "pos": pos}
    if duration is not None:
        kwargs[TIME_KEYWORD[duration.unit]] = _number(duration.value)
    kwargs["thickness"] = _number(thickness if thickness is not None else settings.get("thickness", 1.0))
    if run_type == RunType.TRANS:
        dae = settings.get("trans_dae")
    elif run_type == RunType.SANS_TRANS:
        dae = settings.get("sans_trans_dae") or settings.get("sans_dae")
    else:
        dae = settings.get("sans_dae")
    if dae:
        kwargs["dae"] = dae
    if settings.get("aperture"):
        kwargs["aperture"] = settings["aperture"]
    for block, value in (mode_blocks or {}).items():
        kwargs[str(block)] = value
    return function, kwargs


def format_call(function: str, kwargs: Dict[str, Any]) -> str:
    return f"{function}({', '.join(f'{k}={v!r}' for k, v in kwargs.items())})"


def step_to_calls(step: Step, samples: Dict[str, Sample]) -> List[DriverCallSpec]:
    return block_to_calls(step.block, samples)


def iter_all_calls(sequence) -> Iterator[Tuple[DriverCallSpec, "Step | None"]]:
    """All calls for a Sequence in execution order: setup first, then each step's calls.

    Yields (call, step) pairs; `step` is None for the setup call.
    """
    assign_meas_ids(sequence.blocks, sequence.samples)
    for call in setup_calls(sequence.setup):
        yield call, None
    for step in iter_steps(sequence.blocks):
        for call in step_to_calls(step, sequence.samples):
            yield call, step


# ------------------------------------------------------------------ script text


def _python_name(text: str) -> str:
    name = "".join(c if c.isalnum() else "_" for c in text).strip("_") or "sans_sequence"
    return name if not name[0].isdigit() else f"seq_{name}"


def _cset(block: str, value: Any) -> str:
    if block.isidentifier():
        return f"g.cset({block}={_number(value)!r})"
    return f"g.cset({block!r}, {_number(value)!r})"


def _waitfor(duration: Duration) -> str:
    if duration.unit not in (DurationUnit.SECONDS, DurationUnit.MINUTES):
        raise ValueError(f"a wait must be in seconds or minutes, got {duration.unit.value}")
    return f"g.waitfor_time({TIME_KEYWORD[duration.unit]}={_number(duration.value)!r})"


class _Renderer:
    def __init__(self, sequence) -> None:
        self.sequence = sequence
        self.setup: SetupConfig = sequence.setup
        self.settings = default_setup_block(self.setup.instrument_name).settings()
        self.temperatures: Dict[str, float] = {}
        self.lines: List[str] = []
        self.step_meas_ids = assign_step_meas_ids(sequence.blocks, sequence.samples)

    def emit(self, depth: int, text: str) -> None:
        self.lines.append("    " * depth + text)

    def blocks(
        self,
        blocks: List[Block],
        depth: int,
        loop_var: str = "",
        meas_id_var_map: Optional[Dict[str, str]] = None,
    ) -> None:
        for block in blocks:
            if isinstance(block, LoopBlock):
                var = f"i{depth}"
                var_map = dict(meas_id_var_map or {})
                for child in block.children:
                    if isinstance(child, SampleBlock):
                        v_name = f"meas_ids_{child.id[:8]}"
                        cycle_ids = [
                            self.step_meas_ids.get((child.id, (it,)), child.meas_id or "")
                            for it in range(block.repeat_count)
                        ]
                        self.emit(depth, f"{v_name} = {cycle_ids!r}")
                        var_map[child.id] = v_name
                self.emit(depth, f"for {var} in range({block.repeat_count}):")
                if block.children:
                    self.blocks(block.children, depth + 1, var, var_map)
                else:
                    self.emit(depth + 1, "pass")
            elif isinstance(block, InstrumentSetupBlock):
                self.instrument_setup(block, depth)
            elif isinstance(block, SampleEnvironmentBlock):
                eq = f", equilibrate {block.equilibration.value:g} {block.equilibration.unit.value}" \
                    if block.equilibration else ""
                racks = ", ".join(f"rack {rack} {value:g} C" for rack, value in block.setpoints.items())
                self.lines.append("")
                self.emit(depth, f"# temperature: {racks}{eq}")
                for rack, value in block.setpoints.items():
                    self.emit(depth, _cset(temperature_block_for(self.setup, rack), value))
                    self.temperatures[rack] = value
                if block.equilibration is not None:
                    self.emit(depth, _waitfor(block.equilibration))
            elif isinstance(block, WaitBlock):
                self.emit(depth, _waitfor(block.duration))
            elif isinstance(block, SampleBlock):
                self.sample(block, depth, loop_var, meas_id_var_map)
            else:
                raise TypeError(f"unknown block type: {type(block)!r}")

    def instrument_setup(self, block: InstrumentSetupBlock, depth: int) -> None:
        self.settings = block.settings()
        self.emit(depth, "# instrument setup: "
                  f"SANS dae={block.sans_dae!r}, TRANS dae={block.trans_dae!r}"
                  + (f", aperture={block.aperture!r}" if block.aperture else ""))
        if block.is_disc:
            self.emit(depth, f"# disc, diameter {block.width:g} mm: width and height are the diameter")
        self.emit(depth, f"g.change_sample_par('Geometry', {block.geometry!r})")
        self.emit(depth, f"g.change_sample_par('Width', '{block.width:g}')")
        self.emit(depth, f"g.change_sample_par('Height', '{self.settings['height']:g}')")
        for command in block.commands:
            self.emit(depth, command.strip())

    def sample(
        self,
        block: SampleBlock,
        depth: int,
        loop_var: str = "",
        meas_id_var_map: Optional[Dict[str, str]] = None,
    ) -> None:
        sample = self.sequence.samples[block.sample_id]
        title = full_title(run_title(sample), self.temperatures.get(sample.rack))
        function, kwargs = measure_call(
            sample.run_type, title, position_name(self.setup, sample.rack, sample.rack_position),
            sample.duration, sample.thickness, self.settings,
            self.setup.run_mode_blocks.get(sample.run_type.value),
        )
        text = format_call(function, kwargs)
        if block.done:
            self.emit(depth, f"# done, not measured: {text}")
            return
        if sample.sample_uuid:
            self.emit(depth, f"g.change_sample_par('ID', {str(sample.sample_uuid)!r})")
        if meas_id_var_map and block.id in meas_id_var_map and loop_var:
            v_name = meas_id_var_map[block.id]
            self.emit(depth, f"g.change_sample_par('MEAS:ID', {v_name}[{loop_var}])")
        elif block.meas_id:
            self.emit(depth, f"g.change_sample_par('MEAS:ID', {str(block.meas_id)!r})")
        self.emit(depth, f"g.change_sample_par('MEAS:SUBID', {str(sample.background_uuid or '')!r})")
        self.emit(depth, text)


def render_script(sequence, name: str = "") -> str:
    """The sequence as a genie_python script using the ISIS instrument scripts."""
    assign_meas_ids(sequence.blocks, sequence.samples)
    profile = load_profile(sequence.setup.instrument_name)
    package = profile.scripts_package if profile else "instrument.<name>"
    function = _python_name(name or "sans_sequence")
    renderer = _Renderer(sequence)
    renderer.blocks(sequence.blocks, 1)
    if not sequence.blocks:
        renderer.emit(1, "pass")
    header = [
        f"# Script created by sans_sequencer at {datetime.now():%d/%m/%Y %H:%M:%S}",
        f"# Instrument: {sequence.setup.instrument_name or '<unset>'} -- review before running.",
        "",
        "import sys",
        "from genie_python import genie as g, BLOCK_NAMES as b",
        f'sys.path.append(r"{SCRIPTS_PATH_ON_INSTRUMENT}")',
        f"from {package} import *  # pylint: disable=wildcard-import, unused-wildcard-import",
        "",
        "",
        f"def {function}():",
    ]
    return "\n".join(header + renderer.lines) + "\n"
