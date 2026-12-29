"""`koi edit`: a text in the person's editor ($VISUAL, $EDITOR, else vi), saved only when it is valid."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

from koi import paths, prompt


def run(path: Path) -> int:
    """Open the file and wait; the editor's exit code."""
    return subprocess.call([*shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"), str(path)])


def edit_text(args, filename: str, original: str, save: Callable[[str], int]) -> int:
    """Edit a private copy (folder mode 700, file mode 600, removed afterwards) and give the new text to `save`. When that
    raises ValueError the person may edit again; nothing is saved without a change or when the editor fails."""
    tmpdir = tempfile.mkdtemp(prefix="koi-edit-")
    tmp = Path(tmpdir) / filename
    try:
        paths.ensure_secret_file(tmp, original)
        while True:
            rc = run(tmp)
            if rc != 0:
                print(f"koi: the editor exited with {rc}; nothing was changed", file=sys.stderr)
                return 1
            text = tmp.read_text()
            if text == original:
                print("no changes")
                return 0
            try:
                return save(text)
            except ValueError as e:
                print(f"koi: {e}", file=sys.stderr)
            if not (prompt.interactive(args) and prompt.confirm("Edit again?", True)):
                print("nothing was changed", file=sys.stderr)
                return 1
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
