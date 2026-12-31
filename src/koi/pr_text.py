"""What koi says about a finished ticket to the person who merges it: the text of the pull request, written for someone
who does not know koi, and what to do with a branch that has none. No AI: the words come from the ticket's runs."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from koi import gitcore, run_redact, textfile
from koi.workflow import BUILD_ROLES

_WRITERS = (*BUILD_ROLES, "programmer")  # old runs: a role koi had until T-556
REVIEW_ROLES = ("reviewer", "diffreview")
_FOLDERS = ("", ".github/", "docs/")  # where GitHub looks for a template
_TEMPLATE = re.compile(r"pull_request_template(\.md|\.txt)?", re.IGNORECASE)
_HEADING = re.compile(r"#{1,6}\s+(.+?)\s*#*$")
_WHAT = re.compile(r"\b(descri\w*|summary|overview|what (does|did|has|have|is|are|was|changed)|what$)|^(proposed )?changes?( made)?$",
                   re.IGNORECASE)
_CHECKS = re.compile(r"\b(test\w*|verif\w*|qa|checked)\b", re.IGNORECASE)
_NOT_FREE_TEXT = re.compile(r"\b(type|kind|checklist)\b", re.IGNORECASE)  # lists of boxes for the author
_MENTION = re.compile(r"(?<![\w`])@(?=\w)")


def title(t: Any) -> str:
    """The ticket's id comes first: koi knows a squashed pull request by it."""
    return f"{t.id}: {t.title}"


def template(repo: Path, ref: str) -> str:
    """The repository's own pull request template at `ref`; "" without one. A folder with several is a person's choice."""
    for folder in _FOLDERS:
        rows = gitcore.git("ls-tree", "-z", ref, *([folder] if folder else []), cwd=repo, check=False)
        for row in rows.split("\0"):  # "mode type id<TAB>path"
            kind, _, name = row.partition("\t")
            if " blob " in kind and _TEMPLATE.fullmatch(name.removeprefix(folder)):
                return textfile.decode(gitcore.file_at(repo, ref, name) or b"").replace("\r\n", "\n").strip()
    return ""


def _headings(lines: list[str]) -> list[tuple[int, str]]:
    """(line, text) of the headings, without those in code blocks and comments."""
    out, code, comment = [], False, False
    for i, line in enumerate(lines):
        if not comment and line.lstrip().startswith("```"):
            code = not code
        if code:
            continue
        if not comment and (m := _HEADING.match(line)):
            out.append((i, m[1]))
        if "<!--" in line or comment:
            comment = "-->" not in line.rpartition("<!--")[2]
    return out


def _fill(form: str, what: str, checks: str) -> str:
    """The template with koi's two answers under the headings that ask for them. An answer no heading asks for goes on
    top; everything else stays for the person, ticks included."""
    lines = form.split("\n")
    free = [(i, h) for i, h in _headings(lines) if not _NOT_FREE_TEXT.search(h)]
    at_checks = next((i for i, h in free if _CHECKS.search(h)), None)
    at_what = next((i for i, h in free if i != at_checks and _WHAT.search(h)), None)
    top = []
    for at, name, text in sorted(((at_what, "What changed", what), (at_checks, "How it was checked", checks)),
                                 key=lambda a: -1 if a[0] is None else a[0], reverse=True):  # from the end: lines keep their numbers
        if at is None:
            top.append((name, text))
        else:
            lines[at + 1:at + 1] = ["", text]
    order = sorted(top, key=lambda a: a[0] != "What changed")
    return "\n\n".join([*(f"## {name}\n\n{text}" for name, text in order), "\n".join(lines)])


def body(t: Any, what: str, checks: list[str], form: str = "") -> str:
    said = "\n".join(f"- {c}" for c in checks)
    main = _fill(form, what, said) if form else f"## What changed\n\n{what}\n\n## How it was checked\n\n{said}"
    left = " The parts of the template it did not fill in are left for you." if form else ""
    return (f"{main}\n\n---\nAn AI coding agent made this change; it was started by koi, which runs such agents for this "
            f"project (its number there: {t.id}).{left} Nothing is merged until a person merges it.\n")


def _said(store: Any, tid: str, roles: tuple[str, ...]) -> str:
    """The summary of the newest finished run of these roles."""
    return next((s for r in store.runs(tid) if r["role"] in roles and r["status"] == "finished"
                 and (s := (r["summary"] or "").strip())), "")


def for_ticket(cfg: Any, store: Any, t: Any, base: str) -> str:
    """The text of the pull request of `t` onto the ref `base`."""
    clean = run_redact.cleaner(cfg)

    def public(text: str) -> str:
        return _MENTION.sub("@\u200b", clean(text))  # an agent's "@name" must not notify anyone

    what = public(_said(store, t.id, _WRITERS) or t.title)
    review, tested = _said(store, t.id, REVIEW_ROLES), _said(store, t.id, ("tester",))
    checks = [f"A second AI agent, which did not write the change, reviewed it: {public(review)}"] if review else []
    if tested:
        checks.append(f"Tested: {public(tested)}")
    if cfg.commands.verify:
        checks.append(f"Not done yet: the project's whole test command on the merged code. To run it: `{clean(cfg.commands.verify)}`")
    return body(t, what, checks or ["No separate check was recorded: please read the change before you merge it."],
                template(cfg.repo, base))


def merge_yourself(branch: str, base: str) -> str:
    """The next step for a branch without a page to merge it on."""
    return (f"branch {branch}. Merge it into {base} yourself: `git checkout {base}`, then `git merge {branch}`; "
            "koi notices it and closes the ticket")


GONE = "was deleted on the remote"
MISSING = "its branch is missing"


def branch_missing(t: Any) -> str:
    """Why koi asks about a finished ticket that has no branch any more, so nothing tells whether it was merged."""
    return (f"ready to merge but {MISSING}. If you merged it: `koi set {t.id} status=done`. "
            f"If not: `koi retry {t.id} --to in_progress` builds it again")


def branch_gone(t: Any, base: str) -> str:
    """Why koi asks about a ticket whose branch disappeared from the remote before koi saw its changes in `base`."""
    pr = f" ({t.meta['pr']})" if t.meta.get("pr") else ""
    return (f"its branch {t.meta['branch']}{pr} {GONE}, and koi does not find its changes in {base}. "
            f"If you merged them: `koi set {t.id} status=done`. If not: `koi set {t.id} status=ready_to_merge` "
            f"offers the branch again, `koi delete {t.id}` drops the ticket")
