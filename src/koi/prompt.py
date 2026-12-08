"""Small shared prompt helpers (standard library only). Used by every command that asks for missing arguments.

Ctrl+C / Ctrl+D print "cancelled" on stderr and exit with 130, without a traceback.
"""

from __future__ import annotations

import sys


def interactive(args=None) -> bool:
    """True when we may ask questions: stdin is a terminal and --no-input was not given."""
    return sys.stdin.isatty() and not getattr(args, "no_input", False)


def _cancel() -> None:
    print("\ncancelled: nothing was changed.", file=sys.stderr)
    raise SystemExit(130)


def _read(shown: str, input_fn=None) -> str:
    try:
        return (input_fn or input)(shown)
    except (EOFError, KeyboardInterrupt):
        _cancel()
        raise  # unreachable


def ask(prompt: str, default: str = "", input_fn=None) -> str:
    """One line. Shows `prompt [default]: `; Enter returns the default."""
    shown = f"{prompt} [{default}]: " if default else f"{prompt}: "
    return _read(shown, input_fn).strip() or default


def ask_multiline(prompt: str, input_fn=None) -> str:
    """Several lines, ended by an empty line. May return ''."""
    print(f"{prompt} (finish with an empty line):")
    lines: list[str] = []
    while True:
        line = _read("> ", input_fn).rstrip()
        if not line:
            return "\n".join(lines)
        lines.append(line)


def confirm(prompt: str, default: bool = False, input_fn=None) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        a = _read(f"{prompt} ({hint}): ", input_fn).strip().lower()
        if not a:
            return default
        if a in ("y", "yes"):
            return True
        if a in ("n", "no"):
            return False
        print("  please answer y or n")


def choose(prompt: str, options: list[str], default: int | None = None, input_fn=None) -> int:
    """Print a numbered list (1-based) and return the 0-based index picked. `default` is a 0-based index."""
    if not options:
        raise ValueError("nothing to choose from")
    print(prompt)
    for i, o in enumerate(options, 1):
        print(f"  {i}) {o}")
    shown = f"Number [{default + 1}]: " if default is not None else "Number: "
    while True:
        a = _read(shown, input_fn).strip()
        if not a and default is not None:
            return default
        if a.isdigit() and 1 <= int(a) <= len(options):
            return int(a) - 1
        print(f"  please enter a number from 1 to {len(options)}")
