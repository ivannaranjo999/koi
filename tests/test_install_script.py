"""install.sh, run in a temp HOME with shim programs on PATH. No network, no Docker, no real pip."""

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "install.sh"
SH = shutil.which("sh")
pytestmark = pytest.mark.skipif(SH is None, reason="sh not available")


def shim(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "home"
    bin_ = tmp_path / "shims"
    home.mkdir()
    bin_.mkdir()
    log = tmp_path / "calls.log"
    log.touch()
    # system tools the script needs; everything else is a shim
    for tool in ("sed", "grep", "sort", "tail", "date", "mkdir", "ln", "cat", "printf", "dirname", "chmod", "cp"):
        p = shutil.which(tool)
        if p:
            (bin_ / tool).symlink_to(p)
    shim(bin_ / "git", f'echo "git $*" >> {log}\nprintf "aaa\\trefs/tags/v0.2.0\\nbbb\\trefs/tags/v0.10.0\\nccc\\trefs/tags/v0.9.1\\nddd\\trefs/tags/nightly\\n"\n')
    shim(bin_ / "docker", f'echo "docker $*" >> {log}\n')
    shim(bin_ / "koi", f'echo "koi $*" >> {log}\n[ "$1" = doctor ] && exit 1\nexit 0\n')
    shim(bin_ / "python3", f'''echo "python3 $*" >> {log}
case "$1" in
  -c) case "$2" in *"print("*) echo "${{FAKE_PY:-3.12}}";; *) [ "${{FAKE_PY:-3.12}}" = 3.12 ];; esac ;;
  -m) d="$3"; mkdir -p "$d/bin"
      printf '#!/bin/sh\\necho "pip $*" >> {log}\\n' > "$d/bin/pip"
      printf '#!/bin/sh\\necho "venvkoi $*" >> {log}\\n' > "$d/bin/koi"
      chmod +x "$d/bin/pip" "$d/bin/koi" ;;
esac
''')
    e = {"HOME": str(home), "PATH": str(bin_), "KOI_REPO": "https://example.invalid/koi.git"}
    return e, bin_, home, log


def run(e, *args):
    """Without a controlling terminal, so /dev/tty cannot be opened."""
    return subprocess.run([SH, str(SCRIPT), *args], env=e, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, start_new_session=True)


def calls(log):
    return log.read_text().splitlines()


def test_syntax():
    assert subprocess.run([SH, "-n", str(SCRIPT)]).returncode == 0


def test_uv_install(env):
    e, bin_, home, log = env
    shim(bin_ / "uv", f'echo "uv $*" >> {log}\nmkdir -p "$HOME/.local/bin"\ncp {bin_}/koi "$HOME/.local/bin/koi"\n')
    r = run(e)
    assert r.returncode == 0, r.stderr
    assert "uv tool install --force git+https://example.invalid/koi.git@v0.10.0" in calls(log)
    data = json.loads((home / ".koi" / "state" / "install.json").read_text())
    assert data["method"] == "uv" and data["version"] == "v0.10.0"
    assert data["source"] == "https://example.invalid/koi.git"
    assert data["bin"] == str(home / ".local/bin/koi")
    assert "docker info" in " ".join(calls(log))
    assert "koi run image" in calls(log) and "koi doctor" in calls(log)  # doctor failing is not fatal
    assert "koi up -d" in r.stdout and "http://localhost:7777" in r.stdout


def test_venv_fallback_symlink_path_warning_and_rerun(env):
    e, bin_, home, log = env
    r = run(e)
    assert r.returncode == 0, r.stderr
    link = home / ".local/bin/koi"
    assert link.is_symlink() and os.readlink(link) == str(home / ".koi/venv/bin/koi")
    assert any(c.startswith("pip install --upgrade git+https://example.invalid/koi.git@v0.10.0") for c in calls(log))
    assert 'export PATH="$HOME/.local/bin:$PATH"' in r.stdout
    assert json.loads((home / ".koi/state/install.json").read_text())["method"] == "venv"
    assert str(link) in r.stdout  # full path used while PATH lacks it
    r2 = run(e)  # idempotent
    assert r2.returncode == 0, r2.stderr


def test_no_tags_uses_main_and_no_docker_skips_image(env):
    e, bin_, home, log = env
    shim(bin_ / "git", "exit 0\n")
    (bin_ / "docker").unlink()
    r = run(e)
    assert r.returncode == 0, r.stderr
    assert json.loads((home / ".koi/state/install.json").read_text())["version"] == "main"
    assert "koi run image" not in calls(log)
    assert "docker" in r.stderr


def test_explicit_version_and_koi_home(env, tmp_path):
    e, bin_, home, log = env
    e.update(KOI_VERSION="0.3.0", KOI_HOME=str(tmp_path / "data"))
    assert run(e).returncode == 0
    assert json.loads((tmp_path / "data/state/install.json").read_text())["version"] == "v0.3.0"


def test_old_python_rejected(env):
    e, bin_, home, log = env
    e["FAKE_PY"] = "3.10"
    r = run(e)
    assert r.returncode != 0
    assert "3.11" in r.stderr
    assert not (home / ".koi/state/install.json").exists()


def test_git_required(env):
    e, bin_, home, log = env
    (bin_ / "git").unlink()
    r = run(e)
    assert r.returncode != 0 and "git" in r.stderr


# ------------------------------------------------------------------ the AI tool
KOI_SHIM = """echo "koi $* [KOI_TOOLS=${KOI_TOOLS-unset}]" >> LOG
if [ "$*" = "get tool -h" ]; then [ -z "$OLD_KOI" ]; exit; fi
[ "$1 $2" = "set tool" ] || exit 0
[ -n "$TOOL_FAILS" ] && exit 2
if [ -t 0 ]; then printf 'which tool? '; read -r a; echo "answer=$a" >> LOG; fi
"""


@pytest.fixture
def koi_env(env):
    e, bin_, home, log = env
    shim(bin_ / "koi", KOI_SHIM.replace("LOG", str(log)))
    shim(bin_ / "uv", f'mkdir -p "$HOME/.local/bin"\ncp {bin_}/koi "$HOME/.local/bin/koi"\n')
    return e, log


def koi_calls(log):
    return [c for c in calls(log) if c.startswith(("koi", "answer"))]


@pytest.mark.parametrize("variable, args, tools", [
    ("codex", [], "codex"), ("codex,claude", [], "codex,claude"), (None, ["--tool", "codex"], "codex"),
    (None, ["--tool=local-ai"], "local-ai"), ("claude", ["--tool", "codex"], "codex"),  # the option wins
])
def test_a_named_tool_reaches_the_command_and_the_image(koi_env, variable, args, tools):
    e, log = koi_env
    if variable:
        e["KOI_TOOLS"] = variable
    r = run(e, *args)
    assert r.returncode == 0, r.stderr
    assert koi_calls(log) == [f"koi {c} [KOI_TOOLS={tools}]" for c in ("get tool -h", f"set tool {tools}", "run image", "doctor")]


def test_no_choice_and_no_terminal(koi_env):
    e, log = koi_env
    r = run(e)
    assert r.returncode == 0 and "tty" not in r.stderr
    assert koi_calls(log) == [f"koi {c} [KOI_TOOLS=]" for c in ("get tool -h", "set tool", "run image", "doctor")]


def test_an_unknown_tool_name_still_installs(koi_env):
    e, log = koi_env
    e.update(TOOL_FAILS="1", KOI_TOOLS="codex")
    r = run(e)
    assert r.returncode == 0 and "no AI tool was chosen" in r.stderr
    assert "koi run image [KOI_TOOLS=]" in calls(log)


def test_a_release_older_than_the_script_gets_a_clear_warning(koi_env):
    """The commands of this script are unknown words there, so none of them is run or recommended."""
    e, log = koi_env
    e.update(OLD_KOI="1", KOI_VERSION="0.3.0", KOI_TOOLS="codex")
    r = run(e)
    assert r.returncode == 0 and "koi v0.3.0 is older than this installer" in r.stderr and "install.sh of v0.3.0" in r.stderr
    assert [c.split(" [")[0] for c in koi_calls(log)] == ["koi get tool -h", "koi doctor"]
    assert "koi v0.3.0 is installed" in r.stdout and "create project" not in r.stdout


@pytest.mark.parametrize("args", [["--bogus"], ["codex"], ["--tool"], ["--tool", ""], ["--tool="]])
def test_wrong_options_stop_before_installing(koi_env, args):
    e, log = koi_env
    r = run(e, *args)
    assert r.returncode == 1 and "usage: install.sh [--tool" in r.stderr and calls(log) == []


def test_without_docker_the_later_command_keeps_the_tools(koi_env, env):
    e, log = koi_env
    (env[1] / "docker").unlink()
    r = run(e, "--tool", "codex,claude")
    assert "KOI_TOOLS=codex,claude koi run image" in r.stderr


def test_curl_pipe_sh_asks_once_in_a_terminal(koi_env):
    """stdin is the script, the answer comes from the controlling terminal."""
    pty = pytest.importorskip("pty")
    e, log = koi_env
    pid, fd = pty.fork()
    if pid == 0:  # pragma: no cover - the child
        script = os.open(SCRIPT, os.O_RDONLY)
        os.dup2(script, 0)
        os.execve(SH, [SH], e)
    seen, sent = b"", False
    while True:
        try:
            data = os.read(fd, 4096)
        except OSError:
            break
        if not data:
            break
        seen += data
        if not sent and b"which tool?" in seen:
            os.write(fd, b"codex\n")
            sent = True
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0, seen
    os.close(fd)
    assert [c.split(" [")[0] for c in koi_calls(log)] == ["koi get tool -h", "koi set tool", "answer=codex", "koi run image", "koi doctor"]
