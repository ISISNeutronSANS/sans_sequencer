"""Unit and characterization tests for sans_sequencer.models."""
import pytest
import uuid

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
    normalize_rack,
    position_name,
    rack_names,
    temperature_block_for,
)


def test_duration_valid():
    d = Duration(10.0, DurationUnit.SECONDS)
    assert d.value == 10.0
    assert d.unit == DurationUnit.SECONDS


def test_duration_invalid_zero_or_negative():
    with pytest.raises(ValueError, match="duration value must be positive"):
        Duration(0.0, DurationUnit.SECONDS)

    with pytest.raises(ValueError, match="duration value must be positive"):
        Duration(-5.0, DurationUnit.MINUTES)


def test_wait_block_duration_units():
    w_sec = WaitBlock(Duration(10.0, DurationUnit.SECONDS))
    assert w_sec.duration.value == 10.0

    w_min = WaitBlock(Duration(2.0, DurationUnit.MINUTES))
    assert w_min.duration.value == 2.0

    with pytest.raises(ValueError, match="a wait must be in seconds or minutes"):
        WaitBlock(Duration(10.0, DurationUnit.UAMPS))


def test_sample_environment_equilibration_units():
    with pytest.raises(ValueError, match="equilibration wait must be in seconds or minutes"):
        SampleEnvironmentBlock(
            setpoints={"T": 25.0},
            equilibration=Duration(10.0, DurationUnit.UAMPS),
        )


def test_normalize_rack():
    assert normalize_rack("T") == "T"
    assert normalize_rack("t") == "T"
    assert normalize_rack("top") == "T"
    assert normalize_rack("Rack T") == "T"
    assert normalize_rack("rack 1") == "T"
    assert normalize_rack("1") == "T"

    assert normalize_rack("B") == "B"
    assert normalize_rack("b") == "B"
    assert normalize_rack("bottom") == "B"
    assert normalize_rack("bot") == "B"
    assert normalize_rack("2") == "B"
    assert normalize_rack("2.0") == "B"


def test_sample_defaults():
    d = Duration(5.0, DurationUnit.MINUTES)
    s = Sample(name="TestSample", rack_position="A", duration=d, run_type=RunType.SANS)
    assert s.name == "TestSample"
    assert s.rack_position == "A"
    assert s.rack == "T"
    assert s.thickness is None
    assert s.run_type == RunType.SANS
    assert isinstance(s.id, str) and len(s.id) > 0
    assert isinstance(s.sample_uuid, str) and len(s.sample_uuid) > 0
    assert s.background == ""
    assert s.background_uuid == ""


def test_instrument_setup_block_disc():
    block = InstrumentSetupBlock(geometry="Disc", width=8.5, height=12.0)
    assert block.is_disc is True
    settings = block.settings()
    assert settings["geometry"] == "Disc"
    assert settings["width"] == 8.5
    assert settings["height"] == 8.5  # For disc, height matches width


def test_loop_block_invariants():
    child1 = WaitBlock(Duration(10.0, DurationUnit.SECONDS))
    loop = LoopBlock(repeat_count=5, children=[child1])
    assert loop.repeat_count == 5
    assert len(loop.children) == 1
    assert loop.children[0] is child1


def test_position_name_formatting():
    setup = SetupConfig(rack_position_formats={"T": "{position}T", "B": "{position}B"})
    assert position_name(setup, "T", "A") == "AT"
    assert position_name(setup, "B", "C") == "CB"


def test_temperature_block_for():
    setup = SetupConfig(rack_temperature_blocks={"T": "Julabo1_SP", "B": "Julabo2_SP"})
    assert temperature_block_for(setup, "T") == "Julabo1_SP"
    assert temperature_block_for(setup, "B") == "Julabo2_SP"
    assert temperature_block_for(setup, "X") == "RACKX_TEMP"
