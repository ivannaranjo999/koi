"""Web layout guard (T-349): koi.css and the page script are split into small parts served as bundles (/koi.css, /app.js)."""
from pathlib import Path

from koi.web import assets

LINE_GUIDE = 400


def test_css_parts_exist_and_are_small():
    for part in assets.CSS_PARTS:
        f = assets.CSS_DIR / part
        assert f.is_file(), part
        assert len(f.read_text().splitlines()) <= LINE_GUIDE, part
    assert not (assets.STATIC / "koi.css").exists()


def test_bundle_is_the_parts_in_order():
    want = b"".join(f"/* --- {p} --- */\n".encode() + (assets.CSS_DIR / p).read_bytes() for p in assets.CSS_PARTS)
    assert assets.css_bundle() == want


def test_get_koi_css_returns_the_bundle(tmp_path, monkeypatch):
    import threading
    import urllib.request
    from koi.web import server
    monkeypatch.setenv("KOI_HOME", str(tmp_path))
    srv = server.make_server("127.0.0.1", 0) if hasattr(server, "make_server") else None
    assert srv is not None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        body = urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/koi.css").read()
    finally:
        srv.shutdown()
    assert body == assets.css_bundle()


def test_js_parts_exist_and_are_small():
    for part in assets.JS_PARTS:
        f = assets.JS_DIR / part
        assert f.is_file(), part
        assert len(f.read_text().splitlines()) <= LINE_GUIDE, part
    assert sorted(p.name for p in assets.JS_DIR.glob("*.js")) == sorted(assets.JS_PARTS)  # no orphan part


def test_index_html_is_small_and_has_one_external_script():
    text = (assets.STATIC / "index.html").read_text()
    assert len(text.splitlines()) <= LINE_GUIDE
    assert '<script src="/app.js"></script>' in text
    assert text.count("<script>") == 2  # the theme script and the token line


def test_js_bundle_is_the_parts_in_order():
    want = b"".join(f"// --- {p} ---\n".encode() + (assets.JS_DIR / p).read_bytes() for p in assets.JS_PARTS)
    assert assets.js_bundle() == want
    assert assets.page_source().endswith(want.decode())


def test_js_bundle_passes_node_check(tmp_path):
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    f = tmp_path / "app.js"
    f.write_bytes(assets.js_bundle())
    r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_view_modules_exist_and_are_small():
    """T-351: the read views live in area modules, each within the line guide."""
    from koi.web import api_activity, api_board, common
    for mod in (common, api_board, api_activity):
        assert len(Path(mod.__file__).read_text().splitlines()) <= LINE_GUIDE, mod.__name__


def test_moved_names_stay_reachable_from_server():
    from koi.web import api_activity, api_board, common, server
    moved = {
        common: ["ApiError", "STATIC", "_now", "_pid_alive", "read_state", "load_project", "_iso_local", "_part", "_text"],
        api_board: ["disk_usage", "_tree_bytes", "_disk_cache", "run_row", "role_tag", "merge_stage", "ticket_row", "board_columns",
                    "project_summary", "overview", "release_info", "broken_row", "project_detail", "blocked_reason",
                    "blocked_info", "ticket_detail"],
        api_activity: ["decisions_view", "actions_view", "resolve_action", "jobs_view", "run_job", "sweeps_view", "models_view",
                       "overhead_view", "transcript", "shots", "shot_file", "history", "commit_detail"],
    }
    for mod, names in moved.items():
        for n in names:
            assert getattr(server, n) is getattr(mod, n), n


def test_new_modules_do_not_import_server():
    from koi.web import api_activity, api_board, common
    for mod in (common, api_board, api_activity):
        assert "web.server" not in Path(mod.__file__).read_text() and "import server" not in Path(mod.__file__).read_text(), mod.__name__


def test_t352_modules_are_small_and_server_is_routing_only():
    """T-352: POST actions, settings, MCP and workflow handlers live in api_* modules; server.py keeps routing."""
    from koi.web import api_actions, api_mcp, api_settings, api_workflow, server
    for mod in (api_actions, api_settings, api_mcp, api_workflow):
        text = Path(mod.__file__).read_text()
        assert len(text.splitlines()) <= LINE_GUIDE, mod.__name__
        assert "web.server" not in text and "import server" not in text, mod.__name__
    assert len(Path(server.__file__).read_text().splitlines()) <= LINE_GUIDE


def test_t352_moved_names_stay_reachable_from_server():
    from koi.web import api_actions, api_mcp, api_settings, api_workflow, server
    moved = {
        api_actions: ["_kind", "_priority", "post_action", "detect_repo", "device_action"],
        api_settings: ["SettingsError", "settings_view", "save_settings", "save_skill_role", "skills_view"],
        api_mcp: ["mcp_view", "mcp_action", "_mcp_action"],
        api_workflow: ["workflow_view", "save_workflow", "roles_view", "role_view", "save_role", "reset_role", "role_diff"],
    }
    for mod, names in moved.items():
        for n in names:
            assert getattr(server, n) is getattr(mod, n), n
