"""Failed deploys: the DEPLOY rows of `koi get todo` (describe, take off)."""
from __future__ import annotations

import sys

from koi import cli, deploy_jobs, deploys, textfmt
from koi.commands import todo_texts


def _show(store, env: str, item: dict) -> None:
    state = deploys.load(store, env)
    when = {k: textfmt.when(state[k]) if state.get(k) else None for k in ("started", "finished")}
    print(textfmt.kv([("Ticket", deploy_jobs.TICKET), ("Action", env), ("What", item["what"]), ("Why", item["why"]),
                      ("How", item["how"]), ("Commit", deploys.label(state.get("sha"), state.get("tag")) or None),
                      ("Started", when["started"]), ("Finished", when["finished"]), ("Log", state.get("log"))]))
    if state.get("output"):  # stored redacted by the running koi; the log file itself is not
        print("\n" + textfmt.section("End of the log", "\n".join(map(textfmt.plain, state["output"].splitlines()))))


def run(args) -> int:
    if not args.action_id and args.action != "approve":
        cli._missing(args.cmd, "environment")
    cfg = cli._cfg(args)
    store, _ = cli._stores(cfg)
    failed = deploy_jobs.failures(cfg, store)
    env = (args.action_id or (failed[0]["id"] if failed else "")).lower()
    try:
        item = next((f for f in failed if f["id"] == env), None)
        if item is None:
            raise KeyError(f"no failed deploy {repr(env) if env else ''}".rstrip() + f" on {deploy_jobs.TICKET}")
        if args.action == "show":
            _show(store, env, item)
        elif args.action == "dismiss":
            deploy_jobs.dismiss(cfg, store, env)
            print(f"{env} dismissed; nothing was deployed.")
        else:
            return todo_texts.nothing_to_approve(deploy_jobs.TICKET, env, f"to deploy again: {item['how']}")
        return 0
    except KeyError as e:
        print(f"koi: {e.args[0]}", file=sys.stderr)
    return 1
