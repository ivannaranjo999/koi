"""The yes to declared project tools in Needs you, and the build koi does after it (T-667). Docker is faked."""
import json
import time

import pytest

from engine_helpers import happy_agent, make_engine
from koi import agent_images, config, jobs, needs, paths, project_image, project_tools, routines, tool_approval
from koi.store import Store
from koi.web import api_activity
from koi.web.common import ApiError
from test_project_image import POM, SHARED, image_of, koi, make
from test_project_image_tools import JQ, ZORB, declare, docker  # noqa: F401 (docker is a fixture)

TICKET = tool_approval.TICKET


@pytest.fixture(autouse=True)
def only_this_job(monkeypatch):
    monkeypatch.setattr(jobs, "REGISTRY", {"project_tools": jobs.REGISTRY["project_tools"]})


@pytest.fixture
def old(tmp_path, docker):  # noqa: F811
    make(tmp_path, files={})
    declare(ZORB)
    docker.calls.clear()
    return docker


def rows(name="old"):
    cfg = config.load(name)
    return [n for n in needs.items(cfg, Store(cfg.db_path), []) if n.kind == tool_approval.KIND]


def row():
    [found] = rows()
    return found


def web_rows():
    return [a for a in api_activity.actions_view()["actions"] if a.get("kind") == tool_approval.KIND]


def press(ident, verb="apply"):
    return api_activity.resolve_action(TICKET, ident, {"project": "old"}, apply=verb == "apply")


def engine():
    return make_engine(config.load("old"), happy_agent)


def work(e, turns=400):
    """Turns of the loop's job step until the build ended."""
    for _ in range(turns):
        e.reload_config()
        jobs.run_due(e)
        state = jobs.load_state(e, "project_tools")
        if not jobs._workers(e) and state.get("last_run"):
            return state
        time.sleep(0.01)
    raise AssertionError("the job did not end")


def notices(e):
    return [r["message"] for r in e.store.events_of_kind("notice")]


# ------------------------------------------------------------------ one yes, one build
@pytest.mark.parametrize("where", ["cli", "dashboard"])
def test_one_yes_builds_and_uses_the_image(old, where, capsys):
    e = engine()
    jobs.run_due(e)
    assert not jobs._workers(e) and not old.builds(), "nothing is built without the yes"
    [shown] = web_rows()
    assert shown["steps"] == row().raw["steps"] and "chmod +x /usr/local/bin/zorb" in shown["steps"]
    assert shown["rank"] == 2 and shown["can_build"] and "read the steps" in shown["blocks_line"]
    if where == "cli":
        assert koi("approve", TICKET, shown["id"], "--yes") == 0
        assert "koi is not running" in capsys.readouterr().out
    else:
        assert "builds the image" in press(shown["id"])["message"]
    assert rows() == [] and not old.builds(), "the yes is only recorded"
    state = work(e)
    assert state["last_ok"], state
    assert image_of() == "koi-agent-old:latest" and len(old.builds()) == 1
    assert rows() == [] and agent_images.BUILD_LOCK.acquire(blocking=False)
    agent_images.BUILD_LOCK.release()
    jobs.run_due(e)
    assert not jobs._workers(e), "one yes, one build"


def test_changed_steps_ask_again_and_an_old_yes_is_refused(old, capsys):
    first = row().id
    declare(ZORB, JQ)
    with pytest.raises(ApiError, match="steps changed"):
        press(first)
    assert koi("approve", TICKET, first, "--yes") == 1 and "steps changed" in capsys.readouterr().err
    assert row().id != first
    press(row().id)
    declare(JQ)  # after the yes, before the build
    assert not jobs.due(engine(), jobs.REGISTRY["project_tools"], jobs.utcnow())
    assert row().raw["state"] == "ask" and not old.builds()


def test_steps_that_change_while_the_job_starts_are_not_built(old):
    e = engine()
    press(row().id)
    declare(JQ)
    assert "nobody said yes" in tool_approval.job(e, None) and not old.builds()  # e.cfg still has the old steps


def test_the_question_shows_the_steps_and_no_changes_nothing(old, monkeypatch, capsys):
    monkeypatch.setattr("koi.prompt.confirm", lambda *a, **k: False)
    assert koi("approve", TICKET) == 1
    out = capsys.readouterr().out
    assert "curl -fsSLo /usr/local/bin/zorb" in out and "run as root" in out and "nothing changed" in out
    assert row().raw["state"] == "ask"
    assert koi("approve", TICKET, "--yes") == 1 and "needs the id" in capsys.readouterr().err
    declared = []
    monkeypatch.setattr("koi.prompt.confirm", lambda *a, **k: declared.append(declare(JQ)) or True)
    assert koi("approve", TICKET) == 1 and "steps changed" in capsys.readouterr().err, "changed while the question was open"


def test_dismiss_is_remembered_until_the_steps_change(old, capsys):
    assert koi("delete", "todo", TICKET, row().id) == 0
    assert rows() == [] and web_rows() == []
    declare({**ZORB, "check": "zorb"})
    assert press(row().id, "resolve")["ok"] and rows() == []


# ------------------------------------------------------------------ failures
def test_a_failed_build_is_shown_and_can_be_tried_again(old, capsys):
    e = engine()
    old.build = 1
    press(row().id)
    assert not work(e)["last_ok"]
    failed = row()
    assert failed.raw["state"] == "failed" and "E: boom" in failed.raw["output"] and "the build failed" in failed.raw["why"]
    assert image_of() == SHARED and any("project_tools: failed" in n and "describe todo" in n for n in notices(e))
    assert koi("describe", "todo", TICKET) == 0 and "The end of the build log:\nE: boom" in capsys.readouterr().out
    jobs.run_due(e)
    assert not jobs._workers(e), "never again without another yes"
    old.build = 0
    press(failed.id)
    assert work(e)["last_ok"] and image_of() == "koi-agent-old:latest" and rows() == []


def test_a_build_koi_did_not_finish_is_told_and_not_repeated(old):
    e = engine()
    press(row().id)
    cfg = e.cfg
    tool_approval.record(cfg, e.store, "building", tool_approval.waiting(cfg, e.store)["at"])
    e.store.set("job:project_tools", json.dumps({"running": True, "started": jobs._iso(jobs.utcnow())}))
    assert not work(e)["last_ok"] and not old.builds()
    assert row().raw["state"] == "failed" and "koi stopped" in row().raw["why"]


def test_another_build_makes_it_wait_and_keeps_the_yes(old):
    e = engine()
    press(row().id)
    with agent_images.BUILD_LOCK:
        assert work(e)["last_result"].startswith("postponed")
        assert tool_approval.waiting(e.cfg, e.store) and not old.builds()
    assert not jobs.due(e, jobs.REGISTRY["project_tools"], jobs.utcnow())


def test_a_yes_during_a_build_is_not_lost(old):
    e = engine()
    press(row().id)
    at = tool_approval.waiting(e.cfg, e.store)["at"]
    declare(JQ)
    press(row().id)
    tool_approval.record(e.cfg, e.store, "done", at)  # the first build ends after the second yes
    assert tool_approval.waiting(config.load("old"), e.store)


def test_secret_values_never_reach_the_row(old):
    cfg = config.load("old")
    cfg.secrets["API_KEY"] = "s3cret-value"
    store = Store(cfg.db_path)
    tool_approval.record(cfg, store, "failed", error=project_image.BuildFailed("no s3cret-value", "x s3cret-value"))
    assert "s3cret" not in store.get(tool_approval.BUILD)


# ------------------------------------------------------------------ what koi does not build
def test_new_language_versions_are_not_part_of_this_yes(tmp_path, docker):  # noqa: F811
    make(tmp_path, files={"pom.xml": POM})
    declare(JQ)
    press(row().id)
    assert work(engine())["last_ok"]
    assert docker.has("koi-agent-old:latest") == []


def test_an_edited_file_is_the_owners(old, capsys):
    file = paths.project_image_file("old")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"FROM {SHARED}\n")
    assert row().raw["state"] == "edited" and not web_rows()[0]["can_build"]
    with pytest.raises(ApiError, match="edited"):
        press(row().id)
    file.write_text(f"FROM {SHARED}\n" + "\n".join(project_tools.steps(config.load("old").project_tools)) + "\n")
    assert koi("run", "image", "--for-project", "--yes") == 0 and rows() == []


def test_the_local_runner_only_names_what_to_install(tmp_path, docker, capsys):  # noqa: F811
    make(tmp_path, files={}, extra="runner: {kind: local}\n")
    declare(JQ)
    assert row().raw["state"] == "local" and "jq --version" in row().raw["why"]
    assert koi("approve", TICKET) == 1 and "install what is missing" in capsys.readouterr().err
    assert not tool_approval.asked(engine())
    assert koi("delete", "todo", TICKET, row().id) == 0 and rows() == []


def test_a_build_by_hand_settles_the_row(old, capsys):
    old.build = 1
    assert koi("run", "image", "--for-project", "--yes") == 1 and row().raw["state"] == "failed"
    old.build = 0
    assert koi("run", "image", "--for-project", "--yes") == 0 and rows() == []


def test_an_image_built_from_these_steps_is_not_built_again(old, capsys):
    """The command and the job ask the same question (`project_image.already`)."""
    assert koi("run", "image", "--for-project", "--yes") == 0 and len(old.builds()) == 1
    e = engine()
    for key in (project_tools.APPROVED, tool_approval.BUILD):  # koi forgot the yes; the image is still right
        e.store.set(key, None)
    press(row().id)
    state = work(e)
    assert state["last_ok"] and "already built" in state["last_result"] and len(old.builds()) == 1
    capsys.readouterr()
    assert koi("run", "image", "--for-project", "--yes") == 0 and len(old.builds()) == 1
    assert capsys.readouterr().out.strip() == state["last_result"] and rows() == []


def test_the_job_is_listed_but_cannot_be_started_by_hand(old, capsys):
    e = engine()
    e.cfg.jobs.disabled = ["project_tools"]
    [job] = [r for r in routines.overview(e) if r["name"] == "project_tools"]
    assert job["enabled"] and not job["runnable"] and job["schedule"] == "after your yes"
    with pytest.raises(ValueError, match="after your yes"):
        jobs.run_now(e, "project_tools")
    assert koi("get", "jobs") == 0


def test_hidden_characters_and_notes_are_shown_as_text(old):
    declare({**JQ, "install": ["echo \u202e x"]})
    assert "\\u202e" in row().raw["steps"] and "\u202e" not in row().raw["steps"]


def test_files_and_secrets_are_part_of_the_yes(old, tmp_path):
    (tmp_path / "inhouse").mkdir()
    script = tmp_path / "inhouse" / "install.sh"
    script.write_text("echo one\n")
    paths.project_env("old").write_text("MY_TOKEN=s3cret-value\n")
    declare()
    assert koi("set", "project-tool", "inhouse", f"files={tmp_path / 'inhouse'}", "secrets=MY_TOKEN",
               "install=sh /koi-files/inhouse/install.sh", "check=inhouse --version", project="old") == 0
    shown = row()
    assert "sha256 " in shown.raw["steps"] and "secrets: MY_TOKEN" in shown.raw["steps"] and "MY_TOKEN" in shown.raw["why"]
    script.write_text("echo two\n")
    with pytest.raises(ApiError, match="steps changed"):
        press(shown.id)
    press(row().id)
    script.write_text("echo three\n")  # after the yes, before the build
    assert row().raw["state"] == "ask" and not old.builds()
    press(row().id)
    state = work(engine())
    assert state["last_ok"], state
    assert len(old.builds()) == 1 and rows() == []
    script.unlink()
    (tmp_path / "inhouse").rmdir()
    assert row().raw["state"] == "files" and not web_rows()[0]["can_build"]
