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


def assign_step_meas_ids(
    blocks: List[Block], samples: Dict[str, Sample]
) -> Dict[Tuple[str, Tuple[int, ...]], str]:
    """Assign condition-based MEAS:ID UUIDs for every step execution across loops.

    Returns mapping of (block_id, loop_coords) -> meas_id.
    - SANS and TRANS runs of the same sample within the same loop cycle under identical
      conditions share the same MEAS:ID.
    - Each repeat cycle/iteration through a loop allocates a distinct, unique MEAS:ID.
    """
    current_temp: Dict[str, float] = {}
    current_epoch: Dict[str, int] = {}
    first_epoch_for_temp: Dict[Tuple[str, float], int] = {}
    next_epoch = 1
    setup_sig: Tuple[Any, ...] = ()
    condition_to_meas_id: Dict[Tuple[Any, ...], str] = {}
    used_meas_ids: set[str] = set()
    result: Dict[Tuple[str, Tuple[int, ...]], str] = {}

    for step in iter_steps(blocks):
        block = step.block
        loop_coords = tuple(it for _, it in step.loop_path)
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
            key = (sample.sample_uuid, temp, epoch, setup_sig, loop_coords)
            if key in condition_to_meas_id:
                meas_id = condition_to_meas_id[key]
            elif not loop_coords and block.meas_id and block.meas_id not in used_meas_ids:
                meas_id = block.meas_id
                condition_to_meas_id[key] = meas_id
                used_meas_ids.add(meas_id)
            else:
                meas_id = str(uuid.uuid4())
                condition_to_meas_id[key] = meas_id
                used_meas_ids.add(meas_id)
            result[(block.id, loop_coords)] = meas_id
            if not loop_coords:
                block.meas_id = meas_id

    return result


def assign_meas_ids(blocks: List[Block], samples: Dict[str, Sample]) -> Dict[str, str]:
    """Assign (and keep stable) a base MEAS:ID UUID for every SampleBlock in `blocks`.

    Two steps receive the same MEAS:ID when they measure the same physical
    sample (`sample.sample_uuid`) under the same conditions:
      * the same rack temperature setpoint and thermal segment;
      * the same active Instrument setup (aperture, geometry/size, extra commands).

    Sets `block.meas_id` on the tree blocks and returns block.id -> meas_id for cycle 0.
    For cycle-specific IDs across loops, use assign_step_meas_ids.
    """
    step_ids = assign_step_meas_ids(blocks, samples)
    result: Dict[str, str] = {}
    for (block_id, coords), meas_id in step_ids.items():
        if not coords or block_id not in result:
            result[block_id] = meas_id
    for block in iter_blocks(blocks):
        if isinstance(block, SampleBlock) and block.id not in result:
            if not block.meas_id:
                block.meas_id = str(uuid.uuid4())
            result[block.id] = block.meas_id
    return result
