"""`koi release` from another process tells the running supervisor to restart on the new tag (T-137)."""

import json
import types

import pytest

from koi import cli, paths, supervisor as sup_mod
from koi.supervisor import Supervisor


class FakeEngine:
    def __init__(self, self_update=True, ready=True, release_ret="0.3.0"):
        self.cfg = types.SimpleNamespace(
            name="p", git=types.SimpleNamespace(self_update=self_update, work_branch="dev", release_branch="main"))
        self.ready, self.self_updated, self.release_ret = ready, False, release_ret
        self.tags = []

    def self_update_ready(self, tag):
        self.tags.append(tag)
        return self.ready

    def release(self, version=None, by=""):
        self.self_updated = self.ready  # what Engine does after its own release
        return self.release_ret


def _sup(engine):
    s = Supervisor.__new__(Supervisor)
    s.engines = {"p": engine}
    return s


def test_self_update_request_flags_engine():
    e = FakeEngine()
    assert "will restart on v0.3.0" in _sup(e).handle_request({"type": "self_update", "project": "p", "tag": "v0.3.0"})
    assert e.self_updated and e.tags == ["v0.3.0"]


def test_self_update_request_refused_when_off_or_checkout_differs():
    e = FakeEngine(self_update=False)
    assert "off" in _sup(e).handle_request({"type": "self_update", "project": "p", "tag": "v0.3.0"})
    assert not e.self_updated
    e = FakeEngine(ready=False)
    assert "not restarting" in _sup(e).handle_request({"type": "self_update", "project": "p", "tag": "v0.3.0"})
    assert not e.self_updated


def test_dashboard_release_request_flags_restart():
    e = FakeEngine()
    assert _sup(e).handle_request({"type": "release", "project": "p"}) == "p: released v0.3.0"
    assert e.self_updated


def _cli(monkeypatch, home, *, alive, ready, self_update=True, text="released v0.3.0"):
    e = FakeEngine(self_update=self_update, ready=ready)
    e.release_text = lambda version=None, by="": text
    cfg = e.cfg
    cfg.db_path = home / "x.db"
    cfg.telegram = types.SimpleNamespace(chat_ids=[])
    monkeypatch.setattr(cli, "_cfg_ask", lambda args: cfg)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 123 if alive else None)
    import koi.engine as engine_mod
    import koi.store as store_mod
    monkeypatch.setattr(store_mod, "Store", lambda p: object())
    monkeypatch.setattr(engine_mod, "Engine", lambda *a, **k: e)
    e.self_updated = ready
    return cli.cmd_release(types.SimpleNamespace(version=None))


def _requests():
    d = sup_mod.requests_dir()
    return [json.loads(p.read_text()) for p in d.glob("*.json")] if d.exists() else []


@pytest.fixture(autouse=True)
def _koi_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi"))


def test_cli_release_queues_self_update(monkeypatch, tmp_path, capsys):
    assert _cli(monkeypatch, tmp_path, alive=True, ready=True) == 0
    assert "koi will restart on v0.3.0 in a few seconds" in capsys.readouterr().out
    assert _requests() == [{"type": "self_update", "project": "p", "tag": "v0.3.0"}]


def test_cli_release_no_request_without_supervisor_or_match(monkeypatch, tmp_path, capsys):
    assert _cli(monkeypatch, tmp_path, alive=False, ready=True) == 0
    assert _cli(monkeypatch, tmp_path, alive=True, ready=True, self_update=False) == 0
    assert _requests() == []
    assert _cli(monkeypatch, tmp_path, alive=True, ready=False) == 0
    assert "did not restart" in capsys.readouterr().out
    assert _requests() == []
