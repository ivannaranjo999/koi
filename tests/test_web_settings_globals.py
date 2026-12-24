"""Names settings.js shares with phone.js must be declared at top level."""
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "src/koi/web/static/js/settings.js"
RUN = """
const vm = require("vm"), fs = require("fs");
const ctx = vm.createContext({state: {overview: {projects: [{name: "demo"}]}, selected: "demo"}});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
console.log(vm.runInContext('[setScopeNow(), setUrl(SET.scope), SET.restart.size].join(" ")', ctx));
"""


def test_settings_helpers_are_global():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    out = subprocess.run([node, "-e", RUN, str(JS)], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "demo /api/projects/demo/settings 0"
