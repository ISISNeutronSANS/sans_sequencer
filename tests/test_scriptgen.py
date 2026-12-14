"""Unit and characterization tests for sans_sequencer.scriptgen."""
import pytest

from sans_sequencer.examples import build_example_sequence
from sans_sequencer.models import Duration, DurationUnit, RunType, Sample, SampleBlock
from sans_sequencer.scriptgen import (
    DriverCallSpec,
    block_to_calls,
    format_call,
    full_title,
    measure_call,
    render_script,
    run_title,
)


def test_render_script_example_sequence():
    seq = build_example_sequence()
    script = render_script(seq, name="test_sequence")

    # Script must be syntactically valid Python code
    compiled = compile(script, "<rendered_script>", "exec")
    assert compiled is not None

    # Check key structure
    assert "from instrument.larmor import *" in script
    assert "def test_sequence():" in script
    assert "do_sans(" in script
    assert "do_trans(" in script
    assert "Julabo1_SP=" in script


def test_run_title_formatting():
    s1 = Sample("Solvent", "A", Duration(1, DurationUnit.MINUTES), RunType.SANS)
    assert run_title(s1) == "{Solvent}_{}"

    s2 = Sample("Protein", "B", Duration(5, DurationUnit.MINUTES), RunType.SANS, background="Solvent")
    assert run_title(s2) == "{Protein}_{Solvent}"


def test_full_title_formatting():
    base = "{Protein}_{Solvent}"
    assert full_title(base, None) == "{Protein}_{Solvent}"
    assert full_title(base, 25.0) == "{Protein}_{Solvent} 25C"
    assert full_title(base, 37.5) == "{Protein}_{Solvent} 37.5C"


def test_measure_call_keyword_arguments():
    func, kwargs = measure_call(
        RunType.SANS,
        "{Sample}_{}",
        "AT",
        Duration(10.0, DurationUnit.UAMPS),
        thickness=1.5,
        settings={"sans_dae": "event", "thickness": 1.0, "aperture": "MEDIUM"},
    )
    assert func == "do_sans"
    assert kwargs["title"] == "{Sample}_{}"
    assert kwargs["pos"] == "AT"
    assert kwargs["uamps"] == 10
    assert kwargs["thickness"] == 1.5
    assert kwargs["dae"] == "event"
    assert kwargs["aperture"] == "MEDIUM"


def test_waitfor_script_generation():
    from sans_sequencer.scriptgen import _waitfor
    assert _waitfor(Duration(30.0, DurationUnit.SECONDS)) == "g.waitfor_time(seconds=30)"
    assert _waitfor(Duration(5.0, DurationUnit.MINUTES)) == "g.waitfor_time(minutes=5)"
    with pytest.raises(ValueError, match="a wait must be in seconds or minutes"):
        _waitfor(Duration(10.0, DurationUnit.UAMPS))


def test_block_to_calls_done_step_produces_no_calls():
    s = Sample("Test", "A", Duration(1, DurationUnit.MINUTES), RunType.SANS)
    sb = SampleBlock(s.id, done=True)
    calls = block_to_calls(sb, {s.id: s})
    assert calls == []


def test_render_script_loop_cycle_meas_ids(looped_sequence):
    script = render_script(looped_sequence)
    # Must compile cleanly
    assert compile(script, "<test_loop>", "exec") is not None
    # Must contain list of cycle MEAS:IDs and loop indexing
    assert "meas_ids_" in script
    assert "[i1]" in script
