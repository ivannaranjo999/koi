import importlib.machinery
import importlib.util
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from koi import doctor
from koi.runners import docker

SCRIPT = Path(docker.image_dir()) / "koi-shot"


def load():
    loader = importlib.machinery.SourceFileLoader("koi_shot", str(SCRIPT))
    spec = importlib.util.spec_from_loader("koi_shot", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


shot = load()


@pytest.mark.parametrize("url,ok", [
    ("http://localhost:8000/x", True), ("http://127.0.0.1/", True), ("http://[::1]:3000/", True),
    ("file:///etc/hostname", True), ("https://example.com", False), ("http://localhost.evil.com/", False),
    ("http://user@evil.com/", False), ("ftp://localhost/", False), ("javascript:alert(1)", False),
])
def test_url_allowed(url, ok):
    assert shot.url_allowed(url) is ok


def test_parse_size():
    assert shot.parse_size("390x844") == (390, 844)
    for bad in ("390", "axb", "0x5", "99999x5"):
        with pytest.raises(ValueError):
            shot.parse_size(bad)


def test_args_and_version(capsys):
    a = shot.build_parser().parse_args(["http://localhost", "--locale", "es-ES", "--click", "a", "--click", "b", "--text"])
    assert a.locale == "es-ES" and a.click == ["a", "b"] and a.text and a.scale == 0.5
    assert shot.main(["--version"]) == 0
    assert shot.main(["https://example.com"]) == 2
    assert shot.main(["http://localhost", "--size", "bad"]) == 2
    assert shot.main([]) == 2


def test_build_image_arg(monkeypatch):
    calls = []
    monkeypatch.setattr(docker.subprocess, "call", lambda cmd: calls.append(cmd) or 0)
    docker.build_image("t")
    docker.build_image("t", browser=False)
    assert "KOI_BROWSER=1" in calls[0] and "KOI_BROWSER=0" in calls[1]


def test_cli_no_browser(monkeypatch):
    from koi import cli
    seen = []
    monkeypatch.setattr(docker, "build_image", lambda tag, browser=True: seen.append(browser) or 0)
    cli.cmd_image(SimpleNamespace(tag="x", no_browser=True))
    cli.cmd_image(SimpleNamespace(tag="x", no_browser=False))
    assert seen == [False, True]


def test_doctor_browser_check(monkeypatch):
    from koi.config import Config
    cfg = Config.__new__(Config)
    cfg.runner = SimpleNamespace(kind="docker", image="img")
    seen = []

    def run(cmd, timeout=20):
        seen.append(cmd)
        return SimpleNamespace(returncode=0 if "koi-shot" not in cmd else 1, stdout="v\n", stderr="")
    monkeypatch.setattr(doctor, "_run", run)
    c = {x.name: x for x in doctor.check_runner(cfg)}
    assert not c["browser"].ok and not c["browser"].required
    monkeypatch.setattr(doctor, "_run", lambda cmd, timeout=20: SimpleNamespace(returncode=0, stdout="koi-shot 1\n", stderr=""))
    assert {x.name: x for x in doctor.check_runner(cfg)}["browser"].ok


@pytest.mark.skipif(not shutil.which("chromium"), reason="chromium not installed")
def test_text_smoke(tmp_path):
    f = tmp_path / "a.html"
    f.write_text("<body>hello koi</body>")
    r = subprocess.run([str(SCRIPT), f.as_uri(), "--text"], capture_output=True, text=True)
    if "playwright is not installed" in r.stderr:
        pytest.skip("playwright not installed (image built with --no-browser)")
    assert "hello koi" in r.stdout
