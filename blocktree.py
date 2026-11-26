"""Shared traversal of the block tree, used by script generation, estimates and the UI.

iter_steps expands LoopBlocks over a *fixed* tree. The worker's live executor
(worker/runner.py) follows exactly the same expansion order but re-reads the
tree between steps so the sequence can be edited while a run is paused; both
turn a leaf block into driver calls via scriptgen.block_to_calls.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterator, List, Optional, Tuple, Union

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
