"""T-494: the guard of docs/glance.md: the terminal output stays short, on the big sample of `glance_sample.py`.

No line wider than the terminal, no reason or longer line twice, no setting name in `status`, `get tickets` and `get T-3`,
every bar with its percentage, and plain ASCII in a pipe. No AI, Docker or network.
"""
import importlib
import json
import pkgutil
import re
import sys

import pytest

import glance_sample
from koi import cli, doctor, textfmt, usage, views
from koi.board import Board
from koi.store import Store

MODES = {"terminal 80": (80, True), "terminal 120": (120, True), "pipe": (120, False)}
# One ticket per way to wait: usage, another ticket, the person, running, merge queue (its wide title).
TICKETS = ["T-015", "T-023", "T-054", "T-034", "T-049"]
COMMANDS = [["status"], ["get", "tickets"], ["get", "tickets", "--queue"], *[[c, t] for c in ("get", "describe") for t in TICKETS],
            ["get", "usage"], ["get", "config"], ["get", "models"], ["doctor"], ["get", "jobs"]]
NO_SETTINGS = ("status", "get")
SETTINGS_SHOWN = (["get", "config"], ["get", "usage"])  # their point is the setting to change
SETTING = re.compile(r"\b(?:billing|limits|models|runner|git|notify|runs|code|project|data)\.[a-z]+_?[a-z_]*\b")
BAR = re.compile(r"[█░|]{10,}|\[[#|-]{15,}\]")
WIDE_TITLE = "ダッシュボードの待ち行列を電話の画面でも読みやすくして、理由は一度だけ表示する 🚀"  # two columns a character
CHECKS = [  # doctor's own checks ask Docker and the accounts
    doctor.Check("repo", True, "/srv/shop"),
    doctor.Check("docker", False, "not reachable", "install/start Docker and make sure your user can run `docker info`"),
    doctor.Check("dashboard", False, "half configured", "set dashboard_port", required=False)]


def _words(text: str) -> str:
    return " ".join(text.split()).lower()


def too_wide(out: str, limit: int) -> list[str]:
    return [ln for ln in out.splitlines() if textfmt.columns(ln) > limit]


def repeated(out: str, reasons: list[str]) -> list[str]:
    """Reason sentences and lines of 4 or more words that appear twice. A table heading may come again."""
    whole = _words(out)
    found = [r for r in reasons if whole.count(_words(r).rstrip(".")) > 1]
    headings = {_words(ln) for ln in out.splitlines() if ln == ln.upper()}
    seen: set[str] = set()
    for line in map(_words, out.splitlines()):
        if len(line.split()) >= 4 and line not in headings:
            if line in seen:
                found.append(line)
            seen.add(line)
    return found


def bare_bars(out: str) -> list[str]:
    return [ln for ln in out.splitlines() if BAR.search(ln) and not re.search(r"\d%", ln)]


def problems(out: str, limit: int, reasons: list[str], user_text: str = "", ascii_only: bool = False,
             settings: bool = True) -> list[str]:
    """What breaks the rules of docs/glance.md in one command's output; empty when nothing does."""
    found = [f"too wide: {ln}" for ln in too_wide(out, limit)]
    found += [f"twice: {r}" for r in repeated(out, reasons)]
    found += [f"bar without a percentage: {ln}" for ln in bare_bars(out)]
    if not settings:
        found += [f"setting name: {s}" for s in SETTING.findall(out)]
    if ascii_only:
        found += [f"not ASCII: {c}" for c in sorted({c for c in out if not c.isascii() and c not in user_text})]
    return found


@pytest.fixture
def sample(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "home"))
    cfg = glance_sample.build(tmp_path / "home", repo)
    board = Board.for_config(cfg)
    for tid in ("T-016", "T-049", "T-055"):  # planned, merging and waiting for the person
        board.update(tid, title=WIDE_TITLE)
    raw = Store(cfg.db_path).get("sample_usage")
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: raw)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 1)
    monkeypatch.setattr(doctor, "run_checks", lambda c: CHECKS)
    monkeypatch.chdir(repo)
    return cfg


def queue_reasons(cfg) -> list[str]:
    snap = json.loads(Store(cfg.db_path).get("queue"))
    texts = [r["text"] for g in snap["waiting"] for e in g["entries"] for r in e["reasons"]]
    texts += [e["text"] for e in snap["merge_queue"]] + [snap["now"]["limit"]["text"]]
    return sorted({t.rstrip(".") for t in texts})


# Imported before any patch: a view first imported under one would keep its fake `width` for every later mode.
for _view in pkgutil.iter_modules(views.__path__):
    importlib.import_module(f"koi.views.{_view.name}")


def _terminal(monkeypatch, width: int, unicode: bool) -> None:
    """`textfmt.width` and `symbols` patched, also in the modules that imported them by name."""
    fakes = {textfmt.width: lambda: width, textfmt.symbols: lambda: unicode}
    modules = [m for name, m in list(sys.modules.items()) if name.startswith("koi.")]
    for real, fake in fakes.items():
        for module in modules:
            if getattr(module, real.__name__, None) is real:
                monkeypatch.setattr(module, real.__name__, fake)


def test_the_output_stays_short(sample, capsys, monkeypatch):
    reasons = queue_reasons(sample)
    titles = "".join(t.title for t in Board.for_config(sample).tickets())
    found = []
    for mode, (width, unicode) in MODES.items():  # one sample for all: it is slow to build
        with monkeypatch.context() as patch:
            _terminal(patch, width, unicode)
            for argv in COMMANDS:
                cli.main(["-p", "shop", "--no-input", *argv])
                out = capsys.readouterr().out
                assert out.strip(), (mode, argv)
                found += [f"{mode}, koi {' '.join(argv)}: {p}" for p in problems(
                    out, width, reasons, titles, ascii_only=mode == "pipe", settings=argv[0] not in NO_SETTINGS or argv in SETTINGS_SHOWN)]
    assert not found, "\n".join(found)


@pytest.mark.parametrize("out, expected", [
    ("x" * 81, "too wide"),
    ("待" * 41, "too wide"),  # 41 characters, 82 columns
    ("T-1 Session pacing: 1 of 2 agents\nT-2 session pacing: 1 of 2 agents.", "twice"),
    ("wait for the session\nwait for the  session", "twice"),
    ("session ███|████░░░░░░░░░░░░░ slow", "bar without"),
    ("[###|####-------------]", "bar without"),
    ("waits for billing.pace", "setting name"),
    ("waits · usage", "not ASCII"),
])
def test_the_checks_catch_bad_output(out, expected):
    found = problems(out, 80, ["Session pacing: 1 of 2 agents."], ascii_only=True, settings=False)
    assert any(f.startswith(expected) for f in found), found


def test_the_checks_pass_good_output():
    out = ("ID  P  STAGE  NOW\nID  P  STAGE  NOW\nsession [###|####-------------]  36%\n" + "待" * 40)
    assert problems(out, 80, ["Session pacing"], user_text="待", ascii_only=True, settings=False) == []


def test_columns_count_wide_characters():
    assert textfmt.columns("ab待🚀e\u0301") == 7
    assert textfmt.clip("待" * 10, 10) == "待待待..." and textfmt.pad("待", 4) == "待  "
    out = textfmt.table(["id", "note"], [("T-1", "待" * 30)], max_width=20, wrap=[1])
    assert max(map(textfmt.columns, out.splitlines())) <= 20 and out.count("待") == 30
