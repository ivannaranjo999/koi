"""The thing `device`: the phones and browsers paired with the dashboard. Never prints their tokens, not even hashed."""
from __future__ import annotations

import datetime as dt
import sys

from koi import cli, config as config_mod, devices, textfmt
from koi.things import output


def _iso(seconds) -> str | None:
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).isoformat(timespec="seconds") if seconds else None


def get_devices(args) -> int:
    rows = [{"id": d["id"], "name": d["label"], **{k: _iso(d[k]) for k in ("created", "last_seen", "expires")}}
            for d in devices.list_devices()]
    if args.output:
        output.show(args.output, rows)
        return 0
    if not rows:
        return textfmt.empty("No paired devices.")
    print(textfmt.table(["ID", "NAME", "EXPIRES"],
                        [(r["id"], r["name"] or "-", textfmt.when(r["expires"], date_only=True)) for r in rows]))
    return 0


def pair(gcfg) -> int:
    """Print a one-time code and where to enter it (also the end of `koi dash --lan`)."""
    from koi import dashboard

    try:
        urls = dashboard.lan_urls(gcfg, dashboard.lan_addresses(gcfg))
    except RuntimeError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    code = devices.new_pairing_code(300)
    print("open on your phone: " + "  or  ".join(u + "/pair" for u in urls))
    print(f"pairing code: {code}  (valid 5 minutes, one use)")
    return 0


def create_device(args) -> int:
    gcfg = config_mod.load_global()
    if not gcfg.dashboard_lan:
        print("koi: the dashboard is not on the local network. Run `koi dash --lan` first.", file=sys.stderr)
        return 1
    return pair(gcfg)


def delete_device(args) -> int:
    if bool(args.id) == args.all:
        cli._SUBS["delete device"].error("give a device ID or --all (see `koi get devices`)")
    known = devices.list_devices()
    if args.id and args.id not in [d["id"] for d in known]:
        print(f"koi: no device {args.id} (see `koi get devices`)", file=sys.stderr)
        return 1
    if args.dry_run:
        rows = [d for d in known if args.all or d["id"] == args.id]
        print("would sign out: " + (", ".join(f"{d['id']} ({d['label'] or 'no name'})" for d in rows) or "nothing, no device is paired"))
        return 0
    if args.all:
        print(f"revoked {devices.revoke_all()} device(s)")
    else:
        devices.revoke(args.id)
        print(f"revoked {args.id}")
    return 0
