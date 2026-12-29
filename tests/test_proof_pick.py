"""Which proof files are kept when a run left more than koi shows (T-620)."""
from collections import Counter

import pytest

from koi import proof, proof_pick

# The shape of T-567, the phone check: 72 pictures of four screens; by name the first 12 were all `desktop-*`.
PAGES = ("board", "costs", "done", "home", "needs", "pond", "run", "speed", "ticket")
T567 = [f"{screen}-{page}-{light}.png" for screen in ("desktop", "phone", "s360", "tablet")
        for page in PAGES for light in ("day", "night")]


@pytest.fixture
def run(tmp_path):
    def collect(shots=(), texts=(), show_first=None, same=()):
        out = tmp_path / "out"
        for sub, names in (("shots", shots), ("proof", texts)):
            (out / sub).mkdir(parents=True, exist_ok=True)
            for n in names:
                (out / sub / n).write_bytes(b"same" if n in same else f"{sub}/{n}".encode())
        got = proof.collect(out, tmp_path / "dest", 1, "builder", show_first)
        return got, [f["name"] for f in got.files], proof.latest(tmp_path / "dest")
    return collect


def test_72_pictures_show_every_screen_day_and_night(run):
    assert len(T567) == 72
    got, names, latest = run(T567)
    assert Counter(n.split("-")[0] for n in names) == {"desktop": 3, "phone": 3, "s360": 3, "tablet": 3}
    assert len({(n.split("-")[0], n.split("-")[2]) for n in names}) == 8  # each screen by day and by night
    assert {n.split("-")[1] for n in names} == set(PAGES)
    assert latest["left_out"] == "12 of 72 pictures" and got.skipped == ["kept 12 of 72 pictures"]


def test_the_agents_choice_comes_first(run):
    first = ["tablet-pond-night.png", "out/shots/phone-home-day.png", "tablet-pond-night.png"]
    _, names, latest = run(T567, show_first=first)
    assert names[:2] == ["tablet-pond-night.png", "phone-home-day.png"]
    assert len(set(names)) == 12 and {n.split("-")[0] for n in names} == {"desktop", "phone", "s360", "tablet"}
    assert latest["left_out"] == "12 of 72 pictures"


def test_a_choice_of_more_than_12_keeps_its_first_12(run):
    first = [n for n in T567 if n.startswith("phone")]
    assert run(T567, show_first=first)[1] == first[:12]


def test_a_choice_with_missing_files(run):
    got, names, _ = run(T567, show_first=["gone.png", "../../secret.png", "proof/phone-home-day.png", 5, "", "s360-run-day.png"])
    assert names[0] == "s360-run-day.png" and len(names) == 12
    assert got.skipped[:3] == [f"show_first {n}: no such file" for n in ("gone.png", "../../secret.png", "proof/phone-home-day.png")]


@pytest.mark.parametrize("choice", ["phone-home-day.png", {"a": 1}, 7, []])
def test_a_choice_that_is_no_list_is_no_choice(run, choice):
    got, names, _ = run(T567, show_first=choice)
    assert len(names) == 12 and got.skipped == ["kept 12 of 72 pictures"]


def test_the_same_picture_is_kept_once(run):
    both = "desktop-board-allcolumns.png"
    got, names, latest = run([both, "phone-a.png"], [both, "copy.png"], same={both, "copy.png"})
    assert names == ["copy.png", "phone-a.png"] and latest["left_out"] == ""
    assert got.skipped == [f"proof/{both}: same picture as proof/copy.png", f"shots/{both}: same picture as proof/copy.png"]


def test_the_name_the_agent_chose_wins_over_its_double(run):
    assert run(["a.png", "b.png", "c.png"], show_first=["b.png"], same={"a.png", "b.png"})[1] == ["b.png", "c.png"]


def test_texts_that_are_equal_are_both_kept(run):
    assert run(texts=["a.txt", "b.txt"], same={"a.txt", "b.txt"})[1] == ["a.txt", "b.txt"]


def test_different_pictures_with_one_name_are_both_kept(run):
    assert run(["x.png"], ["x.png", "shots-x.png"])[1] == ["shots-x.png", "x.png", "shots-shots-x.png"]


def test_fewer_than_12_are_all_kept_in_order(run):
    got, names, latest = run(T567[:11])
    assert names == T567[:11] and got.skipped == [] and latest["left_out"] == ""
    assert run(T567[:12])[1] == T567[:12]


def test_texts_and_pictures_do_not_push_each_other_out(run):
    texts = [f"{c}check.txt" for c in "abcdefghijklmnop"]
    _, names, latest = run(T567, texts)
    kinds = Counter(proof_pick.kind(n) for n in names)
    assert kinds["image"] >= 4 and kinds["text"] >= 4
    assert latest["left_out"] == f"{kinds['image']} of 72 pictures, {kinds['text']} of 16 text files"


def test_pages_first_and_numbered_names_are_mixed_too(run):
    names = [f"{i:02}-{page}-{screen}.png" for i, (page, screen) in enumerate(
        (p, s) for p in ("board", "home", "pond") for s in ("desktop", "phone", "tablet", "wide", "zoom"))]
    kept = [n.split("-")[1:] for n in run(names)[1]]
    assert Counter(p for p, _ in kept) == {"board": 4, "home": 4, "pond": 4}
    assert len({s for _, s in kept}) == 5


def test_a_picture_that_is_too_large_counts_as_left_out(run, monkeypatch):
    monkeypatch.setattr(proof, "MAX_IMAGE", 20)
    _, names, latest = run(["a.png", "a-very-long-name-is-a-large-file.png"])
    assert names == ["a.png"] and latest["left_out"] == "1 of 2 pictures"


def test_runs_of_an_older_koi_say_nothing():
    assert proof.left_out({"files": [{"kind": "image"}]}) == ""
    assert proof.left_out({"files": [], "of": {"image": "x"}}) == "" and proof.left_out({"files": [], "of": 3}) == ""
