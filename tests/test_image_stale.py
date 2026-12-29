import subprocess
from types import SimpleNamespace

from koi import agent_images
from koi.runners import docker as docker_runner


def _run_with(stdout, rc=0, calls=None):
    def run(cmd, **kw):
        if calls is not None:
            calls.append(cmd)
        return SimpleNamespace(returncode=rc, stdout=stdout)
    return run


def setup_function(_):
    agent_images._IMAGE_CACHE.clear()
    agent_images._BROWSER_PROBE.clear()


def _docker(inspect, probe_rc=0, calls=None):
    """Fake docker: `image inspect` answers `inspect` (a "code|browser|id" line); `run ... sh -c` answers probe_rc."""
    def run(cmd, **kw):
        if calls is not None:
            calls.append(cmd)
        if cmd[:3] == ["docker", "image", "inspect"]:
            return SimpleNamespace(returncode=0 if inspect is not None else 1, stdout=inspect or "")
        if cmd[:2] == ["docker", "run"]:
            return SimpleNamespace(returncode=probe_rc, stdout="")
        return SimpleNamespace(returncode=0, stdout="")
    return run


def test_current_with_browser():
    st = agent_images.image_state("x", _run_with(f"{docker_runner.agent_image_hash()}|1\n"))
    assert st == {"exists": True, "stale": False, "browser": True, "label_missing": False, "browser_unknown": False, "missing_tools": []}


def test_stale():
    st = agent_images.image_state("x", _run_with("old|0"))
    assert st["exists"] and st["stale"] and not st["browser"] and not st["label_missing"]


def test_labelled_without_browser_never_probes():
    calls = []
    st = agent_images.image_state("x", _docker("old|0|sha256:a", calls=calls))
    assert st["browser"] is False and not st["label_missing"]
    assert not any(c[:2] == ["docker", "run"] for c in calls)


def test_missing_browser_label_with_koi_shot_probes_true():
    calls = []
    st = agent_images.image_state("x", _docker(f"{docker_runner.agent_image_hash()}||sha256:a", probe_rc=0, calls=calls))
    assert st == {"exists": True, "stale": False, "browser": True, "label_missing": True, "browser_unknown": False, "missing_tools": []}
    probe = [c for c in calls if c[:2] == ["docker", "run"]]
    assert probe == [["docker", "run", "--rm", "--entrypoint", "sh", "x", "-c", "command -v koi-shot"]]


def test_missing_browser_label_without_koi_shot_is_false():
    st = agent_images.image_state("x", _docker("old||sha256:b", probe_rc=1))
    assert st == {"exists": True, "stale": True, "browser": False, "label_missing": True, "browser_unknown": False, "missing_tools": []}


def test_probe_is_cached_per_image_id_across_cache_expiry():
    calls = []
    t = [0.0]
    run = _docker("old||sha256:c", probe_rc=0, calls=calls)
    agent_images.image_state("x", run, now=lambda: t[0])
    t[0] = 120.0  # the 60 s state cache expired, the probe answer for this image id stays
    st = agent_images.image_state("x", run, now=lambda: t[0])
    assert st["browser"] is True
    assert len([c for c in calls if c[:2] == ["docker", "run"]]) == 1
    t[0] = 240.0
    assert agent_images.image_state("x", _docker("old||sha256:d", probe_rc=1, calls=calls), now=lambda: t[0])["browser"] is False
    assert len([c for c in calls if c[:2] == ["docker", "run"]]) == 2  # a new image id is probed again


def test_probe_docker_error_is_unknown_and_not_cached_as_an_answer():
    calls = []
    t = [0.0]
    run = _docker("old||sha256:e", probe_rc=125, calls=calls)
    assert agent_images.image_state("x", run, now=lambda: t[0])["browser"] is False
    agent_images.image_state("x", run, now=lambda: t[0] + agent_images.PROBE_RETRY_SECONDS + 1)
    assert len([c for c in calls if c[:2] == ["docker", "run"]]) == 2


def test_probe_timeout_is_false():
    def run(cmd, **kw):
        if cmd[:2] == ["docker", "run"]:
            raise subprocess.TimeoutExpired(cmd, 60)
        return SimpleNamespace(returncode=0, stdout="old||sha256:f")
    st = agent_images.image_state("x", run)
    assert st["browser"] is False and st["browser_unknown"] is True


def test_probe_no_answer_is_retried_only_after_the_retry_window():
    calls = []
    t = [0.0]
    run = _docker("old||sha256:i", probe_rc=125, calls=calls)
    agent_images.image_state("x", run, now=lambda: t[0])
    t[0] = 61.0  # state cache expired, but inside PROBE_RETRY_SECONDS: no new container
    assert agent_images.image_state("x", run, now=lambda: t[0])["browser_unknown"] is True
    assert len([c for c in calls if c[:2] == ["docker", "run"]]) == 1
    t[0] = 301.0
    agent_images.image_state("x", run, now=lambda: t[0])
    assert len([c for c in calls if c[:2] == ["docker", "run"]]) == 2


def test_probe_rc_127_means_no_sh_and_is_a_real_answer():
    calls = []
    st = agent_images.image_state("x", _docker("old||sha256:j", probe_rc=127, calls=calls))
    assert st["browser"] is False and st["browser_unknown"] is False
    agent_images.image_state("x", _docker("old||sha256:j", probe_rc=127, calls=calls), now=lambda: 1000.0)
    assert len([c for c in calls if c[:2] == ["docker", "run"]]) == 1  # cached per image id


def test_old_image_without_browser_label_is_probed_not_false():
    st = agent_images.image_state("x", _docker(f"{docker_runner.agent_image_hash()}||sha256:h", probe_rc=0))
    assert st["browser"] is True and st["label_missing"] is True and st["stale"] is False


def test_missing_image_and_no_docker():
    assert agent_images.image_state("a", _run_with("", rc=1)) == {"exists": False, "stale": False, "browser": False,
                                                        "label_missing": False, "browser_unknown": False, "missing_tools": []}

    def boom(cmd, **kw):
        raise FileNotFoundError("docker")
    assert agent_images.image_state("b", boom)["exists"] is False


def test_doctor_reports_missing_label_as_not_current(monkeypatch, tmp_path):
    from koi import doctor, runner_doctor
    from koi.config import Config

    cfg = Config(name="p", repo=tmp_path, dir=tmp_path)
    monkeypatch.setattr(doctor, "_run", lambda cmd, timeout=20: SimpleNamespace(returncode=0, stdout=""))
    monkeypatch.setattr(runner_doctor, "_claude_version", lambda cmd, timeout=20: "1.0")
    for label, expect_ok in ((f"{docker_runner.agent_image_hash()}|1", True), (f"{docker_runner.agent_image_hash()}||sha256:g", False)):
        monkeypatch.setattr(agent_images, "image_state", lambda image, label=label: lifecycle_state(label))
        (c,) = [c for c in doctor.check_runner(cfg) if c.name == "agent image current"]
        assert c.ok is expect_ok
        if not expect_ok:
            assert c.detail == agent_images.STALE_LABEL_TEXT and "koi.browser" in c.detail


def lifecycle_state(label):
    code, _, rest = label.partition("|")
    browser = rest.partition("|")[0]
    return {"exists": True, "stale": False, "browser": browser == "1", "label_missing": browser == "",
            "browser_unknown": False}


def test_cache():
    calls = []
    t = [0.0]
    run = _run_with("old|1", calls=calls)
    agent_images.image_state("x", run, now=lambda: t[0])
    agent_images.image_state("x", run, now=lambda: t[0] + 30)
    state_calls = lambda: [c for c in calls if "koi.code" in c[4]]  # the koi.tools lookup is a second call
    assert len(state_calls()) == 1
    agent_images.image_state("x", run, now=lambda: t[0] + 61)
    assert len(state_calls()) == 2


def test_build_sets_labels(monkeypatch):
    seen = []
    monkeypatch.setattr(subprocess, "call", lambda cmd: seen.append(cmd) or 0)
    docker_runner.build_image("t", browser=False)
    assert f"koi.code={docker_runner.agent_image_hash()}" in seen[0] and "koi.browser=0" in seen[0]
