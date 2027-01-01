"""What sensitive means, its reason, and that a split part is rated on its own (T-670)."""

import pytest

from koi import prompts, risk
from koi.board import parse
from koi.views import ticket as ticket_view
from koi.web.api_board import ticket_row

from conftest import write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet

WHY = "Deletes older backups."
DEFINITION = "undoing the code does not repair"


def build(cfg, result, meta=None):
    """One build run with this result.json; returns (engine, ticket)."""
    def agent(role, spec):
        happy_agent(role, spec)
        if role == "builder":
            write_result(spec, {"status": "success", "summary": "built", **result})

    e = make_engine(cfg, agent)
    t = e.board.create("Job", complexity="small", **(meta or {}))
    e.board.update(t.id, status="planned", role="programmer")
    run_until_quiet(e)
    return e, e.board.get(t.id)


def test_sensitive_with_reason_is_stored_and_shown(cfg):
    e, t = build(cfg, {"risk": "sensitive", "risk_reason": WHY, "complexity": "small"})
    assert (t.meta["risk"], t.meta["risk_reason"], t.meta["complexity"]) == ("sensitive", WHY, "small")
    shown = ticket_view.render(cfg, e.board, e.store, t.id)
    assert "small, risk sensitive: Deletes older backups." in shown
    assert ticket_row(t, e.store, {})["risk_text"] == "risk sensitive: Deletes older backups."
    assert risk.NO_REASON not in t.body


@pytest.mark.parametrize("given", [{}, {"risk_reason": "  "}, {"risk_reason": ["x"]}])
def test_sensitive_without_reason_is_normal_and_logged(cfg, given):
    e, t = build(cfg, {"risk": "sensitive", **given})
    assert t.meta["risk"] == "normal" and not t.meta.get("risk_reason")
    assert t.body.count(risk.NO_REASON) == 1 and t.status in ("ready_to_merge", "done")
    assert ticket_row(t, e.store, {})["risk_text"] == ""


def test_old_sensitive_ticket_keeps_its_rating_until_rated_again(cfg):
    e, t = build(cfg, {}, {"risk": "sensitive"})
    assert t.meta["risk"] == "sensitive"
    assert "risk sensitive" in ticket_view.render(cfg, e.board, e.store, t.id)


def test_a_normal_rating_drops_the_old_reason(cfg):
    _, t = build(cfg, {"risk": "normal"}, {"risk": "sensitive", "risk_reason": WHY})
    assert t.meta["risk"] == "normal" and not t.meta["risk_reason"]


def test_small_sensitive_starts_on_the_medium_tier(cfg):
    e, t = build(cfg, {}, {"risk": "sensitive", "risk_reason": WHY})
    assert t.meta["complexity"] == "small"
    first = [r for r in e.store.runs(t.id, 10) if r["role"] == "builder"][0]
    assert (first["complexity"], first["model"]) == ("small", cfg.models.medium), first["model_reason"]


def test_split_parts_are_rated_on_their_own(cfg, tmp_path):
    e = make_engine(cfg, lambda *a: None)
    parent = e.board.create("Big", risk="sensitive", risk_reason=WHY)
    heads = {"01-unrated": "", "02-noreason": "risk: sensitive\n",
             "03-reason": f"risk: sensitive\nrisk_reason: {WHY}\n"}
    files = []
    for name, head in heads.items():
        files.append(tmp_path / f"{name}.md")
        files[-1].write_text(f"---\ntitle: {name}\n{head}---\nbody\n")
        assert parse(files[-1].read_text())[0]["title"] == name
    unrated, unreasoned, rated = [e.board.get(i) for i in e._import_tickets(parent, files)]
    assert "risk" not in unrated.meta and "risk_reason" not in unrated.meta
    assert unreasoned.meta["risk"] == "normal" and risk.NO_REASON in unreasoned.body
    assert (rated.meta["risk"], rated.meta["risk_reason"]) == ("sensitive", WHY)


def test_the_definition_exists_once_and_every_rating_role_has_it():
    files = [p for p in prompts.PACKAGE_ROLES.glob("*.md") if DEFINITION in p.read_text()]
    assert [p.name for p in files] == ["_common.md"]
    for role in ("builder", "uiux", "architect"):
        assert prompts.system_prompt(role).count(DEFINITION) == 1
