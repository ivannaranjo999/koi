"""LAN access for the dashboard: which private addresses and Host names are allowed. Pure and stdlib only.

No packet is sent: `private_addresses` only asks the OS (hostname lookup, UDP connect picks a route).
Loopback, link-local, public and unspecified addresses are never returned or accepted.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from typing import Callable, Iterable

# Set in the dashboard container: the host addresses it is published on, comma separated, empty while the LAN is off.
# In there the OS only knows the container's own address (172.17.x.x), which no phone can open.
PUBLISHED_ENV = "KOI_DASH_LAN_ADDRS"


def is_private(addr: str) -> bool:
    """RFC1918 IPv4 or IPv6 unique-local (fc00::/7). Not loopback, link-local, unspecified or public."""
    try:
        ip = ipaddress.ip_address(addr.strip().split("%")[0])
    except ValueError:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        return any(ip in ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
    return ip in ipaddress.ip_network("fc00::/7")


def _os_addresses() -> list[str]:
    found: list[str] = []
    try:
        found += [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None)]
    except OSError:
        pass
    for family, target in ((socket.AF_INET, ("10.255.255.255", 1)), (socket.AF_INET6, ("fd00::1", 1))):
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as s:
                s.connect(target)  # UDP connect: selects a route, sends nothing
                found.append(s.getsockname()[0])
        except OSError:
            pass
    return found


def private_addresses(source: Callable[[], Iterable[str]] | None = None) -> list[str]:
    """Private addresses of this machine, normalised, de-duplicated, in discovery order."""
    out: list[str] = []
    for a in (source or _os_addresses)():
        a = str(a).strip().split("%")[0]
        if is_private(a):
            a = str(ipaddress.ip_address(a))
            if a not in out:
                out.append(a)
    return out


def bind_addresses(gcfg, source: Callable[[], Iterable[str]] | None = None) -> list[str]:
    """Addresses to listen on: the explicit `dashboard_lan_bind` (must be private) or the detected ones."""
    explicit = (getattr(gcfg, "dashboard_lan_bind", "") or "").strip()
    if explicit:
        if not is_private(explicit):
            raise ValueError("dashboard_lan_bind must be a private address (e.g. 192.168.x.x), "
                             "never 0.0.0.0, :: or a public IP")
        return [str(ipaddress.ip_address(explicit))]
    return private_addresses(source)


def _hostport(addr: str, port: int) -> str:
    return f"[{addr}]:{port}" if ":" in addr else f"{addr}:{port}"


def allowed_hosts(gcfg, addrs: Iterable[str], port: int) -> set[str]:
    """Exact Host header values for the LAN: `ip:port` ([ip]:port for IPv6), plus the configured host name
    with and without port. Localhost names are not included (the server keeps its own ALLOWED_HOSTS)."""
    hosts = {_hostport(a, port) for a in addrs if is_private(a)}
    name = (getattr(gcfg, "dashboard_lan_hostname", "") or "").strip().lower().rstrip(".")
    if name:
        hosts |= {name, f"{name}:{port}"}
    return hosts


def lan_status(gcfg, source: Callable[[], Iterable[str]] | None = None) -> dict:
    """{on, addresses, port, url, restart_needed} for the dashboard badge and `koi doctor`; url is "" when off or no
    address. In the dashboard container the addresses are the published ones; `restart_needed`: on, but it was started
    without them."""
    port = int(getattr(gcfg, "dashboard_port", 7777))
    on = bool(getattr(gcfg, "dashboard_lan", False))
    published = os.environ.get(PUBLISHED_ENV) if source is None else None
    try:
        if published is not None:
            addrs = private_addresses(lambda: published.split(",")) if on else []
        else:
            addrs = bind_addresses(gcfg, source) if on else []
    except ValueError:
        addrs = []
    url = f"http://{_hostport(addrs[0], port)}" if addrs else ""
    return {"on": on, "addresses": addrs, "port": port, "url": url,
            "restart_needed": on and published is not None and not addrs}
