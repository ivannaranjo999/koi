"""`koi run image --for-project`: shows the agent image with the language versions this project needs and the tools it
declares, asks, builds it and uses it for this project only. Before the yes nothing is built or written."""
from __future__ import annotations

import sys

from koi import cli, image_need, paths, project_image, project_tools, prompt, run_folders, settings
from koi import tool_files, tool_secrets, toolchain_recipes, toolchains


def _say(text: str) -> int:
    print(f"koi: {text}", file=sys.stderr)
    return 1


def _files(tool: project_tools.ProjectTool, bundle: tool_files.Bundle) -> str:
    return (f"files, in {project_tools.FILES_AT} for these lines: {', '.join(project_tools.shown(str(r)) for r in bundle.roots)} "
            f"({run_folders.count(bundle.count, 'file')}, {bundle.size / 1e6:.1f} MB, sha256 {bundle.hash[:12]})")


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
    for t in tools:
        print(f"  project tool {t.name}:")
        for line in t.install:
            print(f"    {project_tools.shown(line)}")
        if t.name in plan.files:
            print(f"    {_files(t, plan.files[t.name])}")
        print(f"    check: {project_tools.shown(t.check)}")
    print(f"\n{file}" + (" (you edited it: koi keeps it as it is)" if plan.edited else "") + f"\n\n{plan.text}")
    if tools:
        print("The lines of the project tools run as root while the image is built and can download anything from the "
              "internet: say yes only when you know what each one does.")
    if secrets := project_tools.secrets_in(plan.text):
        print(f"The build gets the value of {', '.join(secrets)} from koi's .env files, in {project_tools.SECRETS_AT}/NAME. koi "
              "hides it in the output, but a line can send it anywhere, and what a line writes to disk stays in the image.")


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


def _not_checked(tools: list[project_tools.ProjectTool]) -> str:
    """For the local runner. koi does not run the checks: nobody said yes to running them on this machine."""
    if not tools:
        return ""
    return ". Declared project tools, not checked by koi; each should answer: " + ", ".join(
        f"{t.name} (`{project_tools.shown(t.check)}`)" for t in tools)


def run(args) -> int:
    cfg = cli._cfg(args)
    if args.tag or args.tools or args.no_browser:
        return _say("--for-project takes no --tag, --tools or --no-browser: those are for the shared image (`koi run image`)")
    if cfg.runner.kind != "docker":
        found = toolchains.report(cfg.repo, cfg.runner.kind, cfg.runner.image)
        return _say("agents of this project run on this machine, not in an image; install what is missing here"
                    + (f". The project {found.sentence}" if found else "") + _not_checked(cfg.project_tools))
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
    if cfg.runner.image == image and project_image.current(cfg.name, plan.text):
        print(f"{image} is already built from {paths.project_image_file(cfg.name)} and in use; nothing to build")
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
    if not by_hand:  # else the yes was not about the declared lines
        project_tools.approve(cli._stores(cfg)[0], cfg.project_tools, plan.hashes)
    try:
        print(project_image.build(cfg.name, plan.text, show=True, files=plan.files))
    except RuntimeError as e:
        return _say(f"{e}, and runner.image is still {cfg.runner.image}")
    try:
        settings.set_value("project", cfg.name, "runner.image", image)
    except (OSError, ValueError) as e:
        return _say(f"the image is ready but the setting was not saved: {e}. Set it: koi set config runner.image {image}")
    print(f"runner.image is now {image}, for {cfg.name} only. {_back(cfg, plan.base)}")
    cfg.runner.image = image
    image_need.record(cfg, image, toolchains.report(cfg.repo, "docker", image), decided=True)
    return 0
