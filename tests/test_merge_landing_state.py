"""T-294: while a merge is pushed, the engine's background state names the ticket (`landing`) for the dashboard."""

from conftest import settle
from test_conflicts import _replace, _scenario, resolving_agent
from test_merge_parked import _clean_ticket

from koi import gitmerge


def test_landing_is_reported_only_while_the_push_runs(cfg, tmp_path, monkeypatch):
    e, _t, _remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                               {"app.py": _replace(1, "feature\n")})
    clean = _clean_ticket(e, cfg)
    seen = []
    real = gitmerge.publish_merge

    def spy(*a, **kw):
        seen.append([b for b in e.background_state() if b["kind"] == "landing"])
        return real(*a, **kw)

    monkeypatch.setattr(gitmerge, "publish_merge", spy)
    e.sync_remote(force=True)
    settle(e)
    assert e.board.get(clean.id).status == "done"
    assert seen and seen[0] == [{"kind": "landing", "ticket": clean.id, "state": "pushing to the base branch"}]
    assert e._landing is None
    assert not [b for b in e.background_state() if b["kind"] == "landing"]
