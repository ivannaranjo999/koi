"""Dashboard POST actions to drop a ticket, put it back, or let one go on without a dropped ticket (T-201)."""

from __future__ import annotations

import re
from http import HTTPStatus

from koi import drop_ops, person_stop
from koi.board import Board, normalize_id
from koi.store import Store
from koi.web import common
from koi.web.common import ApiError, _text

PATH = re.compile(r"/api/projects/([^/]+)/tickets/([^/]+)/(drop|undrop|without)")


def drop_action(project: str, ticket: str, action: str, body: dict) -> dict:
    """`drop` {reason, parts}: `parts` true drops the open parts of a split ticket too; `without` {ticket}."""
    cfg = common.load_project(project)
    store, board, tid = Store(cfg.db_path), Board.for_config(cfg), normalize_id(ticket)
    try:
        if action == "undrop":
            msg = drop_ops.undrop(store, board, tid)
        elif action == "without":
            msg = drop_ops.without(board, tid, _text(body, "ticket", 32))
        else:
            msg, ids = drop_ops.drop(store, board, tid, _text(body, "reason", 1000), body.get("parts") is True)
            koi_runs = bool(common.read_state()["supervisor"].get("running"))
            msg += next((s for i in ids if (s := person_stop.notice(cfg, store, board, i, koi_runs))), "")
    except KeyError:
        raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e)) from None
    return {"ok": True, "message": msg}
