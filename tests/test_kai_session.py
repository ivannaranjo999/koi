"""session.sh with fake `claude` and `tmux` (T-451)."""

import os
import signal
import socket
import stat
import subprocess
import time
from pathlib import Path

import pytest

from kai_helpers import write
from koi import kai

SCRIPT = Path(kai.__file__).resolve().parent / "session.sh"


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A KOI_HOME `.koi` with HOME inside it, and a bin/ first on PATH."""
    home = tmp_path / "my_user" / ".koi"
    (home / "kai").mkdir(parents=True)
    monkeypatch.setenv("KOI_HOME", str(home))
    monkeypatch.setenv("HOME", str(home / "kai"))
    monkeypatch.setenv("KOI_KAI_MODEL", "opus")
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.setenv("KOI_KAI_SOCKET", str(tmp_path / "term.sock"))
    monkeypatch.setenv("LOG", str(tmp_path / "log"))
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    return tmp_path, home


def fake(base, name, body):
    write(base / "bin" / name, f"#!/bin/bash\n{body}\n").chmod(0o755)


def run_chat(home, enters, *prompt):
    """Press Enter `enters` times, then close the terminal."""
    with subprocess.Popen(["bash", str(SCRIPT), "chat", *prompt], cwd=home, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as p:
        p.stdin.write("\n" * enters)
        p.stdin.flush()
        seen = ""
        while seen.count("Press Enter to start kAI again") <= enters:
            seen += p.stdout.read(1)
        p.kill()


def make_chat(home):
    folder = "".join(c if c.isascii() and c.isalnum() else "-" for c in str(home))
    write(home / "kai/.claude/projects" / folder / "1.jsonl", "{}")


def test_continue_only_with_a_chat_for_this_folder(box):
    base, home = box
    fake(base, "claude", 'echo "$@" >> "$LOG"')
    write(home / "kai/.claude/projects/-other/1.jsonl", "{}")
    run_chat(home, 0)
    make_chat(home)
    run_chat(home, 1)
    assert (base / "log").read_text().splitlines() == ["--model opus"] + ["--model opus --continue"] * 2


def test_a_chat_that_cannot_continue_does_not_block_a_new_one(box):
    base, home = box
    make_chat(home)
    fake(base, "claude", 'echo "$@" >> "$LOG"; [ $# = 2 ]')
    run_chat(home, 1)
    assert (base / "log").read_text().splitlines() == ["--model opus --continue", "--model opus"]


def test_a_prompt_starts_a_new_chat_once(box):
    base, home = box
    make_chat(home)
    fake(base, "claude", 'printf "%s|" "$@" >> "$LOG"; echo >> "$LOG"')
    run_chat(home, 1, "set up $(touch pwned) 'x'\"")
    assert (base / "log").read_text().splitlines() == [
        "--model|opus|set up $(touch pwned) 'x'\"|", "--model|opus|--continue|"]
    assert not (home / "pwned").exists()


def test_a_prompt_that_was_never_seen_is_kept(box):
    base, home = box
    make_chat(home)
    fake(base, "claude", 'echo "$@" >> "$LOG"; false')
    run_chat(home, 1, "set up")
    assert (base / "log").read_text().splitlines() == ["--model opus set up"] * 2


def test_exit_leaves_the_terminal_and_opening_it_again_continues(box, monkeypatch):
    base, home = box
    make_chat(home)
    monkeypatch.setenv("TMUX_PANE", "%1")
    fake(base, "claude", 'echo "claude $@" >> "$LOG"')
    fake(base, "tmux", f'''echo "$1" >> "$LOG"; case "$1" in
      detach-client) rm -f {base}/open;;
      list-clients) [ -e {base}/open ] && echo tty;;
      display-message) [ -e {base}/open ] && echo 1 || echo 0;; esac''')
    write(base / "open", "")

    def log(word):
        lines = (base / "log").read_text().splitlines() if (base / "log").exists() else []
        return [line for line in lines if line.startswith(word)]

    with subprocess.Popen(["bash", str(SCRIPT), "chat"], cwd=home, stdout=subprocess.PIPE, text=True) as p:
        try:
            wait_for(lambda: len(log("display-message")) >= 2)
            assert log("claude") == ["claude --model opus --continue"] and log("detach-client")
            write(base / "open", "")  # `koi chat` or the panel attaches again
            wait_for(lambda: len(log("claude")) == 2)
        finally:
            p.kill()


def start(home):
    return subprocess.run(["bash", str(SCRIPT)], cwd=home, capture_output=True, text=True, timeout=15)


TMUX = 'echo "$@" >> "$LOG"; case " $* " in *" has-session "*) [ ! -e "$LOG.end" ];; esac'


def test_a_visible_secret_never_starts_claude(box):
    base, home = box
    fake(base, "tmux", TMUX)
    write(home / "config/secrets.env")
    assert start(home).returncode == 1
    assert not (base / "log").exists()


def test_a_secret_that_appears_ends_the_container(box):
    base, home = box
    env = home / "config/projects/new.env"
    fake(base, "tmux", TMUX + f'\ncase " $* " in *" new-session "*) mkdir -p {env.parent}; echo A=1 > {env};; esac')
    p = start(home)
    assert p.returncode == 1 and "new.env" in p.stderr
    first = (base / "log").read_text().splitlines()[0]
    assert "new-session -d -s kai" in first and first.endswith("session.sh chat")


def test_the_end_of_tmux_ends_the_container(box):
    base, home = box
    fake(base, "tmux", TMUX)
    write(base / "log.end", "")
    p = start(home)
    assert p.returncode == 1 and "tmux session ended" in p.stderr


def server_pid(path):
    """The process that listens on the unix socket `path`, found through /proc; 0 when there is none."""
    wanted = str(path).encode()
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            args = (proc / "cmdline").read_bytes()
            if b"koi.kai.term" in args and wanted in (proc / "environ").read_bytes():
                return int(proc.name)
        except OSError:
            continue
    return 0


def wait_for(check, seconds=15):
    deadline = time.monotonic() + seconds
    while not (found := check()):
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)
    return found


def answers(path):
    """Whether something accepts connections on the unix socket `path`. After a crash its file is still there."""
    with socket.socket(socket.AF_UNIX) as s:
        try:
            s.connect(str(path))
        except OSError:
            return False
    return True


def test_the_terminal_server_is_restarted_after_a_crash(box):
    base, home = box
    fake(base, "tmux", TMUX)
    sock = base / "term.sock"
    with subprocess.Popen(["bash", str(SCRIPT)], cwd=home, stderr=subprocess.PIPE, text=True) as p:
        try:
            wait_for(lambda: answers(sock))
            first = server_pid(sock)
            os.kill(first, signal.SIGKILL)
            wait_for(lambda: server_pid(sock) not in (0, first))
            wait_for(lambda: answers(sock))
            assert stat.S_IMODE(sock.stat().st_mode) == 0o600
            assert p.poll() is None  # the container, and the chat in it, keep running
        finally:
            write(base / "log.end", "")  # tmux ends
            _, err = p.communicate(timeout=15)
    assert "the terminal server ended (code 137)" in err
    assert not server_pid(sock)


def test_tmux_offers_no_plain_shell():
    conf = (SCRIPT.parent / "tmux.conf").read_text()
    assert "unbind -a -T prefix" in conf
    keys = [line.split()[1:] for line in conf.splitlines() if line.startswith("bind ")]
    assert {k[1] for k in keys} == {"send-prefix", "detach-client", "choose-tree", "next-window", "previous-window", "copy-mode"}


def test_kai_has_all_of_claude_code_but_no_updates(box, monkeypatch):
    base, home = box
    monkeypatch.setenv("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")
    monkeypatch.setenv("DISABLE_AUTOUPDATER", "1")
    fake(base, "claude", 'echo "${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC-unset} $DISABLE_AUTOUPDATER" >> "$LOG"')
    run_chat(home, 0)
    assert (base / "log").read_text().splitlines()[0] == "unset 1"


@pytest.mark.parametrize("login, used", [('{"claudeAiOauth": {}}', "none"), ('{"mcpOAuth": {}}', "token"), (None, "token")])
def test_a_login_made_in_kai_comes_before_the_token(box, monkeypatch, login, used):
    base, home = box
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "token")
    if login:
        write(home / "kai/.claude/.credentials.json", login)
    fake(base, "claude", 'echo "${CLAUDE_CODE_OAUTH_TOKEN-none}" >> "$LOG"')
    run_chat(home, 0)
    assert (base / "log").read_text().splitlines()[0] == used
