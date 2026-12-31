"""`koi run image --for-project`: shows the agent image with the language versions this project needs, asks, builds it
and uses it for this project only. Before the yes nothing is built or written."""
from __future__ import annotations

import sys

from koi import agent_images, cli, image_need, paths, project_image, prompt, settings, toolchain_recipes, toolchains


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
    print(f"\n{file}" + (" (you edited it: koi keeps it as it is)" if plan.edited else "") + f"\n\n{plan.text}")


def run(args) -> int:
    cfg = cli._cfg(args)
    if args.tag or args.tools or args.no_browser:
        return _say("--for-project takes no --tag, --tools or --no-browser: those are for the shared image (`koi run image`)")
    if cfg.runner.kind != "docker":
        found = toolchains.report(cfg.repo, cfg.runner.kind, cfg.runner.image)
        return _say("agents of this project run on this machine, not in an image; install what is missing here"
                    + (f". The project {found.sentence}" if found else ""))
    try:
        plan = project_image.plan(cfg)
    except RuntimeError as e:
        return _say(f"{e}; nothing changed")
    if plan.without:
        print(f"{toolchains.no_recipe(plan.without)}, or add them to {paths.project_image_file(cfg.name)}.\n")
    if not plan.text:
        if plan.without:
            return 1
        print(f"{plan.base} has every language version the project needs; nothing to build")
        return 0
    image = project_image.tag(cfg.name)
    if cfg.runner.image == image and project_image.current(cfg.name, plan.text):
        print(f"{image} is already built from {paths.project_image_file(cfg.name)} and in use; nothing to build")
        return 0
    _show(cfg, plan)
    if not args.yes:
        if not prompt.interactive(args):
            return _say("nothing was built; add --yes to build it without a question")
        if not prompt.confirm("Build this image and use it for this project? Compiling old versions takes some minutes", False):
            print(f"nothing was built or changed. To stop koi from proposing it: koi delete todo {image_need.TICKET} {image_need.ACTION}")
            return 0
    if not agent_images.BUILD_LOCK.acquire(blocking=False):
        return _say("another image build is running; nothing changed")
    try:
        print(project_image.build(cfg.name, plan.text, show=True))
    except RuntimeError as e:
        return _say(f"{e}, and runner.image is still {cfg.runner.image}")
    finally:
        agent_images.BUILD_LOCK.release()
    try:
        settings.set_value("project", cfg.name, "runner.image", image)
    except (OSError, ValueError) as e:
        return _say(f"the image is ready but the setting was not saved: {e}. Set it: koi set config runner.image {image}")
    print(f"runner.image is now {image}, for {cfg.name} only. Back to the shared one: koi -p {cfg.name} set config runner.image {plan.base}")
    cfg.runner.image = image
    image_need.record(cfg, image, toolchains.report(cfg.repo, "docker", image), decided=True)
    return 0
