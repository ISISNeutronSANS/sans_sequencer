"""Security validation for user-supplied instrument setup commands.

Restricts custom commands to a strict whitelist of known ISIS instrument methods.
"""
from __future__ import annotations

import ast
from typing import Set

ALLOWED_ISIS_COMMANDS: Set[str] = {
    "set_lrange",
    "set_aperture",
    "change_sample_par",
    "set_dae",
    "set_aperture_shape",
    "cset",
}


class SecurityError(ValueError):
    """Raised when an unapproved or unsafe instrument command is detected."""
    pass


def validate_instrument_command(command: str) -> None:
    """Validate that `command` is a call to an allowed ISIS instrument method.

    Raises `SecurityError` if the command contains syntax errors, unapproved
    functions, imports, attribute lookups, or unsafe code.
    """
    cmd = command.strip()
    if not cmd:
        return

    try:
        tree = ast.parse(cmd, mode="exec")
    except SyntaxError as exc:
        raise SecurityError(f"syntax error in instrument command {command!r}: {exc}") from exc

    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.Expr):
        raise SecurityError(f"command must be a single function call, got {command!r}")

    expr = tree.body[0].value
    if not isinstance(expr, ast.Call):
        raise SecurityError(f"command must be a function call, got {command!r}")

    # Resolve function name: either func(...) or g.func(...)
    func = expr.func
    func_name: str
    if isinstance(func, ast.Name):
        func_name = func.id
    elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "g":
        func_name = func.attr
    else:
        raise SecurityError(f"disallowed function call structure in {command!r}")

    if func_name not in ALLOWED_ISIS_COMMANDS:
        raise SecurityError(
            f"command {func_name!r} is not an allowed ISIS instrument method. "
            f"Allowed: {', '.join(sorted(ALLOWED_ISIS_COMMANDS))}"
        )

    # Walk AST to ensure no dangerous nodes (dunder access, imports, lambdas, exec)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise SecurityError(f"imports are forbidden in instrument commands: {command!r}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise SecurityError(f"dunder attributes are forbidden in instrument commands: {command!r}")
        if isinstance(node, ast.Name) and node.id in ("eval", "exec", "compile", "open", "__import__"):
            raise SecurityError(f"dangerous built-in {node.id!r} is forbidden: {command!r}")
