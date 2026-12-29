"""The brain code is split over modules behind `koi.brain` and `koi.brainsplit`: each imports on its own."""

import subprocess
import sys

import pytest


@pytest.mark.parametrize("name,hubs", [
    ("brain_rules", ("brain", "brain_log", "brainsplit")),
    ("brain_log", ("brain", "brainsplit")),
    ("brainparse", ("brain", "brainsplit")),
    ("brainsplit", ("brain",)),
])
def test_imports_alone_and_without_the_hub(name, hubs):
    code = f"import sys, koi.{name}; sys.exit(any('koi.' + h in sys.modules for h in {hubs!r}))"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0
