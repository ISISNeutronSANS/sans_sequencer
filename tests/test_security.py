"""Unit tests for ISIS instrument command security validation."""
import pytest

from sans_sequencer.security import SecurityError, validate_instrument_command


def test_allowed_commands():
    # Valid allowed commands
    validate_instrument_command("set_lrange('0.9-13.25')")
    validate_instrument_command("set_aperture('MEDIUM')")
    validate_instrument_command("change_sample_par('Geometry', 'Flat Plate')")
    validate_instrument_command("set_dae('event')")
    validate_instrument_command("set_aperture_shape('CIRCULAR')")
    validate_instrument_command("cset(Julabo1_SP=25.0)")
    validate_instrument_command("g.set_lrange('0.9-13.25')")
    validate_instrument_command("g.cset('Julabo1_SP', 25.0)")
    validate_instrument_command("")  # Empty command is safe


def test_disallowed_commands():
    # Functions outside whitelist
    with pytest.raises(SecurityError, match="not an allowed ISIS instrument method"):
        validate_instrument_command("system('dir')")

    with pytest.raises(SecurityError, match="not an allowed ISIS instrument method"):
        validate_instrument_command("print('hello')")

    with pytest.raises(SecurityError, match="disallowed function call structure"):
        validate_instrument_command("g.shutil.rmtree('/')")


def test_forbidden_imports_and_builtins():
    # Import statement
    with pytest.raises(SecurityError):
        validate_instrument_command("import os; os.system('calc')")

    # From import
    with pytest.raises(SecurityError):
        validate_instrument_command("from os import system")

    # Dangerous built-ins
    with pytest.raises(SecurityError):
        validate_instrument_command("eval('2 + 2')")

    with pytest.raises(SecurityError):
        validate_instrument_command("open('/etc/passwd')")


def test_forbidden_dunder_attributes():
    with pytest.raises(SecurityError):
        validate_instrument_command("set_lrange(arg=__class__.__bases__)")
