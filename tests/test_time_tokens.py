"""T-440: stored and dashboard sentences carry UTC time tokens; the CLI and Telegram show local time."""
import datetime as dt
import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from koi import config as config_mod
from koi import ops, pause as pause_mod, queue as queue_mod, times
from koi import usage as usage_mod
from koi.cli import main
from koi.notify import Notifier
from koi.telegram import TelegramBot
from koi.views import ticket as ticket_view
from koi.web import common

from test_dashboard_gate import overview, write_state
from test_pause_reason import _paused_engine
from test_supervisor_web import home, web  # noqa: F401  fixtures

CORE_JS = Path(times.__file__).parent / "web" / "static" / "js" / "core.js"


@pytest.fixture
def server_tz(monkeypatch):
    def set_tz(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()
    yield set_tz
    monkeypatch.undo()
    time.tzset()


def _until():
    return dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0) + dt.timedelta(hours=30)


def _texts(cfg):
    e, _ = _paused_engine(cfg)
    e.tick()
    return e, queue_mod.load(e.store)


def test_usage_and_pause_texts(server_tz):
    server_tz("Europe/Madrid")
    when = dt.datetime(2026, 12, 22, 20, 23, tzinfo=dt.timezone.utc)
    u = usage_mod.Usage(session=usage_mod.Window(90, when), weeks=[])
    assert "2026-12-22T20:23+00:00" in u.summary(raw=True)
    assert "resets Tue 21:23" in u.summary()
    p = {"by": "usage_line", "until": when.isoformat(), "numbers": u.summary(raw=True)}
    assert pause_mod.pause_detail(p, raw=True).count("2026-12-22T20:23+00:00") == 2
    assert pause_mod.pause_detail(p).count("Tue 21:23") == 2
    assert pause_mod.pause_text(p) == "Paused: usage limit reached. Resuming Tue 21:23."


def test_old_stored_pause_text_is_shown_as_is():
    text = "Pausing: usage. Resuming at Tue 21:23."
    assert times.localize(text) == text
    p = {"by": "week_pace", "until": None, "numbers": "resuming at Tue 21:23"}
    assert "Tue 21:23" in pause_mod.pause_detail(p)


def test_queue_and_overview_share_tokens_in_any_server_timezone(cfg, web, server_tz):  # noqa: F811
    found = []
    for tz in ("UTC", "Europe/Madrid"):
        server_tz(tz)
        e, snap = _texts(cfg)
        limit = snap["now"]["limit"]["text"]
        pause = pause_mod.pause_state(e.store)
        write_state(None)
        path = common.state_path()
        state = json.loads(path.read_text())
        state["speed"] = {"pause": pause, "running": 0, "max": 2}
        path.write_text(json.dumps(state))
        speed = overview(web)["speed"]["text"]
        token = times.token(pause["until"])
        assert token in limit and token in speed
        found.append(token)
        e.store.set("paused_until", None)
    assert found[0][-6:] == found[1][-6:] == "+00:00"
    if shutil.which("node"):
        js = CORE_JS.read_text()
        start = js.index("const TIME_TOKEN")
        line = js[start:js.index("\n", start)]
        script = (line + f"\nconsole.log({json.dumps([limit, speed])}.map(t=>t.match(TIME_TOKEN)[0])"
                  ".map(v=>new Date(v).toLocaleTimeString('en-GB')).join('|'))")
        out = subprocess.run([shutil.which("node"), "-e", script], env={"TZ": "Europe/Madrid", "PATH": "/usr/bin:/bin"},
                             capture_output=True, text=True, check=True).stdout.strip()
        a, b = out.split("|")
        assert a == b


def test_cli_and_telegram_and_push_show_local_time(web, capsys, monkeypatch, server_tz):  # noqa: F811
    server_tz("Europe/Madrid")
    cfg = config_mod.load("webby")
    e, _ = _texts(cfg)
    token = times.token(_until())
    local = times.local(token)
    e.store.set("pause_info", json.dumps({"cause": "week_pace", "numbers": f"week 79% used (resets {token})"}))
    e.store.event("pause", f"Pausing: usage (resets {token}). Resuming at {token}.", "T-001")
    e.store.decision("pacing", "pause", f"resets {token}; resuming at {token}", "T-001")
    e.tick()
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setattr(Notifier, "_send", lambda self, chat, text: sent.append(text))
    Notifier(e.store, [1])(f"Resuming at {token}.")
    assert local in sent[0] and local in capsys.readouterr().err
    assert e.store.events(1)[0]["message"] == f"Resuming at {token}."

    e.store.set("paused_until", str(_until()))  # `koi status` says until when
    outputs = [ops.status_text(cfg, e.store, e.board, running=True), ops.decisions_text(e.store),
               ticket_view.render(cfg, e.board, e.store, "T-001", decisions=5)]
    for argv in (["status"], ["ls", "--queue"], ["ls"], ["show", "T-001", "--full"]):
        assert main(["-p", cfg.name, *argv]) == 0
        outputs.append(capsys.readouterr().out)

    calls = []

    class Transport:
        def call(self, method, params, timeout):
            calls.append(params["text"])

    bot = TelegramBot(e, [1], Transport())
    for command in ("/status", "/show T-001"):
        bot._process({"text": command, "chat": {"id": 1}, "date": time.time()})
    outputs += calls
    for out in outputs:
        assert not times.TOKEN_RE.search(out), out
    assert all(local in o for o in (outputs[0], outputs[1], outputs[2], outputs[3], outputs[6]))  # status, decisions, show
    assert any(local in o for o in calls)
