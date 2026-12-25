"""Proof store: what a coding agent leaves after running its change like a user (no AI).

Agents write `out/proof/*` (text or images) and `out/shots/*` (images). `collect` copies them into
`paths.proofs_dir(name) / <ticket>` as `r<run>-<file>` and records them in `proof.json`.
"""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

TEXT_TYPES = {".txt", ".log", ".out", ".md"}
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp"}
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
MAX_FILES = 12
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


def _kind(name: str) -> str:
    return "image" if Path(name).suffix.lower() in IMAGE_TYPES else "text"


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


def collect(out_dir: Path, dest_dir: Path, run_id: int, role: str) -> Collected:
    res = Collected()
    dest_dir = Path(dest_dir)
    for f, images_only in _candidates(out_dir, res.skipped):
        label = f"{f.parent.name}/{f.name}"
        if f.is_symlink() or not f.is_file() or not safe_name(f.name) or (images_only and _kind(f.name) != "image"):
            res.skipped.append(f"{label}: not a plain proof file")
            continue
        if len(res.files) >= MAX_FILES:
            res.skipped.append(f"{label}: more than {MAX_FILES} files")
            continue
        kind = _kind(f.name)
        try:
            if kind == "image" and f.stat().st_size > MAX_IMAGE:
                res.skipped.append(f"{label}: image over {MAX_IMAGE} bytes")
                continue
            data = f.read_bytes()
        except OSError:
            res.skipped.append(f"{label}: unreadable")
            continue
        if kind == "image" and len(data) > MAX_IMAGE:
            res.skipped.append(f"{label}: image over {MAX_IMAGE} bytes")
            continue
        if kind == "text" and len(data) > MAX_TEXT:
            cut = data[:MAX_TEXT].decode("utf-8", "ignore").rsplit("\n", 1)[0]
            data = (cut + "\n" + CUT_LINE + "\n").encode()
        name = f.name
        if any(e["name"] == name for e in res.files):  # same name in proof/ and shots/
            name = f"shots-{name}"
        res.files.append({"name": name, "stored": f"r{run_id}-{name}", "kind": kind, "bytes": len(data), "_data": data})
    if not res.files:
        return res
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        for e in res.files:
            (dest_dir / e["stored"]).write_bytes(e.pop("_data"))
        doc = _load(dest_dir)
        doc["runs"] = [r for r in doc["runs"] if r.get("run") != run_id]  # collected before koi was killed
        doc["runs"].append({"run": run_id, "role": role, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            "files": [dict(e) for e in res.files]})
        tmp = dest_dir / (INDEX + ".tmp")
        tmp.write_text(json.dumps(doc, indent=1))
        tmp.replace(dest_dir / INDEX)
    except OSError as e:
        res.skipped.append(f"store failed: {e}")
        res.files = []
    return res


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
    """Runs newest first. Each file entry carries `stored`, the on-disk name to pass to read/excerpt."""
    runs = [r for r in _load(dest_dir)["runs"] if isinstance(r, dict)]
    for r in runs:
        files = r.get("files") if isinstance(r.get("files"), list) else []
        r["files"] = [f for f in files if isinstance(f, dict)]
        for f in r["files"]:
            f.setdefault("stored", f"r{r.get('run')}-{f.get('name', '')}")
    return list(reversed(runs))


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
