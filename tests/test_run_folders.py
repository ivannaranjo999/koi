"""Retention of run folders: the job `run_cleanup`, compressed transcripts and their readers (T-400)."""
from __future__ import annotations

import datetime as dt
import gzip
import json

import pytest

from koi import config as config_mod, feed, friction_doctor, jobs, overhead, run_folders, streamfile, transcript
from koi.store import Store
from tests.test_engine import make_engine

NOW = dt.datetime(2026, 12, 24, 12, 0, tzinfo=dt.timezone.utc)
SAID = json.dumps({"type": "assistant", "message": {"content": [
    {"type": "text", "text": "hello from the pond"}, {"type": "tool_use", "name": "Edit", "input": {}}]}}) + "\n" + json.dumps(
    {"type": "result", "subtype": "success", "num_turns": 2, "permission_denials": [1, 2, 3]}) + "\n"


@pytest.fixture
def engine(cfg):
    return make_engine(cfg, lambda role, spec: None)


def ticket(engine, status="done"):
    t = engine.board.create("a ticket", "body")
    engine.board.update(t.id, status=status)
    return t.id


def add(engine, tid, days, status="finished", role="programmer", ended=True):
    rid = engine.store.add_run(tid, role, "haiku")
    wd = engine.cfg.runs_dir / f"{rid:05d}-{tid}-{role}"
    for sub in ("ctx", "home", "out"):
        (wd / sub).mkdir(parents=True)
    (wd / "ctx" / "prompt.md").write_text("p" * 1000)
    (wd / "out" / "stream.jsonl").write_text(SAID)
    (wd / "out" / "handoff.md").write_text("handoff")
    at = (NOW - dt.timedelta(days=days)).isoformat(timespec="seconds")
    engine.store.update_run(rid, workdir=str(wd), status=status, started_at=at, ended_at=at if ended else None)
    return rid, wd


def clean(engine, **kw):
    return run_folders.job(engine.cfg, NOW + dt.timedelta(days=9999), now=NOW, **kw)


def state(wd):
    out = wd / "out"
    return ((wd / "ctx").exists(), (out / "stream.jsonl").exists(), (out / "stream.jsonl.gz").exists()) if wd.exists() else None


WHOLE, TRIMMED, PACKED = (True, True, False), (False, True, False), (False, False, True)


@pytest.mark.parametrize("days,closed,open_", [(2, WHOLE, WHOLE), (4, TRIMMED, WHOLE), (8, PACKED, WHOLE),
                                               (89, PACKED, WHOLE), (91, None, None)])
def test_what_happens_at_which_age(engine, days, closed, open_):
    a = add(engine, ticket(engine, "done"), days)[1]
    b = add(engine, ticket(engine, "dropped"), days)[1]
    c = add(engine, ticket(engine, "in_progress"), days)[1]
    clean(engine)
    assert (state(a), state(b), state(c)) == (closed, closed, open_)
    if closed:
        assert (a / "out" / "handoff.md").read_text() == "handoff" and (a / "home").exists() == (days < 3)


def test_running_unknown_and_foreign_folders_are_never_touched(engine, tmp_path):
    tid = ticket(engine)
    running = add(engine, tid, 400, status="running", ended=False)[1]
    runs = engine.cfg.runs_dir
    others = [runs / "merge-T-001", runs / "00999-T-001-programmer", runs / "00001-T-001-other"]
    for d in others:
        (d / "ctx").mkdir(parents=True)
    outside = tmp_path / "outside"
    (outside / "ctx").mkdir(parents=True)
    rid, wd = add(engine, tid, 400)
    import shutil
    shutil.rmtree(wd)
    wd.symlink_to(outside)
    assert clean(engine) == "nothing to clean up"
    assert state(running) == WHOLE and all((d / "ctx").is_dir() for d in others) and (outside / "ctx").is_dir()


def test_run_without_an_end_counts_from_its_start(engine):
    wd = add(engine, ticket(engine), 91, status="interrupted", ended=False)[1]
    clean(engine)
    assert not wd.exists()


def test_missing_or_broken_ticket_counts_as_open(engine):
    tid = ticket(engine)
    a, b = add(engine, tid, 10)[1], add(engine, "T-777", 10)[1]
    engine.board.get(tid).path.write_text("no header")
    clean(engine)
    assert state(a) == WHOLE and state(b) == WHOLE


def test_keep_days_zero_keeps_folders_but_still_shrinks(engine):
    engine.cfg.runs.keep_days = 0
    wd = add(engine, ticket(engine), 5000)[1]
    text = clean(engine)
    assert state(wd) == PACKED
    assert text.startswith("1 prompt folder removed, 1 transcript compressed; freed ")
    assert clean(engine) == "nothing to clean up"


@pytest.mark.parametrize("bad", [-1, "90", None, 1.5, True])
def test_keep_days_must_be_a_whole_number(bad):
    with pytest.raises(ValueError, match="runs.keep_days"):
        config_mod.RunsConfig(keep_days=bad)


def test_links_an_agent_left_are_not_followed(engine, tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("host file")
    tid = ticket(engine)
    a, b = add(engine, tid, 10)[1], add(engine, tid, 10)[1]
    (a / "out" / "stream.jsonl").unlink()
    (a / "out" / "stream.jsonl").symlink_to(secret)
    (b / "out" / "stream.jsonl.gz.tmp").symlink_to(secret)
    (b / "ctx" / "link").symlink_to(tmp_path, target_is_directory=True)
    clean(engine)
    assert secret.read_text() == "host file" and not (a / "out" / "stream.jsonl.gz").exists()
    assert state(b) == PACKED


def test_out_of_time_stops_and_says_so(engine):
    wd = add(engine, ticket(engine), 91)[1]
    text = run_folders.job(engine.cfg, dt.datetime.now(dt.timezone.utc), now=NOW)
    assert "out of time" in text and wd.exists()


def test_one_failing_folder_does_not_stop_the_others(engine, monkeypatch):
    tid = ticket(engine)
    a, b = add(engine, tid, 8)[1], add(engine, tid, 8)[1]
    real = streamfile.pack
    monkeypatch.setattr(streamfile, "pack", lambda p: real(p) if a not in p.parents else (_ for _ in ()).throw(OSError("full")))
    assert f"1 could not be cleaned: {a.name}" in clean(engine)
    assert state(a) == TRIMMED and state(b) == PACKED


def test_failed_packing_keeps_the_plain_transcript(tmp_path, monkeypatch):
    p = tmp_path / "stream.jsonl"
    p.write_text(SAID)
    monkeypatch.setattr(streamfile.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        streamfile.pack(p)
    assert [f.name for f in tmp_path.iterdir()] == ["stream.jsonl"]


def test_every_reader_reads_compressed_transcripts(engine):
    _, wd = add(engine, ticket(engine), 8)
    path = wd / "out" / "stream.jsonl"

    def read():
        return (feed.read(path, running=False), transcript.render(path), overhead.turns_before_first_edit(str(wd)),
                friction_doctor.refused(str(wd)))
    before = read()
    clean(engine)
    assert not path.exists() and read() == before
    assert "hello from the pond" in before[1] and before[2:] == (1, 3)


def test_damaged_archive_reads_as_no_transcript(tmp_path):
    (tmp_path / "out").mkdir()
    path = tmp_path / "out" / "stream.jsonl"
    streamfile.packed(path).write_bytes(gzip.compress(SAID.encode() * 50)[:60])
    assert transcript.render(path) == "This run left no transcript." and not friction_doctor.refused(str(tmp_path))


def test_deleted_run_says_why_there_is_nothing(engine):
    rid, wd = add(engine, ticket(engine), 91)
    clean(engine)
    path = wd / "out" / "stream.jsonl"
    assert "runs.keep_days" in feed.render(feed.read(path, running=False), rid)
    assert "runs.keep_days" in transcript.render(path)
    assert feed.render(feed.read(path, running=True), rid) == "Nothing to show yet."


def test_job_runs_beside_an_agent_and_is_recorded(engine):
    engine.cfg.jobs.disabled = [n for n in jobs.REGISTRY if n != "run_cleanup"]
    tid = ticket(engine)
    old = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=91)
    _, wd = add(engine, tid, 0)
    engine.store.db.execute("UPDATE runs SET ended_at = ?", (old.isoformat(),))
    engine.store.db.commit()
    engine.store.add_run(tid, "tester", "haiku")  # an agent works
    assert jobs.run_due(engine) is None
    jobs._workers(engine)["run_cleanup"][2].join(20)
    assert jobs.run_due(engine).startswith("run_cleanup: ok: 1 old run folder deleted")
    assert not wd.exists()


def test_doctor_shows_the_size(engine):
    add(engine, ticket(engine), 1)
    (check,) = run_folders.doctor_check(engine.cfg)
    assert check.ok and check.detail.endswith("KB, 1 run, deleted after 90 days (runs.keep_days)")
    engine.cfg.runs.keep_days = 0
    assert "kept forever" in run_folders.doctor_check(engine.cfg)[0].detail
