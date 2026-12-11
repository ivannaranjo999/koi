"""Compact per-area source outlines so agents read them instead of opening files.

Pure functions, stdlib only, no AI and no network.
"""
from __future__ import annotations

import ast
import hashlib
import re
import subprocess
from pathlib import Path

EXTS = (".py", ".js", ".ts", ".tsx")
SKIP_DIRS = {".git", "node_modules", ".venv", "tests", "__pycache__", "venv", "dist", "build"}


def _doc(node: ast.AST) -> str:
    d = ast.get_docstring(node)  # type: ignore[arg-type]
    return d.strip().splitlines()[0] if d and d.strip() else ""


def _sig(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = ast.unparse(node.args)
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    pre = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    return f"{pre}{node.name}({args}){ret}"


def _with_doc(line: str, node: ast.AST) -> str:
    d = _doc(node)
    return f"{line}  # {d}" if d else line


def outline_python(text: str) -> list[str]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return ["(unparsable)"]
    out: list[str] = []
    mod = _doc(tree)
    if mod:
        out.append(mod)
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            out.append(_with_doc(f"class {node.name}({bases})" if bases else f"class {node.name}", node))
            for sub in node.body:
                if isinstance(sub, funcs) and not sub.name.startswith("_"):
                    out.append("  " + _with_doc(_sig(sub), sub))
        elif isinstance(node, funcs) and not node.name.startswith("_"):
            out.append(_with_doc(_sig(node), node))
    return out


_JS_PATTERNS = [
    re.compile(r"^(export\s+(?:default\s+)?)?(?:async\s+)?function\b[^{\n]*"),
    re.compile(r"^(export\s+(?:default\s+)?)?(?:abstract\s+)?class\b[^{\n]*"),
    re.compile(r"^export\b[^{\n=]*(?:=[^\n{]*)?"),
    re.compile(r"^(?:const|let|var)\s+\w+\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::[^=]+)?=>"),
]


def outline_js(text: str) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        if not line or line[0] in " \t/*":
            continue
        for pat in _JS_PATTERNS:
            m = pat.match(line)
            if m:
                out.append(line[: m.end()].rstrip().rstrip("{").rstrip())
                break
    return out


def _files(repo: Path) -> list[str]:
    try:
        r = subprocess.run(["git", "ls-files"], cwd=repo, capture_output=True, text=True, check=True)
        names = [n for n in r.stdout.splitlines() if n]
    except (OSError, subprocess.CalledProcessError):
        names = []
        for p in repo.rglob("*"):
            rel = p.relative_to(repo)
            if p.is_file() and not any(s in SKIP_DIRS for s in rel.parts[:-1]):
                names.append(rel.as_posix())
    return sorted(n for n in names if n.endswith(EXTS) and (repo / n).is_file())


def _area_name(path: str) -> str:
    parts = path.split("/")[:-1][:2]
    return "-".join(parts) if parts else "root"


def _skipped(path: str) -> bool:
    return any(s in SKIP_DIRS for s in path.split("/")[:-1])


def _groups(repo: Path, areas: dict[str, list[str]] | None) -> dict[str, list[str]]:
    if areas is not None:
        return {k: sorted(v) for k, v in sorted(areas.items())}
    groups: dict[str, list[str]] = {}
    for f in _files(repo):
        if _skipped(f):
            continue
        groups.setdefault(_area_name(f), []).append(f)
    return groups


def _hash(repo: Path, paths: list[str]) -> str:
    h = hashlib.sha256()
    for p in paths:
        h.update(p.encode() + b"\0")
        h.update((repo / p).read_bytes() + b"\0")
    return h.hexdigest()


def _render(repo: Path, paths: list[str], day: str, max_lines: int) -> str:
    body: list[str] = []
    for p in paths:
        text = (repo / p).read_text(encoding="utf-8", errors="replace")
        n = len(text.splitlines())
        items = outline_python(text) if p.endswith(".py") else outline_js(text)
        body.append(f"### {p} ({n} lines)")
        body.extend(items)
    if len(body) > max_lines:
        body = body[: max_lines - 1] + ["(truncated, open the files)"]
    head = ["---", f"updated: {day}", "tags: [skeleton]", f"source_hash: {_hash(repo, paths)}", "---", "",
            "Outline of the source. Back to [[Map]].", ""]
    return "\n".join(head + body) + "\n"


def build(repo, areas: dict[str, list[str]] | None = None, max_lines: int = 55,
          day: str = "") -> dict[str, str]:
    """Return {area name: markdown}. `areas` maps a name to repo-relative paths."""
    repo = Path(repo)
    return {name: _render(repo, paths, day, max_lines) for name, paths in _groups(repo, areas).items() if paths}


_HASH_RE = re.compile(r"^source_hash:\s*(\S+)", re.M)


def refresh(repo, out_dir, day: str, areas: dict[str, list[str]] | None = None,
            max_lines: int = 55) -> list[str]:
    """Rewrite only the area files whose source hash changed; return names written."""
    repo, out_dir = Path(repo), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    groups = {k: v for k, v in _groups(repo, areas).items() if v}
    written: list[str] = []
    for name, paths in groups.items():
        target = out_dir / f"{name}.md"
        digest = _hash(repo, paths)
        if target.exists():
            m = _HASH_RE.search(target.read_text(encoding="utf-8"))
            if m and m.group(1) == digest:
                continue
        target.write_text(_render(repo, paths, day, max_lines), encoding="utf-8")
        written.append(target.name)
    for old in out_dir.glob("*.md"):
        if old.stem not in groups and "tags: [skeleton]" in old.read_text(encoding="utf-8"):
            old.unlink()
    return sorted(written)
