"""Proof store: what a coding agent leaves after running its change like a user (no AI).

Agents write `out/proof/*` (text or images) and `out/shots/*` (images). `collect` copies them into
`paths.proofs_dir(name) / <ticket>` as `r<run>-<file>` and records them in `proof.json`, with how many there were (`of`).
Which files are kept when there are too many: `proof_pick.py`.
"""
from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import chain
from pathlib import Path

from koi import proof_pick
from koi.proof_pick import IMAGE_TYPES, kind

TEXT_TYPES = {".txt", ".log", ".out", ".md"}
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
MAX_FILES = 12
KIND_WORDS = {"image": "pictures", "text": "text files"}
MAX_TEXT = 64_000
MAX_IMAGE = 2_000_000
CUT_LINE = "[... cut by koi]"
INDEX = "proof.json"
MIN_REASON = 10
MAX_REASON = 300


@dataclass
class Collected:
    files: list[dict] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def safe_name(name: str) -> bool:
    if not name or name != Path(name).name or name.startswith(".") or "\\" in name or "/" in name or "\0" in name:
        return False
    return Path(name).suffix.lower() in TEXT_TYPES | IMAGE_TYPES


def _load(dest_dir: Path) -> dict:
    try:
        data = json.loads((Path(dest_dir) / INDEX).read_text())
    except (OSError, ValueError):
        return {"runs": []}
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list):
        return {"runs": []}
    return data


def _candidates(out_dir: Path, skipped: list[str]) -> list[tuple[Path, bool]]:
    """Files in proof/ and shots/. A linked directory is refused: it could point anywhere on the host."""
    found = []
    for sub, images_only in (("proof", False), ("shots", True)):
        d = Path(out_dir) / sub
        try:
            if d.is_symlink() or (d.exists() and Path(out_dir).resolve() not in d.resolve().parents):
                skipped.append(f"{sub}/: linked directory")
                continue
            entries = sorted(d.iterdir())
        except OSError:
            continue
        found += [(e, images_only) for e in entries]
    return found


def _usable(out_dir: Path, skipped: list[str]) -> tuple[list[Path], int]:
    """The files koi can keep, and how many pictures are too large for that."""
    files, too_large = [], 0
    for f, images_only in _candidates(out_dir, skipped):
        label = _label(f)
        if f.is_symlink() or not f.is_file() or not safe_name(f.name) or (images_only and kind(f.name) != "image"):
            skipped.append(f"{label}: not a plain proof file")
            continue
        try:
            if kind(f.name) == "image" and f.stat().st_size > MAX_IMAGE:
                skipped.append(f"{label}: image over {MAX_IMAGE} bytes")
                too_large += 1
                continue
        except OSError:
            skipped.append(f"{label}: unreadable")
            continue
        files.append(f)
    return files, too_large


def _label(f: Path) -> str:
    return f"{f.parent.name}/{f.name}"


def collect(out_dir: Path, dest_dir: Path, run_id: int, role: str, show_first=None) -> Collected:
    """Keep at most MAX_FILES files of a run: first what the agent named in `show_first`, then a fair mix."""
    res = Collected()
    dest_dir = Path(dest_dir)
    files, too_large = _usable(out_dir, res.skipped)
    chosen, missing = proof_pick.named(files, show_first)
    res.skipped += [f"show_first {m}: no such file" for m in missing]
    files, doubles = proof_pick.without_doubles(chosen + [f for f in files if f not in chosen])
    res.skipped += [f"{_label(d)}: same picture as {_label(f)}" for d, f in doubles]
    of = Counter(kind(f.name) for f in files) + Counter(image=too_large)
    if len(files) > MAX_FILES:
        chosen = [f for f in files if f in chosen]
        files = chain(chosen, proof_pick.fair_mix([f for f in files if f not in chosen], chosen))
    for f in files:
        if len(res.files) >= MAX_FILES:
            break
        try:
            data = f.read_bytes()
        except OSError:
            res.skipped.append(f"{_label(f)}: unreadable")
            continue
        if kind(f.name) == "text" and len(data) > MAX_TEXT:
            cut = data[:MAX_TEXT].decode("utf-8", "ignore").rsplit("\n", 1)[0]
            data = (cut + "\n" + CUT_LINE + "\n").encode()
        name = f.name
        while any(e["name"] == name for e in res.files):  # same name in proof/ and shots/
            name = f"{f.parent.name}-{name}"
        res.files.append({"name": name, "stored": f"r{run_id}-{name}", "kind": kind(name), "bytes": len(data), "_data": data})
    if not res.files:
        return res
    run = {"run": run_id, "role": role, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "files": res.files, "of": dict(of)}
    if text := left_out(run):
        res.skipped.append(f"kept {text}")
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        for e in res.files:
            (dest_dir / e["stored"]).write_bytes(e.pop("_data"))
        doc = _load(dest_dir)
        doc["runs"] = [r for r in doc["runs"] if r.get("run") != run_id]  # collected before koi was killed
        doc["runs"].append(run)
        tmp = dest_dir / (INDEX + ".tmp")
        tmp.write_text(json.dumps(doc, indent=1))
        tmp.replace(dest_dir / INDEX)
    except OSError as e:
        res.skipped.append(f"store failed: {e}")
        res.files = []
    return res


def left_out(run: dict, kinds: tuple[str, ...] = ("image", "text")) -> str:
    """`12 of 72 pictures` when the run left more than koi kept, else "" (also for runs of an older koi). The one place
    that builds these words."""
    of = run.get("of") if isinstance(run.get("of"), dict) else {}
    parts = []
    for k in kinds:
        kept, total = sum(f.get("kind") == k for f in run["files"]), of.get(k)
        if isinstance(total, int) and total > kept:
            parts.append(f"{kept} of {total} {KIND_WORDS[k]}")
    return ", ".join(parts)


def no_proof_reason(result: dict, meta: dict) -> str:
    for src in (result, meta):
        v = (src or {}).get("no_proof")
        if isinstance(v, str):
            text = re.sub(r"\s+", " ", v).strip()[:MAX_REASON]
            if len(text) >= MIN_REASON:
                return text
    return ""


def shown_reason(meta: dict, decisions: list[dict]) -> str:
    """The no-proof reason to display (`decisions` newest first). The gate empties the ticket's
    `no_proof_reason` once a round passes, so the latest `proof` decision keeps it after that."""
    if meta.get("no_proof_reason"):
        return str(meta["no_proof_reason"])
    last = next((d for d in decisions if d.get("kind") == "proof"), None)
    if last:
        return str(last.get("reason") or "") if last.get("choice") == "none" else ""
    return "" if meta.get("proof") else no_proof_reason({}, meta)


def index(dest_dir: Path) -> list[dict]:
    """Runs newest first, each with the words of `left_out`. Each file entry carries `stored`, the on-disk name to pass
    to read/excerpt."""
    runs = [r for r in _load(dest_dir)["runs"] if isinstance(r, dict)]
    for r in runs:
        files = r.get("files") if isinstance(r.get("files"), list) else []
        r["files"] = [f for f in files if isinstance(f, dict)]
        for f in r["files"]:
            f.setdefault("stored", f"r{r.get('run')}-{f.get('name', '')}")
        r["left_out"] = left_out(r)
    return list(reversed(runs))


def latest_pictures(dest_dir: Path) -> tuple[list[dict], str]:
    """The pictures of the newest run that left any, and `12 of 72 pictures` when some of that run are not here."""
    for run in index(dest_dir):
        if found := [f for f in run["files"] if f.get("kind") == "image"]:
            return found, left_out(run, ("image",))
    return [], ""


def latest(dest_dir: Path) -> dict | None:
    runs = index(dest_dir)
    return runs[0] if runs else None


def _stored(dest_dir: Path, file: str) -> Path:
    dest_dir = Path(dest_dir)
    f = dest_dir / file
    if not safe_name(file) or f.is_symlink() or not f.is_file() or dest_dir.resolve() not in f.resolve().parents:
        raise FileNotFoundError(file)
    return f


def read(dest_dir: Path, file: str) -> tuple[bytes, str]:
    f = _stored(dest_dir, file)
    return f.read_bytes(), MIME.get(f.suffix.lower(), "text/plain; charset=utf-8")


def excerpt(dest_dir: Path, file: str, lines: int = 20) -> str:
    f = _stored(dest_dir, file)
    if f.suffix.lower() in IMAGE_TYPES:
        return ""
    text = f.read_text(errors="replace").splitlines()
    out = text[:lines]
    if len(text) > lines:
        out.append(f"[... {len(text) - lines} more lines]")
    return "\n".join(out)


def copy_latest(dest_dir: Path, target_dir: Path) -> list[str]:
    run = latest(dest_dir)
    if not run:
        return []
    copied = []
    for e in run.get("files", []):
        name = e.get("name", "")
        try:
            src = _stored(dest_dir, e["stored"])
        except FileNotFoundError:
            continue
        Path(target_dir).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, Path(target_dir) / name)
        copied.append(name)
    return copied
