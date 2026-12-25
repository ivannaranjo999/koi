"""The architecture scan (no AI): changed files, growing files, twin functions and the report."""
import os

import pytest
from conftest import git

from koi import archscan, archtwins
from koi.config import CodeConfig

FORMAT_TIME = '''from datetime import datetime


def format_time(ts):
    """Clock time."""
    moment = datetime.fromtimestamp(ts)
    return moment.strftime("%H:%M")
'''
TIME_TEXT = '''def time_text(when, zone=None):
    local = when.astimezone(zone)
    return local.strftime("%d %b %H:%M")
'''


def commit(repo, files, msg="c", date=None):
    for name, text in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if text is None:
            p.unlink()
        else:
            p.write_bytes(text if isinstance(text, bytes) else text.encode())
    git("add", "-A", cwd=repo)
    old = {k: os.environ.get(k) for k in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE")}
    if date:
        os.environ.update({k: date for k in old})
    try:
        git("commit", "-q", "-m", msg, cwd=repo)
    finally:
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.update({k: v})
    return git("rev-parse", "HEAD", cwd=repo)


def names(twins):
    return [(t.kind, {t.a.name, t.b.name}) for t in twins]


def test_seeded_time_formatters_are_found_and_reported(repo):
    base = git("rev-parse", "HEAD", cwd=repo)
    commit(repo, {"a.py": FORMAT_TIME, "b.py": TIME_TEXT})
    found = archscan.twins(repo, "HEAD")
    assert names(found) == [("similar body", {"format_time", "time_text"})]
    assert "strftime" in found[0].reason and "time" in found[0].reason
    text = archscan.report(repo, base, "HEAD", CodeConfig())
    assert "`format_time` (a.py:4) and `time_text` (b.py:1)" in text
    assert "not findings" in text and "moment" not in text


def test_minimal_formatters_are_found_too(repo):
    commit(repo, {"a.py": 'def format_time(t):\n    return t.strftime("%H")\n',
                  "b.py": 'def time_text(when):\n    text = when.strftime("%d %b")\n    return text.lower()\n'})
    assert names(archscan.twins(repo, "HEAD")) == [("similar body", {"format_time", "time_text"})]


def test_unrelated_functions_are_not_reported(repo):
    commit(repo, {"a.py": FORMAT_TIME, "b.py": '''def load_users(path):
    lines = path.read_text().splitlines()
    return [line.strip() for line in lines]
''', "c.py": '''def send_mail(server, text):
    server.connect()
    server.post(text)
'''})
    assert archscan.twins(repo, "HEAD") == []


BODY = '''def {name}({arg}, limit=3):
    total = 0
    for item in {arg}:
        if item.size > {n}:
            total += helper(item, retry={n})
    return total
'''


def test_same_body_with_other_names_and_constants(repo):
    commit(repo, {"a.py": BODY.format(name="count", arg="rows", n=1),
                  "b.py": "class Box:\n" + "".join("    " + line + "\n" for line in
                                                   BODY.format(name="sum_up", arg="things", n=7).splitlines()),
                  "c.py": BODY.format(name="third", arg="z", n=0)})
    found = archscan.twins(repo, "HEAD")
    assert names(found) == [("same body", {"count", "Box.sum_up"}), ("same body", {"count", "third"})]
    assert found[0].b.line == 2


def test_other_helpers_or_flags_are_another_body(repo):
    other = BODY.format(name="b", arg="rows", n=1).replace("item.size", "item.age").replace("helper", "tool")
    commit(repo, {"a.py": BODY.format(name="a", arg="rows", n=1), "b.py": other})
    assert archscan.twins(repo, "HEAD") == []


def test_trivial_equal_bodies_do_not_count(repo):
    commit(repo, {"a.py": "def left(a):\n    return a.x\n", "b.py": "def right(b):\n    return b.x\n"})
    assert archscan.twins(repo, "HEAD") == []


def test_same_name_in_two_modules_but_not_plugins_or_methods(repo):
    files = {f"m{i}.py": f"def rows():\n    return {i}\n\n\ndef main():\n    pass\n" for i in range(4)}
    files["a.py"] = "def slug(t):\n    return t.lower()\n\n\nclass A:\n    def go(self):\n        return 1\n"
    files["b.py"] = "def slug(t):\n    return t.strip()\n\n\nclass B:\n    def go(self):\n        return 2\n"
    commit(repo, files)
    assert names(archscan.twins(repo, "HEAD")) == [("same name", {"slug"})]


def test_js_is_compared_by_name_only(repo):
    commit(repo, {"a.js": "\nfunction fmtTime(t) { return 1; }\nconst pad = (n) => n;\nconst size = 3;\n",
                  "b.ts": "export function fmtTime(d: Date) { return 2; }\n",
                  "c.js": "const size = 3;\nconst tidy = async (n) => n;\n",
                  "d.py": "def pad(n):\n    return n\n"})
    found = archscan.twins(repo, "HEAD")
    assert names(found) == [("same name", {"fmtTime"})]
    assert (found[0].a.line, found[0].b.line) == (2, 1)


def test_focus_comes_first(repo):
    commit(repo, {"a.py": BODY.format(name="count", arg="rows", n=1),
                  "b.py": BODY.format(name="third", arg="z", n=0),
                  "c.py": "def slug(t):\n    return t.lower()\n", "d.py": "def slug(t):\n    return t.strip()\n"})
    assert [t.kind for t in archscan.twins(repo, "HEAD")] == ["same body", "same name"]
    found = archscan.twins(repo, "HEAD", ["d.py"])
    assert [(t.kind, t.in_focus) for t in found] == [("same name", True), ("same body", False)]


def test_tests_vendored_generated_and_links_are_left_out(repo):
    copies = ["tests/x.py", "web/__tests__/x.py", "test_x.py", "vendor/x.py", "lib/x.py"]
    commit(repo, {**{p: FORMAT_TIME for p in copies}, "a.py": FORMAT_TIME,
                  "gen.py": "# Code generated by tool. DO NOT EDIT.\n" + FORMAT_TIME,
                  ".gitattributes": "lib/** linguist-vendored\n"})
    (repo / "link.py").symlink_to("a.py")
    head = commit(repo, {})
    assert archscan.twins(repo, head) == []
    assert [h.path for h in archscan.changed(repo, None, head)] == ["a.py"]


def test_changed_counts_commits_and_lines(repo):
    base = git("rev-parse", "HEAD", cwd=repo)
    commit(repo, {"a.go": "1\n", "b.py": "1\n2\n3\n", "notes.md": "x\n", "gone.py": "1\n"})
    head = commit(repo, {"a.go": "1\n2\n", "gone.py": None})
    commit(repo, {"b.py": "later\n"})
    assert archscan.changed(repo, base, head) == [archscan.Hot("a.go", 2, 2, 2), archscan.Hot("b.py", 1, 3, 3)]
    assert archscan.changed(repo, head, head) == []


@pytest.mark.parametrize("since", ["", None, "0" * 40, "no-such-branch", "--all"])
def test_unknown_since_means_the_last_7_days(repo, since):
    commit(repo, {"old.py": "1\n"}, date="2030-01-01T00:00:00Z")
    commit(repo, {"new.py": "1\n"}, date="2030-01-20T00:00:00Z")
    commit(repo, {"new.py": "1\n2\n"}, date="2030-01-22T00:00:00Z")
    assert archscan.changed(repo, since, "HEAD") == [archscan.Hot("new.py", 2, 2, 2)]


def test_growing_needs_growth_near_the_limit(repo):
    cfg = CodeConfig(max_file_lines=100)
    line = "x = 1\n"
    base = commit(repo, {"over.py": line * 95, "near.py": line * 10, "small.py": line, "shrunk.py": line * 150,
                         "still.py": line * 120})
    commit(repo, {"over.py": line * 130, "near.py": line * 90, "small.py": line * 89, "shrunk.py": line * 140})
    found = archscan.growing(repo, base, "HEAD", cfg)
    assert [(f.path, f.old, f.new, f.crossed) for f in found] == [("over.py", 95, 130, True), ("near.py", 10, 90, False)]
    assert archscan.growing(repo, base, "HEAD", CodeConfig(max_file_lines=0)) == []


def test_nothing_raises_on_bad_input(repo, tmp_path):
    base = commit(repo, {"gone.py": FORMAT_TIME})
    commit(repo, {"gone.py": None, "broken.py": "def x(:\n", "blob.py": b"\0\1\2", "blob.js": b"\0function a() {}\n",
                  "latin.py": "s = 'é'\n".encode("latin-1"), "empty.py": "",
                  "deep.py": "x = " + "-" * 50_000 + "1\n", "name with space.py": "def ok():\n    pass\n"})
    cfg = CodeConfig()
    text = archscan.report(repo, base, "HEAD", cfg)
    assert "name with space.py" in text and "gone.py" not in text
    for where, head in ((repo, "no-such-rev"), (tmp_path, "HEAD"), (tmp_path / "missing", "HEAD")):
        assert archscan.changed(where, "", head) == [] == archscan.twins(where, head)
        assert archscan.growing(where, "", head, cfg) == []
        assert archscan.report(where, "", head, cfg).count("None.") == 3


def test_report_is_capped_and_says_what_is_missing(repo):
    commit(repo, {f"m{i}.py": f"def slug{i}():\n    pass\n" for i in range(60)}
           | {f"n{i}.py": f"def slug{i}():\n    return 1\n" for i in range(60)})
    text = archscan.report(repo, "", "HEAD", CodeConfig(), max_lines=40)
    assert len(text.splitlines()) <= 40
    assert "(107 more left out)" in text and "(48 more left out)" in text
    assert len(archscan.report(repo, "", "HEAD", CodeConfig(), max_lines=5).splitlines()) <= 5


def test_share_gives_unused_room_to_the_others():
    assert archscan._share([100, 1, 3], 20) == [16, 1, 3]
    assert archscan._share([1, 1], -4) == [0, 0]


def test_classes_of_one_module_with_one_interface_are_no_twins():
    cls = "class {n}:\n    def fetch(self, url):\n        return self.client.request(url).json()\n\n"
    funcs = archtwins.functions("a.py", (cls.format(n="A") + cls.format(n="B")).encode())
    assert [f.name for f in funcs] == ["B.fetch", "A.fetch"] and archtwins.find(funcs) == []
