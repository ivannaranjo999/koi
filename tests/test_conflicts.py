"""Cheap conflict resolution at merge time: plain git -> automatic rules -> resolver agent -> programmer."""

import json
import textwrap

from koi import config as config_mod
from koi import conflicts, gitops, paths

from conftest import git, settle, write_result
from test_engine import make_engine

LINES = [f"line {i}\n" for i in range(1, 11)]


def _with_remote(cfg, tmp_path):
    remote = tmp_path / "remote.git"
    git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    git("remote", "add", "origin", str(remote), cwd=cfg.repo)
    git("push", "-q", "-u", "origin", "main", cwd=cfg.repo)
    cfg.git.push = True
    cfg.git.auto_merge = True
    return remote


def _commit(repo, files: dict, msg: str):
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", msg, cwd=repo)


def _scenario(cfg, tmp_path, agent, base_change: dict, branch_change: dict, start: dict | None = None):
    """T-001 (done) already changed main; T-002's branch changed the same area. Returns (engine, T-002, remote)."""
    remote = _with_remote(cfg, tmp_path)
    repo = cfg.repo
    _commit(repo, start or {"app.py": "".join(LINES)}, "start")
    e = make_engine(cfg, agent)
    e.board.create("Other unrelated ticket", status="backlog",
                   body="## Goal\nSECRET-UNRELATED goal\n\n## Acceptance criteria\n- [ ] nothing\n")
    base_t = e.board.create("Base work", status="done",
                            body="## Goal\nBase side goal\n\n## Acceptance criteria\n- [ ] base criterion\n")
    t = e.board.create("Feature", body="## Goal\nFeature side goal\n\n## Acceptance criteria\n- [ ] feature criterion\n"
                                       "\n## Plan\nPLAN-TEXT-NOT-FOR-RESOLVER\n")
    branch = f"koi/{t.id}-feature"
    git("checkout", "-q", "-b", branch, cwd=repo)
    _commit(repo, branch_change, f"{t.id}: feature")
    git("checkout", "-q", "main", cwd=repo)
    _commit(repo, base_change, f"{base_t.id}: base change")
    git("push", "-q", "origin", "main", cwd=repo)
    t = e.board.update(t.id, status="ready_to_merge", branch=branch)
    return e, t, remote


def _replace(i, text):
    lines = list(LINES)
    lines[i] = text
    return "".join(lines)


def _roles(e):
    return [r for r, _ in e.runner.started]


def _events(e, kind="conflict"):
    return [r["message"] for r in e.store.events(1000) if r["kind"] == kind]


def resolving_agent(content="line 1\nbase and feature\n" + "".join(LINES[2:]), extra: dict | None = None):
    seen = []

    def play(role, spec):
        assert role == "resolver"
        repo = spec.workdir / "repo"
        seen.append(spec)
        (repo / "app.py").write_text(content)
        git("add", "app.py", cwd=repo)
        git("-c", "core.editor=true", "commit", "-q", "--no-edit", cwd=repo)
        write_result(spec, {"status": "success", "summary": "resolved", **(extra or {})})

    play.seen = seen
    return play


# ------------------------------------------------------------- plain git / rules
def test_different_hunks_in_one_file_merge_with_plain_git_and_no_agent(cfg, tmp_path):
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(0, "base\n")},
                             {"app.py": _replace(8, "feature\n")})
    assert e.merge(t) is True
    assert e.board.get(t.id).status == "done"
    assert e.runner.started == []
    merged = git("show", "main:app.py", cwd=remote)
    assert "base" in merged and "feature" in merged
    assert _events(e) == []


def test_changelog_never_conflicts_with_the_resolver_on(cfg, tmp_path):
    start = {"app.py": "x\n", "CHANGELOG.md": "# Changelog\n\n## Unreleased\n"}
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(),
                             {"CHANGELOG.md": start["CHANGELOG.md"] + "- base line\n"},
                             {"CHANGELOG.md": start["CHANGELOG.md"] + "- feature line\n"}, start=start)
    assert e.merge(t) is False
    settle(e)
    assert e.runner.started == []
    log = git("show", "main:CHANGELOG.md", cwd=remote)
    assert "- base line" in log and "- feature line" in log


def test_lockfile_conflict_is_fixed_by_its_rule_with_a_fake_command(cfg, tmp_path):
    start = {"app.py": "x\n", "web/package-lock.json": '{"v": 0}\n'}
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"web/package-lock.json": '{"v": "base"}\n'},
                             {"web/package-lock.json": '{"v": "feature"}\n'}, start=start)
    ran = []

    def fake_run(ws, command, timeout_s, name=None):
        ran.append(command)
        if "npm install" in command:
            assert json.loads((ws / "web/package-lock.json").read_text()) == {"v": "base"}  # base side taken
            (ws / "web/package-lock.json").write_text('{"v": "regenerated"}\n')
        return 0, "ok"

    e.runner.run_command = fake_run
    assert e.merge(t) is False
    settle(e)
    assert e.runner.started == []  # no agent
    assert any("command -v npm" in c and "cd web && npm install --package-lock-only" in c for c in ran)
    assert git("show", "main:web/package-lock.json", cwd=remote) == '{"v": "regenerated"}'
    assert any("resolution=auto" in m and "package-lock.json" in m for m in _events(e))


def _conflicted_ws(tmp_path, base_files, ours, theirs):
    ws = tmp_path / "ws"
    ws.mkdir()
    git("init", "-q", "-b", "main", cwd=ws)
    _commit(ws, base_files, "base")
    git("checkout", "-q", "-b", "b", cwd=ws)
    _commit(ws, theirs, "theirs")
    git("checkout", "-q", "main", cwd=ws)
    _commit(ws, ours, "ours")
    ok, files = gitops.merge_keep_conflict(ws, "b", "merge")
    assert not ok
    return ws, files


def test_rules_skip_missing_tools_and_restore_the_conflict(tmp_path):
    ws, files = _conflicted_ws(tmp_path, {"Cargo.lock": "a\n"}, {"Cargo.lock": "b\n"}, {"Cargo.lock": "c\n"})
    res = conflicts.apply_rules(ws, files, [], lambda ws, c, t: (conflicts.UNAVAILABLE, "no cargo"))
    assert res.remaining == ["Cargo.lock"] and res.applied == []
    assert conflicts.has_markers((ws / "Cargo.lock").read_text())  # still the conflicted version
    assert gitops.unmerged_files(ws) == ["Cargo.lock"]


def test_configured_rule_rebuilds_a_generated_file(tmp_path):
    ws, files = _conflicted_ws(tmp_path, {"docs/api.md": "a\n"}, {"docs/api.md": "b\n"}, {"docs/api.md": "c\n"})

    def run(ws_, command, timeout_s):
        assert command == "make api-docs"
        (ws_ / "docs/api.md").write_text("rebuilt\n")
        return 0, ""

    res = conflicts.apply_rules(ws, files, [{"glob": "docs/*.md", "command": "make api-docs"}], run)
    assert res.remaining == [] and res.applied == [("docs/api.md", "rule: make api-docs")]
    assert gitops.unmerged_files(ws) == []
    assert gitops.conclude_merge(ws)


# ---------------------------------------------------------------- resolver
def test_real_conflict_is_fixed_by_the_resolver_then_verified_and_pushed(cfg, tmp_path):
    cfg.git.verify_command = "make test"
    agent = resolving_agent()
    e, t, remote = _scenario(cfg, tmp_path, agent, {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    assert e.merge(t) is False  # the resolver runs; the merge continues when it ends
    settle(e)
    assert _roles(e) == ["resolver"]
    assert "feature" not in git("show", "main:app.py", cwd=remote)  # nothing pushed yet
    assert e.board.get(t.id).status == "ready_to_merge"
    e.check_runs()
    settle(e)
    settle(e)
    t2 = e.board.get(t.id)
    assert t2.status == "done"
    assert "base and feature" in git("show", "main:app.py", cwd=remote)
    assert e.runner.verified == ["make test"]
    runs = e.store.runs(t.id)
    assert [(r["role"], r["model"], r["status"]) for r in runs] == [("resolver", "haiku", "finished")]
    assert any("resolution=resolver" in m and "cost=$0.01" in m and "extra=no" in m for m in _events(e))
    assert not t2.meta.get("resolution_extra")
    assert not (cfg.runs_dir / f"merge-{t.id}").exists()
    assert not (agent.seen[0].workdir / "repo").exists()  # workspace cleaned up


def test_fetch_merge_timing_after_a_resolver_counts_only_the_resumed_call(cfg, tmp_path, monkeypatch):
    # T-270: the resolver's time (here a clock jump of 1e6 s while it runs) must not end up in fetch_merge
    import time as time_mod
    from koi import engine as engine_mod
    cfg.git.verify_command = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    assert e.merge(t) is False  # the first _merge_from call stops at the conflict
    real = time_mod.monotonic
    monkeypatch.setattr(engine_mod.time, "monotonic", lambda: real() + 1e6)
    settle(e)
    e.check_runs()
    settle(e)
    settle(e)
    assert e.board.get(t.id).status == "done"
    m = next(d for d in e.store.decisions(t.id) if d["kind"] == "merge")["data"]
    assert 0 <= m["timings"]["fetch_merge"] < 60
    assert m["verify"] == "ran" and 0 <= m["timings"]["verify"] < 60


def test_resolver_human_actions_are_recorded_on_the_ticket(cfg, tmp_path):
    action = {"what": "Confirm the merged API wording", "why": "both sides rename the same field",
              "how": "read app.py", "blocking": False}
    agent = resolving_agent(extra={"human_actions": [action]})
    e, t, remote = _scenario(cfg, tmp_path, agent, {"app.py": _replace(1, "base\n")}, {"app.py": _replace(1, "feature\n")})
    assert e.merge(t) is False
    settle(e)
    e.check_runs()
    settle(e)
    settle(e)
    t2 = e.board.get(t.id)
    assert t2.status == "done"  # a non-blocking action does not hold the merge back
    acts = t2.human_actions
    assert [(a["what"], a["role"], a["status"], a["blocking"]) for a in acts] == \
        [("Confirm the merged API wording", "resolver", "open", False)]
    assert any(ev["kind"] == "human_action" for ev in e.store.events(1000))


def test_resolver_context_holds_only_the_hunks_and_both_goals(cfg, tmp_path):
    agent = resolving_agent()
    e, t, _ = _scenario(cfg, tmp_path, agent, {"app.py": _replace(1, "base\n")}, {"app.py": _replace(1, "feature\n")})
    e.merge(t)
    settle(e)
    ctx = agent.seen[0].workdir / "ctx"
    assert sorted(p.name for p in ctx.rglob("*")) == ["conflicts.md", "prompt.md", "system.md", "tickets.md"]
    hunks = (ctx / "conflicts.md").read_text()
    assert "<<<<<<<" in hunks and "|||||||" in hunks and "app.py" in hunks
    tickets = (ctx / "tickets.md").read_text()
    assert "Feature side goal" in tickets and "feature criterion" in tickets
    assert "Base side goal" in tickets and "base criterion" in tickets
    assert "SECRET-UNRELATED" not in tickets and "PLAN-TEXT-NOT-FOR-RESOLVER" not in tickets
    prompt = (ctx / "prompt.md").read_text()
    assert "conflicts.md" in prompt and "- app.py" in prompt
    system = (ctx / "system.md").read_text()
    assert "merge-conflict resolver" in system and "Project brain" not in system


def test_far_context_lines_stay_out_of_the_hunks(tmp_path):
    text = "".join(f"l{i}\n" for i in range(200)) + "<<<<<<< ours\na\n=======\nb\n>>>>>>> theirs\n" + \
        "".join(f"m{i}\n" for i in range(200))
    (tmp_path / "f.txt").write_text(text)
    md = conflicts.hunks_markdown(tmp_path, ["f.txt"])
    assert "l160" in md and "l159" not in md and "m39" in md and "m40" not in md


def test_resolver_failure_steps_up_a_tier_then_hands_to_the_programmer(cfg, tmp_path):
    def failing(role, spec):
        write_result(spec, {"status": "failed", "summary": "cannot tell"})

    e, t, remote = _scenario(cfg, tmp_path, failing, {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    e.board.update(t.id, bounces=1)
    before = git("rev-parse", "main", cwd=remote)
    e.merge(e.board.get(t.id))
    settle(e)
    e.check_runs()  # haiku failed -> sonnet starts
    settle(e)
    e.check_runs()  # sonnet failed -> programmer
    settle(e)
    runs = sorted(e.store.runs(t.id), key=lambda r: r["id"])
    assert [(r["role"], r["model"], r["status"]) for r in runs] == [
        ("resolver", "haiku", "failed"), ("resolver", "sonnet", "failed")]
    t = e.board.get(t.id)
    assert t.status == "in_progress"
    assert t.meta["bounces"] == 1 and t.meta["conflicts"] == 1
    text = e.board.handoffs(t.id)[-1].read_text()
    assert "Merge conflict" in text and "resolver tried 2x" in text
    assert git("rev-parse", "main", cwd=remote) == before
    msgs = _events(e)
    assert sum("resolution=resolver" in m and "failed" in m for m in msgs) == 2
    assert any("resolution=programmer" in m for m in msgs)
    assert e.store.get(f"resolver:{t.id}") is None


def test_a_resolution_that_fails_the_tests_is_kept_in_the_branch_for_the_builder(cfg, tmp_path):
    cfg.git.verify_command = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    e.runner.verify_result = (1, "3 failed")
    before = git("rev-parse", "main", cwd=remote)
    e.merge(t)
    settle(e)
    e.check_runs()
    settle(e)
    t = e.board.get(t.id)
    assert git("rev-parse", "main", cwd=remote) == before and e.runner.verified == ["make test"]
    assert t.status == "in_progress" and int(t.meta.get("bounces") or 0) == 0 and t.meta["conflicts"] == 1
    assert _roles(e) == ["resolver"]  # nobody solves the same conflict twice
    assert "base and feature" in git("show", f"{t.meta['branch']}:app.py", cwd=cfg.repo)
    assert git("log", "-1", "--format=%s", t.meta["branch"], cwd=cfg.repo) == f"{t.id}: resolve conflicts with main"
    assert "3 failed" in e.board.handoffs(t.id)[-1].read_text()


def test_markers_left_count_as_a_failed_try(cfg, tmp_path):
    def sloppy(role, spec):
        repo = spec.workdir / "repo"
        git("add", "app.py", cwd=repo)  # stages the file with its markers
        git("-c", "core.editor=true", "commit", "-q", "--no-edit", cwd=repo)
        write_result(spec, {"status": "success", "summary": "done (not really)"})

    e, t, remote = _scenario(cfg, tmp_path, sloppy, {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    before = git("rev-parse", "main", cwd=remote)
    e.merge(t)
    settle(e)
    e.check_runs()
    settle(e)
    assert git("rev-parse", "main", cwd=remote) == before
    assert any("markers left" in m for m in _events(e))
    assert [r["status"] for r in e.store.runs(t.id)][-1] == "failed"


def test_resolution_outside_the_hunks_is_merged_and_shown_for_review(cfg, tmp_path):
    resolved = "line 1 CHANGED OUTSIDE\nbase and feature\n" + "".join(LINES[2:])
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(resolved), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    e.merge(t)
    settle(e)
    e.check_runs()
    settle(e)
    t = e.board.get(t.id)
    assert t.status == "done" and t.meta["resolution_extra"] is True
    assert "CHANGED OUTSIDE" in git("show", "main:app.py", cwd=remote)
    for tid in (t.id, "T-002"):  # T-002 = the base-side ticket
        last = e.board.handoffs(tid)[-1].read_text()
        assert "Resolution diff" in last and "resolution_extra=True" in last
    assert any("resolution_extra=True" in m for m in _events(e))


def test_extra_changes_detects_other_files(tmp_path):
    ws, files = _conflicted_ws(tmp_path, {"a.txt": "1\n2\n3\n", "b.txt": "b\n"},
                               {"a.txt": "1\nours\n3\n"}, {"a.txt": "1\ntheirs\n3\n"})
    pre = conflicts.snapshot(ws, files)
    (ws / "a.txt").write_text("1\nboth\n3\n")
    (ws / "b.txt").write_text("sneaky\n")
    git("add", "-A", cwd=ws)
    gitops.conclude_merge(ws)
    assert conflicts.extra_changes(ws, pre) == ["b.txt"]


def test_resolver_waits_when_paused_and_the_switch_turns_it_off(cfg, tmp_path):
    e, t, _ = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                        {"app.py": _replace(1, "feature\n")})
    e.store.set("paused", "1")
    assert e.merge(t) is False
    settle(e)
    assert e.runner.started == [] and e.board.get(t.id).status == "ready_to_merge"
    e.store.set("paused", None)
    cfg.limits.conflict_resolver = False
    e.merge(e.board.get(t.id))
    settle(e)
    t = e.board.get(t.id)
    assert e.runner.started == [] and t.status == "in_progress" and t.meta["conflicts"] == 1


def test_group_merge_continues_after_the_resolver(cfg, tmp_path):
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    repo = cfg.repo
    partner = e.board.create("Partner", ships_with=[t.id])
    git("checkout", "-q", "-b", "koi/partner", "main", cwd=repo)
    _commit(repo, {"partner.py": "p\n"}, f"{partner.id}: partner")
    git("checkout", "-q", "main", cwd=repo)
    e.board.update(partner.id, status="ready_to_merge", branch="koi/partner")
    e.merge(e.board.get(t.id))
    settle(e)
    assert _roles(e) == ["resolver"]
    e.check_runs()
    settle(e)
    assert e.board.get(t.id).status == "done" and e.board.get(partner.id).status == "done"
    files = git("ls-tree", "--name-only", "main", cwd=remote)
    assert "partner.py" in files and "base and feature" in git("show", "main:app.py", cwd=remote)


# ------------------------------------------------------------------ config
def test_old_config_without_new_keys_gets_resolver_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi"))
    path = paths.project_config("old")
    path.parent.mkdir(parents=True)
    path.write_text(textwrap.dedent(f"""\
        project: {{name: old, repo: {tmp_path}}}
        limits: {{max_bounces: 2}}
        git: {{auto_merge: true}}
        roles:
          programmer: {{model: opus}}
        models:
          routing: {{programmer: {{small: medium}}}}
        """))
    cfg = config_mod.load("old")
    assert cfg.limits.conflict_resolver is True and cfg.git.conflict_rules == []
    assert cfg.roles["resolver"].max_parallel == 1 and cfg.roles["resolver"].model == "auto"
    assert cfg.models.routing["resolver"] == {"small": "small", "medium": "small", "large": "small"}


def test_conflict_rules_are_validated():
    config_mod.GitConfig(conflict_rules=[{"glob": "a/*", "command": "make"}])
    for bad in ([{"glob": "a"}], [{"glob": "a", "command": "b", "x": 1}], "nope"):
        try:
            config_mod.GitConfig(conflict_rules=bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad!r}")


def test_sync_gives_a_conflicting_ready_ticket_to_the_resolver_not_the_programmer(cfg, tmp_path):
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    e.sync_remote(force=True)
    settle(e)
    assert _roles(e) == ["resolver"]
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge" and not t.meta.get("conflicts")
    e.check_runs()
    settle(e)
    assert e.board.get(t.id).status == "done"


def test_resolver_model_tiers(cfg):
    e = make_engine(cfg, resolving_agent())
    t = e.board.create("x", complexity="large")
    assert e._resolver_model(t, 0) == "haiku" and e._resolver_model(t, 1) == "sonnet"
    t = e.board.update(t.id, risk="sensitive")
    assert e._resolver_model(t, 0) == "sonnet" and e._resolver_model(t, 1) == "opus"
    cfg.roles["resolver"].model = "opus"
    assert e._resolver_model(t, 0) == "opus"


def test_merge_verify_command_runs_in_the_background_without_marking_the_engine_busy(cfg, tmp_path):
    cfg.git.verify_command = "make test"
    e, t, _ = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                        {"app.py": _replace(5, "feature\n")})  # different lines: merges cleanly
    assert e.merge(t) is False  # tests run in the background
    assert e.busy is None
    settle(e)
    assert e.runner.verified == ["make test"]
    assert e.board.get(t.id).status == "done"
