"""Proof of a ticket for the dashboard (T-417): list the runs' files and serve one of them."""

from __future__ import annotations

import re
from http import HTTPStatus
from pathlib import Path

from koi import paths, proof
from koi.board import Board, BrokenTicketError, normalize_id
from koi.store import Store
from koi.web import common
from koi.web.common import ApiError

_TICKET_ID = re.compile(r"T-\d+")


def _ticket(name: str, tid: str) -> tuple:
    """(config, ticket, proof dir); 404 for anything that is not a known ticket with a plain directory."""
    cfg = common.load_project(name)
    tid = normalize_id(tid)
    if not _TICKET_ID.fullmatch(tid):  # before Board.get, which globs on the id
        raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
    try:
        ticket = Board.for_config(cfg).get(tid)
    except (KeyError, BrokenTicketError):
        raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
    dest: Path = paths.proofs_dir(cfg.name) / ticket.id
    if dest.is_symlink():
        raise ApiError(HTTPStatus.NOT_FOUND, "not found")
    return cfg, ticket, dest


def proof_view(name: str, tid: str) -> dict:
    cfg, ticket, dest = _ticket(name, tid)
    decisions = Store(cfg.db_path).decisions(ticket.id, 200)
    return {"runs": proof.index(dest), "no_proof": proof.shown_reason(ticket.meta, decisions)}


def proof_file(name: str, tid: str, file: str) -> tuple[bytes, str]:
    dest = _ticket(name, tid)[2]
    try:
        return proof.read(dest, file)
    except (OSError, ValueError):
        raise ApiError(HTTPStatus.NOT_FOUND, "not found")
