"""The agent image during a usage pause (T-154): all Docker and registry calls are faked."""
from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import pytest

from koi import agent_images, image_refresh, jobs, tool_update
from koi.runners import docker as docker_runner
from engine_helpers import happy_agent, make_engine

IMAGE, AHEAD, BASE = "koi-agent:latest", "koi-agent:latest-tools", image_refresh.base_name()


class Docker:
    """Images as {tag: {id, layers, versions, labels}}; a pull brings `newest`, a build starts from the local base."""

    def __init__(self, newest="base1", pull=0, build=0, starts=True, code=None):
        self.calls, self.newest, self.pull, self.build, self.starts = [], newest, pull, build, starts
        labels = {"koi.code": code or docker_runner.agent_image_hash(), "koi.browser": "1", "koi.tools": "claude"}
        self.images = {BASE: {"id": "base1", "layers": ["base1"]},
                       IMAGE: {"id": "old", "layers": ["base1", "x"], "versions": {"claude": "2.1.355"}, "labels": labels}}
        self.gone = {}

    def find(self, ref):
        return self.images.get(ref) or next((i for i in [*self.images.values(), *self.gone.values()] if i["id"] == ref), None)

    def tag(self, name, image):
        if name in self.images:
            self.gone[self.images[name]["id"]] = self.images[name]
        self.images[name] = image

    def builds(self):
        return [c for c in self.calls if c[1] == "build"]

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        out = lambda code=0, text="", err="": SimpleNamespace(returncode=code, stdout=text, stderr=err)
        if cmd[1] == "pull":
            if not self.pull and self.images[BASE]["id"] != self.newest:
                self.tag(BASE, {"id": self.newest, "layers": [self.newest]})
            return out(self.pull, err="no route to host")
        if cmd[1:3] == ["image", "inspect"]:
            fmt, img = cmd[4], self.find(cmd[5])
            if img is None:
                return out(1)
            labels = img.get("labels", {})
            if "Layers" in fmt:
                return out(0, json.dumps(img["layers"]))
            if "RepoTags" in fmt:
                return out(0, f"{img['id']}|{sum(i is img for i in self.images.values())}")
            if "|" in fmt:
                return out(0, f"{labels.get('koi.code', '')}|{labels.get('koi.browser', '')}|{img['id']}")
            return out(0, labels.get(fmt.split('"')[1], ""))
        if cmd[1] == "build":
            if self.build:
                return out(self.build, err="E: boom")
            version = next(a.split("=")[1] for a in cmd if a.startswith("CLAUDE_CODE_VERSION="))
            labels = dict(a.split("=", 1) for f, a in zip(cmd, cmd[1:]) if f == "--label")
            self.tag(cmd[cmd.index("-t") + 1], {"id": f"new-{version}", "layers": [*self.images[BASE]["layers"], "y"],
                                                "versions": {"claude": version if self.starts else None}, "labels": labels})
        elif cmd[1] == "tag":
            self.tag(cmd[3], self.images[cmd[2]])
        elif cmd[1] == "rmi":
            self.images.pop(cmd[2], None)
        elif "--version" in cmd:
            v = self.find(cmd[-2])["versions"]["claude"]
            return out(0, f"{v} (Claude Code)") if v else out(127, err="not found")
        elif cmd[1] == "run":
            raise AssertionError(f"no prompt during a pause: {cmd}")
        return out()


@pytest.fixture(autouse=True)
def _enabled(cfg):
    agent_images._IMAGE_CACHE.clear()
    cfg.jobs.disabled = []


def go(cfg, docker, claude="2.1.355", **kw):
    return image_refresh.refresh(cfg, run=docker, fetch=lambda tool: claude, **kw)


def test_current_image_is_left_alone(cfg):
    d = Docker()
    assert go(cfg, d) == f"base {BASE} is current"
    assert not d.builds()


@pytest.mark.parametrize("versions", ["latest", "pinned"])
def test_updated_base_rebuilds_with_the_same_tools(cfg, versions, monkeypatch):
    monkeypatch.setattr(image_refresh.image_tools, "pinned", lambda image: versions == "pinned")
    cfg.runner.tool_versions = versions
    d = Docker(newest="base2")
    assert go(cfg, d) == f"rebuilt on the updated {BASE}"
    assert d.images[IMAGE]["layers"][0] == "base2" and d.images[IMAGE]["versions"] == {"claude": "2.1.355"}
    assert AHEAD not in d.images
    assert ["docker", "rmi", "old"] in d.calls and ["docker", "rmi", "base1"] in d.calls
    assert go(cfg, d) == f"base {BASE} is current" and len(d.builds()) == 1


@pytest.mark.parametrize("broken", [{"build": 1}, {"starts": False}])
def test_bad_rebuild_keeps_the_old_image(cfg, broken):
    d = Docker(newest="base2", **broken)
    with pytest.raises(RuntimeError, match="old image kept"):
        go(cfg, d)
    assert d.images[IMAGE]["id"] == "old"


def test_stale_image_is_left_to_its_own_job(cfg):
    d = Docker(newest="base2", code="older")
    assert "image_rebuild" in go(cfg, d)
    assert not d.builds()


def test_no_network_is_tried_again_later(cfg):
    with pytest.raises(jobs.Later, match="could not pull") as e:
        go(cfg, Docker(pull=1))
    assert e.value.hours == image_refresh.RETRY_HOURS


def test_due_tool_update_is_built_ahead_but_not_used(cfg):
    d = Docker()
    assert go(cfg, d, "2.1.400").endswith("claude 2.1.400 built ahead for tool_update")
    assert d.images[IMAGE]["id"] == "old" and d.images[AHEAD]["versions"] == {"claude": "2.1.400"}


def test_tool_update_later_runs_the_very_same_build(cfg, monkeypatch):
    """Only an identical command line takes its steps from Docker's cache."""
    d = Docker()
    go(cfg, d, "2.1.400")
    monkeypatch.setattr(tool_update.tool_smoke, "check", lambda *a: "ok")
    tool_update.build_and_swap(cfg, IMAGE, ["claude"], {"claude": "2.1.400"}, jobs.utcnow(), d, lambda *a: "ok")
    first, second = d.builds()
    assert first == second and d.images[IMAGE]["versions"] == {"claude": "2.1.400"} and AHEAD not in d.images


@pytest.mark.parametrize("why", ["pinned", "job off", "updated lately", "no time"])
def test_nothing_is_built_ahead_when(cfg, why):
    kw = {}
    if why == "pinned":
        cfg.runner.tool_versions = "pinned"
    elif why == "job off":
        cfg.jobs.disabled = ["tool_update"]
    elif why == "updated lately":
        tool_update._record(cfg, {"claude": "2.1.355"})
    else:
        kw["deadline"] = jobs.utcnow() + dt.timedelta(minutes=2)
    d = Docker()
    assert go(cfg, d, "2.1.400", **kw) == f"base {BASE} is current"
    assert not d.builds()


def test_failed_build_ahead_is_only_named(cfg):
    assert "could not build claude 2.1.400 ahead" in go(cfg, Docker(build=1), "2.1.400")


def test_foreign_image_and_local_runner_are_never_touched(cfg):
    d = Docker()
    d.images[IMAGE]["labels"] = {}
    assert "not built by koi" in go(cfg, d)
    cfg.runner.kind = "local"
    d.calls.clear()
    assert "nothing to do" in go(cfg, d) and not d.calls


def test_layers():
    assert image_refresh.built_on(["a", "b", "c"], ["a", "b"])
    assert not image_refresh.built_on(["a", "c"], ["a", "b"]) and not image_refresh.built_on(["a"], [])


def test_job_runs_only_while_koi_waits_for_tokens(cfg, monkeypatch):
    engine = make_engine(cfg, happy_agent)
    engine.cfg.jobs.disabled = []
    job, now = jobs.REGISTRY["image_refresh"], jobs.utcnow()
    assert job.alongside and not job.tokens
    assert not jobs.due(engine, job, now)
    monkeypatch.setattr(engine, "usage_paused", lambda: True)
    assert jobs.due(engine, job, now)
    jobs._save(engine, job.name, {"last_run": jobs._iso(now)})
    assert not jobs.due(engine, job, now + dt.timedelta(hours=23)) and jobs.due(engine, job, now + dt.timedelta(hours=25))
