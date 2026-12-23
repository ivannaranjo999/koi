"""Layout of the engine split (T-311): engine.py is the hub, engine_parts/ holds mixins."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

import koi.engine as engine_mod
from koi.engine import Engine

PARTS = Path(engine_mod.__file__).parent / "engine_parts"
LINE_GUIDE = 400
ENGINE_MAX = 500
MIXINS = {
    "housekeeping": "HousekeepingMixin",
    "idle": "IdleMixin",
    "integrate": "IntegrateMixin",
    "releasing": "ReleaseMixin",
    "release_auto": "AutoReleaseMixin",
    "resolver": "ResolverMixin",
    "shipping": "ShippingMixin",
    "hotfix": "HotfixMixin",
    "merge": "MergeMixin",
    "merge_complete": "MergeCompleteMixin",
    "run_start": "RunStartMixin",
    "runs": "RunsMixin",
    "outcomes": "OutcomesMixin",
    "checks": "ChecksMixin",
    "verdicts": "VerdictsMixin",
    "schedule": "ScheduleMixin",
    "models": "ModelsMixin",
    "gate": "GateMixin",
    "merge_lane": "MergeLaneMixin",
    "queue_state": "QueueStateMixin",
    "questions": "QuestionsMixin",
    "deploying": "DeployMixin",
    "remote_fetch": "RemoteFetchMixin",
}
REEXPORTS = (
    "CODING_ROLES RISKS ACTIVE_STATUSES HOLDING_STATUSES INTEGRATE_STATUSES active_statuses holding_statuses "
    "integrate_statuses _norm_path touches_overlap StreamStats parse_stream read_result _coding_roles role_for "
    "_child_priority _coding_complexity _brain_areas _now _tail _pr_body"
).split()


@pytest.mark.parametrize("mod,cls", MIXINS.items())
def test_mixin_module_and_base(mod, cls):
    assert (PARTS / f"{mod}.py").is_file()
    m = importlib.import_module(f"koi.engine_parts.{mod}")
    assert issubclass(Engine, getattr(m, cls))


@pytest.mark.parametrize("name", REEXPORTS)
def test_names_importable_from_engine(name):
    assert hasattr(engine_mod, name)


def test_common_exists():
    assert (PARTS / "common.py").is_file()


def test_parts_stay_small():
    for f in PARTS.glob("*.py"):
        assert len(f.read_text().splitlines()) <= LINE_GUIDE, f.name


def test_mixins_do_not_import_engine():
    for f in PARTS.glob("*.py"):
        assert "koi.engine import" not in f.read_text() and "from koi import engine" not in f.read_text()


def test_no_two_mixins_define_the_same_method():
    seen: dict[str, str] = {}
    for mod, cls in MIXINS.items():
        m = importlib.import_module(f"koi.engine_parts.{mod}")
        for name in vars(getattr(m, cls)):
            if name.startswith("__"):
                continue
            assert name not in seen, f"{name} defined in {seen[name]} and {mod}"
            seen[name] = mod


def test_engine_hub_stays_small():
    assert len(Path(engine_mod.__file__).read_text().splitlines()) <= ENGINE_MAX
