"""`koi run image --for-project`: shows the agent image with the language versions this project needs and the tools it
declares, asks, builds it and uses it for this project only. Before the yes nothing is built or written."""
from __future__ import annotations

import sys
import textwrap

from koi import cli, image_need, paths, project_image, project_tools, prompt, tool_approval, tool_secrets, toolchain_recipes
from koi import toolchains


def _say(text: str) -> int:
    print(f"koi: {text}", file=sys.stderr)
    return 1


def _show(cfg, plan: project_image.Plan) -> None:
    file = paths.project_image_file(cfg.name)
    print(f"Image for {cfg.name}: {project_image.tag(cfg.name)}, built on {plan.base}")
    for r in plan.recipes:
        wanted = [n.label() for n in plan.lacking if toolchains.has([r.release_numbers], n) and n.language == r.language]
        print(f"  {r.name}: {r.version} from {r.origin}" + (f"; the project needs {', '.join(wanted)}" if wanted else ""))
        for d in r.files.values():
            print(f"    {d.url}")
    for version in sorted({r.openssl for r in plan.recipes if r.openssl}):
        print(f"  OpenSSL {version}, only for the old versions compiled here\n    {toolchain_recipes.OPENSSL[version].url}")
    tools = [] if plan.edited else cfg.project_tools
    if tools:
        print(textwrap.indent(tool_approval.listing(tools, plan.files), "  "))
    print(f"\n{file}" + (" (you edited it: koi keeps it as it is)" if plan.edited else "") + f"\n\n{plan.text}")
    if tools:
        print(tool_approval.ROOT_WARNING)
    if secrets := project_tools.secrets_in(plan.text):
        print(tool_approval.secrets_warning(secrets))


def _by_hand(blocks: list[str], where: str) -> None:
    """Declared tools koi does not put into a file or an image that is the user's."""
    if blocks:
        print(f"koi does not add the declared project tools to {where}. Lines to add by hand:\n\n" + "\n\n".join(blocks) + "\n")


def _own_build(tools: list[project_tools.ProjectTool]) -> None:
    """What the person's own `docker build` needs for these lines."""
    for t in tools:
        if t.files:
            print(f"Copy {', '.join(map(project_tools.shown, t.files))} into files/{t.name}/ next to your Dockerfile.")
    if secrets := list(dict.fromkeys(n for t in tools for n in t.secrets)):
        print(f"Build it with: docker build {' '.join(f'--secret id={n},env={n}' for n in secrets)} ...")


def _back(cfg, base: str) -> str:
    return f"Back to the shared one: koi -p {cfg.name} set config runner.image {base}"


def run(args) -> int:
    cfg = cli._cfg(args)
    if args.tag or args.tools or args.no_browser:
        return _say("--for-project takes no --tag, --tools or --no-browser: those are for the shared image (`koi run image`)")
    if cfg.runner.kind != "docker":
        found = toolchains.report(cfg.repo, cfg.runner.kind, cfg.runner.image)
        return _say("agents of this project run on this machine, not in an image; install what is missing here"
                    + (f". The project {found.sentence}" if found else "")
                    + (f". {tool_approval.not_checked(cfg.project_tools)}" if cfg.project_tools else ""))
    try:
        plan = project_image.plan(cfg)
    except RuntimeError as e:
        if isinstance(e, project_image.OwnImage):
            _by_hand(project_tools.steps(cfg.project_tools)[:-1], f"{cfg.runner.image}, which is your own image")
            _own_build(cfg.project_tools)
        return _say(f"{e}; nothing changed")
    image = project_image.tag(cfg.name)
    if plan.without:
        print(f"{toolchains.no_recipe(plan.without)}, or add them to {paths.project_image_file(cfg.name)}.\n")
    if not plan.text:
        if not plan.without:
            print(f"{plan.base} has every language version the project needs; nothing to build")
        if cfg.runner.image == image != plan.base:
            print(f"{image} is still in use with everything that was built into it, but koi has nothing to add to the "
                  f"shared image any more. {_back(cfg, plan.base)}")
        return 1 if plan.without else 0
    by_hand = project_tools.not_in(plan.text, cfg.project_tools, plan.hashes) if plan.edited else []
    _by_hand(by_hand, f"{paths.project_image_file(cfg.name)}, because you edited it")
    if built := project_image.already(cfg, plan):
        print(built)
        if not by_hand:  # the image has these tools: Needs you need not ask for them
            tool_approval.settled(cfg, cli._stores(cfg)[0], plan.hashes)
        return 0
    try:
        tool_secrets.values(cfg.name, project_tools.secrets_in(plan.text))
    except (OSError, RuntimeError) as e:
        return _say(f"{e}; nothing changed")
    _show(cfg, plan)
    if not args.yes:
        if not prompt.interactive(args):
            return _say("nothing was built; add --yes to build it without a question")
        slow = " Compiling old versions takes some minutes" if plan.recipes else ""
        if not prompt.confirm(f"Build this image and use it for this project?{slow}", False):
            print("nothing was built or changed." + (f" To stop koi from proposing it: koi delete todo {image_need.TICKET} "
                                                     f"{image_need.ACTION}" if plan.recipes else ""))
            return 0
    store = cli._stores(cfg)[0]
    if not by_hand:  # else the yes was not about the declared lines
        project_tools.approve(store, cfg.project_tools, plan.hashes)
    try:
        print(project_image.build_and_use(cfg, plan, decided=True, show=True))
    except RuntimeError as e:
        if cfg.project_tools and not plan.edited:  # a failed build of an edited file is its owner's
            tool_approval.record(cfg, store, "failed", error=e)
        return _say(str(e))
    if not by_hand:
        tool_approval.settled(cfg, store, plan.hashes)
    print(f"runner.image is now {image}, for {cfg.name} only. {_back(cfg, plan.base)}")
    return 0
