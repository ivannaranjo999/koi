"""The pip and npm downloads the runs of a project share (T-154)."""
from __future__ import annotations

import datetime as dt
import os
import subprocess

import pytest

from koi import config, jobs, package_cache, paths, run_folders
from koi.config import RunnerConfig
from koi.runners import RunSpec
from koi.runners import docker as docker_mod
from koi.runners import local as local_mod
from engine_helpers import happy_agent, make_engine


def put(root, rel, size, age):
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x" * size)
    os.utime(f, (1_000_000 - age, 1_000_000 - age))
    return f


def spec(tmp_path, cache):
    for d in ("ctx", "out", "home", "repo"):
        (tmp_path / d).mkdir(exist_ok=True)
    return RunSpec(1, "T-1", "programmer", "sonnet", tmp_path, ["Read"], 5, package_cache=cache)


def test_each_project_has_its_own_folder(cfg):
    root = package_cache.for_run(cfg)
    assert root == str(paths.package_cache_dir(cfg.name)) and sorted(os.listdir(root)) == ["npm", "pip"]
    cfg.name = "other"
    assert package_cache.for_run(cfg) != root


def test_off_or_not_writable_means_no_cache(cfg):
    cfg.runner.package_cache_gb = 0
    assert package_cache.for_run(cfg) is None
    cfg.runner.package_cache_gb = 5
    root = paths.package_cache_dir(cfg.name)
    root.parent.mkdir(parents=True, exist_ok=True)
    root.write_text("in the way")
    assert package_cache.for_run(cfg) is None


@pytest.mark.parametrize("cache", ["/host/cache", None])
def test_docker_run_mounts_it(tmp_path, monkeypatch, cache):
    calls = []
    monkeypatch.setattr(docker_mod.subprocess, "run",
                        lambda args, **kw: calls.append(args) or subprocess.CompletedProcess(args, 0, "", ""))
    docker_mod.DockerRunner(RunnerConfig()).start(spec(tmp_path, cache))
    args = calls[0]
    for part in ("/host/cache:/koi-packages", "PIP_CACHE_DIR=/koi-packages/pip", "npm_config_cache=/koi-packages/npm"):
        assert (part in args) == bool(cache)


def test_local_run_gets_the_same_folder(tmp_path, monkeypatch):
    seen = {}

    def popen(cmd, env, **kw):
        seen.update(env)
        return type("P", (), {"pid": 1})()

    monkeypatch.setattr(local_mod.subprocess, "Popen", popen)
    local_mod.LocalRunner().start(spec(tmp_path, "/host/cache"))
    assert seen["PIP_CACHE_DIR"] == "/host/cache/pip" and seen["npm_config_cache"] == "/host/cache/npm"


def test_trim_deletes_what_was_unused_for_longest(tmp_path):
    old, mid, new = (put(tmp_path, f"pip/{n}", 100, age) for n, age in (("old", 300), ("mid", 200), ("new", 100)))
    assert package_cache.trim(tmp_path, 300) == 0
    assert package_cache.trim(tmp_path, 250) == 100
    assert not old.exists() and mid.exists() and new.exists()


def test_trim_never_leaves_half_an_npx_package(tmp_path):
    a, b = put(tmp_path, "npm/_npx/h1/node_modules/a.js", 100, 900), put(tmp_path, "npm/_npx/h1/package.json", 100, 10)
    other = put(tmp_path, "npm/_cacache/c", 100, 500)
    package_cache.trim(tmp_path, 200)
    assert a.exists() and b.exists() and not other.exists()  # one fresh file keeps the whole package
    package_cache.trim(tmp_path, 100)
    assert not (tmp_path / "npm/_npx/h1").exists()


def test_trim_does_not_follow_links(tmp_path):
    mine = put(tmp_path, "outside/keep", 100, 10)
    root = tmp_path / "cache"
    put(root, "pip/x", 10, 10)
    (root / "pip" / "link").symlink_to(mine.parent)
    (root / "pip" / "file").symlink_to(mine)
    package_cache.trim(root, 0)
    assert mine.exists() and not (root / "pip" / "x").exists()


def test_daily_cleanup_trims(cfg):
    engine = make_engine(cfg, happy_agent)
    root = paths.package_cache_dir(engine.cfg.name)
    f = put(root, "pip/x", 2048, 10)
    later = jobs.utcnow() + dt.timedelta(minutes=30)
    assert "package cache" not in run_folders.job(engine.cfg, later) and f.exists()
    engine.cfg.runner.package_cache_gb = 0
    assert run_folders.job(engine.cfg, later).endswith("package cache: freed 2 KB")
    assert not f.exists()


@pytest.mark.parametrize("bad", ["-1", "true", "lots", ".inf"])
def test_bad_size_is_refused(cfg, bad):
    path = paths.project_config("bad")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"project:\n  repo: {cfg.repo}\nrunner:\n  package_cache_gb: {bad}\n")
    with pytest.raises(ValueError, match="package_cache_gb"):
        config.load("bad")


def test_a_started_run_uses_the_cache(cfg):
    seen = []

    def agent(role, spec):
        seen.append(spec.package_cache)
        happy_agent(role, spec)

    engine = make_engine(cfg, agent)
    engine.board.create("a feature", status="planned")
    engine.tick()
    assert seen[0] == str(paths.package_cache_dir(cfg.name))
