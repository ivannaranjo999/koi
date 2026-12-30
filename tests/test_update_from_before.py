"""What the koi of before an update still calls afterwards: exactly these argument lists, through the real parser.

The old supervisor probes the new code with `koi smoke` and then replaces itself with `koi up` (the arguments it was started
with). The unit file, the containers and the installer were written by the old version too. Renaming one of these commands
stops koi on every machine that updates, so these lists change only together with a way for the old version to go on.
"""
import json
import subprocess
import sys

import pytest

from koi import cli, dashboard, lifecycle, projects, service
from koi.commands import daemon, maintenance
from koi.supervisor_parts import restart

# (arguments, handler, values the handler reads)
CALLS = [
    (["smoke"], maintenance.cmd_smoke, {}),  # supervisor_parts/restart.py, before the restart
    (["up"], daemon.cmd_up, {"detach": False, "once": False, "project": None}),  # the systemd unit; a restart in place
    (["up", "-d"], daemon.cmd_up, {"detach": True, "project": None}),  # `koi update`
    (["-p", "demo", "up"], daemon.cmd_up, {"detach": False, "project": "demo"}),  # the child of `koi -p demo up -d`
    (["dash", "--serve", "--host", "0.0.0.0", "--port", "7777"], daemon.cmd_dash,  # the dashboard container
     {"serve": True, "host": "0.0.0.0", "port": 7777, "local": False, "stop": False}),
    (["doctor"], maintenance.cmd_doctor, {"all": False}),  # install.sh
]


@pytest.mark.parametrize("argv, handler, values", CALLS, ids=[" ".join(c[0]) for c in CALLS])
def test_the_call_reaches_its_handler(argv, handler, values):
    args = cli.parse(argv)
    assert args.fn is handler
    assert {k: getattr(args, k) for k in values} == values


def test_smoke_as_the_old_supervisor_runs_it(repo):
    """`python -m koi smoke`: nothing but JSON on stdout, exit 0."""
    projects.init_project(repo, "demo")
    r = subprocess.run([sys.executable, "-m", "koi", "smoke"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"projects": {"demo": "ok"}}


def test_this_version_calls_the_same(monkeypatch):
    """The next update starts from this code: what it writes and calls is in the list too."""
    known = [c[0] for c in CALLS]
    unit = next(ln for ln in service.render_unit(python="py").splitlines() if ln.startswith("ExecStart="))
    assert unit.split(" -m koi ")[1].split() in known
    cmd = next(ln for ln in dashboard.DOCKERFILE.splitlines() if ln.startswith("CMD "))
    argv = json.loads(cmd.removeprefix("CMD "))
    assert argv[:3] == ["python", "-m", "koi"] and argv[3:] in known
    ran = []
    monkeypatch.setattr(restart.subprocess, "run", lambda a, **k: ran.append(a))
    restart._run_smoke()
    assert ran[0][1:3] == ["-m", "koi"] and ran[0][3:] in known
    assert lifecycle.koi_command(None)
