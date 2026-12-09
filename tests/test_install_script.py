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


def run(e):
    return subprocess.run([SH, str(SCRIPT)], env=e, capture_output=True, text=True, timeout=60)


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
    assert "koi image build" in calls(log) and "koi doctor" in calls(log)  # doctor failing is not fatal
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
    assert "koi image build" not in calls(log)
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
