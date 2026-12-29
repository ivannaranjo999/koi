"""`-o json|yaml|id`: the one printer of machine-readable output. The normal view of a thing stays in `koi.views`."""
from __future__ import annotations

import argparse
import json
from typing import Any, Callable

FORMATS = ("json", "yaml", "id")


def add_option(s: argparse.ArgumentParser, formats: tuple[str, ...] = FORMATS) -> None:
    s.add_argument("-o", "--output", choices=formats, metavar="FORMAT",
                   help=f"for scripts: {', '.join(formats[:-1])} or {formats[-1]}"
                        + (" (only the ids)" if "id" in formats else ""))


def show(fmt: str, data: Any, ident: Callable[[dict], Any] = lambda row: row["id"]) -> None:
    """Print rows, or one dict, in this format. `ident`: what `-o id` prints for a row."""
    if fmt == "id":
        for row in data if isinstance(data, list) else [data]:
            print(ident(row))
        return
    data = json.loads(json.dumps(data, default=str))  # both formats show the same plain values
    if fmt == "yaml":
        import yaml

        print(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), end="")
    else:
        print(json.dumps(data, indent=2, ensure_ascii=False))
