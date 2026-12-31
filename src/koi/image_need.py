"""Language versions the project needs and its agent image lacks: the IMAGE row of Needs you.

The daily job `image_need` and the commands look (the repository and Docker are only there); the result is a file, so
the dashboard can show it. A dismissed row comes back only when other versions are missing."""
from __future__ import annotations

import json

from koi import filewrite, paths, toolchains

TICKET = "IMAGE"  # pseudo ticket id in Needs you
ACTION = "versions"
DISMISSED = "dismissed; koi asks again only when other versions are missing. The image was not changed"


def _load(cfg) -> dict:
    try:
        data = json.loads(paths.image_need_json(cfg.name).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(cfg, data: dict) -> None:
    filewrite.atomic_write(paths.image_need_json(cfg.name), json.dumps(data, indent=1))


def record(cfg, image: str, found: toolchains.Report | None, decided: bool = False) -> None:
    """Keep what `toolchains.report` said about `image`. `decided`: the person just dealt with it, what is left is known."""
    lacking = list(found.lacking) if found else []
    dismissed = lacking if decided else _load(cfg).get("dismissed")
    _save(cfg, {"image": image, "lacking": lacking, "says": found.sentence if lacking else "",
                "hint": found.hint if lacking else "", "dismissed": dismissed})


def look(cfg) -> str:
    """The job: one line. Nothing is built; without Docker the last answer stays."""
    if cfg.runner.kind != "docker":
        return "not using the docker runner; nothing to do"
    found = toolchains.report(cfg.repo, cfg.runner.kind, cfg.runner.image)
    if found and not found.lacking:  # not checked
        return found.sentence
    record(cfg, cfg.runner.image, found)
    return found.sentence if found else "the agent image has what the project needs"


def items(cfg) -> list[dict]:
    """The open row, shaped like a human action. Nothing after the image was changed, until the next look."""
    rec = _load(cfg)
    if (cfg.runner.kind != "docker" or not rec.get("lacking") or rec.get("image") != cfg.runner.image
            or rec.get("dismissed") == rec["lacking"]):
        return []
    can_build = f"`{toolchains.BUILD_COMMAND}`" in str(rec.get("hint"))
    return [{"id": ACTION, "blocking": False, "what": f"the project {rec['says']}",
             "why": f"agents cannot run the project with these versions; {rec['hint']}",
             "how": f"koi -p {cfg.name} {toolchains.BUILD_COMMAND.removeprefix('koi ')}" if can_build
             else f"koi describe todo {TICKET} {ACTION}"}]


def dismiss(cfg) -> None:
    """KeyError when there is no row."""
    if not items(cfg):
        raise KeyError(f"no missing language versions on {TICKET}")
    rec = _load(cfg)
    _save(cfg, {**rec, "dismissed": rec["lacking"]})
