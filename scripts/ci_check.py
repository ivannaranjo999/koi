#!/usr/bin/env python3
"""Reproduce the CI job locally. Thin wrapper around `koi system ci-check` (src/koi/ci_parity.py).

Usage: python3 scripts/ci_check.py [--ref HEAD] [--repo .]
Exit: 0 pass, 1 tests failed / dirty tree, 3 install failed.
Unlike `koi system ci-check`, a CI runtime missing on this machine (exit 4) is only a loud warning here and exits 0:
the agent image has one Python, so the other matrix versions can only be verified by CI or `koi system ci-check`.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from koi.ci_parity import main  # noqa: E402

if __name__ == "__main__":
    rc = main()
    if rc == 4:
        print("WARNING: some CI runtimes are missing on this machine, those matrix entries were NOT verified "
              "(run `koi system ci-check` where they are installed).", file=sys.stderr)
        rc = 0
    sys.exit(rc)
