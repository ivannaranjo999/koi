"""T-485: the big sample project for the at-a-glance look builds and `koi status` runs on it."""
import os
import re
from pathlib import Path

from koi import cli, queue, speed, usage
from koi.board import Board
from koi.store import Store

import glance_sample


def test_sample_builds_and_status_runs(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "home"))
    cfg = glance_sample.build(tmp_path / "home", repo)
    tickets = Board.for_config(cfg).tickets()
    assert len([t for t in tickets if t.status != "done"]) == 60
    raw = Store(cfg.db_path).get("sample_usage")
    assert "Current session: 36%" in raw
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: raw)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: os.getpid())
    monkeypatch.chdir(repo)
    assert not cli.main(["-p", cfg.name, "--no-input", "status"])
    out = capsys.readouterr().out
    assert "+23  slow" in out and "you 3, paused 4" in out


def _doc() -> str:
    docs = Path(__file__).parents[1] / "docs"
    return "".join((docs / name).read_text() for name in ("glance.md", "glance-more.md"))


def test_glance_page_has_a_word_for_every_reason_and_cause():
    doc = _doc()
    missing = [code for code in [*queue.CODES, *speed.CAUSE_LABEL] if f"| `{code}` |" not in doc]
    assert not missing


def test_glance_mockups_fit_their_width():
    blocks = re.findall(r"```text w(\d+)\n(.*?)```", _doc(), re.S)
    assert len(blocks) >= 20
    for width, body in blocks:
        assert not [ln for ln in body.splitlines() if len(ln) > int(width)], body
