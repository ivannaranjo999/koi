import subprocess
import json

from koi import __version__, cli, dashboard, parity, paths, supervisor


def _state(tmp_path, monkeypatch, **kw):
    f = tmp_path / "state.json"
    f.write_text(json.dumps({"version": kw.get("version", __version__), **({"code_hash": kw["code"]} if "code" in kw else {}),
                             "supervisor": {"running": kw.get("running", True)}}))
    monkeypatch.setattr(paths, "state_json", lambda: f)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 123)


def _setup(monkeypatch, dash=None):
    monkeypatch.setattr(dashboard, "code_hash", lambda: "ref0000000000000")
    monkeypatch.setattr(dashboard, "container_info", lambda: dash)


def test_all_ok(tmp_path, monkeypatch):
    _setup(monkeypatch, ("ref0000000000000", ""))
    _state(tmp_path, monkeypatch, code="ref0000000000000")
    (c,) = parity.runtime_checks(None)
    assert c.ok and not c.required and "supervisor ok" in c.detail and "dashboard ok" in c.detail


def test_old_state_without_code_hash_compares_version(tmp_path, monkeypatch):
    _setup(monkeypatch)
    _state(tmp_path, monkeypatch)
    assert parity.runtime_checks(None)[0].ok
    _state(tmp_path, monkeypatch, version="0.0.1")
    assert not parity.runtime_checks(None)[0].ok


def test_mismatch_and_skips(tmp_path, monkeypatch):
    _setup(monkeypatch, ("old0000000000000", ""))
    _state(tmp_path, monkeypatch, code="bad0000000000000")
    (c,) = parity.runtime_checks(None)
    assert not c.ok and "supervisor" in c.detail and "dashboard old00000" in c.detail and "koi down" in c.fix
    _setup(monkeypatch)  # no container, supervisor stopped -> skipped
    _state(tmp_path, monkeypatch, running=False)
    (c,) = parity.runtime_checks(None)
    assert c.ok and "supervisor skipped (not running)" in c.detail
    assert "dashboard skipped (no running container)" in c.detail


def test_mismatch_becomes_health_alert(tmp_path, monkeypatch):
    from koi import autoideas
    _setup(monkeypatch, ("old0000000000000", ""))
    _state(tmp_path, monkeypatch, running=False)
    alerts = autoideas.health_alerts(None, checks=parity.runtime_checks(None))
    assert alerts[0]["key"] == "health:runtime parity"


def test_supervisor_state_has_code_hash(cfg, monkeypatch):
    from engine_helpers import make_engine
    monkeypatch.setattr(dashboard, "code_hash", lambda: "ref0000000000000")
    sup = supervisor.Supervisor.solo(make_engine(cfg, {}))
    sup.sub_budget = None
    sup.write_state()
    assert json.loads(paths.state_json().read_text())["code_hash"] == "ref0000000000000"


def test_schedule_health_scan(cfg):
    import datetime as dt

    from engine_helpers import make_engine
    eng = make_engine(cfg, {})
    eng.schedule_health_scan()
    t = dt.datetime.fromisoformat(eng.store.get("health_scan_t"))
    left = 3600 - (dt.datetime.now(dt.timezone.utc) - t).total_seconds()
    assert 290 <= left <= 300


def test_doctor_run_checks_has_parity(cfg, monkeypatch):
    from koi import doctor
    monkeypatch.setattr(doctor, "check_runner", lambda c: [])  # the other checks are not under test
    monkeypatch.setattr(parity, "runtime_checks", lambda c=None: [doctor.Check("runtime parity", True, "x", required=False)])
    assert any(c.name == "runtime parity" for c in doctor.run_checks(cfg))


def test_empty_code_hash_is_version_only(tmp_path, monkeypatch):
    _setup(monkeypatch)
    _state(tmp_path, monkeypatch, code="")
    assert parity.runtime_checks(None)[0].ok


def test_scan_health_files_bug_ticket_on_mismatch(cfg, monkeypatch):
    from engine_helpers import make_engine
    cfg.auto_ideas.koi_project = True
    _setup(monkeypatch, ("old0000000000000", ""))
    eng = make_engine(cfg, {})
    filed = []
    monkeypatch.setattr(eng, "file_ideas", lambda fs: filed.extend(fs))
    monkeypatch.setattr("koi.doctor.run_checks", lambda c: parity.runtime_checks(c))
    eng._scan_health()
    assert any("runtime parity" in json.dumps(f, default=str) for f in filed)


def test_release_and_self_update_schedule_scan(cfg, monkeypatch):
    from engine_helpers import make_engine
    eng = make_engine(cfg, {})
    sup = supervisor.Supervisor.solo(eng)
    calls = []
    monkeypatch.setattr(eng, "schedule_health_scan", lambda: calls.append(1))
    eng.self_updated = True
    monkeypatch.setattr(sup, "_checkout_head", lambda u: "h")
    monkeypatch.setattr(sup, "smoke_check", lambda: (True, ""))
    monkeypatch.setattr(supervisor.lifecycle, "read_install", lambda: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 0, "stderr": ""})())
    sup.maybe_restart()
    assert calls == [1] and sup.restart_requested


def test_release_calls_schedule(cfg, monkeypatch):
    from engine_helpers import make_engine
    from test_release import _commit
    _commit(cfg.repo, {"CHANGELOG.md": "# Changelog\n\n## Unreleased\n\n- Fix f\n"}, "T-1: f")
    eng = make_engine(cfg, {})
    calls = []
    monkeypatch.setattr(eng, "schedule_health_scan", lambda: calls.append(1))
    eng.release()
    assert calls == [1]
