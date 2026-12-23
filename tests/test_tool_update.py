"""The weekly update of the agent CLIs in the agent image (T-434): all Docker and registry calls are faked."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from koi import agent_images, image_tools, jobs, tool_smoke, tool_update, tool_versions

IMAGE = "koi-agent:latest"


class Docker:
    """A tiny Docker: images with labels and CLI versions; `docker build` installs what the build arguments say."""

    def __init__(self, versions, answers=None, build=0, tools=None):
        self.images = {IMAGE: {"id": "sha-old", "versions": dict(versions), "labels": {
            "koi.code": "abc", "koi.browser": "1", "koi.tools": tools or ",".join(versions)}}}
        self.build, self.answers, self.calls, self.prompts, self.untagged = build, answers or {}, [], [], []

    def find(self, ref):
        return self.images.get(ref) or next((i for i in [*self.images.values(), *self.untagged] if i["id"] == ref), None)

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        out = lambda code=0, text="", err="": SimpleNamespace(returncode=code, stdout=text, stderr=err)
        if cmd[1] == "info":
            return out()
        if cmd[1:3] == ["image", "inspect"]:
            fmt, img = cmd[4], self.find(cmd[5])
            if img is None:
                return out(1)
            if "RepoTags" in fmt:
                return out(0, f"{img['id']}|{sum(i is img for i in self.images.values())}")
            if "|" in fmt:
                return out(0, f"{img['labels']['koi.code']}|{img['labels'].get('koi.browser', '')}|{img['id']}")
            return out(0, img["labels"].get(fmt.split('"')[1], ""))
        if cmd[1] == "build":
            if self.build:
                return out(self.build, err="npm ERR! boom")
            args = dict(a.split("=", 1) for f, a in zip(cmd, cmd[1:]) if f == "--build-arg")
            labels = dict(a.split("=", 1) for f, a in zip(cmd, cmd[1:]) if f == "--label")
            self.images[cmd[cmd.index("-t") + 1]] = {"id": "sha-new", "labels": labels, "versions": {
                t: args[p.build_arg] for t, p in tool_versions.PACKAGES.items() if p.build_arg in args}}
            return out()
        if cmd[1] == "tag":
            self.untagged.append(self.images[cmd[3]])  # as in Docker: the old image stays, without this tag
            self.images[cmd[3]] = self.images.get(cmd[2], self.images[cmd[3]])
        elif cmd[1] == "rmi":
            self.images.pop(cmd[2], None)
        elif "--version" in cmd:
            v = self.find(cmd[-2])["versions"].get(cmd[4])
            return out(0, f"{v} (tool)") if v else out(127, err="not found")
        elif cmd[1] == "run":
            return self.prompt(cmd, out)
        return out()

    def prompt(self, cmd, out):
        work = Path(cmd[cmd.index("-v") + 1].split(":")[0])
        script = (work / "ctx" / "run.sh").read_text()
        model = script.split("--model ")[1].split()[0] if "--model " in script else ""
        self.prompts.append((model, cmd))
        reply = self.answers.get(model, "ok")
        if reply == "ok" and "codex exec" in script:
            events = [{"type": "item.completed", "item": {"type": "agent_message", "text": "ok"}}, {"type": "turn.completed"}]
        elif reply == "ok":
            events = [{"type": "system", "model": model}, {"type": "assistant", "message": {"model": f"claude-{model}-9"}},
                      {"type": "result", "subtype": "success", "result": "ok"}]
        else:
            events = [{"type": "result", "is_error": True, "result": reply,
                       "api_error_status": 429 if reply == "limit" else 404}]
        (work / "out" / "stream.jsonl").write_text("\n".join(map(json.dumps, events)))
        return out(0 if reply == "ok" else 1)


@pytest.fixture(autouse=True)
def _clear():
    agent_images._IMAGE_CACHE.clear()


def go(cfg, docker, **latest):
    return tool_update.update(cfg, run=docker, fetch=latest.get)


def test_newer_version_is_built_checked_and_swapped_in(cfg):
    d = Docker({"claude": "2.1.355"})
    cfg.secrets = {"CLAUDE_CODE_OAUTH_TOKEN": "s3cret-token"}
    out = go(cfg, d, claude="2.1.400")
    assert out == ("claude 2.1.355 -> 2.1.400 (haiku ran claude-haiku-9; sonnet ran claude-sonnet-9; opus ran claude-opus-9)")
    assert [m for m, _ in d.prompts] == ["haiku", "sonnet", "opus"]  # cheapest first
    assert all(f"{IMAGE}-tools" in c for _, c in d.prompts)  # the check runs on the new image, not on the one in use
    assert not any("s3cret-token" in part for c in d.calls for part in c)
    assert list(d.images) == [IMAGE] and d.images[IMAGE]["id"] == "sha-new"
    assert ["docker", "rmi", "sha-old"] in d.calls  # no unused image stays behind, and never by force
    assert tool_versions.parse_label(d.images[IMAGE]["labels"][tool_versions.LABEL]) == {"claude": "2.1.400"}
    assert tool_update.failures(cfg) == []


def test_old_image_with_another_tag_is_kept(cfg):
    d = Docker({"claude": "2.1.355"})
    d.images["mine:1"] = d.images[IMAGE]
    go(cfg, d, claude="2.1.400")
    assert d.images["mine:1"]["id"] == "sha-old" and ["docker", "rmi", "sha-old"] not in d.calls


def test_current_image_builds_nothing_and_clears_the_failure(cfg):
    d = Docker({"claude": "2.1.355"}, build=1)
    with pytest.raises(RuntimeError):
        go(cfg, d, claude="2.1.400")
    assert tool_update.failures(cfg)
    d = Docker({"claude": "2.1.400"})
    assert go(cfg, d, claude="2.1.400") == "up to date (claude 2.1.400)"
    assert not any(c[1] == "build" for c in d.calls) and tool_update.failures(cfg) == []
    assert go(cfg, d, claude="2.1.399").startswith("up to date")  # never back to an older version


@pytest.mark.parametrize("answers,build,why", [
    ({"sonnet": "model not found"}, 0, "claude with model sonnet: model not found"), ({}, 1, "npm ERR! boom")])
def test_failure_keeps_the_image_and_needs_you(cfg, answers, build, why):
    d = Docker({"claude": "2.1.355"}, answers=answers, build=build)
    with pytest.raises(RuntimeError, match="old image kept"):
        go(cfg, d, claude="2.1.400")
    assert d.images == {IMAGE: d.images[IMAGE]} and d.images[IMAGE]["id"] == "sha-old"
    item, = tool_update.failures(cfg)
    assert why in item["what"] and "2.1.355 -> 2.1.400" in item["what"] and item["how"] == "koi job run tool_update"
    tool_update.dismiss(cfg)
    assert tool_update.failures(cfg) == []
    with pytest.raises(KeyError):
        tool_update.dismiss(cfg)


def test_wrong_version_in_the_new_image_fails(cfg, monkeypatch):
    d = Docker({"claude": "2.1.355"})
    with pytest.raises(tool_smoke.SmokeError, match="not 2.1.401"):
        tool_smoke.check(cfg, IMAGE, {"claude": "2.1.401"}, d)


def test_failure_of_another_project_is_not_repeated(cfg):
    d = Docker({"claude": "2.1.355"}, build=1)
    with pytest.raises(RuntimeError):
        go(cfg, d, claude="2.1.400")
    cfg.name = "other"
    n = len(d.calls)
    assert "already failed" in go(cfg, d, claude="2.1.400") and tool_update.failures(cfg) == []
    assert not any(c[1] == "build" for c in d.calls[n:])
    with pytest.raises(RuntimeError):  # a newer release is a new try
        go(cfg, d, claude="2.1.401")


def test_usage_limit_network_and_missing_image_postpone(cfg):
    d = Docker({"claude": "2.1.355"}, answers={"haiku": "limit"})
    with pytest.raises(jobs.Later, match="usage limit"):
        go(cfg, d, claude="2.1.400")
    assert d.images[IMAGE]["id"] == "sha-old" and tool_update.failures(cfg) == []
    with pytest.raises(jobs.Later, match="registry"):
        go(cfg, d)
    d.images.clear()
    with pytest.raises(jobs.Later, match="not built"):
        go(cfg, d, claude="2.1.400")


def test_api_billing_skips_prompts_unless_allowed(cfg):
    cfg.billing.mode = "api"
    d = Docker({"claude": "2.1.355"})
    assert "prompts skipped" in go(cfg, d, claude="2.1.400") and d.prompts == []
    cfg.runner.tool_check_paid = True
    d = Docker({"claude": "2.1.355"})
    go(cfg, d, claude="2.1.400")
    assert len(d.prompts) == 3


def test_codex_is_updated_like_claude(cfg):
    cfg.tool, cfg.runner.tool_check_paid = "codex", True
    cfg.workflow.stages[0].tool = "claude"
    d = Docker({"claude": "2.1.400", "codex": "0.50.0"})
    out = go(cfg, d, claude="2.1.400", codex="0.60.1")
    assert out.startswith("codex 0.50.0 -> 0.60.1 (") and "codex default model ran answered" in out
    assert d.images[IMAGE]["versions"] == {"claude": "2.1.400", "codex": "0.60.1"}


def test_pinned_local_and_foreign_images_are_left_alone(cfg, monkeypatch):
    d = Docker({"claude": "2.1.355"})
    d.images[IMAGE]["labels"]["koi.code"] = ""
    assert "not built by koi" in go(cfg, d, claude="2.1.400")
    cfg.runner.tool_versions = "pinned"
    assert "pinned" in go(cfg, d, claude="2.1.400")
    cfg.runner.tool_versions = "latest"
    other = SimpleNamespace(runner=SimpleNamespace(image=IMAGE, tool_versions="pinned"))
    monkeypatch.setattr(image_tools, "load_configs", lambda: [other])  # projects share the image
    assert "pinned" in go(cfg, d, claude="2.1.400")
    cfg.runner.kind = "local"
    assert "nothing to do" in go(cfg, d, claude="2.1.400")


def test_slow_prompt_removes_its_container(cfg):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[1] == "run":
            raise subprocess.TimeoutExpired(cmd, 1)
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    with pytest.raises(tool_smoke.SmokeError, match="no answer"):
        tool_smoke.ask(cfg, IMAGE, "claude", "haiku", run)
    assert calls[1] == ["docker", "rm", "-f", calls[0][calls[0].index("--name") + 1]]


def test_rebuilds_keep_the_updated_versions(cfg, monkeypatch):
    def rebuilt(version):
        d, built = Docker({"claude": version}), []
        d.images[IMAGE]["labels"][tool_versions.LABEL] = f"claude={version}"
        agent_images._IMAGE_CACHE.clear()
        agent_images.rebuild_stale_image(IMAGE, d, lambda tag, browser, **kw: built.append(kw) or 0)
        agent_images.rebuild_agent_images(d, lambda tag, **kw: built.append(kw) or 0, lambda m: None)
        return [b.get("versions") for b in built]
    assert rebuilt("99.0.0") == [{"claude": "99.0.0"}] * 2
    assert rebuilt("1.0.0") == [None] * 2  # koi ships a newer one by now
    monkeypatch.setattr(image_tools, "pinned", lambda image: True)
    assert rebuilt("99.0.0") == [None] * 2


def test_builds_do_not_wait_for_each_other(cfg):
    with agent_images.BUILD_LOCK:
        with pytest.raises(jobs.Later) as e:
            go(cfg, Docker({"claude": "2.1.355"}), claude="2.1.400")
        assert e.value.hours == 1
        assert "another image build" in agent_images.rebuild_stale_image(IMAGE, Docker({"claude": "2.1.355"}), None)


def test_job_is_weekly_beside_agents_and_not_while_paused(cfg):
    job = jobs.REGISTRY["tool_update"]
    assert (job.when, job.every_hours, job.alongside, job.tokens) == ("every", 168, True, True)
    assert dt.timedelta(hours=tool_update.RETRY_HOURS) < dt.timedelta(hours=job.every_hours)
