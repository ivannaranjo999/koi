"""`koi system tool`: the AI tool of new projects on this machine (setting `new_project_tool`) and its login step.

install.sh runs it before the first image build. Without a name it asks at most once: a saved choice, or a machine that
already has projects, is only shown. Creates the empty secrets.env the login step names; never asks for or stores a
secret."""
from __future__ import annotations

import sys

from koi import config as config_mod
from koi import first_tool, local_ai, paths, projects, prompt, settings
from koi.executors import credentials


def _login_step(tool: str, gcfg) -> str:
    billing = gcfg.defaults.get("billing") or {}
    return credentials.login_steps(tool, billing.get("mode") or "subscription", str(paths.secrets_env()),
                                   local_ai.build(gcfg.defaults.get("local")), machine_wide=True)


def _image_hint(names: list[str]) -> str:
    """Only the first name is saved, so several need the variable that names them all."""
    if len(names) > 1:
        return f"`KOI_TOOLS={','.join(names)} koi system image build` adds the missing ones"
    return "`koi system image build` adds it when it is missing"


def cmd_tool(args) -> int:
    try:
        return _tool(args)
    except (ValueError, OSError) as e:  # OSError: koi.yaml cannot be written
        print(f"koi: {e}", file=sys.stderr)
        return 1


def _tool(args) -> int:
    gcfg = config_mod.load_global()
    saved = gcfg.new_project_tool
    given = args.names is not None
    if given:
        names, why = first_tool.parse_names(args.names), ""
        if not names:
            raise ValueError(f"no AI tool named; koi knows {', '.join(first_tool.choices())}")
    elif saved:
        names, why = [saved], " (already set; change it with `koi system tool NAME`)"
    elif config_mod.projects():
        print("AI tool: every project keeps its own. Choose one for new projects with `koi system tool NAME` "
              f"({', '.join(first_tool.choices())}).")
        return 0
    else:
        found = first_tool.detected(url=local_ai.build(gcfg.defaults.get("local")).base_url)
        tool = first_tool.default(found)
        why = " (found on this machine)" if found else " (the default; no AI tool was found on this machine)"
        if prompt.interactive(args):
            tool, given, why = first_tool.ask(found, tool, what="new projects"), True, ""
        names = [tool]
        given = given or bool(found)  # nothing found and nobody asked: leave it open, a later run can still ask
    if given:
        settings.set_value("global", None, "new_project_tool", names[0])
    print(f"AI tool for new projects: {names[0]}{why}")
    if len(names) > 1:
        print(f"Also for the agent image: {', '.join(names[1:])}")
    if given:
        print(f"Agent image: {_image_hint(names)}")
    paths.ensure_secret_file(paths.secrets_env(), projects.SHARED_ENV)  # the login steps name lines of this file
    for name in names:
        print(f"Login: {_login_step(name, gcfg)}")
    return 0
