"""The brain code is split over modules behind `koi.brain` and `koi.brainsplit`: each imports on its own."""

import subprocess
import sys

import pytest

from koi import brain, brain_log, brain_rules, brainparse, brainsplit


@pytest.mark.parametrize("name,hubs", [
    ("brain_rules", ("brain", "brain_log", "brainsplit")),
    ("brain_log", ("brain", "brainsplit")),
    ("brainparse", ("brain", "brainsplit")),
    ("brainsplit", ("brain",)),
])
def test_imports_alone_and_without_the_hub(name, hubs):
    code = f"import sys, koi.{name}; sys.exit(any('koi.' + h in sys.modules for h in {hubs!r}))"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


@pytest.mark.parametrize("hub,part", [(brain, brain_rules), (brain, brain_log), (brainsplit, brainparse)])
def test_the_hub_re_exports_every_moved_name(hub, part):
    own = [n for n, v in vars(part).items() if getattr(v, "__module__", None) == part.__name__ or
           (n.lstrip("_").isupper() and not hasattr(v, "__module__"))]
    assert own
    assert [n for n in own if getattr(hub, n, None) is not getattr(part, n)] == []
