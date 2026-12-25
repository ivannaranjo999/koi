"""Ticket files koi cannot use: why, where and how to fix them (T-397). Pure, no board import."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

HEADER_HINT = "fix the header (quote titles that contain ': ')"


class TicketFileError(ValueError):
    """A ticket file that reads fine but is not a usable ticket; carries its own fix."""

    def __init__(self, message: str, hint: str):
        super().__init__(message)
        self.hint = hint


@dataclass
class BrokenTicket:
    path: Path
    error: str
    line: int | None = None
    hint: str = HEADER_HINT

    @property
    def file(self) -> str:
        return self.path.name

    def describe(self) -> str:
        where = f", line {self.line}" if self.line else ""
        return f"broken: {self.file}{where}: {self.error}"

    def describe_fix(self) -> str:
        return f"{self.describe()}; fix: {self.hint}"

    def shares_number_with(self, tid: str, other: str) -> None:
        """Say that `other` is the file koi uses for this ticket number."""
        self.error += f"; {tid} is already {other}"
        self.hint = f"move what you need into {other} and delete this file, or give it a new number (file name and id)"


class BrokenTicketError(ValueError):
    """The ticket asked for has no usable file; the message says which file, line and why."""

    def __init__(self, broken: BrokenTicket):
        super().__init__(broken.describe())
        self.hint = broken.hint


def broken_from(path: Path, err: Exception) -> BrokenTicket:
    mark = getattr(err, "problem_mark", None)
    line = mark.line + 2 if mark is not None else None  # +1 for 1-based, +1 for the `---` line
    problem = getattr(err, "problem", None) or str(err)
    return BrokenTicket(path, " ".join(str(problem).split()), line, getattr(err, "hint", HEADER_HINT))


def check_identity(path: Path, has_header: bool, ids: list[str]) -> str:
    """The one of `ids` (the ways to write the header's id, empty when missing) the file name starts with.
    Raises TicketFileError when there is no header or no such id."""
    if not has_header:
        raise TicketFileError("no header (the file must start with a `---` block)",
                              "add a header with id and title between two `---` lines, "
                              "or move the file out of the board if it is not a ticket")
    if not ids:
        raise TicketFileError("the header has no id", "add the id from the file name to the header, e.g. `id: T-12`")
    for tid in ids:
        if path.name == f"{tid}.md" or path.name.startswith(f"{tid}-"):
            return tid
    raise TicketFileError(f"the header id {ids[-1]} does not match the file name",
                          f"correct the id, or rename the file so it starts with {ids[-1]}-")
