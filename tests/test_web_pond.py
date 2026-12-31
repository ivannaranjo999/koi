"""T-526: `GET /api/pond`, one row per running agent of every project."""
import datetime as dt
import json

import pytest

from koi import activities, config as config_mod, glance, paths, queue
from koi.store import Store
from koi.supervisor import state_path
from koi.web import api_pond

EVENT = {"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 10, "output_tokens": 5}, "content": [
    {"type": "tool_use", "id": "u1", "name": "Edit", "input": {"file_path": "/work/repo/a.py", "old_string": "a", "new_string": "b"}}]}}
RESULT = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "u1", "content": "ok"}]}}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koihome"))
    paths.projects_config_dir().mkdir(parents=True)
    api_pond._parsed.clear()
    return tmp_path


def project(tmp_path, name):
    paths.project_config(name).write_text(f"project:\n  repo: {tmp_path}\n")
    cfg = config_mod.load(name)
    return cfg, Store(cfg.db_path)


def run(cfg, store, ticket="T-1", role="programmer", minutes=5, workdir=None):
    rid = store.add_run(ticket, role, "sonnet")
    wd = workdir or cfg.runs_dir / f"r{rid}"
    (wd / "out").mkdir(parents=True)
    (wd / "out" / "stream.jsonl").write_text(json.dumps(EVENT) + "\n" + json.dumps(RESULT) + "\n")
    started = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).isoformat(timespec="seconds")
    store.update_run(rid, workdir=str(wd), started_at=started)
    return rid


def row(rid, ticket="T-1", role="programmer"):
    return activities.row(f"run:{rid}", role, ticket, ai=True, model="sonnet")


def publish(store, rows):
    store.set("queue", json.dumps({"running": queue._running_rows({}, rows, lambda t: [])}))


def test_agents_of_all_projects_warned_first_then_longest_running(home):
    a_cfg, a = project(home, "alpha")
    b_cfg, b = project(home, "beta")
    short, long = run(a_cfg, a, "T-1", minutes=2), run(a_cfg, a, "T-2", minutes=50)
    warned = run(b_cfg, b, "T-3", "tester", minutes=1)
    publish(a, [row(short), row(long, "T-2"), activities.row("check:T-9", "check", "T-9")])
    publish(b, [row(warned, "T-3", "tester")])
    b.set("run_warnings", json.dumps({str(warned): {"warnings": [{"code": "same_command", "text": "Same command 6 times"}]}}))
    view = api_pond.pond_view()
    assert [(x["project"], x["ticket"]) for x in view["agents"]] == [("beta", "T-3"), ("alpha", "T-2"), ("alpha", "T-1")]
    first = view["agents"][0]
    assert first["warning_word"] == "looping" and first["warnings"] == ["Same command 6 times"]
    assert first["role"] == "tester" and first["run"] == warned and first["phase"] and first["started_at"]
    assert first["cost"] == "known when it ends" and first["signals"]["files"].startswith("1 file changed")
    assert view["notes"] == []


def test_the_queue_snapshot_is_the_only_source(home):
    cfg, store = project(home, "alpha")
    run(cfg, store)  # a running row of the store that the queue does not list
    assert api_pond.pond_view()["agents"] == []


def test_empty_sentence_says_how_to_start_a_stopped_koi(home):
    project(home, "alpha")
    assert api_pond.pond_view()["empty"] == glance.START
    state_path().parent.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    state_path().write_text(json.dumps({"supervisor": {"running": True, "updated": now}}))
    assert api_pond.pond_view()["empty"] == api_pond.QUIET


def test_a_broken_project_does_not_hide_the_others(home):
    cfg, store = project(home, "alpha")
    publish(store, [row(run(cfg, store))])
    paths.project_config("broken").write_text("project: [unclosed\n")
    view = api_pond.pond_view()
    assert [a["project"] for a in view["agents"]] == ["alpha"]
    assert view["notes"] == ["koi cannot read the project broken."]


def test_a_stream_outside_the_runs_folder_is_not_read(home):
    cfg, store = project(home, "alpha")
    publish(store, [row(run(cfg, store, workdir=home / "elsewhere"))])
    [agent] = api_pond.pond_view()["agents"]
    assert agent["ticket"] == "T-1" and agent["phase"] == "" and agent["signals"]["files"] == ""


def test_a_run_that_ended_after_the_snapshot(home):
    cfg, store = project(home, "alpha")
    rid = run(cfg, store)
    publish(store, [row(rid)])
    store.update_run(rid, status="finished", cost_usd=1.5, ended_at=dt.datetime.now(dt.timezone.utc).isoformat())
    [agent] = api_pond.pond_view()["agents"]
    assert agent["running"] is False and agent["phase"] == "Finished" and agent["cost"] == "$1.50" and agent["ended_at"]


def test_a_snapshot_of_an_older_koi_without_ai(home):
    cfg, store = project(home, "alpha")
    rid = run(cfg, store)
    old = [{"ticket": "T-1", "role": "programmer", "model": "sonnet", "activity": f"run:{rid}"},
           {"ticket": "T-2", "role": "check", "model": "no AI", "activity": "check:T-2"}]
    store.set("queue", json.dumps({"running": old}))
    assert [a["run"] for a in api_pond.pond_view()["agents"]] == [rid]


def test_an_unchanged_stream_is_parsed_once_and_ended_runs_are_dropped(home, monkeypatch):
    cfg, store = project(home, "alpha")
    rid = run(cfg, store)
    publish(store, [row(rid)])
    reads, real = [], api_pond.feed.read
    monkeypatch.setattr(api_pond.feed, "read", lambda *a: reads.append(1) or real(*a))
    api_pond.pond_view()
    api_pond.pond_view()
    assert len(reads) == 1
    with (cfg.runs_dir / f"r{rid}" / "out" / "stream.jsonl").open("a") as f:
        f.write(json.dumps(EVENT) + "\n")
    api_pond.pond_view()
    assert len(reads) == 2
    publish(store, [])
    api_pond.pond_view()
    assert api_pond._parsed == {}


def test_a_model_the_tool_does_not_name_is_left_out(home):
    cfg, store = project(home, "alpha")
    publish(store, [activities.row(f"run:{run(cfg, store)}", "programmer", "T-1", ai=True)])
    assert api_pond.pond_view()["agents"][0]["model"] == ""


def alive(running=True):
    state_path().parent.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    state_path().write_text(json.dumps({"supervisor": {"running": running, "updated": now}}))


def ago(seconds):
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=seconds)).isoformat()


@pytest.mark.parametrize("agent", [False, True])
def test_work_without_ai_is_one_piece_per_key_with_or_without_agents(home, agent):
    cfg, store = project(home, "alpha")
    alive()
    rows = [activities.row("merge:T-2", "merge", t, "T-2", ago(200)) for t in ("T-2", "T-3")]
    if agent:
        rows.append(row(run(cfg, store)))
    publish(store, rows)
    view = api_pond.pond_view()
    assert len(view["agents"]) == int(agent)
    [merge] = view["work"]
    assert merge["tickets"] == ["T-2", "T-3"] and merge["title"] == "T-2 and 1 more"
    assert merge["label"] == "merge tests, no AI" and merge["verb"] == "running merge tests" and merge["fish"]


def test_short_work_has_no_fish_yet_and_an_unknown_kind_says_its_name(home):
    _, store = project(home, "alpha")
    alive()
    publish(store, [activities.row("refresh:T-1", "refresh", "T-1", since=ago(2)),
                    activities.row("job:x", "smoke_boat", None, "nightly-boat", ago(90))])
    boat, refresh = api_pond.pond_view()["work"]
    assert boat["title"] == "nightly-boat" and boat["verb"] == "running smoke boat" and boat["fish"]
    assert refresh["verb"] == "refreshing a branch" and not refresh["fish"]


def test_no_work_when_there_is_none_or_koi_is_stopped(home):
    _, store = project(home, "alpha")
    alive()
    assert api_pond.pond_view()["work"] == []
    publish(store, [activities.row("sweep:alpha", "sweep", None, "alpha", ago(90))])
    alive(running=False)
    assert api_pond.pond_view()["work"] == []


def test_the_words_after_koi_is():
    assert activities.verb(activities.row("run:1", "lint")) == "running the command stage lint"
    assert activities.verb(activities.row("deploy:prod", "deploy")) == "deploying"
    assert activities.verb(activities.row("sweep:p", "sweep")) == "running a test sweep"
