import subprocess

from koi import skeleton as sk

PY = '''"""Module doc.
more"""
class Foo(Base):
    """Foo doc."""
    def run(self, x: int = 1) -> str:
        """Run it."""
    def _hidden(self): ...
async def go(a, *, b=2) -> None:
    """Go."""
def _priv(): ...
'''


def test_python_outline():
    out = sk.outline_python(PY)
    assert out[0] == "Module doc."
    assert "class Foo(Base)  # Foo doc." in out
    assert "  def run(self, x: int=1) -> str  # Run it." in out
    assert "async def go(a, *, b=2) -> None  # Go." in out
    assert not any("_hidden" in l or "_priv" in l for l in out)


def test_syntax_error():
    assert sk.outline_python("def (") == ["(unparsable)"]


def test_js_outline():
    js = "export function a(x) {\n  return 1;\n}\nclass B extends C {\n}\nconst f = (x) => x;\n  function inner() {}\n"
    assert sk.outline_js(js) == ["export function a(x)", "class B extends C", "const f = (x) =>"]


def _repo(tmp_path):
    r = tmp_path / "r"
    (r / "src/pkg").mkdir(parents=True)
    (r / "web/app").mkdir(parents=True)
    (r / "node_modules/x").mkdir(parents=True)
    (r / "src/pkg/a.py").write_text("def a(): ...\n")
    (r / "src/pkg/b.py").write_text("def b(): ...\n")
    (r / "web/app/m.js").write_text("function m() {}\n")
    (r / "node_modules/x/n.js").write_text("function n() {}\n")
    (r / "README.md").write_text("x")
    return r


def test_build_and_refresh(tmp_path):
    r, out = _repo(tmp_path), tmp_path / "out"
    areas = sk.build(r, day="2026-01-01")
    assert sorted(areas) == ["src-pkg", "web-app"]
    t = areas["src-pkg"]
    assert "tags: [skeleton]" in t and "source_hash:" in t and "[[Map]]" in t
    assert t.index("### src/pkg/a.py (1 lines)") < t.index("### src/pkg/b.py")
    assert areas == sk.build(r, day="2026-01-01")
    assert sk.refresh(r, out, "2026-01-01") == ["src-pkg.md", "web-app.md"]
    assert sk.refresh(r, out, "2026-01-02") == []
    (r / "web/app/m.js").write_text("function m2() {}\n")
    assert sk.refresh(r, out, "2026-01-03") == ["web-app.md"]
    (r / "web/app/m.js").unlink()
    assert sk.refresh(r, out, "2026-01-04") == []
    assert not (out / "web-app.md").exists() and (out / "src-pkg.md").exists()


def test_git_listing(tmp_path):
    r = _repo(tmp_path)
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    subprocess.run(["git", "add", "src", "web"], cwd=r, check=True)
    assert sorted(sk.build(r)) == ["src-pkg", "web-app"]


def test_line_cap(tmp_path):
    r = tmp_path / "r"
    (r / "a/b").mkdir(parents=True)
    (r / "a/b/x.py").write_text("".join(f"def f{i}(): ...\n" for i in range(100)))
    text = sk.build(r, max_lines=10)["a-b"]
    body = text.split("---\n", 2)[2]
    assert "(truncated, open the files)" in body
    assert "f50" not in body
