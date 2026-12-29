"""T-487: one reading of the queue snapshot feeds the short words and the sentences of `koi get tickets -o json`."""
from koi.commands import get_cmd
from koi.queue_places import other_work, places, waits
from koi.views import notes

SNAP = {
    "running": [{"id": "T-1", "ticket": "T-1", "role": "merge_check", "model": "no AI"},
                {"id": "deploy-dev", "ticket": None, "role": "deploy"}, {"id": "T-2", "role": "tester"}],
    "next": [{"id": "T-1", "rank": 1}, {"id": "T-3", "rank": 2}, {"id": "T-4"}],
    "waiting": [{"code": "depends_on", "entries": [
                    {"id": "T-3"}, {"id": "T-5", "reasons": [{"code": "x", "text": "no"},
                                                             {"code": "depends_on", "text": "waits for T-3"}]}]},
                {"code": "new_code", "entries": [{"id": "T-6"}]}],
    "merge_queue": [{"id": "T-5", "stage": "merging"}, {"id": "T-7", "stage": "merging"}, {"id": "T-8"}]}


def test_the_first_place_counts():
    got = places(SNAP)
    assert {i: p.kind for i, p in got.items()} == {
        "T-1": "running", "T-2": "running", "T-3": "next", "T-4": "next", "T-5": "waiting", "T-6": "waiting",
        "T-7": "line", "T-8": "line"}
    assert got["T-5"].reason["text"] == "waits for T-3" and other_work(SNAP) == ["deploy-dev"]


def test_sentences_and_words_come_from_the_same_places():
    assert get_cmd._queue_notes(SNAP) == {
        "T-1": "running: merge_check (no AI)", "T-2": "running: tester", "T-3": "next #2", "T-4": "next #-",
        "T-5": "waits: waits for T-3", "T-6": "waits: new_code"}  # the merge line has no sentence in --json
    words = notes.of(SNAP, [])
    assert words.keys() == places(SNAP).keys()
    assert [words[i].word for i in ("T-1", "T-3", "T-4", "T-7")] == ["merge check", "next 2", "next -", "merging"]
    assert words["T-1"].text(False, wide=True) == "> merge check, no AI" and words["T-3"].rank == 2
    assert notes.of(SNAP, [], alive=False)["T-1"].word == "stopped"


def test_every_ticket_that_does_not_run_has_a_wait_label():
    got = waits(SNAP)
    assert got.keys() == places(SNAP).keys() - {"T-1", "T-2"}
    assert got["T-4"]["label"] == "waiting for a free slot" and got["T-8"]["label"] == "waiting · merge queue"
    assert got["T-5"] == {"label": "waiting · other ticket", "why": "waits for T-3"}
    for code, label in (("usage_slow", "waiting · paced"), ("paused", "waiting · paused"), ("no_slot", "waiting for a free slot")):
        limit = {"code": code, "text": "the limit"}  # what holds or slows everyone also holds what is next
        assert waits({"now": {"limit": limit}, "next": [{"id": "T-1"}]})["T-1"]["label"] == label


def test_no_snapshot():
    assert waits(None) == {}
    assert places(None) == places({}) == {} and other_work(None) == [] and get_cmd._queue_notes(None) == {}


def test_a_narrow_terminal_leaves_room_for_the_title():
    row = {"id": "T-1", "ticket": "T-1", "role": "merge", "ai": False, "doing": "resolving conflicts (rules)"}
    note = notes.of({"running": [row]}, [])["T-1"]
    assert note.text(False) == "> resolving conflicts"
    assert note.text(False, wide=True) == "> resolving conflicts (rules), no AI"
