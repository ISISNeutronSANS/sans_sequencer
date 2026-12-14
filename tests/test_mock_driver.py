"""Unit and characterization tests for sans_sequencer.drivers.mock."""
import pytest

from sans_sequencer.drivers.mock import MockDriver
from sans_sequencer.models import Duration, DurationUnit, SetupConfig


def test_mock_driver_call_trace():
    driver = MockDriver()
    config = SetupConfig(instrument_name="LARMOR")

    driver.do_setup(config, should_abort=lambda: False)
    assert len(driver.call_trace) == 1
    assert driver.call_trace[0][0] == "do_setup"

    driver.set_temperature("T", 37.0, should_abort=lambda: False)
    assert driver.setpoints["T"] == 37.0
    assert driver.call_trace[-1][0] == "set_temperature"

    driver.wait_for(Duration(5.0, DurationUnit.SECONDS), should_abort=lambda: False)
    assert driver.call_trace[-1][0] == "wait_for"

    driver.run_sans("T", "A", Duration(10.0, DurationUnit.SECONDS), "{Sample}_{}", 1.0, should_abort=lambda: False)
    assert driver.call_trace[-1][0] == "run_sans"

    driver.run_trans("T", "A", Duration(5.0, DurationUnit.SECONDS), "{Sample}_{}", 1.0, should_abort=lambda: False)
    assert driver.call_trace[-1][0] == "run_trans"


def test_mock_driver_abort():
    driver = MockDriver()
    # When should_abort returns True, wait terminates immediately
    driver.wait_for(Duration(100.0, DurationUnit.SECONDS), should_abort=lambda: True)
    assert driver.call_trace[-1] == ("wait_for", (Duration(100.0, DurationUnit.SECONDS),))
