"""The per-area code outlines older koi versions generated in `projects/<n>/skeleton/`: koi removes them."""
from __future__ import annotations

from pathlib import Path


def remove(folder: Path) -> None:
    """Delete the files tagged `skeleton` in their front matter, then the folder if nothing else is in it.
    Anything a person put there stays, and a link is never followed."""
    if folder.is_symlink() or not folder.is_dir():
        return
    for f in folder.glob("*.md"):
        if f.is_symlink() or not f.is_file():
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        if text.startswith("---\n") and "\ntags: [skeleton]\n" in text.split("\n---\n", 1)[0] + "\n":
            f.unlink()
    if not any(folder.iterdir()):
        folder.rmdir()
