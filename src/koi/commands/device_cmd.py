"""`koi get devices`: the phones and browsers paired with the dashboard. Never their tokens, not even hashed."""
from __future__ import annotations

import datetime as dt

from koi import devices, textfmt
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
