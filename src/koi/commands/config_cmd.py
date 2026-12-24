"""Command handlers: koi config."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from koi import config as config_mod
from koi import paths
from koi import places
from koi import prompt
from koi import cli
from koi.commands.rule_cmd import rules_table
from koi.kai import inside


# ------------------------------------------------------------------ koi config
CONFIG_FILES = {
    "project": "config/projects/<n>.yaml (default)",
    "global": "config/koi.yaml",
    "secrets": "config/secrets.env",
    "project-secrets": "config/projects/<n>.env",
}


_FILE_SCOPE = {"project": "project", "global": "global", "secrets": "secret_shared",
               "project-secrets": "secret_project"}


def _project_name(args) -> str:
    """The project for project settings, without loading its config (so a broken file can still be fixed)."""
    cached = getattr(args, "_config_project", None)
    if cached:
        return cached
    name = getattr(args, "project", None) or os.environ.get("KOI_PROJECT")
    if name:
        if not config_mod.exists(name):
            raise SystemExit(f"koi: no project named {name!r} (run `koi init`)")
    else:
        name = config_mod.find_project(None).name
    args._config_project = name
    return name


def _setting_scope(args, s) -> tuple[str, str | None]:
    """Where a setting is read and written. Secrets go to the shared file unless -p/--project NAME (or
    project-only). `--global` writes the machine-wide level: koi.yaml (`defaults:` for project keys) or secrets.env."""
    from koi import settings

    glob = getattr(args, "glob", False)
    if glob and getattr(args, "project", None):
        raise ValueError("--global and --project cannot be used together")
    if s.scope == "global":
        return "global", None
    if s.secret:
        if glob:
            if s.scope == "secret_project":
                raise ValueError(f"{s.key} is set per project only (use --project NAME)")
            return "secret_shared", None
        if s.scope == "secret_project" or getattr(args, "project", None):
            return "secret_project", _project_name(args)
        return "secret_shared", None
    if glob:
        if not settings.machine_wide_ok(s):
            raise ValueError(f"{s.key} cannot be set machine-wide (per project only); use --project NAME")
        return "global_default", None
    return "project", _project_name(args)


def _changed(path, s=None, scope: str = "project") -> None:
    """`s`: the Setting changed (None: a whole file, e.g. `koi config edit` of `scope`)."""
    if path is None:
        print("unchanged (already that value)")
        return
    print(f"saved {path} (backup in {paths.config_backups_dir()})")
    if cli._pid_alive():
        if s is not None and not s.restart:
            print("koi is running: applies live (picked up within a tick)")
        elif s is None and scope == "project":
            print("koi is running: project settings apply live; changes to repo, secrets or runner.kind "
                  "need a restart (`koi down`, then `koi up`)")
        else:
            print("koi is running: restart koi to apply (`koi down`, then `koi up`)")
    else:
        print("applies the next time koi starts")


def _secret_input(args, s) -> str | None:
    import getpass

    if args.stdin:
        return sys.stdin.read().rstrip("\r\n")
    if prompt.interactive(args):
        try:
            return getpass.getpass(f"{s.key} (hidden): ")
        except (EOFError, KeyboardInterrupt):
            prompt._cancel()
    return None


def _config_rows(args, group: str | None):
    """(rows, skipped, the project's config or None); a row is (place, key, value, default, applies, origin), in registry
    order. Origin (project / machine-wide / built-in default / detected) is shown once a project is known."""
    from koi import settings

    try:
        project = _project_name(args)
    except SystemExit:
        project = None
    repo, verify, cfg = None, "", None
    if project is not None:
        try:
            cfg = config_mod.load(project, with_secrets=False)
            repo, verify = cfg.repo, cfg.git.verify_command
        except Exception:  # noqa: BLE001 - a broken file must not stop the listing
            pass
    rows, skipped = [], False
    for s in settings.all_settings(group):
        if project is None and s.scope not in ("global", "secret_shared"):
            skipped = True
            continue
        info = settings.resolve(project, s.key)
        origin = info["origin"]
        if s.secret:
            value, default = inside.secret_state(info["set"]), "-"
        else:
            raw, origin = places.detected(repo, s.key, info["value"], origin, verify)
            value = settings.show(raw)
            default = "(required)" if s.key == "project.repo" else settings.show(info["default"])
        # one row per deploy environment or remote data source, so each is readable
        values = settings.OWNER_ONLY[s.key].lines(info["value"]) if s.key in settings.OWNER_ONLY else []
        rows += [(places.place_of(s.key, s.group), s.key, v, default, "restart" if s.restart else "live", origin)
                 for v in values or [value]]
    return rows, skipped, cfg


def _config_table(rows) -> str:
    from koi import textfmt

    # long values are cut to fit; `koi config get KEY` prints one whole
    cut = [(k, textfmt.clip(v, 48), textfmt.clip(d, 24), a, o) for _, k, v, d, a, o in rows]
    return textfmt.table(["KEY", "VALUE", "DEFAULT", "APPLIES", "ORIGIN"], cut, right=[], shrink=[1, 2])


def _config_list(args) -> int:
    from koi import settings

    if args.group and args.group not in settings.GROUPS:
        print(f"koi: unknown group {args.group!r} (one of {', '.join(settings.GROUPS)})", file=sys.stderr)
        return 2
    if args.place and args.place not in places.PLACES:
        print(f"koi: unknown place {args.place!r} (one of {', '.join(places.PLACES)})", file=sys.stderr)
        return 2
    rows, skipped, cfg = _config_rows(args, args.group)
    if args.place:
        rows = [r for r in rows if r[0] == args.place]
    if args.group:  # one group is a plain table, without place headings
        print(_config_table(rows))
    else:
        blocks = []
        for place in [args.place] if args.place else places.PLACES:
            own = [r for r in rows if r[0] == place]
            body = _config_table(own) if own else places.EMPTY_NOTE.get(place, "none shown")
            if place == "gates" and cfg is not None:
                gate_rows = places.gate_lines(cfg.workflow) or ["no approve stage in this workflow (docs/workflow.md)"]
                body += "\nApproval gates:\n" + "\n".join(f"  {line}" for line in gate_rows)
            if place == "rules" and cfg is not None:
                body = rules_table(cfg) or body
            blocks.append(f"{places.heading(place)}\n{body}")
        print("\n\n".join(blocks))
    if skipped:
        print("Project settings not shown: pass -p NAME or run inside a project's repo.", file=sys.stderr)
    return 0


def _config_edit(args) -> int:
    import shlex
    import shutil
    import tempfile

    from koi import settings

    which = args.key or "project"
    if which not in _FILE_SCOPE:
        print(f"koi: edit one of: {', '.join(CONFIG_FILES)}", file=sys.stderr)
        return 2
    scope = _FILE_SCOPE[which]
    name = _project_name(args) if scope in ("project", "secret_project") else None
    path = settings.file_for(scope, name)
    original = path.read_text() if path.exists() else ""
    editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
    tmpdir = tempfile.mkdtemp(prefix="koi-edit-")  # mode 700: the copy of a .env file stays private
    tmp = Path(tmpdir) / path.name
    try:
        paths.ensure_secret_file(tmp, original)
        while True:
            rc = subprocess.call([*editor, str(tmp)])
            text = tmp.read_text()
            if rc != 0:
                print(f"koi: the editor exited with {rc}; nothing was changed", file=sys.stderr)
                return 1
            if text == original:
                print("no changes")
                return 0
            try:
                settings.check_text(scope, name, text)
                break
            except ValueError as e:
                print(f"koi: {e}", file=sys.stderr)
                if prompt.interactive(args) and prompt.confirm("Edit again?", True):
                    continue
                print("nothing was changed", file=sys.stderr)
                return 1
        _changed(settings.write_file(scope, name, text), None, scope)
        return 0
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _config_menu(args) -> int:
    import getpass

    from koi import settings

    try:
        project = _project_name(args)
    except SystemExit:
        project = None
    while True:
        groups = list(settings.GROUPS)
        g = groups[prompt.choose("Which group?", [f"{k}: {v}" for k, v in settings.GROUPS.items()])]
        items = [s for s in settings.all_settings(g) if project or s.scope in ("global", "secret_shared")]
        if not items:
            print("these are project settings: pass -p NAME or run inside a project's repo")
            return 1
        infos = [settings.get(*_setting_scope(args, s), s.key) for s in items]
        labels = [f"{s.key} = {inside.secret_state(i['set']) if s.secret else settings.show(i['value'])}"
                  for s, i in zip(items, infos)]
        k = prompt.choose("Which setting?", labels)
        s, info = items[k], infos[k]
        scope, name = _setting_scope(args, s)
        print(f"\n{s.key}: {s.help}")
        if s.secret:
            print(f"  currently {inside.secret_state(info['set'])} in {settings.file_for(scope, name)}")
        else:
            print(f"  current: {settings.show(info['value'])}   default: {settings.show(info['default'])}")
            allowed = settings._allowed(s).replace(" \\|", ",")
            if allowed:
                print(f"  allowed: {allowed}")
        action = prompt.choose("What now?", ["set a new value", "reset to the default", "cancel"])
        try:
            if s.secret and action != 2:
                inside.check_secret(s.key, name)
            if action == 0:
                if s.secret:
                    try:
                        value = getpass.getpass("New value (hidden, empty = cancel): ")
                    except (EOFError, KeyboardInterrupt):
                        prompt._cancel()
                    if value:
                        _changed(settings.set_value(scope, name, s.key, value), s)
                else:
                    current = "" if info["value"] is None else settings.show(info["value"])
                    text = prompt.ask("New value", current)
                    if text != current:
                        _changed(settings.set_value(scope, name, s.key, text), s)
            elif action == 1:
                _changed(settings.reset_to_default(scope, name, s.key), s)
        except ValueError as e:
            print(f"koi: {e}", file=sys.stderr)
        if not prompt.confirm("Change another setting?", False):
            return 0


def cmd_config(args) -> int:
    from koi import settings

    action = args.action
    if action is None:
        if prompt.interactive(args):
            return _config_menu(args)
        cli._missing("config", "action")
    try:
        if action == "path":
            if args.key:
                s = settings.find(args.key)
                print(settings.file_for(*_setting_scope(args, s)))
                return 0
            print(f"global:          {paths.global_config()}")
            print(f"secrets:         {paths.secrets_env()}")
            try:
                name = _project_name(args)
                print(f"project:         {paths.project_config(name)}")
                print(f"project secrets: {paths.project_env(name)}")
            except SystemExit:
                pass
            print(f"backups:         {paths.config_backups_dir()}")
            return 0
        if action == "list":
            return _config_list(args)
        if action == "edit":
            return _config_edit(args)
        if not args.key:
            cli._missing("config", "KEY")
        s = settings.find(args.key)
        scope, name = _setting_scope(args, s)
        if action == "get":
            if scope in ("global_default", "secret_shared") and getattr(args, "glob", False):
                info = settings.get(scope, name, s.key)  # --global: just the machine-wide level
                origin = "machine-wide" if info["set"] else ("not set" if s.secret else "built-in default")
            elif s.secret and not args.show_origin:
                info = settings.get(scope, name, s.key)  # the level this flag selects (as before)
                origin = ""
            else:
                info = settings.resolve(name if scope in ("project", "secret_project") else None, s.key)
                origin = info["origin"]
            text = inside.secret_state(info["set"]) if s.secret else settings.show(info["value"])
            print(f"{text}\t{origin}" if args.show_origin else text)
            return 0
        if s.secret:
            inside.check_secret(s.key, name)
        if action == "unset":
            _changed(settings.reset_to_default(scope, name, s.key), s)
            return 0
        # set
        value = args.value
        if s.secret:
            if value is not None:
                print("koi: warning: a secret on the command line can end up in your shell history; "
                      "use --stdin or leave the value out to be asked", file=sys.stderr)
            else:
                value = _secret_input(args, s)
        elif value is None and args.stdin:
            value = sys.stdin.read().strip()
        elif value is None and prompt.interactive(args):
            value = prompt.ask(f"{s.key}", settings.show(settings.get(scope, name, s.key)["value"]))
        if value is None:
            cli._missing("config", "VALUE")
        _changed(settings.set_value(scope, name, s.key, value), s)
        return 0
    except ValueError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
