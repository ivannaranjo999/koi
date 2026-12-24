"""T-487: one reading of the queue snapshot feeds the short words and the sentences of `koi ls --json`."""
from koi import cli
from koi.queue_places import other_work, places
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
    assert cli._queue_notes(SNAP) == {
        "T-1": "running: merge_check (no AI)", "T-2": "running: tester", "T-3": "next #2", "T-4": "next #-",
        "T-5": "waits: waits for T-3", "T-6": "waits: new_code"}  # the merge line has no sentence in --json
    words = notes.of(SNAP, [])
    assert words.keys() == places(SNAP).keys()
    assert [words[i].word for i in ("T-1", "T-3", "T-4", "T-7")] == ["running", "next 2", "next -", "merging"]
    assert words["T-1"].who == "merge check" and words["T-3"].rank == 2
    assert notes.of(SNAP, [], alive=False)["T-1"].word == "stopped"


def test_no_snapshot():
    assert places(None) == places({}) == {} and other_work(None) == [] and cli._queue_notes(None) == {}
