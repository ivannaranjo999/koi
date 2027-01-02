"""Command handlers: koi set config and koi edit config. Reading settings is in `config_get`."""
from __future__ import annotations

import os
import sys
from koi import config as config_mod
from koi import machine_billing
from koi import paths
from koi import prompt
from koi import cli
from koi.commands import editor
from koi.kai import inside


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
    if s.key in machine_billing.KEYS:  # machine-wide whatever -p or the folder say; `set_config` refuses -p
        return "global_default", None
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
    """`s`: the Setting changed (None: a whole file, e.g. `koi edit config` of `scope`)."""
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


def edit_config(args) -> int:
    """`koi edit config [FILE]`: a whole file, checked before it is written."""
    from koi import settings

    scope = _FILE_SCOPE[args.file]
    name = _project_name(args) if scope in ("project", "secret_project") else None
    path = settings.file_for(scope, name)

    def save(text: str) -> int:
        settings.check_text(scope, name, text)
        _changed(settings.write_file(scope, name, text), None, scope)
        return 0

    return editor.edit_text(args, path.name, path.read_text() if path.exists() else "", save)


def _config_menu(args) -> int:
    import getpass

    from koi import settings, settings_registry, settings_schema, settings_text

    try:
        project = _project_name(args)
    except SystemExit:
        project = None
    while True:
        groups = list(settings_schema.GROUPS)
        g = groups[prompt.choose("Which group?", [f"{k}: {v}" for k, v in settings_schema.GROUPS.items()])]
        items = [s for s in settings_registry.all_settings(g)
                 if project or s.scope in ("global", "secret_shared") or s.key in machine_billing.KEYS]
        if not items:
            print("these are project settings: pass -p NAME or run inside a project's repo")
            return 1
        infos = [settings.get(*_setting_scope(args, s), s.key) for s in items]
        labels = [f"{s.key} = {inside.secret_state(i['set']) if s.secret else settings_text.show(i['value'])}"
                  for s, i in zip(items, infos)]
        k = prompt.choose("Which setting?", labels)
        s, info = items[k], infos[k]
        scope, name = _setting_scope(args, s)
        print(f"\n{s.key}: {s.help}")
        if s.secret:
            print(f"  currently {inside.secret_state(info['set'])} in {settings.file_for(scope, name)}")
        else:
            print(f"  current: {settings_text.show(info['value'])}   default: {settings_text.show(info['default'])}")
            allowed = settings_text._allowed(s).replace(" \\|", ",")
            if allowed:
                print(f"  allowed: {allowed}")
        action = prompt.choose("What now?", ["set a new value", "reset to the default", "cancel"])
        try:
            if s.secret and action != 2:
                inside.check_secret(s.key, name)
            if s.key in machine_billing.KEYS and getattr(args, "project", None) and action != 2:
                raise ValueError(machine_billing.refusal(s.key))
            if action == 0:
                if s.secret:
                    try:
                        value = getpass.getpass("New value (hidden, empty = cancel): ")
                    except (EOFError, KeyboardInterrupt):
                        prompt._cancel()
                    if value:
                        _changed(settings.set_value(scope, name, s.key, value), s)
                else:
                    current = "" if info["value"] is None else settings_text.show(info["value"])
                    text = prompt.ask("New value", current)
                    if text != current:
                        _changed(settings.set_value(scope, name, s.key, text), s)
            elif action == 1:
                _changed(settings.reset_to_default(scope, name, s.key), s)
        except ValueError as e:
            print(f"koi: {e}", file=sys.stderr)
        if not prompt.confirm("Change another setting?", False):
            return 0


def set_config(args) -> int:
    """`koi set config KEY VALUE`, `KEY --default`, or the menu without a key."""
    from koi import settings, settings_text

    if args.key is None:
        if prompt.interactive(args) and not (args.stdin or args.glob or args.default):
            return _config_menu(args)
        cli._missing("set config", "KEY")
    if args.default and (args.value is not None or args.stdin):
        cli._SUBS["set config"].error("--default takes no VALUE: it goes back to the default")
    try:
        s = settings.find(args.key)
        if s.key in machine_billing.KEYS and getattr(args, "project", None):
            raise ValueError(machine_billing.refusal(s.key, "--default" if args.default else args.value))
        scope, name = _setting_scope(args, s)
        if s.secret:
            inside.check_secret(s.key, name)
        if args.default:
            _changed(settings.reset_to_default(scope, name, s.key), s)
            return 0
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
            value = prompt.ask(f"{s.key}", settings_text.show(settings.get(scope, name, s.key)["value"]))
        if value is None:
            cli._missing("set config", "VALUE")
        _changed(settings.set_value(scope, name, s.key, value), s)
        return 0
    except ValueError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
