"""Command handlers: koi smoke, doctor, update and uninstall, koi run ci-check and koi run image."""
from __future__ import annotations

import os
import sys

from koi import config as config_mod
from koi import ops
from koi import paths
from koi import prompt
from koi import cli


def cmd_smoke(args) -> int:
    """The probe of a self-update. A koi.yaml this code cannot load ends it with 1: `koi up` could not start."""
    import json

    try:
        config_mod.load_global()
    except Exception as e:  # noqa: BLE001  any loader failure counts
        print(f"config/koi.yaml: {type(e).__name__}: {e}"[:300], file=sys.stderr)
        return 1
    print(json.dumps({"projects": ops.smoke_probe()}))
    return 0


def cmd_doctor(args) -> int:
    from koi import doctor
    from koi.kai import inside

    cfg = cli._cfg(args)
    if inside.inside():
        from koi.kai import doctor as kai_doctor

        text, code = kai_doctor.report(cfg, args.all)
    else:
        text, code = doctor.doctor(cfg, args.all)
    print(text)
    return code


def run_ci_check(args) -> int:
    from koi import ci_parity

    argv = ["--ref", args.ref, "--repo", args.repo]
    for p in args.python or []:
        argv += ["--python", p]
    if getattr(args, "cpus", None):
        argv += ["--cpus", str(args.cpus)]
    return ci_parity.main(argv)


def run_image(args) -> int:
    if getattr(args, "for_project", False):
        from koi.commands import project_image_cmd

        return project_image_cmd.run(args)
    from koi.runners.docker import build_image, parse_tools

    try:
        tools = parse_tools(getattr(args, "tools", None))
    except ValueError as e:
        raise SystemExit(f"koi: --tools: {e}")
    cfg = cli._cfg(args) if config_mod.projects() else None
    from koi import agent_images, first_tool, image_tools, project_image

    # a project's own image is never built from the shared Dockerfile: the shared one below it is, then its own file
    tag = project_image.base_of(args.tag or (cfg.runner.image if cfg else project_image.SHARED))

    if not tools:  # no --tools: the tools chosen for this machine, what the config needs, what the existing image has
        try:
            chosen = first_tool.parse_names(os.environ.get("KOI_TOOLS", ""))
        except ValueError as e:
            raise SystemExit(f"koi: KOI_TOOLS: {e}")
        chosen += [t for t in [config_mod.load_global().new_project_tool] if t]
        try:
            label = agent_images.image_label(tag, key="koi.tools")  # None: no image yet
        except OSError:  # no docker here: the build fails with its own message
            label = None
        tools = image_tools.build_tools(label, chosen)
        print(f"tools: {','.join(tools)} (from config)")
    kw = {"tools": tools} if tools != ["claude"] else {}
    try:
        versions = agent_images.kept_versions(tag, tools)
    except OSError:
        versions = {}
    if versions:
        print("versions: " + ", ".join(f"{t} {v}" for t, v in versions.items()) + " (from the current image)")
        kw["versions"] = versions
    code = build_image(tag, browser=not getattr(args, "no_browser", False), **kw)
    return code or (0 if project_image.rebuild_all(tag, show=True) else 1)


def cmd_update(args) -> int:
    from koi import lifecycle

    return lifecycle.update(version=args.version)


def cmd_uninstall(args) -> int:
    from koi import lifecycle

    home = paths.home()
    install = lifecycle.read_install()
    found = lifecycle.discover()
    if install is None:
        print("koi was not installed by install.sh: the koi package itself is left alone "
              f"(remove it yourself, e.g. `pip uninstall {lifecycle.PACKAGE_NAME}`).")
    delete_home = False
    if home.exists():
        if args.purge:
            delete_home = True
            print(f"--purge: {home} will be deleted. Lost for good:")
            for line in lifecycle.what_is_lost(home):
                print(f"  - {line}")
        elif not args.dry_run and prompt.interactive(args):
            delete_home = prompt.confirm(f"Delete {home}? tickets, history and tokens in config/*.env will be lost", False)
    steps = lifecycle.plan_uninstall(install, home, delete_home=delete_home, pid=cli._pid_alive(), **found)
    if args.dry_run:
        print("koi uninstall would:")
        for i, step in enumerate(steps, 1):
            print(f"  {i}. {step.description}")
        return 0
    failed = 0
    for step in steps:
        print(f"- {step.description}")
        try:
            step.action()
        except Exception as e:  # keep going: a half-done uninstall is worse than a reported failure
            failed += 1
            print(f"  failed: {e}", file=sys.stderr)
    print("koi is uninstalled." if not failed else f"koi uninstall finished with {failed} failed step(s).")
    return 1 if failed else 0
