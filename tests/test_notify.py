"""`Notifier`: every message is an event, and a console line with local times."""

from koi import times
from koi.notify import Notifier
from koi.store import Store


def test_the_event_log_keeps_the_token_and_the_console_says_local_time(cfg, capsys):
    store = Store(cfg.db_path)
    token = "2026-12-29T12:00:00+00:00"
    Notifier(store)(f"Resuming at {token}.", "T-1", kind="resume")
    [event] = store.events(1)
    assert (event["kind"], event["message"], event["ticket_id"]) == ("resume", f"Resuming at {token}.", "T-1")
    assert capsys.readouterr().err == f"[koi] {times.localize(f'Resuming at {token}.')}\n"
    Notifier(store, echo=False)("quiet")
    assert capsys.readouterr().err == "" and store.events(1)[0]["message"] == "quiet"
