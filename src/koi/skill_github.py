"""A skill folder on GitHub: read an address, fix the commit, read the files. Nothing of it is ever run.

git downloads into an empty scratch repository without a checkout, so no hook, filter or link of the other repository
acts here; the files are written one by one after their names were checked."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from koi import skills

MAX_FILES = 300
MAX_BYTES = 20 * 1024 * 1024
TIMEOUT = 120
FORM = "https://github.com/OWNER/REPO/tree/BRANCH/FOLDER"
_WORD = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_SCRIPT = {".sh", ".bash", ".zsh", ".fish", ".py", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".php", ".lua", ".ps1",
           ".bat", ".cmd", ".exe", ".jar"}
_LICENCE = re.compile(r"^(licen[cs]e|copying)([.-].*)?$", re.I)


@dataclass(frozen=True)
class Address:
    repo: str  # owner/name
    rest: str = ""  # `BRANCH/FOLDER` as written; "" = the default branch, whole repository

    @property
    def commit(self) -> str | None:
        """The full commit when the address names one."""
        first = self.rest.split("/", 1)[0]
        return first if _SHA.match(first) else None


@dataclass
class File:
    path: str  # inside the skill folder
    data: bytes
    executable: bool = False

    @property
    def is_script(self) -> bool:
        return self.executable or Path(self.path).suffix.lower() in _SCRIPT or self.data.startswith(b"#!")


@dataclass
class Found:
    name: str
    repo: str
    folder: str
    commit: str
    ref: str  # the branch or tag the commit was read from; "" = the address named the commit
    files: list[File] = field(default_factory=list)
    licence: str = ""
    date: str = ""  # of the commit, YYYY-MM-DD

    @property
    def url(self) -> str:
        """The address of exactly this content."""
        return f"https://github.com/{self.repo}/tree/{self.commit}" + (f"/{quote(self.folder)}" if self.folder else "")

    @property
    def text(self) -> str:
        return next((f.data.decode(errors="replace") for f in self.files if f.path == "SKILL.md"), "")

    @property
    def size(self) -> int:
        return sum(len(f.data) for f in self.files)


def is_address(text: str) -> bool:
    return "://" in text or text.startswith(("git@", "github.com/", "www.github.com/"))


def parse(text: str) -> Address:
    """ValueError when it is no address of a GitHub folder. The text is not repeated: it may hold a password."""
    bad = ValueError(f"koi reads skills from GitHub folders only: {FORM}")
    try:
        url = urlsplit(text if "://" in text else f"https://{text}")
        host = url.hostname
    except ValueError:
        raise bad from None
    parts = [p for p in unquote(url.path).split("/") if p]
    if url.scheme not in ("https", "http") or host not in ("github.com", "www.github.com") or len(parts) < 2:
        raise bad
    owner, repo, rest = parts[0], parts[1].removesuffix(".git"), parts[2:]
    if not _WORD.match(owner) or not _WORD.match(repo):
        raise bad
    if rest:
        if rest[0] not in ("tree", "blob") or len(rest) < 2 or any(p in (".", "..") for p in rest):
            raise bad
        if rest[0] == "blob":  # a file: the folder it is in
            if rest[-1] != "SKILL.md" or len(rest) < 3:
                raise ValueError(f"give the folder of the skill or its SKILL.md, not another file: {FORM}")
            rest = rest[:-1]
    return Address(f"{owner}/{repo}", "/".join(rest[1:]))


def _git(folder: Path, *args: str, stdin: bytes | None = None) -> bytes:
    env = {**{k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")},
           "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true", "LC_ALL": "C"}
    try:
        p = subprocess.run(["git", "-c", "gc.auto=0", "-c", "maintenance.auto=false", *args], cwd=folder, env=env,
                           input=stdin if stdin is not None else b"", capture_output=True, timeout=TIMEOUT)
    except FileNotFoundError as e:
        raise ValueError("git is not installed") from e
    except subprocess.TimeoutExpired as e:
        raise ValueError(f"GitHub did not answer within {TIMEOUT} seconds") from e
    if p.returncode:
        why = p.stderr.decode(errors="replace").strip()
        if re.search(r"not found|could not read Username|Authentication failed|does not exist|does not appear to be a git", why, re.I):
            raise ValueError("GitHub has no such repository, or it is private")
        if re.search(r"not our ref|no such remote ref|bad object", why, re.I):
            raise ValueError("the repository has no such commit")
        raise ValueError(f"could not read it from GitHub: {(why.splitlines() or ['git failed'])[-1]}")
    return p.stdout


def _resolve(tmp: Path, remote: str, a: Address) -> tuple[str, str, str]:
    """(commit, branch or tag, folder)."""
    if a.commit:
        return a.commit, "", a.rest.partition("/")[2]
    refs, head = {}, ""
    for line in _git(tmp, "ls-remote", "--symref", remote, "HEAD", "refs/heads/*", "refs/tags/*").decode().splitlines():
        value, _, ref = line.partition("\t")
        if value.startswith("ref: "):
            head = value[5:].removeprefix("refs/heads/")
        else:
            refs[ref] = value
    if not a.rest:
        if "HEAD" not in refs:
            raise ValueError("the repository is empty")
        return refs["HEAD"], head, ""
    parts = a.rest.split("/")
    for n in range(len(parts), 0, -1):  # a branch name can have slashes
        name = "/".join(parts[:n])
        for ref in (f"refs/heads/{name}", f"refs/tags/{name}^{{}}", f"refs/tags/{name}"):
            if ref in refs:
                return refs[ref], name, "/".join(parts[n:])
    raise ValueError(f"{a.repo} has no branch or tag for {a.rest!r}")


def _checked(rel: str) -> bool:
    """Whether to take this file; ValueError for a name that could leave the folder or fool a reader."""
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts) or "\\" in rel or any(unicodedata.category(c)[0] == "C" for c in rel):
        raise ValueError(f"the skill has a file with an unsafe name ({rel!r})")
    return not any(p.lower() in skills.SKIP for p in parts)


def _blobs(tmp: Path, shas: list[str]) -> dict[str, bytes]:
    """The content of these blobs, downloaded in one request."""
    shas = list(dict.fromkeys(shas))
    if shas:
        _git(tmp, "fetch", "-q", "--no-tags", "--no-write-fetch-head", "--filter=blob:none", "--stdin", "origin",
             stdin="\n".join(shas).encode() + b"\n")
    raw, out = _git(tmp, "cat-file", "--batch", stdin="\n".join(shas).encode() + b"\n") if shas else b"", {}
    at = 0
    for sha in shas:
        end = raw.index(b"\n", at)
        size = int(raw[at:end].split()[-1])
        out[sha] = raw[end + 1:end + 1 + size]
        at = end + size + 2
    return out


def _licence(files: dict[str, bytes], skill_text: str) -> str:
    said = skills.front_matter(skill_text, "license")
    for name, data in files.items():
        first = next((x.strip(" #*=-") for x in data.decode(errors="replace").splitlines() if x.strip(" #*=-")), "")
        if first:
            return f"{said + '; ' if said else ''}{' '.join(first.split())[:80]} ({name})"
    return said


def fetch(a: Address) -> Found:
    """Download the skill. ValueError says why it cannot be used."""
    remote = f"https://github.com/{a.repo}"
    with tempfile.TemporaryDirectory(prefix="koi-skill-", ignore_cleanup_errors=True) as folder:
        tmp = Path(folder)
        _git(tmp, "init", "-q", "--bare")
        commit, ref, inside = _resolve(tmp, remote, a)
        _git(tmp, "remote", "add", "origin", remote)
        _git(tmp, "fetch", "-q", "--depth", "1", "--no-tags", "--filter=blob:none", "origin", commit)
        date = _git(tmp, "show", "-s", "--format=%cs", commit).decode().strip()
        entries = []  # (mode, sha, path)
        for row in _git(tmp, "ls-tree", "-r", "-z", commit).decode(errors="replace").split("\0"):
            if row:
                meta, _, path = row.partition("\t")
                mode, _, sha = meta.split()
                entries.append((mode, sha, path))
        prefix = f"{inside}/" if inside else ""
        mine = [(mode, sha, p[len(prefix):]) for mode, sha, p in entries if p.startswith(prefix)]
        if not any(p == "SKILL.md" for _, _, p in mine):
            others = [p.removesuffix("/SKILL.md") for _, _, p in entries if p.endswith("/SKILL.md")]
            near = [p for p in others if p.startswith(prefix)] or others
            more = f", and {len(near) - 10} more" if len(near) > 10 else ""
            raise ValueError(f"no SKILL.md in {inside or 'the top folder'} of {a.repo}" + (
                f"; it has skills in: {', '.join(near[:10])}{more}" if near else ""))
        mine = [e for e in mine if _checked(e[2])]
        for mode, _, p in mine:
            if mode not in ("100644", "100755"):
                raise ValueError(f"the skill has a link ({p}); koi copies only normal files from GitHub")
        if len(mine) > MAX_FILES:
            raise ValueError(f"the skill has {len(mine)} files; koi copies at most {MAX_FILES}")
        near_licences = [(sha, p[len(prefix):]) for _, sha, p in entries
                         if p.startswith(prefix) and _LICENCE.match(p[len(prefix):])]
        licences = near_licences or [(sha, p) for m, sha, p in entries if m.startswith("100") and _LICENCE.match(p)]
        blobs = _blobs(tmp, [sha for _, sha, _ in mine] + [sha for sha, _ in licences])
    name = re.sub(r"[^a-z0-9]+", "-", (inside or a.repo).split("/")[-1].lower()).strip("-")
    found = Found(name, a.repo, inside, commit, ref,
                  [File(p, blobs[sha], mode == "100755") for mode, sha, p in sorted(mine, key=lambda e: e[2])])
    if found.size > MAX_BYTES:
        raise ValueError(f"the skill is larger than {MAX_BYTES // 1024 ** 2} MB")
    found.date = date
    found.licence = _licence({p: blobs[sha] for sha, p in licences}, found.text)
    return found


def write(found: Found, folder: Path) -> None:
    """The files as a new folder."""
    folder.mkdir(parents=True)
    for f in found.files:
        target = folder / f.path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            out.write(f.data)
        target.chmod(0o755 if f.executable else 0o644)
