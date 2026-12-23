"""`koi init`: show the detected data paths as a checklist and save the answer as `runner.mounts`."""
from __future__ import annotations

from pathlib import Path

from koi import config as config_mod
from koi import datadetect, prompt, settings


def _size_text(size: int) -> str:
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _picked(answer: str, count: int) -> list[int] | None:
    """Indexes chosen by `answer` (Enter = all, `none`, or numbers like `1 3`); None = not understood."""
    words = answer.replace(",", " ").split()
    if not words:
        return list(range(count))
    if [w.lower() for w in words] == ["none"]:
        return []
    if all(w.isdecimal() and 1 <= int(w) <= count for w in words):
        return sorted({int(w) - 1 for w in words})
    return None


def propose(name: str, repo: Path, args, input_fn=None) -> None:
    """Ask once which detected paths agents may use. Without a terminal or --yes, nothing is saved."""
    found = datadetect.detect(repo)
    if not found:
        return
    print("\nData this project seems to use (each agent run would get its own copy):")
    for i, c in enumerate(found, 1):
        print(f"  [x] {i}) {c.path}  ({_size_text(c.size)}, {c.kind}; {c.source})")
    if args.yes:
        keep = list(range(len(found)))
    elif not prompt.interactive(args):
        print("Not saved (no terminal). Set runner.mounts to decide, see docs/data.md.")
        return
    else:
        keep = None
        while keep is None:
            try:
                answer = (input_fn or input)("Which may agents use? Enter = all, numbers (1 3) = only those, "
                                             "none = no data: ")
            except (EOFError, KeyboardInterrupt):
                print("\nNo data paths saved.")
                return
            keep = _picked(answer, len(found))
            if keep is None:
                print(f"  please enter numbers from 1 to {len(found)}, `none`, or just Enter")
    chosen = [found[i].path for i in keep]
    try:
        settings.set_value("project", name, "runner.mounts", chosen)
    except ValueError as e:
        print(f"koi: could not save runner.mounts: {e}")
        return
    print(f"Saved runner.mounts: {', '.join(chosen) if chosen else '[] (no data)'}")


def add_project(args, repo_arg: str | None) -> int:
    """`koi init` / `koi project add`: set the project up, then propose its data paths."""
    from koi import cli

    pdir = cli._add_project(args, repo_arg)
    if not pdir:
        return 1
    propose(pdir.name, config_mod.load(pdir.name).repo, args)
    return 0
