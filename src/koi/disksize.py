"""Size of a folder on disk, without following links."""
from __future__ import annotations

import os
from pathlib import Path


def tree_bytes(root: Path) -> int:
    """Apparent size of all regular files under `root`. Symlinks are not followed; unreadable entries are skipped."""
    total = 0
    stack = [str(root)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total
