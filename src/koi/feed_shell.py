"""What a shell command an agent ran is about: tests, a commit, a search, reading files... (pure, no AI).

A guess from the words of the command, good enough for one plain sentence; the command itself stays in the details.
"""

from __future__ import annotations

import posixpath
import re
import shlex
from dataclasses import dataclass, field

_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?(?:\n\s*\2(?=\s|$)|\Z)", re.S)
_ASSIGN = re.compile(r"^\w+=")
_REDIRECT = re.compile(r"^(?:\d|&)?>{1,2}(.*)$")
_NOISE = {"cd", "echo", "printf", "export", "set", "true", "false", "pwd", "sleep", "mkdir", "which", "source", ".", "test", "[",
          "for", "done", "fi", "esac", "case", "wait", "unset", "date", "exit", "command", "type", "touch", "chmod", "tee"}
_KEYWORDS = {"do", "then", "else", "if", "elif", "while", "until", "!", "{", "(", "time", "sudo", "exec", "nohup"}
_READERS = {"cat", "head", "tail", "less", "more", "nl", "wc", "bat", "jq", "cut", "sort", "uniq", "diff"}
_RUNNERS = {("uv", "run"), ("poetry", "run"), ("pipenv", "run"), ("bundle", "exec"), ("pnpm", "exec"), ("yarn", "exec")}
_TESTERS = {"pytest", "py.test", "tox", "nox", "jest", "vitest", "mocha", "rspec", "phpunit", "ctest", "unittest"}
_TEST_SUB = {"npm", "yarn", "pnpm", "bun", "go", "cargo", "make", "mvn", "gradle", "gradlew", "dotnet", "deno", "mix", "swift"}
_INSTALLERS = {"pip", "pip3", "npm", "pnpm", "yarn", "apt", "apt-get", "bun", "poetry", "uv", "bundle", "gem"}
_VALUE_FLAGS = {"-n", "-c", "-f", "-d"}  # head -n 5, cut -d: -f1
_SEARCH_FLAGS = {"-A", "-B", "-C", "-m", "-g", "-t", "-f", "--glob", "--type"}  # here -n and -c stand alone
# the most telling part of a chain names the whole command
_ORDER = ("test", "commit", "shot", "edit", "install", "other", "search", "read", "git", "list")


@dataclass
class Command:
    kind: str = "other"
    targets: list[str] = field(default_factory=list)  # files, search patterns or the program's name
    paths: list[str] = field(default_factory=list)  # where a search looks; empty: the current folder


def _segments(command: str) -> list[tuple[str, bool]]:
    """(simple command, whether it only filters a pipe) in order; quotes are respected."""
    out, cur, quote, piped, i = [], [], "", False, 0
    while i < len(command):
        ch = command[i]
        if ch == "\\" and quote != "'":
            cur.append(command[i:i + 2])
            i += 2
            continue
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in ";|\n" or command.startswith("&&", i):
            out.append(("".join(cur), piped))
            double = command[i:i + 2] in ("&&", "||")
            cur, piped, i = [], ch == "|" and not double, i + (2 if double else 1)
            continue
        cur.append(ch)
        i += 1
    out.append(("".join(cur), piped))
    return [(text.strip(), p) for text, p in out if text.strip()]


def _words(text: str) -> list[str]:
    try:
        words = shlex.split(text, comments=True)
    except ValueError:
        words = text.split()
    while words:
        if _ASSIGN.match(words[0]) or words[0] in _KEYWORDS or words[0] in ("env", "npx"):
            words = words[1:]
        elif words[0] == "timeout":
            words = words[1:]
            while words and (words[0].startswith("-") or re.match(r"^\d", words[0])):
                words = words[1:]
        elif tuple(words[:2]) in _RUNNERS:
            words = words[2:]
        else:
            break
    return words


def _split_redirects(words: list[str]) -> tuple[list[str], list[str]]:
    """The words without redirections, and the files written to."""
    keep, files, i = [], [], 0
    while i < len(words):
        m = _REDIRECT.match(words[i])
        if words[i] in ("<", "<<<"):
            i += 1
        elif m:
            target = m.group(1)
            if not target and i + 1 < len(words):
                i += 1
                target = words[i]
            if target and not target.startswith("&") and target != "/dev/null":
                files.append(target)
        else:
            keep.append(words[i])
        i += 1
    return keep, files


def _plain_args(args: list[str], with_value: set[str] = _VALUE_FLAGS) -> list[str]:
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
        elif a in with_value:
            skip = True
        elif not a.startswith("-"):
            out.append(a)
    return out


def _is_test(prog: str, args: list[str]) -> bool:
    if prog in _TESTERS:
        return True
    if prog in _TEST_SUB:
        plain = [a for a in args if not a.startswith("-")]
        if plain[:1] == ["run"]:
            plain = plain[1:]
        return bool(plain) and bool(re.match(r"^(test|check$)", plain[0]))
    return prog == "node" and "--test" in args


def _one(words: list[str]) -> Command | None:
    """One simple command; None when it says nothing (cd, echo...)."""
    words, written = _split_redirects(words)
    if not words:
        return None
    prog, args = posixpath.basename(words[0]), words[1:]
    if re.match(r"^python[\d.]*$", prog) and "-m" in args[:3]:
        at = args.index("-m")
        if len(args) > at + 1:
            prog, args = args[at + 1], args[at + 2:]
    if _is_test(prog, args):
        return Command("test")
    if prog in ("cat", "echo", "printf") and written:
        return Command("edit", written)
    if prog in _NOISE:
        return None
    if prog == "koi-shot":
        return Command("shot")
    if prog == "git":
        args = list(args)
        while args[:1] in (["-C"], ["-c"]):
            args = args[2:]
        sub = next((a for a in args if not a.startswith("-")), "")
        if sub == "commit":
            return Command("commit")
        if sub in ("diff", "log", "show", "status", "blame", "add", "branch", "rev-parse", "ls-files", "grep"):
            return Command("git")
        return Command("other", [f"git {sub}".strip()])
    if prog in _INSTALLERS and any(a in ("install", "ci", "add", "sync", "i") for a in args[:2]):
        return Command("install")
    if prog in ("grep", "rg", "egrep", "fgrep", "ag"):
        pattern = args[args.index("-e") + 1] if "-e" in args[:-1] else next(iter(_plain_args(args, _SEARCH_FLAGS)), "")
        plain = _plain_args(args, _SEARCH_FLAGS | {"-e"})
        given = any(a in ("-e", "-f") for a in args)  # the pattern came with a flag: every word left is a place
        return Command("search", [pattern] if pattern else [], plain if given else plain[1:])
    if prog in ("sed", "perl") and any(re.match(r"^-\w*i", a) for a in args):
        return Command("edit", _plain_args([a for a in args if a != "-e"])[1:])
    if prog in ("sed", "awk"):
        return Command("read", [a for a in args if not a.startswith("-")][1:])
    if prog in _READERS:
        files = _plain_args(args, _VALUE_FLAGS if prog in ("head", "tail", "cut") else set())
        return Command("read", [a for a in files[prog == "jq":] if not a.isdigit()])
    if prog in ("ls", "find", "tree", "du", "stat", "file"):
        return Command("list")
    return Command("other", [prog])


def parts(command: str, cwd: str = "") -> tuple[list[Command], str, str]:
    """(the simple commands that say something, the first program, the folder the command line ends in). Files
    read, written and searched are joined to the folder they were named in, which starts as `cwd`."""
    text = _HEREDOC.sub(r" \3\n", command.replace("\\\n", " "))
    found, first = [], ""
    for segment, piped in _segments(text):
        words = _words(segment)
        if not words:
            continue
        if words[0] == "cd" and len(words) > 1:
            cwd = posixpath.join(cwd, words[1])
            continue
        first = first or posixpath.basename(words[0])
        got = _one(words)
        if got is None or (piped and got.kind in ("read", "search", "other", "list")):
            continue  # `| tail` only trims what the command before it said
        if got.kind in ("read", "edit"):
            got.targets = [posixpath.join(cwd, t) for t in got.targets if "$" not in t]
        elif got.kind == "search":
            got.paths = [posixpath.join(cwd, t) for t in got.paths or ["."] if "$" not in t]
        found.append(got)
    return found, first, cwd


def describe(command: str) -> Command:
    """What a whole command line is about: its most telling part, with the files of all parts of that kind."""
    found, first, _ = parts(command)
    if not found:
        return Command("other", [first or "a command"])
    kind = min((c.kind for c in found), key=_ORDER.index)
    same = [t for c in found if c.kind == kind for t in c.targets]
    return Command(kind, list(dict.fromkeys(same)))
