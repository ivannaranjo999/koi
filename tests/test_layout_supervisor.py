"""Layout of the supervisor split (T-509): supervisor.py is the hub, supervisor_parts/ holds mixins."""

from __future__ import annotations

import ast
import importlib
import subprocess
import sys
from pathlib import Path

import pytest

import koi.supervisor as supervisor_mod
from koi.supervisor import Supervisor

PARTS = Path(supervisor_mod.__file__).parent / "supervisor_parts"
LINE_GUIDE = 400
MIXINS = {
    "scheduling": "SchedulingMixin",
    "state_file": "StateMixin",
    "restart": "RestartMixin",
    "fairness": "FairnessMixin",
}
MOVED = {
    "state_file": "requests_dir state_path pid_path submit_request".split(),
    "restart": "RESTART_WAIT_MIN SMOKE_TIMEOUT _run_smoke _redact".split(),
}


def _mixin(mod: str) -> type:
    return getattr(importlib.import_module(f"koi.supervisor_parts.{mod}"), MIXINS[mod])


def test_every_part_is_a_base_of_supervisor():
    assert {f.stem for f in PARTS.glob("*.py")} == {"__init__", *MIXINS}
    assert set(Supervisor.__bases__) == {_mixin(mod) for mod in MIXINS}


@pytest.mark.parametrize("mod,name", [(m, n) for m, names in MOVED.items() for n in names])
def test_moved_names_are_reexported(mod, name):
    assert getattr(supervisor_mod, name) is getattr(importlib.import_module(f"koi.supervisor_parts.{mod}"), name)


@pytest.mark.parametrize("name", ["RESTART_EXIT", "GONE_REQUESTS", "HEARTBEAT_SECONDS"])
def test_hub_keeps_its_names(name):
    assert hasattr(supervisor_mod, name)


def test_no_two_classes_define_the_same_method():
    seen: dict[str, str] = {}
    for cls in (Supervisor, *map(_mixin, MIXINS)):
        for name in vars(cls):
            if name.startswith("__"):
                continue
            assert name not in seen, f"{name} defined in {seen[name]} and {cls.__name__}"
            seen[name] = cls.__name__


def test_parts_do_not_import_the_hub():
    for f in PARTS.glob("*.py"):
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                names = [n.module or "", *(f"{n.module}.{a.name}" for a in n.names)]
            else:
                continue
            assert "koi.supervisor" not in names, f.name


@pytest.mark.parametrize("mod", MIXINS)
def test_part_imports_alone(mod):
    r = subprocess.run([sys.executable, "-c", f"import sys, koi.supervisor_parts.{mod}; assert 'koi.supervisor' not in sys.modules"],
                       capture_output=True, text=True, env={"PYTHONPATH": str(PARTS.parent.parent)})
    assert r.returncode == 0, r.stderr


def test_files_stay_small():
    for f in (Path(supervisor_mod.__file__), *PARTS.glob("*.py")):
        assert len(f.read_text().splitlines()) <= LINE_GUIDE, f.name
