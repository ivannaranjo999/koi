"""A stale agent image holds the builder: the image of the test machine and what an earlier test cached must not (T-552)."""

from types import SimpleNamespace

import pytest

from koi import agent_images
from engine_helpers import happy_agent, make_engine


def _start_builder(cfg):
    e = make_engine(cfg, happy_agent)
    e.board.create("A", status="planned", role="builder")
    e.tick()
    return [role for role, _ in e.runner.started]


def test_a_stale_image_of_this_machine_holds_no_builder(cfg, tmp_path, monkeypatch):
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text("#!/bin/sh\necho 'old|1|sha256:a'\n")
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", str(docker.parent), prepend=":")
    assert _start_builder(cfg) == ["builder"]


@pytest.mark.parametrize("turn", [1, 2])  # the second turn would find what the first one left in the cache
def test_a_stale_image_cached_by_an_earlier_test_holds_no_builder(cfg, turn):
    assert _start_builder(cfg) == ["builder"]
    agent_images._IMAGE_CACHE.clear()
    stale = agent_images.image_state(cfg.runner.image, lambda cmd, **kw: SimpleNamespace(returncode=0, stdout="old|1|sha256:a"))
    assert stale["stale"] and "builder" not in _start_builder(cfg)  # it really would wait
