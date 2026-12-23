"""The ~/.koi layout (koi/paths.py), secrets precedence and what `init_project` writes."""

import os
import re
import stat
from pathlib import Path

import pytest

from koi import config as config_mod, dashboard, paths, projects


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "kh"
    monkeypatch.setenv("KOI_HOME", str(h))
    return h


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


def test_home_defaults_to_dot_koi(monkeypatch):
    monkeypatch.delenv("KOI_HOME", raising=False)
    assert paths.home() == Path.home() / ".koi"


def test_layout_under_koi_home(home):
    expected = {
        paths.config_dir(): "config",
        paths.global_config(): "config/koi.yaml",
        paths.secrets_env(): "config/secrets.env",
        paths.projects_config_dir(): "config/projects",
        paths.project_config("p"): "config/projects/p.yaml",
        paths.project_env("p"): "config/projects/p.env",
        paths.project_dir("p"): "projects/p",
        paths.board_dir("p"): "projects/p/board",
        paths.state_dir(): "state",
        paths.global_db(): "state/koi.db",
        paths.state_json(): "state/state.json",
        paths.pid_file(): "state/koi.pid",
        paths.install_json(): "state/install.json",
        paths.requests_dir(): "state/requests",
        paths.log_file(): "state/logs/koi.log",
        paths.project_state_dir("p"): "state/projects/p",
        paths.runs_dir("p"): "state/projects/p/runs",
        paths.remote_data_dir("p"): "state/projects/p/remote-data",
        paths.project_db("p"): "state/projects/p/koi.db",
    }
    for got, rel in expected.items():
        assert got == home / rel


def test_ensure_secret_file_is_600_and_keeps_content(home):
    p = paths.ensure_secret_file(paths.secrets_env(), "A=1\n")
    assert mode(p) == 0o600 and p.read_text() == "A=1\n"
    p.chmod(0o644)
    paths.ensure_secret_file(p, "B=2\n")
    assert mode(p) == 0o600 and p.read_text() == "A=1\n"


def test_init_project_writes_new_layout(home, repo):
    pdir = projects.init_project(repo, "demo")
    assert pdir == home / "projects" / "demo"
    assert (pdir / "board").is_dir()
    assert not (pdir / "brain").exists()  # reserved, created later
    yaml_file = home / "config" / "projects" / "demo.yaml"
    assert "repo: " + str(repo.resolve()) in yaml_file.read_text()
    shared, own = home / "config" / "secrets.env", home / "config" / "projects" / "demo.env"
    assert mode(shared) == 0o600 and mode(own) == 0o600
    for key in ("CLAUDE_CODE_OAUTH_TOKEN=", "ANTHROPIC_API_KEY=", "TELEGRAM_BOT_TOKEN="):
        assert key in shared.read_text()
    assert "GITHUB_TOKEN" in own.read_text()
    assert config_mod.projects() == ["demo"]
    cfg = config_mod.load("demo")
    assert cfg.dir == pdir and cfg.board_dir == pdir / "board"
    assert cfg.runs_dir == home / "state" / "projects" / "demo" / "runs"
    assert cfg.db_path == home / "state" / "projects" / "demo" / "koi.db"
    assert cfg.config_path == yaml_file and cfg.env_path == own
    assert config_mod.find_project("demo").name == "demo"
    with pytest.raises(projects.ProjectError):
        projects.init_project(repo, "demo")


def test_config_state_dir_defaults_to_dir(tmp_path):
    c = config_mod.Config(name="x", repo=tmp_path, dir=tmp_path / "w")
    assert c.state_dir == c.dir and c.runs_dir == tmp_path / "w" / "runs"


def _write_secrets(shared: str, project: str) -> None:
    paths.ensure_secret_file(paths.secrets_env()).write_text(shared)
    paths.ensure_secret_file(paths.project_env("demo")).write_text(project)


def test_secrets_precedence(home, repo, monkeypatch):
    projects.init_project(repo, "demo")
    _write_secrets("CLAUDE_CODE_OAUTH_TOKEN=shared\nTELEGRAM_BOT_TOKEN=tg-shared\nANTHROPIC_API_KEY=\n",
                   "CLAUDE_CODE_OAUTH_TOKEN=project\nANTHROPIC_API_KEY=\n")
    cfg = config_mod.load("demo")
    assert cfg.secret("CLAUDE_CODE_OAUTH_TOKEN") == "project"  # project env overrides secrets.env
    assert cfg.secret("TELEGRAM_BOT_TOKEN") == "tg-shared"
    assert cfg.secret("ANTHROPIC_API_KEY") is None  # empty placeholders are ignored
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert os.environ["CLAUDE_CODE_OAUTH_TOKEN"] == "project"  # process env: project file loaded first

    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "real")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-real")
    cfg = config_mod.load("demo")
    assert cfg.secret("CLAUDE_CODE_OAUTH_TOKEN") == "real"  # the real environment overrides both
    assert cfg.secret("TELEGRAM_BOT_TOKEN") == "tg-real"


def test_github_token_stays_with_its_project(home, repo, tmp_path):
    projects.init_project(repo, "demo")
    other = tmp_path / "other"
    other.mkdir()
    import subprocess

    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=other, check=True)
    projects.init_project(other, "other")
    _write_secrets("", "GITHUB_TOKEN=gh-demo\n")
    assert config_mod.load("demo").secret("GITHUB_TOKEN") == "gh-demo"
    assert "GITHUB_TOKEN" not in os.environ
    assert config_mod.load("other").secret("GITHUB_TOKEN") is None


def test_load_global_reads_config_koi_yaml(home):
    paths.config_dir().mkdir(parents=True)
    paths.global_config().write_text("max_parallel: 5\n")
    assert config_mod.load_global().max_parallel == 5


def test_dashboard_mounts_whole_koi_home(home, monkeypatch):
    calls = []

    class P:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(dashboard, "code_hash", lambda: "abc")
    monkeypatch.setattr(dashboard, "container_code", lambda: None)
    monkeypatch.setattr(dashboard, "image_code", lambda image: "abc")
    monkeypatch.setattr(dashboard, "_docker", lambda *a: calls.append(a) or P())
    dashboard.ensure(config_mod.GlobalConfig())
    run = next(c for c in calls if c[0] == "run")
    assert f"{home}:{home}" in run and f"KOI_HOME={home}" in run


def test_no_module_builds_koi_paths_outside_paths_py():
    src = Path(paths.__file__).parent
    pattern = re.compile(r'koi_home\(|"koi\.db"|"state\.json"|"koi\.pid"|"requests"\s*\)|/ "requests"|"koi\.log"|global\.db')
    hits = [f"{p.relative_to(src)}:{i}" for p in src.rglob("*.py") if p.name not in ("paths.py", "migrate.py")
            for i, line in enumerate(p.read_text().splitlines(), 1) if pattern.search(line)]
    assert hits == []
