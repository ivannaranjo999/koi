"""`koi system issues sync` and the doctor issues check (T-225)."""
import argparse

from koi import cli, doctor
from koi.issues import setup
from test_issue_mirror import FakeProvider


def _args():
    return argparse.Namespace(project=None, action="sync")


def _use(cfg, monkeypatch):
    monkeypatch.setattr(cli, "_cfg", lambda a: cfg)


def test_sync_off(cfg, monkeypatch, capsys):
    _use(cfg, monkeypatch)
    assert cli.cmd_issues(_args(), provider=FakeProvider()) == 1
    assert "issues.mode is off" in capsys.readouterr().err


def test_sync_no_token(cfg, monkeypatch, capsys):
    _use(cfg, monkeypatch)
    cfg.issues.mode = "mirror"
    monkeypatch.setattr(setup, "resolve", lambda c: (None, ("github", "https://github.com", "a/b"), "GITHUB_TOKEN is not set"))
    assert cli.cmd_issues(_args()) == 1
    assert "GITHUB_TOKEN is not set" in capsys.readouterr().err


def test_sync_counts(cfg, monkeypatch, capsys):
    _use(cfg, monkeypatch)
    cfg.issues.mode = "mirror"
    from koi.board import Board
    Board.for_config(cfg).create("One")
    Board.for_config(cfg).create("Two")
    p = FakeProvider()
    assert cli.cmd_issues(_args(), provider=p) == 0
    assert "2 created, 0 updated" in capsys.readouterr().out
    assert cli.cmd_issues(_args(), provider=p) == 0
    assert "0 created, 0 updated, 2 unchanged" in capsys.readouterr().out


def test_doctor_issues(cfg, monkeypatch):
    assert doctor.check_issues(cfg) == []
    cfg.issues.mode = "mirror"

    class P:
        def check(self):
            return True, "ok"

    found = ("github", "https://github.com", "a/b")
    monkeypatch.setattr(setup, "resolve", lambda c: (P(), found, ""))
    c = doctor.check_issues(cfg)
    assert c[0].ok and "github a/b" in c[0].detail
    monkeypatch.setattr(setup, "resolve", lambda c: (None, found, "GITHUB_TOKEN is not set"))
    c = doctor.check_issues(cfg)
    assert not c[0].ok and not c[0].required

    class Bad:
        def check(self):
            raise OSError("secret-token-xyz")

    monkeypatch.setattr(setup, "resolve", lambda c: (Bad(), found, ""))
    c = doctor.check_issues(cfg)
    assert not c[0].ok and not c[0].required and "xyz" not in c[0].detail
