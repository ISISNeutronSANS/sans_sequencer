"""Display helpers shared by the UI panels (no Qt dependency)."""
from __future__ import annotations

from typing import Optional, Tuple

from ..blocktree import iter_blocks, iter_steps
from ..models import Duration, DurationUnit, SampleBlock, SampleEnvironmentBlock, Sequence, WaitBlock

UNIT_LABELS = {
    DurationUnit.SECONDS: "s",
    DurationUnit.MINUTES: "min",
    DurationUnit.UAMPS: "\u00b5A\u00b7h",
}
UNIT_CHOICES = [(u.value, UNIT_LABELS[u]) for u in DurationUnit]

# Text colour for sequence steps marked done (enough data collected).
DONE_COLOUR = "#2e7d32"


def format_number(value: float) -> str:
    return f"{value:g}"


def format_duration(duration: Duration) -> str:
    return f"{format_number(duration.value)} {UNIT_LABELS[duration.unit]}"


def format_temperature(value: Optional[float]) -> str:
    return "\u2014" if value is None else format_number(value)


def format_seconds(total: float) -> str:
    total = int(round(total))
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


def duration_seconds(duration: Duration) -> Optional[float]:
    """Wall-clock seconds, or None for µA·h (depends on beam current)."""
    if duration.unit == DurationUnit.SECONDS:
        return duration.value
    if duration.unit == DurationUnit.MINUTES:
        return duration.value * 60
    return None


def estimate_sequence(sequence: Sequence) -> Tuple[int, float, float]:
    """(runs still to do, total wall-clock seconds, total uamp-hours).

    Steps marked done are excluded. Seconds include counting time
    plus waits / equilibration; uamp-hour runs depend on beam current, so they
    are reported separately rather than guessed.
    """
    runs = 0
    seconds = 0.0
    uamps = 0.0

    def add(duration: Optional[Duration]) -> None:
        nonlocal seconds, uamps
        if duration is None:
            return
        secs = duration_seconds(duration)
        if secs is None:
            uamps += duration.value
        else:
            seconds += secs

    for step in iter_steps(sequence.blocks):
        block = step.block
        if isinstance(block, SampleBlock):
            sample = sequence.samples.get(block.sample_id)
            if sample is None or block.done:
                continue
            runs += 1
            add(sample.duration)
        elif isinstance(block, SampleEnvironmentBlock):
            add(block.equilibration)
        elif isinstance(block, WaitBlock):
            add(block.duration)
    return runs, seconds, uamps


def count_runs(sequence: Sequence) -> int:
    return estimate_sequence(sequence)[0]


def describe_estimate(sequence: Sequence) -> str:
    runs, seconds, uamps = estimate_sequence(sequence)
    parts = [f"{runs} run{'s' if runs != 1 else ''}"]
    timing = []
    if seconds:
        timing.append(format_seconds(seconds))
    if uamps:
        timing.append(f"{format_number(uamps)} {UNIT_LABELS[DurationUnit.UAMPS]}")
    if timing:
        parts.append("time ≈ " + " + ".join(timing) + " (incl. waits)")
    done = sum(1 for b in iter_blocks(sequence.blocks) if isinstance(b, SampleBlock) and b.done)
    if done:
        parts.append(f"{done} step{'s' if done != 1 else ''} marked done")
    return " · ".join(parts)


def format_setpoints(setpoints) -> str:
    """{'1': 25.0, '2': 40.0} -> 'rack 1 25 \u00b0C, rack 2 40 \u00b0C'."""
    return ", ".join(f"rack {rack} {format_number(value)} \u00b0C" for rack, value in setpoints.items())
