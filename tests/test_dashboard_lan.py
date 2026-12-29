"""koi dash --lan: docker args, recreate on toggle, pairing/devices CLI, doctor warning (T-162)."""

import argparse
import subprocess

import pytest

from koi import cli, config as config_mod, dashboard, devices, doctor, lan, settings
from koi.commands import daemon

ADDRS = ["192.168.1.5", "10.0.0.7"]


def gcfg(**kw):
    g = config_mod.GlobalConfig()
    for k, v in kw.items():
        setattr(g, k, v)
    return g


def test_args_lan_off_only_localhost():
    a = dashboard.run_args(gcfg(), "c1", "/h", None, 1000, 1000)
    ports = [a[i + 1] for i, x in enumerate(a) if x == "-p"]
    assert ports == ["127.0.0.1:7777:7777"]
    assert not any("KOI_LAN" in x for x in a)
    assert "koi.lan=off" in a


def test_args_lan_on_private_only_with_env():
    g = gcfg(dashboard_lan=True, dashboard_lan_hostname="pc.local")
    a = dashboard.run_args(g, "c1", "/h", ADDRS, 1000, 1000)
    ports = [a[i + 1] for i, x in enumerate(a) if x == "-p"]
    assert ports == ["127.0.0.1:7777:7777", "192.168.1.5:7777:7778", "10.0.0.7:7777:7778"]
    assert not any(p.startswith("0.0.0.0") for p in ports)
    assert "KOI_LAN_PORT=7778" in a
    hosts = next(x for x in a if x.startswith("KOI_LAN_HOSTS="))
    assert "192.168.1.5:7777" in hosts and "pc.local" in hosts
    assert any(x.startswith("koi.lan=on;") for x in a)


def test_args_refuse_public():
    with pytest.raises(ValueError):
        dashboard.run_args(gcfg(), "c", "/h", ["0.0.0.0"])


def test_no_private_address_is_clear_error(monkeypatch):
    monkeypatch.setattr(lan, "private_addresses", lambda source=None: [])
    with pytest.raises(RuntimeError, match="no private network address"):
        dashboard.lan_addresses(gcfg(dashboard_lan=True))


def _mutating(calls):
    """docker calls that change the container (inspect is read-only)."""
    return [c for c in calls if c[0] in ("run", "rm", "update")]


def test_toggle_recreates(monkeypatch):
    calls = []
    state = {"info": None}
    monkeypatch.setattr(dashboard, "code_hash", lambda: "c1")
    monkeypatch.setattr(dashboard, "image_code", lambda image: "c1")
    monkeypatch.setattr(dashboard, "container_info", lambda: state["info"])
    monkeypatch.setattr(lan, "private_addresses", lambda source=None: ADDRS)

    def docker(*args, check=False):
        calls.append(args)
        if args[0] == "run":
            lab = next(x for x in args if x.startswith("koi.lan=")).split("=", 1)[1]
            state["info"] = ("c1", lab)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(dashboard, "_docker", docker)
    off, on = gcfg(), gcfg(dashboard_lan=True)
    dashboard.ensure(off)
    n = len(_mutating(calls))
    dashboard.ensure(off)
    assert len(_mutating(calls)) == n  # unchanged: nothing recreated
    dashboard.ensure(on)
    assert len(_mutating(calls)) > n and calls[-1][0] == "run"
    n = len(_mutating(calls))
    dashboard.ensure(on)
    assert len(_mutating(calls)) == n
    dashboard.ensure(off)
    assert _mutating(calls)[-1][0] == "run" and "koi.lan=off" in _mutating(calls)[-1]


def ns(**kw):
    d = dict(dash_cmd=None, stop=False, serve=False, local=False, lan=False, no_lan=False, host="127.0.0.1",
             port=0, id=None, all=False)
    d.update(kw)
    return argparse.Namespace(**d)


def test_pair_requires_lan(capsys):
    assert daemon.cmd_dash(ns(dash_cmd="pair")) == 1
    assert "--lan" in capsys.readouterr().err


def test_pair_prints_code_and_url(monkeypatch, capsys):
    settings.set_value("global", None, "dashboard_lan", True)
    monkeypatch.setattr(lan, "private_addresses", lambda source=None: ["192.168.1.5"])
    assert daemon.cmd_dash(ns(dash_cmd="pair")) == 0
    out = capsys.readouterr().out
    assert "http://192.168.1.5:7777/pair" in out
    code = out.split("pairing code: ")[1].split()[0]
    assert devices.redeem(code, "phone") is not None


def test_lan_flag_sets_setting_and_prints_code(monkeypatch, capsys):
    monkeypatch.setattr(lan, "private_addresses", lambda source=None: ["192.168.1.5"])
    monkeypatch.setattr(dashboard, "ensure", lambda g=None: "http://localhost:7777")
    assert daemon.cmd_dash(ns(lan=True)) == 0
    assert config_mod.load_global().dashboard_lan is True
    out = capsys.readouterr().out
    assert "plain HTTP" in out and "pairing code:" in out
    assert daemon.cmd_dash(ns(no_lan=True)) == 0
    assert config_mod.load_global().dashboard_lan is False


def test_devices_and_revoke(capsys):
    code = devices.new_pairing_code()
    did, tok = devices.redeem(code, "my phone")
    assert daemon.cmd_dash(ns(dash_cmd="devices")) == 0
    assert "my phone" in capsys.readouterr().out
    assert daemon.cmd_dash(ns(dash_cmd="revoke", id="nope")) == 1
    assert daemon.cmd_dash(ns(dash_cmd="revoke", id=did)) == 0
    assert devices.list_devices() == []
    assert daemon.cmd_dash(ns(dash_cmd="revoke", all=True)) == 0
    assert daemon.cmd_dash(ns(dash_cmd="revoke")) == 2


def test_doctor_warns_only_when_on():
    assert doctor.check_dashboard_lan(None) == []
    settings.set_value("global", None, "dashboard_lan", True)
    (c,) = doctor.check_dashboard_lan(None)
    assert "plain HTTP" in c.detail and not c.required


def test_parser_accepts_subcommands():
    p = cli._build_parser()
    assert p.parse_args(["dash", "pair"]).dash_cmd == "pair"
    assert p.parse_args(["dash", "revoke", "--all"]).all is True
    assert p.parse_args(["dash", "--lan"]).lan is True


def test_container_knows_the_addresses_it_is_published_on():
    on = dashboard.run_args(gcfg(dashboard_lan=True), "c1", "/h", ADDRS, 1000, 1000)
    assert f"{lan.PUBLISHED_ENV}=192.168.1.5,10.0.0.7" in on
    assert f"{lan.PUBLISHED_ENV}=" in dashboard.run_args(gcfg(), "c1", "/h", None, 1000, 1000)
