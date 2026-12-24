"""Functions that look like the same thing built twice (no AI, no git, pure functions).

Python is compared by syntax tree, JavaScript and TypeScript only by name. `archscan.py` reads the files."""
from __future__ import annotations

import ast
import builtins
import math
import re
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations

from koi import skeleton

JS_EXTS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")
MIN_STATEMENTS, MIN_NODES = 4, 40  # smaller bodies are alike by chance
MAX_SHARED_BY = 40  # a called name used by more functions than this says nothing about what a function does
MIN_SIMILAR = 0.5  # overlap from which two functions are "similar"
MIN_SHORT = 0.35  # the same for two short functions that lean on the same library call
MIN_SIBLING = 20  # smaller similar functions in one file are a family (`log_file`, `pid_file`), not copies
SAME = 0.9  # overlap from which "similar" is as good as equal: one pair per copy is enough
MAX_MODULES = 3  # a name in more modules than this is a plug-in name (`rows`, `handles`), not a copy
PLUGIN_NAMES = {"main", "run"}
KINDS = ("same body", "similar body", "same name")  # strongest first


@dataclass
class Func:
    path: str
    line: int
    name: str  # with its class: `Board.get`
    method: bool = False
    size: int = 0  # syntax nodes in the body
    big: bool = False  # large enough that an equal body is no accident
    body: str = ""  # the body with local names and constants replaced
    calls: frozenset[str] = frozenset()

    @property
    def short(self) -> str:
        return self.name.rsplit(".", 1)[-1]

    @property
    def words(self) -> frozenset[str]:
        parts = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", self.short)
        return frozenset(p.lower() for p in parts if len(p) > 1)


@dataclass
class Twin:
    a: Func
    b: Func
    kind: str  # one of KINDS
    score: float  # orders the pairs of one kind
    reason: str
    copy: bool = False  # (nearly) equal, so copies of a copy need no pair of their own
    in_focus: bool = False


_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
_IGNORED_FIELDS = {"ctx", "type_comment", "annotation", "returns", "decorator_list", "kind", "type_params"}


def _shape(node, names: dict[str, str]) -> str:
    """`node` as text, with local names numbered in order of use and constants reduced to their type."""
    if isinstance(node, list):
        return "[" + ",".join(_shape(n, names) for n in node) + "]"
    if isinstance(node, ast.Constant):
        return str(node.value) if node.value is None or isinstance(node.value, bool) else type(node.value).__name__
    if not isinstance(node, ast.AST):
        if isinstance(node, str) and node in names:
            names[node] = names[node] or f"_{sum(1 for v in names.values() if v)}"
            return names[node]
        return str(node)
    return type(node).__name__ + "(" + ",".join(
        _shape(value, {} if isinstance(node, (ast.Attribute, ast.keyword)) and key in ("attr", "arg") else names)
        for key, value in ast.iter_fields(node) if key not in _IGNORED_FIELDS) + ")"


def _function(path: str, node, owner: str) -> Func:
    body = node.body[1:] if ast.get_docstring(node, clean=False) is not None else node.body
    nodes = [n for stmt in body for n in ast.walk(stmt)]
    local = {node.name: ""}
    local.update((a.arg, "") for a in ast.walk(node) if isinstance(a, ast.arg))
    local.update((n.id, "") for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
    local.update((n.name, "") for n in nodes if isinstance(n, (*_DEFS, ast.ExceptHandler)) and n.name)
    calls = {n.attr for n in nodes if isinstance(n, ast.Attribute)}
    calls |= {n.func.id for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
              and n.func.id not in local and not hasattr(builtins, n.func.id)}
    statements = sum(isinstance(n, ast.stmt) for n in nodes)
    return Func(path, node.lineno, f"{owner}.{node.name}" if owner else node.name, bool(owner), len(nodes),
                statements >= MIN_STATEMENTS or len(nodes) >= MIN_NODES, _shape(body, local), frozenset(calls))


def python_functions(path: str, text: bytes) -> list[Func]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            todo = [(node, "") for node in ast.parse(text).body]
        found = []
        while todo:
            node, owner = todo.pop()
            if isinstance(node, _DEFS):
                found.append(_function(path, node, owner))
            elif isinstance(node, ast.ClassDef):
                todo += [(n, f"{owner}.{node.name}" if owner else node.name) for n in node.body]
            elif isinstance(node, (ast.If, ast.Try)):
                todo += [(n, owner) for n in ast.iter_child_nodes(node)]
        return found
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []


_JS_NAME = re.compile(r"\b(?:function\s*\*?|const|let|var)\s+([\w$]+)")


def js_functions(path: str, text: bytes) -> list[Func]:
    if b"\0" in text:
        return []
    found = []
    for number, line in enumerate(text.decode("utf-8", "replace").splitlines(), 1):
        for item in skeleton.outline_js(line):
            name = _JS_NAME.search(item)
            if name and ("function" in item or "=>" in item):
                found.append(Func(path, number, name.group(1)))
    return found


def _same_bodies(funcs: list[Func]) -> list[Twin]:
    groups = defaultdict(list)
    for f in funcs:
        if f.big:
            groups[f.body].append(f)
    return [Twin(g[0], f, "same body", float(f.size), "same body, other names or constants", copy=True)
            for g in groups.values() for f in g[1:]]


def _overlap(a: frozenset[str], b: frozenset[str], counts: Counter, total: int) -> float:
    """0 to 1: how much of two sets is shared, where a rare entry counts more than a common one."""
    def weight(keys) -> float:
        return sum(math.log(1 + total / counts[k]) for k in keys)

    return weight(a & b) / weight(a | b) if a & b else 0.0


def _plugin_names(funcs: list[Func]) -> set[str]:
    """Public names many modules use on purpose (`run`, `render`): sharing one says nothing."""
    modules = defaultdict(set)
    for f in funcs:
        modules[f.short].add(f.path)
    return PLUGIN_NAMES | {n for n, paths in modules.items() if len(paths) > MAX_MODULES and not n.startswith("_")}


def _short_overlap(a: Func, b: Func, own: set[str]) -> float:
    """Like the overlap, for short functions sharing a library call (`strftime`): there a single call is the point
    of the function, and what surrounds it differs. `own` holds the names the repository defines itself."""
    calls = a.calls & b.calls
    if max(a.size, b.size) > MIN_NODES or not calls - own:
        return 0.0
    return (len(calls) / min(len(a.calls), len(b.calls))
            + len(a.words & b.words) / min(len(a.words), len(b.words))) / 2


def _similar(funcs: list[Func]) -> list[Twin]:
    funcs = [f for f in funcs if not f.short.startswith("__")]
    own = {f.short for f in funcs}
    plugins = _plugin_names(funcs)
    used = Counter(c for f in funcs for c in f.calls)
    named = Counter(w for f in funcs for w in f.words)
    users = defaultdict(list)
    for i, f in enumerate(funcs):
        for call in f.calls:
            if used[call] <= MAX_SHARED_BY:
                users[call].append(i)
    pairs = {pair for ids in users.values() for pair in combinations(ids, 2)}
    found = []
    for i, j in pairs:
        a, b = funcs[i], funcs[j]
        words, size = a.words & b.words, min(a.size, b.size)
        if not words or (a.path == b.path and (size < MIN_SIBLING or a.method and b.method and a.short == b.short)):
            continue  # classes of one module with the same method implement one interface
        alike = _overlap(a.calls, b.calls, used, len(funcs))
        if not (a.short == b.short and a.short in plugins):
            alike = (alike + _overlap(a.words, b.words, named, len(funcs))) / 2
        if alike >= MIN_SIMILAR or (a.path != b.path and _short_overlap(a, b, own) >= MIN_SHORT):
            rare = sorted(a.calls & b.calls, key=lambda c: (used[c], c))[:4]
            # a copy of ten lines matters more than one of a single line
            found.append(Twin(a, b, "similar body", alike * size / (size + MIN_NODES),
                              f"both use {', '.join(rare)}; names share {', '.join(sorted(words))}", alike >= SAME))
    return found


def _same_names(funcs: list[Func]) -> list[Twin]:
    used = Counter(c for f in funcs for c in f.calls)
    groups = defaultdict(list)
    for f in funcs:
        if not f.method and f.name not in PLUGIN_NAMES:
            groups[f.name, f.path.endswith(".py")].append(f)
    found = []
    for group in groups.values():
        if len({f.path for f in group}) <= MAX_MODULES:
            found += [Twin(a, b, "same name", _overlap(a.calls, b.calls, used, len(funcs)),
                           "same name in two modules")
                      for a, b in combinations(group, 2) if a.path != b.path]
    return found


def _without_repeats(pairs: list[Twin]) -> list[Twin]:
    """n copies of one function as n-1 pairs, not as every combination."""
    group: dict[tuple, tuple] = {}

    def root(f: Func) -> tuple:
        key = (f.path, f.line)
        while key in group:
            key = group[key]
        return key

    kept = []
    for twin in pairs:
        a, b = root(twin.a), root(twin.b)
        if a == b:
            continue
        if twin.copy:
            group[b] = a
        kept.append(twin)
    return kept


def functions(path: str, text: bytes) -> list[Func]:
    """The functions of one file; none for a file that cannot be parsed or is in another language."""
    if path.endswith(".py"):
        return python_functions(path, text)
    return js_functions(path, text) if path.endswith(JS_EXTS) else []


def find(funcs: list[Func], focus=()) -> list[Twin]:
    """Pairs that probably do the same thing: pairs with a file of `focus` first, then the strongest."""
    focus = set(focus)
    funcs = sorted(funcs, key=lambda f: (f.path not in focus, f.path, f.line))
    best: dict[tuple, Twin] = {}
    for twin in (*_same_bodies(funcs), *_similar(funcs), *_same_names(funcs)):
        a, b = twin.a, twin.b
        if (a.path, a.name) == (b.path, b.name):
            continue  # a property and its setter, or a fallback definition
        twin.in_focus = a.path in focus or b.path in focus
        best.setdefault((a.path, a.line, b.path, b.line), twin)
    order = sorted(best.values(), key=lambda t: (KINDS.index(t.kind), -t.score, t.a.path, t.a.line, t.b.path, t.b.line))
    return sorted(_without_repeats(order), key=lambda t: not t.in_focus)
