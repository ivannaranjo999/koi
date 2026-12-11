from __future__ import annotations

from test_engine import make_engine

from koi import doctor


def note(body="text", updated="2026-12-08"):
    return f"---\nupdated: {updated}\n---\n{body}\nSee [[Map]].\n"


def _pending(cfg, tid, files):
    d = cfg.brain_pending_dir / tid
    d.mkdir(parents=True)
    for name, text in files.items():
        (d / name).write_text(text)
    return d


def _eng(cfg):
    return make_engine(cfg, lambda role, spec: None)


def test_split_parent_close_settles_brain(cfg):
    e = _eng(cfg)
    p = e.board.create("Parent", status="split")
    e.board.create("Kid", status="done", parent=p.id)
    d = _pending(cfg, p.id, {"Decisions.md": "- 2026-12-10 chose X\n"})
    e._close_split_parents()
    assert e.board.get(p.id).status == "done"
    assert not d.exists()
    assert "chose X" in (cfg.brain_dir / "Decisions.md").read_text()
    e._close_split_parents()
    e._settle_brain_pending()
    assert (cfg.brain_dir / "Log.md").read_text().count(f"{p.id}") == 1


def test_stuck_done_folder_stale_note_safe(cfg):
    e = _eng(cfg)
    t = e.board.create("Old", status="done")
    cfg.brain_dir.mkdir(parents=True)
    (cfg.brain_dir / "Brief.md").write_text(note("live"))
    d = _pending(cfg, t.id, {"Brief.md": note("stale"), "Decisions.md": "- 2026-12-10 kept\n"})
    e._settle_brain_pending()
    assert not d.exists()
    assert (cfg.brain_dir / "Brief.md").read_text() == note("live")
    assert "kept" in (cfg.brain_dir / "Decisions.md").read_text()
    assert any(ev["kind"] == "brain_skipped" for ev in e.store.events(limit=50))


def test_dropped_removed_active_untouched(cfg):
    e = _eng(cfg)
    dr = e.board.create("Dropped", status="dropped")
    act = e.board.create("Active", status="review")
    d1 = _pending(cfg, dr.id, {"Brief.md": note("x")})
    d2 = _pending(cfg, act.id, {"Brief.md": note("y")})
    d3 = _pending(cfg, "T-999", {"Brief.md": note("z")})
    e._settle_brain_pending()
    assert not d1.exists() and d2.exists() and d3.exists()
    assert not (cfg.brain_dir / "Brief.md").exists()


def test_doctor_warns_on_leftovers(cfg):
    e = _eng(cfg)
    assert doctor.check_brain_pending(cfg)[0].ok
    t = e.board.create("Old", status="dropped")
    _pending(cfg, t.id, {"Brief.md": note()})
    c = doctor.check_brain_pending(cfg)[0]
    assert not c.ok and not c.required and t.id in c.detail


def test_split_parent_with_blocking_action_keeps_folder(cfg):
    e = _eng(cfg)
    acts = [{"id": "A1", "what": "Add key", "blocking": True, "status": "open"}]
    p = e.board.create("Parent", status="split", human_actions=acts)
    e.board.create("Kid", status="done", parent=p.id)
    d = _pending(cfg, p.id, {"Decisions.md": "- 2026-12-10 chose X\n"})
    e._close_split_parents()
    assert e.board.get(p.id).status == "needs_human"
    assert d.exists()
    assert not [ev for ev in e.store.events() if ev["kind"] == "brain_error"]


def test_doctor_brain_off_is_ok(cfg):
    e = _eng(cfg)
    t = e.board.create("Old", status="dropped")
    _pending(cfg, t.id, {"Brief.md": note()})
    cfg.brain.enabled = False
    c = doctor.check_brain_pending(cfg)[0]
    assert c.ok and "off" in c.detail
