import pytest

from koi import config as config_mod, lan, settings
from koi.config import GlobalConfig

SRC = lambda: ["127.0.0.1", "::1", "169.254.1.2", "fe80::1%eth0", "0.0.0.0", "::", "8.8.8.8", "2001:db8::1",
               "192.168.1.5", "10.0.0.2", "172.16.3.4", "172.32.0.1", "fd12::5", "192.168.1.5"]


def test_private_only_and_deduped():
    assert lan.private_addresses(SRC) == ["192.168.1.5", "10.0.0.2", "172.16.3.4", "fd12::5"]


def test_os_source_never_raises_and_is_private():
    assert all(lan.is_private(a) for a in lan.private_addresses())


@pytest.mark.parametrize("bad", ["0.0.0.0", "::", "8.8.8.8", "127.0.0.1", "169.254.0.1", "junk", "172.32.0.1"])
def test_bad_bind_rejected(bad):
    with pytest.raises(ValueError):
        lan.bind_addresses(GlobalConfig(dashboard_lan_bind=bad))


def test_explicit_bind_overrides_auto():
    assert lan.bind_addresses(GlobalConfig(dashboard_lan_bind="10.1.2.3"), SRC) == ["10.1.2.3"]
    assert lan.bind_addresses(GlobalConfig(), SRC)[0] == "192.168.1.5"


def test_allowed_hosts():
    g = GlobalConfig(dashboard_lan_hostname="MyPC.local")
    assert lan.allowed_hosts(g, ["192.168.1.5", "fd12::5", "8.8.8.8"], 7777) == {
        "192.168.1.5:7777", "[fd12::5]:7777", "mypc.local", "mypc.local:7777"}
    assert lan.allowed_hosts(GlobalConfig(), ["10.0.0.2"], 80) == {"10.0.0.2:80"}


def test_lan_status():
    assert lan.lan_status(GlobalConfig(), SRC) == {"on": False, "addresses": [], "port": 7777, "url": "",
                                                            "restart_needed": False}
    s = lan.lan_status(GlobalConfig(dashboard_lan=True, dashboard_port=8080), lambda: ["fd12::5", "10.0.0.2"])
    assert s["url"] == "http://[fd12::5]:8080" and s["on"]
    assert lan.lan_status(GlobalConfig(dashboard_lan=True, dashboard_lan_bind="1.1.1.1"), SRC)["addresses"] == []


def test_settings_defaults_and_set():
    g = config_mod.load_global()
    assert (g.dashboard_lan, g.dashboard_lan_bind, g.dashboard_lan_hostname, g.dashboard_device_days) == (False, "", "", 30)
    settings.set_value("global", None, "dashboard_lan", "on")
    assert config_mod.load_global().dashboard_lan is True
    settings.set_value("global", None, "dashboard_lan_bind", "192.168.0.9")
    for key, val in (("dashboard_lan_bind", "0.0.0.0"), ("dashboard_device_days", "400")):
        with pytest.raises(Exception):
            settings.set_value("global", None, key, val)
    assert config_mod.load_global().dashboard_lan_bind == "192.168.0.9"


def test_lan_status_in_the_container_shows_the_published_address(monkeypatch):
    # the container itself only sees 172.17.x.x, which no phone can open (T-295)
    monkeypatch.setattr(lan, "_os_addresses", lambda: ["172.17.0.2"])
    monkeypatch.setenv(lan.PUBLISHED_ENV, "192.168.1.224,10.0.0.7")
    s = lan.lan_status(GlobalConfig(dashboard_lan=True))
    assert s["url"] == "http://192.168.1.224:7777" and not s["restart_needed"]
    assert lan.lan_status(GlobalConfig())["url"] == ""
    monkeypatch.setenv(lan.PUBLISHED_ENV, "")  # switched on, container not recreated yet
    s = lan.lan_status(GlobalConfig(dashboard_lan=True))
    assert s["url"] == "" and s["restart_needed"]


def test_docker_networks_are_not_offered(monkeypatch):
    monkeypatch.setattr(lan.socket, "getaddrinfo", lambda *a: [(2, 1, 6, "", (a, 0)) for a in ("172.17.0.1", "192.168.1.224")])
    monkeypatch.setattr(lan, "virtual_addresses", lambda: {"172.17.0.1"})
    found = lan.private_addresses()
    assert "172.17.0.1" not in found and "192.168.1.224" in found


def test_virtual_interface_names():
    for name in ("docker0", "br-0123456789ab", "veth12ab", "virbr0", "podman0"):
        assert lan._VIRTUAL.fullmatch(name), name
    for name in ("eth0", "wlan0", "enp3s0", "br0", "br-lan", "tailscale0"):
        assert not lan._VIRTUAL.fullmatch(name), name
    assert isinstance(lan.virtual_addresses(), set)
