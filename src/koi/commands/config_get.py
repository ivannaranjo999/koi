"""`koi get config` and `koi describe config KEY`: read settings. Changing them is in `config_cmd`."""
from __future__ import annotations

import sys

from koi import cli, paths, places
from koi.commands.config_cmd import _project_name, _setting_scope
from koi.kai import inside
from koi.things import output


def _project(args) -> str | None:
    """The project, or None outside one: machine-wide settings need none."""
    try:
        return _project_name(args)
    except SystemExit:
        if getattr(args, "project", None):
            raise
        return None


def get_config(args) -> int:
    usage_error = cli._SUBS["get config"].error
    if args.key and (args.all or args.group or args.place):
        usage_error("-a, --group and --place are for the list, not for one KEY")
    if args.path and (args.all or args.group or args.place or args.show_origin):
        usage_error("--path goes only with KEY and --global")
    if not args.key and (args.show_origin or args.glob):
        usage_error("--show-origin and --global need a KEY")
    try:
        if args.path:
            return _paths(args)
        return _one(args) if args.key else _list(args)
    except ValueError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1


def _paths(args) -> int:
    from koi import settings

    if args.key:
        s = settings.find(args.key)
        file = settings.file_for(*_setting_scope(args, s))
        if args.output:
            output.show(args.output, {"key": s.key, "path": file}, ident=lambda r: r["key"])
        else:
            print(file)
        return 0
    files = {"global": paths.global_config(), "secrets": paths.secrets_env()}
    if name := _project(args):
        files |= {"project": paths.project_config(name), "project secrets": paths.project_env(name)}
    files["backups"] = paths.config_backups_dir()
    if args.output == "id":
        print("\n".join(files))
    elif args.output:
        output.show(args.output, files)
    else:
        for what, file in files.items():
            print(f"{what + ':':<16} {file}")
    return 0


def _list(args) -> int:
    from koi import settings, settings_schema
    from koi.views import config as config_view

    if args.group and args.group not in settings_schema.GROUPS:
        print(f"koi: unknown group {args.group!r} (one of {', '.join(settings_schema.GROUPS)})", file=sys.stderr)
        return 2
    if args.place and args.place not in places.PLACES:
        print(f"koi: unknown place {args.place!r} (one of {', '.join(places.PLACES)})", file=sys.stderr)
        return 2
    project = _project(args)
    if args.output:
        data, skipped = config_view.entries(project, args.group, args.place, args.all)
        output.show(args.output, data, ident=lambda r: r["key"])
    else:
        out, skipped = config_view.render(project, args.group, args.place, args.all, getattr(args, "project", None))
        if out:
            print(out)
    if skipped:
        print("Project settings not shown: pass -p NAME or run inside a project's repo.", file=sys.stderr)
    return 0


def _one(args) -> int:
    from koi import settings, settings_text
    from koi.views import config as config_view

    s = settings.find(args.key)
    scope, name = _setting_scope(args, s)
    if args.glob and scope in ("global_default", "secret_shared"):
        info = settings.get(scope, name, s.key)  # --global: just the machine-wide level
        info["origin"] = "machine-wide" if info["set"] else ("not set" if s.secret else "built-in default")
    elif s.secret and not (args.show_origin or args.output):
        info = settings.get(scope, name, s.key)  # the level this flag selects
    else:
        info = settings.resolve(name if scope in ("project", "secret_project") else None, s.key)
    if args.output:
        output.show(args.output, config_view.entry(s, info), ident=lambda r: r["key"])
        return 0
    text = inside.secret_state(info["set"]) if s.secret else settings_text.show(info["value"])
    print(f"{text}\t{info['origin']}" if args.show_origin else text)
    return 0


def describe_config(args) -> int:
    """One setting from the registry: what it does, its default, its value and where that comes from."""
    from koi import settings, textfmt, settings_text
    from koi.views import config as config_view

    try:
        s = settings.find(args.key)
        scope, name = _setting_scope(args, s)
        e = config_view.entry(s, settings.resolve(name if scope in ("project", "secret_project") else None, s.key))
    except ValueError as ex:
        print(f"koi: {ex}", file=sys.stderr)
        return 1
    allowed = "" if s.secret else settings_text._allowed(s).replace(" \\|", ",")
    print(textfmt.kv([
        ("Setting", s.key), ("What it does", s.help), ("Allowed", allowed or None),
        ("Default", None if s.secret else settings_text.show(e["default"])),
        ("Value", e["value"] if s.secret else settings_text.show(e["value"])), ("From", e["origin"]),
        ("Applies", "when koi starts again" if s.restart else "live"), ("Set in", settings_text._where(s)),
        ("File", settings.file_for(scope, name))]))
    return 0
