"""End-to-end functionality and integration test for sans_sequencer on branch rehabilitated."""
import json
import pytest
from pathlib import Path

from sans_sequencer.blocktree import assign_meas_ids, assign_step_meas_ids, iter_steps
from sans_sequencer.drivers.mock import MockDriver
from sans_sequencer.importer import ImportSession, suggest_mapping, _load_table_with_rows
from sans_sequencer.models import (
    DEFAULT_RACKS,
    Duration,
    DurationUnit,
    InstrumentSetupBlock,
    LoopBlock,
    RunType,
    Sample,
    SampleBlock,
    SampleEnvironmentBlock,
    Sequence,
    SetupConfig,
    WaitBlock,
)
from sans_sequencer.recovery import (
    StartPoint,
    atomic_write_json,
    read_checkpoint,
    clear_checkpoint,
)
from sans_sequencer.scriptgen import block_to_calls, render_script
from sans_sequencer.sequence_io import load_sequence, save_sequence


def test_full_end_to_end_workflow(tmp_path, monkeypatch):
    rec_dir = tmp_path / "rec"
    rec_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("SANS_SEQUENCER_RECOVERY_DIR", str(rec_dir))

    # 1. Ingest spreadsheet
    excel_path = Path("example_data") / "example_samples.xlsx"
    headers, rows = _load_table_with_rows(excel_path)
    mapping = suggest_mapping(headers)
    session = ImportSession()
    samples_list, result = session.run(excel_path, mapping)
    assert len(samples_list) > 0

    samples_map = {s.id: s for s in samples_list}

    # 2. Build multi-block experimental sequence
    setup_block = InstrumentSetupBlock(
        sans_dae="event",
        trans_dae="transmission",
        geometry="Flat Plate",
        width=6.0,
        height=8.0,
        thickness=1.0,
        aperture="MEDIUM",
        commands=["set_lrange('0.9-13.25')"],
    )
    env_block = SampleEnvironmentBlock(
        setpoints={"T": 25.0, "B": 25.0},
        equilibration=Duration(2.0, DurationUnit.MINUTES),
    )

    # Pick samples: empty cell (TRANS), and a sample with TRANS and SANS
    sample_blocks = [SampleBlock(s.id) for s in samples_list[:4]]

    # Add a loop with 2 cycles
    loop_samples = [SampleBlock(samples_list[4].id), SampleBlock(samples_list[5].id)]
    loop_block = LoopBlock(repeat_count=2, children=loop_samples)

    wait_block = WaitBlock(Duration(10.0, DurationUnit.SECONDS))

    blocks = [setup_block, env_block] + sample_blocks + [loop_block, wait_block]

    setup_config = SetupConfig(
        instrument_name="LARMOR",
        rack_temperature_blocks={"T": "Julabo1_SP", "B": "Julabo2_SP"},
        rack_position_formats={"T": "{position}T", "B": "{position}B"},
    )
    sequence = Sequence(setup=setup_config, samples=samples_map, blocks=blocks)

    # 3. Assign MEAS:IDs
    step_meas_ids = assign_step_meas_ids(sequence.blocks, sequence.samples)
    base_meas_ids = assign_meas_ids(sequence.blocks, sequence.samples)
    assert len(base_meas_ids) > 0

    # Assert loop cycle MEAS:IDs are distinct
    loop_s1 = loop_samples[0]
    id_cycle0 = step_meas_ids[(loop_s1.id, (0,))]
    id_cycle1 = step_meas_ids[(loop_s1.id, (1,))]
    assert id_cycle0 != id_cycle1, "Loop cycles must receive distinct MEAS:IDs"

    # 4. JSON Serialization roundtrip
    save_file = tmp_path / "experiment.sansseq.json"
    save_sequence(sequence, save_file)
    assert save_file.exists()

    reloaded = load_sequence(save_file)
    assert len(reloaded.samples) == len(sequence.samples)
    assert len(reloaded.blocks) == len(sequence.blocks)

    # 5. Script Generation
    script_text = render_script(sequence, name="larmor_experiment")
    assert "from instrument.larmor import *" in script_text
    assert "def larmor_experiment():" in script_text
    assert "set_lrange('0.9-13.25')" in script_text
    # Verify script compiles under Python syntax
    code_obj = compile(script_text, "<generated_script>", "exec")
    assert code_obj is not None

    # 6. Mock Driver Execution
    driver = MockDriver()
    driver.do_setup(sequence.setup, should_abort=lambda: False)

    steps = list(iter_steps(sequence.blocks))
    assert len(steps) > len(blocks), "iter_steps should expand loop iterations"

    for step in steps:
        block = step.block
        loop_coords = tuple(it for _, it in step.loop_path)
        meas_id = step_meas_ids.get((block.id, loop_coords), getattr(block, "meas_id", ""))
        calls = block_to_calls(block, sequence.samples, meas_id=meas_id)
        for call in calls:
            getattr(driver, call.method)(*call.args, should_abort=lambda: False)

    # Verify calls were recorded in call trace
    method_names = [call[0] for call in driver.call_trace]
    assert "do_setup" in method_names
    assert "set_temperature" in method_names
    assert "run_sans" in method_names
    assert "run_trans" in method_names
    assert "wait_for" in method_names

    # Verify temperature was set to 25.0
    assert driver.setpoints["T"] == 25.0
    assert driver.setpoints["B"] == 25.0
