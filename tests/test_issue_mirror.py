"""Issue mirror core with a fake provider and a fake clock (no network, no engine)."""
import sqlite3
from pathlib import Path

from koi.board import Ticket
from koi.issues.mirror import Mirror, backoff
from koi.issues.providers import IssueRef, ProviderError
from koi.store import Store


class FakeProvider:
    kind = "fake"

    def __init__(self):
        self.issues = {}
        self.calls = []
        self.fail = []  # queue of exceptions raised by the next write calls
        self.n = 0

    def _maybe_fail(self):
        if self.fail:
            raise self.fail.pop(0)

    def ensure_labels(self, names):
        pass

    def create(self, title, body, labels=()):
        self._maybe_fail()
        self.n += 1
        self.issues[self.n] = {"title": title, "body": body, "labels": list(labels), "closed": False}
        self.calls.append(("create", self.n))
        return IssueRef(self.n, f"http://x/{self.n}")

    def update(self, number, title=None, body=None, labels=None, closed=None):
        self._maybe_fail()
        i = self.issues[number]
        for k, v in (("title", title), ("body", body), ("labels", labels), ("closed", closed)):
            if v is not None:
                i[k] = v
        self.calls.append(("update", number))

    def get(self, number):
        return self.issues.get(number)

    def find_marker(self, marker):
        for n, i in self.issues.items():
            if marker in i["body"]:
                return IssueRef(n, f"http://x/{n}")
        return None


def mk(tid="T-012", status="doing", body=None, **meta):
    m = {"id": tid, "title": "Do it", "status": status, **meta}
    return Ticket(Path("x.md"), m, body or "## Goal\nShip.\n\n## Acceptance criteria\n- [ ] a\n- [x] b\n")


def setup(tmp_path):
    clock = [1000.0]
    st = Store(tmp_path / "k.db")
    p = FakeProvider()
    return Mirror(st, p, clock=lambda: clock[0]), p, st, clock


def test_render(tmp_path):
    m, *_ = setup(tmp_path)
    t = mk(branch="koi/T-012-x")
    title, body, labels, closed = m.render(t, {"plan": "\n".join(f"l{i}" for i in range(40)), "pr": "http://pr/1"})
    assert title == "T-012: Do it"
    assert body.startswith("<!-- koi:T-012 -->")
    assert "- [ ] a" in body and "- [x] b" in body and "l19" in body and "l20" not in body
    assert "Branch: koi/T-012-x" in body and "PR: http://pr/1" in body
    assert labels == ["koi", "koi:doing"] and not closed


def test_create_update_only_on_change_close_reopen(tmp_path):
    m, p, st, clock = setup(tmp_path)
    t = mk()
    m.notify("T-012"); m.flush([t], wait=True)
    assert p.calls == [("create", 1)]
    clock[0] += 100
    m.notify("T-012"); m.flush([t], wait=True)
    assert p.calls == [("create", 1)]  # same hash: no write
    t.meta["status"] = "done"; clock[0] += 100
    m.notify("T-012"); m.flush([t], wait=True)
    assert p.calls[-1] == ("update", 1) and p.issues[1]["closed"] is True
    t.meta["status"] = "doing"; clock[0] += 100
    m.notify("T-012"); m.flush([t], wait=True)
    assert p.issues[1]["closed"] is False and "koi:doing" in p.issues[1]["labels"]


def test_foreign_issue_never_touched(tmp_path):
    m, p, st, clock = setup(tmp_path)
    t = mk()
    m.notify("T-012"); m.flush([t], wait=True)
    p.issues[1]["body"] = "someone else's text <!-- koi:T-999 -->"
    t.meta["status"] = "done"; clock[0] += 100
    m.notify("T-012"); m.flush([t], wait=True)
    assert p.calls == [("create", 1)] and p.issues[1]["closed"] is False
    assert any("not touched" in e["message"] for e in st.events())


def test_debounce(tmp_path):
    m, p, st, clock = setup(tmp_path)
    t = mk()
    m.notify("T-012"); m.flush([t], wait=True)
    for s in ("a", "b", "c"):
        t.meta["title"] = s; clock[0] += 5
        m.notify("T-012"); m.flush([t], wait=True)
    assert len(p.calls) == 1
    clock[0] += 30
    m.flush([t], wait=True)
    assert p.calls == [("create", 1), ("update", 1)] and p.issues[1]["title"] == "T-012: c"


def test_retry_backoff(tmp_path):
    m, p, st, clock = setup(tmp_path)
    t = mk()
    p.fail = [ProviderError(503, "down", True), ProviderError(503, "down", True)]
    m.notify("T-012"); m.flush([t], wait=True)
    assert st.issue_map_get("T-012")["fail_count"] == 1 and not p.calls
    clock[0] += 10; m.flush([t], wait=True)  # too early
    assert st.issue_map_get("T-012")["fail_count"] == 1
    clock[0] += 25; m.flush([t], wait=True)  # 30s passed
    assert st.issue_map_get("T-012")["fail_count"] == 2
    clock[0] += 50; m.flush([t], wait=True)  # backoff is now 60s
    assert not p.calls
    clock[0] += 15; m.flush([t], wait=True)
    assert p.calls == [("create", 1)] and st.issue_map_get("T-012")["fail_count"] == 0
    assert backoff(1) == 30 and backoff(2) == 60 and backoff(99) == 3600


def test_permanent_failure_does_not_loop(tmp_path):
    m, p, st, clock = setup(tmp_path)
    t = mk()
    p.fail = [ProviderError(401, "bad token", False)]
    m.notify("T-012"); m.flush([t], wait=True)
    row = st.issue_map_get("T-012")
    assert row["next_try"] == clock[0] + 3600
    clock[0] += 60
    m.flush([t], wait=True); m.notify("T-012"); m.flush([t], wait=True)
    assert not p.calls and len(st.events()) == 1


def test_resync_adopts_marker_and_ignores_debounce(tmp_path):
    m, p, st, clock = setup(tmp_path)
    t = mk()
    m.notify("T-012"); m.flush([t], wait=True)
    st.db.execute("DELETE FROM issue_map"); st.db.commit()
    m.resync_all([t]); m.flush([t], wait=True)
    assert p.n == 1 and st.issue_map_get("T-012")["number"] == 1  # adopted, not duplicated


def test_unexpected_exception_does_not_propagate(tmp_path):
    m, p, st, clock = setup(tmp_path)
    p.fail = [RuntimeError("boom")]
    m.notify("T-012"); m.flush([mk()], wait=True)
    assert any("boom" in e["message"] for e in st.events())


def test_old_db_opens(tmp_path):
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT)"); c.commit(); c.close()
    st = Store(db)
    st.issue_map_set("T-1", number=3)
    assert st.issue_map_get("T-1")["number"] == 3
