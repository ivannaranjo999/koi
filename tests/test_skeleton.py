from koi import skeleton as sk


def test_js_outline():
    js = "export function a(x) {\n  return 1;\n}\nclass B extends C {\n}\nconst f = (x) => x;\n  function inner() {}\n"
    assert sk.outline_js(js) == ["export function a(x)", "class B extends C", "const f = (x) =>"]
