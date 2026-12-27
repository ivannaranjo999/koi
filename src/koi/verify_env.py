"""The variables a project's test command sets for itself (`PYTHONPATH=src pytest`), given to its agent runs (T-572).

Agents that write their own command forget them. `read` finds the fixed `NAME=value` words in front of the commands of
`commands.verify`, `for_run` leaves out what is koi's or looks secret, and `ctx/run.sh` exports the rest just before the
agent starts (`runners.write_script`), so no value is on a `docker run` command line and the project's own app
(`runner.app_command`) does not get them. The commands koi runs itself never pass here."""
from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Sequence
from typing import Any

from koi import package_cache
from koi.config import SECRET_NAMES
from koi.run_redact import cleaner

# one shell word as written, quotes and `$(...)` included
_WORD = re.compile(r"""(?:\\.|'[^']*'|"(?:\\.|[^"\\])*"|`[^`]*`|\$\((?:[^()]|\([^()]*\))*\)|[^\s\\;&|()<>'"`])+""")
_BLANK = re.compile(r"(?:[ \t\r]|\\\n)+")
_NEXT = re.compile(r"&&|\|\||;|\n")  # after these a new command starts
_ASSIGN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.S)
# a value that is the same in every shell: nothing to expand, no escapes, no `~`, no control characters
_FIXED = re.compile(r"""(?:'[^'$`\\~\x00-\x1f]*'|"[^"$`\\~\x00-\x1f]*"|[^'"$`\\~\x00-\x1f])*""")

# search paths of languages: a list of folders and files, only right in the folder the test command runs in
PATH_LISTS = frozenset({"PYTHONPATH", "MYPYPATH", "NODE_PATH", "CLASSPATH", "GOPATH", "RUBYLIB", "GEM_PATH", "PERL5LIB",
                        "ERL_LIBS", "PKG_CONFIG_PATH"})
# what koi, its agent tools or the shell itself depend on
_RESERVED = frozenset({
    "HOME", "PATH", "PWD", "OLDPWD", "SHELL", "USER", "LOGNAME", "ENV", "IFS", "CDPATH", "GLOBIGNORE", "SHELLOPTS",
    "BASHOPTS", "PS4", "PROMPT_COMMAND", "POSIXLY_CORRECT", "TMPDIR", "UID", "EUID", "PPID", "PYTHONHOME", "NODE_OPTIONS",
    "NODE_EXTRA_CA_CERTS", "NODE_TLS_REJECT_UNAUTHORIZED", "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTP_PROXY", "HTTPS_PROXY",
    "ALL_PROXY", "NO_PROXY", "DISABLE_AUTOUPDATER", "MAX_THINKING_TOKENS", "API_TIMEOUT_MS",
    *SECRET_NAMES, *(n.upper() for n in package_cache.ENV)})
_RESERVED_PREFIXES = ("LD_", "DYLD_", "BASH_", "XDG_", "KOI_", "GIT_", "GH_", "GITHUB_", "CLAUDE_", "ANTHROPIC_", "MCP_",
                      "OPENAI_", "CODEX_", "COPILOT_", "GEMINI_", "GOOGLE_")
_SECRET_NAME = re.compile(r"(?:^|_)(?:PASS|PASSPHRASE|PWD|AUTH|KEY|PAT|COOKIE|BEARER|CREDS?)(?:_|$)")
_SECRET_VALUE = re.compile(r"\b(?:sk-|sk_live_|rk_live_|gh[pousr]_|github_pat_|glpat-|xox[a-z]-|AKIA|AIza|eyJ)[\w-]{8,}"
                           r"|PRIVATE KEY")


def without(command: str) -> str:
    """The command without the `NAME=value` words in front of it."""
    pos = 0
    while (word := _WORD.match(command, pos)) and _ASSIGN.match(word.group()):
        if not (blank := _BLANK.match(command, word.end())):
            break
        pos = blank.end()
    return command[pos:]


def _commands(text: str) -> list[list[str]] | None:
    """The words of each command of a shell line, as written; None when it has a subshell or cannot be read."""
    out: list[list[str]] = [[]]
    pos = 0
    while pos < len(text):
        if m := _BLANK.match(text, pos):
            pos = m.end()
        elif m := _NEXT.match(text, pos):
            out.append([])
            pos = m.end()
        elif text[pos] in "|&<>":  # what follows is not at the start of a command of its own line
            out[-1].append(text[pos])
            pos += 1
        elif m := _WORD.match(text, pos):
            out[-1].append(m.group())
            pos = m.end()
        else:
            return None
    return out


def _fixed(raw: str) -> str | None:
    """The value without its quotes; None when a shell would change it, or for both kinds of quotes in one value."""
    if not _FIXED.fullmatch(raw) or ("'" in raw and '"' in raw):
        return None
    return raw.replace("'", "").replace('"', "")


def _cd(words: Sequence[str], folder: str | None) -> str | None:
    """The folder after this command, relative to the repository; None = not known."""
    if not any(w in ("cd", "pushd", "popd") for w in words):
        return folder
    to = _fixed(words[1]) if len(words) == 2 and words[0] == "cd" else None
    return posixpath.join(folder, to) if folder is not None and to and not to.startswith("-") else None


def _absolute(value: str, folder: str | None, repo: str) -> str | None:
    """A search path that works from every folder; None when its start is not known."""
    if not value:
        return value
    parts = value.split(":")
    if folder is None and not all(p.startswith("/") for p in parts):
        return None
    return ":".join(p if p.startswith("/") else posixpath.normpath(posixpath.join(repo, folder, p)) for p in parts)


def read(command: str | None, repo: str) -> dict[str, str]:
    """The fixed variables in front of the commands of a shell line. `repo` is the repository in the agent's own view:
    relative entries of `PATH_LISTS` start there (or in the folder a `cd` before them names). A name that gets two
    different values, or one that is not fixed, is left out."""
    found: dict[str, str | None] = {}
    folder: str | None = ""
    for words in _commands(command or "") or []:
        pairs = []
        for word in words:
            if not (m := _ASSIGN.fullmatch(word)):
                break
            pairs.append(m.groups())
        if len(pairs) < len(words) and words[len(pairs)] not in "|&<>":  # `A=1` alone reaches no command
            for name, raw in pairs:
                value = _fixed(raw)
                if value is not None and name in PATH_LISTS:
                    value = _absolute(value, folder, repo)
                found[name] = value if found.get(name, value) == value else None
        folder = _cd(words, folder)
    return {name: value for name, value in found.items() if value is not None}


def _is_koi_s(name: str) -> bool:
    return name.upper() in _RESERVED or name.upper().startswith(_RESERVED_PREFIXES)


def for_run(cfg: Any, repo: str, taken: Iterable[str] = ()) -> dict[str, str]:
    """What one agent run gets. `taken` = the names koi sets for this run (identity, secrets): they always win."""
    clean, koi_sets = cleaner(cfg), set(taken)

    def secret(name: str, value: str) -> bool:
        line = f"{name.upper()}={value}"
        return bool(_SECRET_NAME.search(name.upper()) or _SECRET_VALUE.search(value)) or clean(line) != line

    return {name: value for name, value in read(cfg.git.verify_command, repo).items()
            if name not in koi_sets and not _is_koi_s(name) and not secret(name, value)}


def prompt_line(names: Iterable[str]) -> str:
    """The sentence of every agent prompt; names only."""
    return ("Already set in your environment, as in the project's test command (no need to write them before a command): "
            + ", ".join(f"`{n}`" for n in names) + ".")
