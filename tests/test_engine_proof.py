"""Proof gate before review and proof in run prompts (T-416)."""

import json

from koi import paths, proof

from conftest import git, write_result
from engine_helpers import _planned, happy_agent, make_engine, run_until_quiet
from workflows import planner_roles

REASON = "docs only, nothing to run"


def agent(proofs=(), result=None, uiux_proof=False):
    """A builder that commits; its Nth run leaves proof when `proofs[N]` is true (the last value repeats)."""
    seen = {"builder": 0, "programmer": 0, "uiux": 0, "ctx": {}, "prompts": {}}

    def script(role, spec):
        seen["prompts"].setdefault(role, []).append((spec.workdir / "ctx" / "prompt.md").read_text())
        if role == "reviewer":
            d = spec.workdir / "ctx" / "proof"
            seen["ctx"][role] = sorted(p.name for p in d.iterdir()) if d.is_dir() else []
        if role not in ("builder", "programmer", "uiux"):
            return happy_agent(role, spec)
        repo = spec.workdir / "repo"
        (repo / "feature.py").write_text(f"print('{role}')  # run {spec.run_id}\n")
        git("add", ".", cwd=repo)
        git("commit", "-q", "-m", f"{spec.ticket_id}: {role}", cwd=repo)
        n, seen[role] = seen[role], seen[role] + 1
        if role != "uiux" and proofs and proofs[min(n, len(proofs) - 1)] or role == "uiux" and uiux_proof:
            (spec.workdir / "out" / "proof").mkdir(parents=True, exist_ok=True)
            (spec.workdir / "out" / "proof" / "run.txt").write_text("$ python feature.py\nhi\n")
        write_result(spec, {"status": "success", "summary": "built", **(result or {})})

    return script, seen


def run(cfg, script, **meta):
    e = make_engine(cfg, script)
    t = _planned(e)
    if meta:
        e.board.update(t.id, **meta)
    run_until_quiet(e)
    return e, e.board.get(t.id)


def choices(e, tid):
    return [d["choice"] for d in reversed(e.store.decisions(tid)) if d["kind"] == "proof"]


def roles(e):
    return [r for r, _ in e.runner.started]


def coordinator_text(e, tid):
    return "\n".join(p.read_text() for p in e.board.handoffs(tid) if p.name.endswith("coordinator.md"))


def test_proof_is_kept_noted_and_shown_to_the_reviewer(cfg):
    script, seen = agent(proofs=[True])
    e, t = run(cfg, script)
    assert t.status == "ready_to_merge"
    assert choices(e, t.id) == ["attached"]
    dest = paths.proofs_dir(cfg.name) / t.id
    assert [f["name"] for f in proof.latest(dest)["files"]] == ["run.txt"]
    assert json.loads((dest / "proof.json").read_text())["runs"][0]["role"] == "builder"
    assert t.meta["proof"] == 1 and t.meta["proof_new"] == 0
    assert "$ python feature.py" in coordinator_text(e, t.id)
    assert seen["ctx"] == {"reviewer": ["run.txt"]}


def test_proof_is_shown_to_the_reviewer(cfg):
    cfg.workflow = planner_roles()
    script, seen = agent(proofs=[True])
    run(cfg, script)
    assert seen["ctx"] == {"reviewer": ["run.txt"]}


def test_require_without_proof_counts_an_attempt_then_passes_with_it(cfg):
    cfg.proof.run_command, cfg.proof.url = "python feature.py", "http://localhost:1"
    script, _ = agent(proofs=[False, True])
    e = make_engine(cfg, script)
    t = _planned(e)
    e.tick()
    e.tick()
    t = e.board.get(t.id)
    assert t.meta["attempts"] == 1 and t.role == "programmer"
    assert "reviewer" not in roles(e)
    note = coordinator_text(e, t.id)
    assert "out/proof/" in note and "`python feature.py`" in note and "http://localhost:1" in note
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert choices(e, t.id) == ["missing", "attached"]
    assert roles(e)[:3] == ["builder", "builder", "reviewer"]


def test_reason_from_result_passes(cfg):
    script, _ = agent(result={"no_proof": REASON})
    e, t = run(cfg, script)
    assert t.status == "ready_to_merge" and choices(e, t.id) == ["none"]
    assert REASON in t.body and not t.meta.get("no_proof_reason")


def test_reason_from_ticket_passes(cfg):
    script, _ = agent()
    e, t = run(cfg, script, no_proof=REASON)
    assert t.status == "ready_to_merge" and choices(e, t.id) == ["none"]


def test_warn_goes_to_review_with_a_note(cfg):
    cfg.proof.mode = "warn"
    script, _ = agent()
    e, t = run(cfg, script)
    assert t.status == "ready_to_merge" and choices(e, t.id) == ["missing"]
    assert "No proof attached" in coordinator_text(e, t.id)


def test_off_collects_nothing_and_leaves_the_prompt_alone(cfg):
    cfg.proof.mode = "off"
    script, seen = agent(proofs=[True])
    e, t = run(cfg, script)
    assert t.status == "ready_to_merge" and choices(e, t.id) == []
    assert not (paths.proofs_dir(cfg.name) / t.id).exists()
    assert "Proof before review" not in seen["prompts"]["builder"][0]


def test_first_coding_role_proof_counts_for_the_round(cfg):
    script, seen = agent(proofs=[True])
    e, t = run(cfg, script, then_roles=["uiux"])
    assert t.status == "ready_to_merge" and choices(e, t.id) == ["attached"]
    assert roles(e)[:3] == ["builder", "uiux", "reviewer"]


def test_small_ticket_is_gated(cfg):
    cfg.workflow = planner_roles()
    script, _ = agent()
    e, t = run(cfg, script, complexity="small")
    assert "missing" in choices(e, t.id)
    assert "tester" not in roles(e)


def test_the_agents_choice_is_kept_and_the_reviewer_is_told_what_is_missing(cfg):
    script, seen = agent(proofs=[True], result={"show_first": ["phone-home.png"]})

    def many(role, spec):
        if role == "builder":
            shots = spec.workdir / "out" / "shots"
            shots.mkdir(parents=True)
            for i in range(20):
                (shots / f"desktop-{i:02}.png").write_bytes(bytes([i]))
            (shots / "phone-home.png").write_bytes(b"phone")
        return script(role, spec)

    e, t = run(cfg, many)
    assert t.status == "ready_to_merge"
    assert proof.latest(paths.proofs_dir(cfg.name) / t.id)["files"][0]["name"] == "phone-home.png"
    assert "phone-home.png" in seen["ctx"]["reviewer"] and len(seen["ctx"]["reviewer"]) == 12
    assert "koi kept 11 of 21 pictures of the latest run." in coordinator_text(e, t.id)


def test_prompt_lines_only_when_set(cfg):
    script, seen = agent(proofs=[True])
    run(cfg, script)
    first = seen["prompts"]["builder"][0]
    assert "Proof before review" in first and "at most 12 of these files" in first and '"show_first": [' in first
    assert "How to run the product" not in first and "Page to check" not in first
    assert "Proof before review" not in seen["prompts"]["reviewer"][0]


def test_collect_error_is_recorded_and_counts_as_no_proof(cfg, monkeypatch):
    def boom(*a):
        raise RuntimeError("disk")

    monkeypatch.setattr(proof, "collect", boom)
    script, _ = agent(proofs=[True])
    e, t = run(cfg, script)
    assert "reviewer" not in roles(e)
    assert any(ev["kind"] == "proof_error" for ev in e.store.events(limit=200))


def test_imported_ticket_keeps_no_proof(cfg, tmp_path):
    e = make_engine(cfg, happy_agent)
    parent = e.board.create("Parent")
    f = tmp_path / "01-docs.md"
    f.write_text(f"---\ntitle: Docs\nno_proof: {'x' * 400}\n---\nbody\n")
    child = e._import_tickets(parent, [f])[0]
    assert e.board.get(child).meta["no_proof"] == "x" * 300
