"""Shared traversal of the block tree, used by script generation, estimates and the UI.

iter_steps expands LoopBlocks over a *fixed* tree. The worker's live executor
(worker/runner.py) follows exactly the same expansion order but re-reads the
tree between steps so the sequence can be edited while a run is paused; both
turn a leaf block into driver calls via scriptgen.block_to_calls.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union
import uuid

from .models import LEAF_BLOCK_TYPES, Block, InstrumentSetupBlock, LoopBlock, Sample, SampleBlock, SampleEnvironmentBlock, WaitBlock

LeafBlock = Union[SampleBlock, SampleEnvironmentBlock, WaitBlock, InstrumentSetupBlock]


@dataclass(frozen=True)
class Step:
    block: LeafBlock
    loop_path: Tuple[Tuple[LoopBlock, int], ...]


def iter_steps(blocks: List[Block]) -> Iterator[Step]:
    """Walk a block list depth-first, expanding LoopBlocks `repeat_count` times.

    Yields one Step per leaf block (sample run, sample-environment change or
    wait) with loop_path recording which LoopBlocks (and which iteration of
    each) the step is nested under -- innermost last.
    """
    yield from _walk(blocks, ())


def _walk(blocks: List[Block], loop_path: Tuple[Tuple[LoopBlock, int], ...]) -> Iterator[Step]:
    for block in blocks:
        if isinstance(block, LEAF_BLOCK_TYPES):
            yield Step(block=block, loop_path=loop_path)
        elif isinstance(block, LoopBlock):
            for iteration in range(block.repeat_count):
                yield from _walk(block.children, loop_path + ((block, iteration),))
        else:
            raise TypeError(f"unknown block type: {type(block)!r}")


def is_done_sample_block(block: Block) -> bool:
    """True for a SampleBlock marked done (that step will be skipped)."""
    return isinstance(block, SampleBlock) and block.done


def iter_blocks(blocks: List[Block]) -> Iterator[Block]:
    """Every block in the tree in pre-order, without expanding loops."""
    for block in blocks:
        yield block
        if isinstance(block, LoopBlock):
            yield from iter_blocks(block.children)


def temperature_in_effect(blocks: List[Block], samples: Dict[str, Sample]) -> Dict[str, Optional[float]]:
    """SampleBlock id -> setpoint of *that sample's rack* when the step first runs.

    Pre-order walk (first loop iteration): each environment block updates the
    racks it lists; None means no setpoint has been requested for the rack yet.
    """
    current: Dict[str, float] = {}
    result: Dict[str, Optional[float]] = {}
    for block in iter_blocks(blocks):
        if isinstance(block, SampleEnvironmentBlock):
            current.update(block.setpoints)
        elif isinstance(block, SampleBlock):
            sample = samples.get(block.sample_id)
            result[block.id] = current.get(sample.rack) if sample is not None else None
    return result


def _setup_signature(block: InstrumentSetupBlock) -> Tuple[Any, ...]:
    """Condition-defining instrument setup fields (optical/geometry/commands)."""
    height = block.width if block.is_disc else block.height
    return (block.aperture, block.geometry, block.width, height, tuple(block.commands))


def assign_meas_ids(blocks: List[Block], samples: Dict[str, Sample]) -> Dict[str, str]:
    """Assign (and keep stable) a MEAS:ID UUID for every SampleBlock in `blocks`.

    Two steps receive the same MEAS:ID when they measure the same physical
    sample (`sample.sample_uuid`) under the same conditions:
      * the same rack temperature setpoint and thermal segment (by default,
        returning to a previous temperature -- e.g. on cooling -- starts a new
        segment unless the Temperature step has `new_meas_id=False`);
      * the same active Instrument setup (aperture, geometry/size, extra commands).

    TRANS and SANS runs of the same physical sample under the same conditions,
    as well as repeated loop iterations, therefore share a MEAS:ID.
    Existing `block.meas_id` values are preserved whenever the condition matches
    so IDs stay stable across edits and save/load.
    """
    current_temp: Dict[str, float] = {}
    current_epoch: Dict[str, int] = {}
    first_epoch_for_temp: Dict[Tuple[str, float], int] = {}
    next_epoch = 1
    setup_sig: Tuple[Any, ...] = ()
    condition_to_meas_id: Dict[Tuple[Any, ...], str] = {}
    used_meas_ids: set[str] = set()
    result: Dict[str, str] = {}

    for block in iter_blocks(blocks):
        if isinstance(block, InstrumentSetupBlock):
            setup_sig = _setup_signature(block)
        elif isinstance(block, SampleEnvironmentBlock):
            for rack, value in block.setpoints.items():
                prev = current_temp.get(rack)
                if prev != value:
                    current_temp[rack] = value
                    if block.new_meas_id or (rack, value) not in first_epoch_for_temp:
                        epoch = next_epoch
                        next_epoch += 1
                        current_epoch[rack] = epoch
                        first_epoch_for_temp.setdefault((rack, value), epoch)
                    else:
                        current_epoch[rack] = first_epoch_for_temp[(rack, value)]
                else:
                    first_epoch_for_temp.setdefault((rack, value), current_epoch.get(rack, 0))
        elif isinstance(block, SampleBlock):
            sample = samples.get(block.sample_id)
            if sample is None:
                continue
            temp = current_temp.get(sample.rack)
            epoch = current_epoch.get(sample.rack, 0)
            key = (sample.sample_uuid, temp, epoch, setup_sig)
            if key in condition_to_meas_id:
                meas_id = condition_to_meas_id[key]
            elif block.meas_id and block.meas_id not in used_meas_ids:
                meas_id = block.meas_id
                condition_to_meas_id[key] = meas_id
                used_meas_ids.add(meas_id)
            else:
                meas_id = str(uuid.uuid4())
                condition_to_meas_id[key] = meas_id
                used_meas_ids.add(meas_id)
            block.meas_id = meas_id
            result[block.id] = meas_id

    return result
