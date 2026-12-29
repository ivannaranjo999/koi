"""No module only passes a name on: import each name from the module that defines it."""

from __future__ import annotations

import ast
from pathlib import Path

import koi

SRC = Path(koi.__file__).parent


def unused_imports(source: str) -> list[str]:
    """Names a module imports at its top level (also below `if` and `try`) and never uses itself."""
    tree = ast.parse(source)
    imported: dict[str, int] = {}
    todo = list(tree.body)
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)) and getattr(node, "module", "") != "__future__":
            for a in node.names:
                imported[a.asname or a.name.split(".")[0]] = node.lineno
        todo += ast.iter_child_nodes(node)
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    return [f"{line}: {name}" for name, line in sorted(imported.items(), key=lambda i: i[1]) if name not in used]


def test_no_module_passes_names_on():
    found = [f"{p.relative_to(SRC)}:{hit}" for p in sorted(SRC.rglob("*.py")) for hit in unused_imports(p.read_text())]
    assert not found, "imported but not used here; import it from the module that defines it:\n" + "\n".join(found)


def test_the_check_finds_them():
    source = ("from __future__ import annotations\nimport os\nimport sys\nfrom koi.a import (  # noqa: F401\n    b, c as d)\n"
              "try:\n    import e\nexcept ImportError:\n    e = None\nprint(sys, b)\n")
    assert unused_imports(source) == ["2: os", "4: d", "7: e"]
