"""What `koi status` and `koi show --full` print, for tests that look for a sentence in them."""

from koi.views import status as status_view, ticket as ticket_view


def status(cfg, store, board, running: bool = False, **facts) -> str:
    return status_view.render(cfg, store, board, running, **facts)


def show(cfg, board, store, tid: str, **kwargs) -> str:
    return ticket_view.render(cfg, board, store, tid, **kwargs)
