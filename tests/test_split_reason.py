"""T-238: split_reason is kept on children and recorded in the split decision."""

from conftest import write_result
from test_engine import make_engine


def _split(cfg, files):
    def splitter(role, spec):
        if role == "planner":
            d = spec.workdir / "out" / "tickets"
            for name, text in files.items():
                (d / name).write_text(text)
            write_result(spec, {"status": "success", "summary": "split"})

    e = make_engine(cfg, splitter)
    t = e.board.create("Big")
    e.tick()
    e.tick()
    d = [x for x in e.store.decisions(t.id) if x["kind"] == "split"][0]
    return e, t, d


def test_reason_stored_and_recorded(cfg):
    e, t, d = _split(cfg, {"01-a.md": "---\ntitle: A\nrole: programmer\nsplit_reason: parts are independent\n---\n## Plan\nx\n"})
    assert d["choice"] == "split" and d["reason"] == "parts are independent"
    assert e.board.get(d["data"]["children"][0]).meta["split_reason"] == "parts are independent"


def test_missing_reason_still_splits(cfg):
    e, t, d = _split(cfg, {"01-a.md": "---\ntitle: A\nrole: programmer\n---\n## Plan\nx\n"})
    assert d["choice"] == "split" and d["reason"] == "no reason given" and d["data"]["children"]
    assert e.board.get(t.id).status == "split"
