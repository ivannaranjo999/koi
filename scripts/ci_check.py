#!/usr/bin/env python3
"""Reproduce the CI job locally. Thin wrapper around `koi ci-check` (src/koi/ci_parity.py).

Usage: python3 scripts/ci_check.py [--ref HEAD] [--repo .]
Exit: 0 pass, 1 tests failed / dirty tree, 3 install failed, 4 a CI runtime is missing.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from koi.ci_parity import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
