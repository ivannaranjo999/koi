"""`koi todo` for failed deploys: the DEPLOY rows (show, done)."""
from __future__ import annotations

import sys
from types import SimpleNamespace

from koi import cli, deploy_jobs, deploys, textfmt


def rows(cfg) -> list[tuple[SimpleNamespace, dict]]:
    """The open failures, shaped like `ops.open_human_actions`: (ticket, action)."""
    if not cfg.deploy:
        return []
    return deploy_jobs.todo_rows(cfg, cli._stores(cfg)[0])


def handles(args) -> bool:
    return args.action not in ("list", "answer") and (args.id or "").upper() == deploy_jobs.TICKET


def _show(store, env: str, item: dict) -> None:
    state = deploys.load(store, env)
    when = {k: textfmt.when(state[k]) if state.get(k) else None for k in ("started", "finished")}
    print(textfmt.kv([("Ticket", deploy_jobs.TICKET), ("Action", env), ("What", item["what"]), ("Why", item["why"]),
                      ("How", item["how"]), ("Commit", deploys.label(state.get("sha"), state.get("tag")) or None),
                      ("Started", when["started"]), ("Finished", when["finished"]), ("Log", state.get("log"))]))
    if state.get("output"):  # stored redacted by the running koi; the log file itself is not
        print("\n" + textfmt.section("End of the log", "\n".join(map(textfmt.plain, state["output"].splitlines()))))


def run(args) -> int:
    if not args.action_id:
        cli._missing(args.cmd, "environment")
    cfg = cli._cfg(args)
    store, _ = cli._stores(cfg)
    env = args.action_id.lower()
    try:
        item = next((f for f in deploy_jobs.failures(cfg, store) if f["id"] == env), None)
        if item is None:
            raise KeyError(f"no failed deploy {env!r} on {deploy_jobs.TICKET}")
        if args.action == "show":
            _show(store, env, item)
        elif args.action == "resolve":
            deploy_jobs.dismiss(cfg, store, env)
            print(f"{env} dismissed; nothing was deployed.")
        else:
            print(f"koi: nothing to apply; to deploy again: {item['how']}", file=sys.stderr)
            return 1
        return 0
    except KeyError as e:
        print(f"koi: {e.args[0]}", file=sys.stderr)
    return 1
