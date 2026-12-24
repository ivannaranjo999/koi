"""Merge queue state on Merging cards (T-294): the badge stage and the "no AI" label, read only."""

from koi.web import assets
from types import SimpleNamespace

from koi.store import Store
from koi.web import api_board


def tk(status="ready_to_merge", tid="T-1"):
    return SimpleNamespace(id=tid, status=status)


def test_only_ready_to_merge_tickets_get_a_stage(tmp_path):
    store = Store(tmp_path / "k.db")
    assert api_board.merge_stage(tk("in_progress"), store, []) is None
    assert api_board.merge_stage(tk("done"), store, []) is None


def test_stages_follow_the_engine_background_state(tmp_path):
    store = Store(tmp_path / "k.db")
    stage = lambda bg: api_board.merge_stage(tk(), store, bg)["stage"]  # noqa: E731
    assert stage([]) == "preparing"  # queued for a slot, or being prepared
    assert stage([{"kind": "rules", "ticket": "T-1"}]) == "preparing"  # rule commands resolve conflicts
    assert stage([{"kind": "merge", "ticket": "T-1"}]) == "tests"
    assert stage([{"kind": "hotfix", "ticket": "T-1"}]) == "tests"
    assert stage([{"kind": "landing", "ticket": "T-1"}]) == "landing"
    assert stage([{"kind": "merge", "ticket": "T-2"}]) == "preparing"  # another ticket's merge


def test_a_parked_merge_waits_for_the_resolver(tmp_path):
    store = Store(tmp_path / "k.db")
    store.set("merge_parked:T-1", '{"why": "paused"}')
    assert api_board.merge_stage(tk(), store, [{"kind": "merge", "ticket": "T-1"}])["stage"] == "resolver"
    assert api_board.merge_stage(tk(), store, [])["label"] == "waiting for resolver"


def test_labels_cover_every_stage(tmp_path):
    assert set(api_board.MERGE_STAGE_LABELS) == {"preparing", "tests", "resolver", "landing"}
    assert len(set(api_board.MERGE_STAGE_LABELS.values())) == len(api_board.MERGE_STAGE_LABELS)


def test_no_ai_label_only_when_no_resolver_or_programmer_took_part(tmp_path):
    store = Store(tmp_path / "k.db")
    assert api_board.merge_stage(tk(), store, [])["no_ai"] is True  # nothing happened yet
    store.event("merge", "kind=none", "T-1")  # a clean merge is still no AI
    assert api_board.merge_stage(tk(), store, [{"kind": "merge", "ticket": "T-1"}])["no_ai"] is True
    store.event("conflict", "resolution=auto files=a.py", "T-1")  # rule commands: still no AI
    assert api_board.merge_stage(tk(), store, [])["no_ai"] is True
    store.event("conflict", "resolution=resolver files=a.py", "T-1")
    assert api_board.merge_stage(tk(), store, [])["no_ai"] is False
    store.event("conflict", "resolution=programmer files=a.py", "T-2")
    assert api_board.merge_stage(tk(tid="T-2"), store, [])["no_ai"] is False


def test_the_waiting_resolver_never_says_no_ai(tmp_path):
    store = Store(tmp_path / "k.db")
    store.set("merge_parked:T-1", "{}")
    assert api_board.merge_stage(tk(), store, [])["no_ai"] is False


def test_ticket_row_carries_the_stage(tmp_path):
    store = Store(tmp_path / "k.db")
    stage = api_board.merge_stage(tk(), store, [{"kind": "merge", "ticket": "T-1"}])
    row = api_board.ticket_row(SimpleNamespace(id="T-1", status="ready_to_merge", origin="ready_to_merge", title="x", role="auto", priority=2,
                                            kind="feature", depends_on=[], meta={}, human_actions=[],
                                            text=lambda: ""),
                            store, {}, merge=stage)
    assert row["merge_stage"]["label"] == "tests running"


def test_each_stage_tag_has_its_own_style_in_the_css():
    """Stage tags are told apart by text and by colour: tests running (green), landing (accent), waiting (amber)."""
    import re
    from koi.web import assets
    text = assets.css_bundle().decode()
    for stage in api_board.MERGE_STAGE_LABELS:
        assert f".tag.merge-{stage}" in text or stage == "preparing", stage
    landing = re.search(r"\.tag\.merge-landing\{([^}]*)\}", text).group(1)
    tests = re.search(r"\.tag\.merge-tests\{([^}]*)\}", text).group(1)
    assert landing != tests
