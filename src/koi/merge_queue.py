"""The order of the one queue of waiting full checks and ready merges. Pure: no git, Board or Store."""

from __future__ import annotations


def sort_key(ticket, hotfix: bool = False) -> tuple[int, int, int]:
    """Bugs and hotfixes first, then priority (1 before 5), then the ticket number."""
    number = ticket.id.rsplit("-", 1)[-1]
    return (0 if hotfix or ticket.kind == "bug" else 1, ticket.priority, int(number) if number.isdigit() else 0)
