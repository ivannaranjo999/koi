"""The yes to a project's declared tools: the PROJECT-TOOLS row of Needs you and the build after it. No AI.

The row comes from the difference between the declared steps (`project_tools.digest`) and those a person said yes to. Its
id is the start of that digest, so a yes can only be for the steps that were shown: changed steps have another id.
The CLI and the dashboard only record the yes (`approve`); the job `project_tools` of the running koi builds once for it.

State keys in the project's store. Each has one writer at a time, so a yes during a build is never lost:
`project_tools.APPROVED` (digest) and `REQUEST` (one build a person asked for) belong to the person, `BUILD` (the last
build and which request it was for) to whoever builds, `DISMISSED` (digest) hides the row until the steps change."""
from __future__ import annotations

import datetime as dt
import json

from koi import agent_images, deploy_process, jobs, project_image, project_tools, run_folders, tool_files
from koi import config as config_mod
from koi.store import Store

TICKET = "PROJECT-TOOLS"  # pseudo ticket id in Needs you
KIND = "project_tools"  # of the row; also the name of the job
REQUEST, BUILD, DISMISSED = "project_tools_request", "project_tools_build", "project_tools_dismissed"
ID_LENGTH = 16  # hex digits: nobody can make other steps with the same id
BUSY_HOURS = 0.1  # the wait when another image build runs
ROOT_WARNING = ("The lines of the project tools run as root while the image is built and can download anything from the "
                "internet: say yes only when you know what each one does.")
DISMISSED_TEXT = "dismissed; koi asks again only when the steps change. The agents' image was not changed"
TODO = {"ask": "read the steps, then say yes or dismiss them",
        "failed": "read why it failed, then try again or dismiss it",
        "edited": "add the lines to your Dockerfile, or dismiss it",
        "files": "fix the files of the project tools, or dismiss this",
        "local": "install what is missing on this machine, then dismiss this"}


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _names(tools) -> str:
    return ", ".join(t.name for t in tools)


def listing(tools: list[project_tools.ProjectTool], files: dict[str, tool_files.Bundle] | None = None) -> str:
    """Everything that runs for `tools`, one line each, with invisible characters written out. `files`: what the files of
    the tools hold now (`tool_files.read`)."""
    out = []
    for t in tools:
        out += [f"project tool {t.name}:", *(f"  {project_tools.shown(line)}" for line in t.install)]
        if bundle := (files or {}).get(t.name):
            roots = ", ".join(project_tools.shown(str(r)) for r in bundle.roots)
            out.append(f"  files, in {project_tools.FILES_AT} for these lines: {roots} "
                       f"({run_folders.count(bundle.count, 'file')}, {bundle.size / 1e6:.1f} MB, sha256 {bundle.hash[:12]})")
        elif t.files:
            out.append(f"  files: {', '.join(map(project_tools.shown, t.files))}")
        if t.secrets:
            out.append(f"  secrets: {', '.join(t.secrets)}")
        out.append(f"  check: {project_tools.shown(t.check)}")
        if t.note:
            out.append(f"  note for agents: {project_tools.shown(t.note)}")
    return "\n".join(out)


def secrets_warning(names: list[str]) -> str:
    return (f"The build gets the value of {', '.join(names)} from koi's .env files, in {project_tools.SECRETS_AT}/NAME. koi "
            "hides it in the output, but a line can send it anywhere, and what a line writes to disk stays in the image.")


def warning(tools: list[project_tools.ProjectTool]) -> str:
    """What a person must know before the yes to `tools`."""
    names = list(dict.fromkeys(n for t in tools for n in t.secrets))
    return ROOT_WARNING + (f" {secrets_warning(names)}" if names else "")


def _current(cfg) -> tuple[str, dict[str, tool_files.Bundle], str]:
    """(digest of the steps and of what the tools' files hold now, those files, why they cannot be read or "")."""
    try:
        files, why = tool_files.read(cfg.project_tools, cfg.repo), ""
    except RuntimeError as e:
        files, why = {}, str(e)
    return _digest(cfg.project_tools, files), files, why


def _digest(tools, files: dict[str, tool_files.Bundle]) -> str:
    """`project_tools.digest`; a tool whose files were not read counts as one without content."""
    return project_tools.digest(tools, {t.name: files[t.name].hash if t.name in files else "" for t in tools})


def not_checked(tools: list[project_tools.ProjectTool]) -> str:
    """For the local runner. koi does not run the checks: nobody said yes to running them on this machine."""
    return "Declared project tools, not checked by koi; each should answer: " + ", ".join(
        f"{t.name} (`{project_tools.shown(t.check)}`)" for t in tools)


# ------------------------------------------------------------------ the row
def waiting(cfg, store) -> dict | None:
    """The yes that was not built yet; None without one, or when the steps changed since."""
    request = jobs.saved_dict(store, REQUEST)
    if cfg.runner.kind != "docker" or not cfg.project_tools or not request.get("at") \
            or jobs.saved_dict(store, BUILD).get("request") == request["at"] \
            or request.get("digest") != _current(cfg)[0]:  # last: it reads the tools' files
        return None
    return request


def _state(cfg, store, digest: str, unreadable: str) -> str:
    """ask, failed, edited, files or local; "" when nothing waits for the person."""
    if store.get(DISMISSED) == digest:
        return ""
    if cfg.runner.kind != "docker":
        return "local"
    if waiting(cfg, store):
        return ""
    last = jobs.saved_dict(store, BUILD)
    about = last.get("state") if last.get("digest") == digest else ""
    if about == "building" or (about != "failed" and store.get(project_tools.APPROVED) == digest):
        return ""
    if project_image.edited(project_image.read(cfg.name)):  # also after a failure: trying again could not help
        return "edited"
    if unreadable:
        return "files"
    return "failed" if about == "failed" else "ask"


def items(cfg, store) -> list[dict]:
    """The open row, shaped like a human action, with `state`, `steps` and, after a failed build, `output`. Needs
    no Docker; reads the tools' own files."""
    tools = cfg.project_tools
    if not tools:
        return []
    digest, files, unreadable = _current(cfg) if cfg.runner.kind == "docker" else (_digest(tools, {}), {}, "")
    state = _state(cfg, store, digest, unreadable)
    if not state:
        return []
    ident = digest[:ID_LENGTH]
    row = {"id": ident, "kind": KIND, "blocking": False, "state": state, "steps": listing(tools, files),
           "can_build": state in ("ask", "failed"), "how": f"koi approve {TICKET} {ident}", "output": ""}
    if state == "ask":
        return [{**row, "what": f"build these project tools into the agents' image? {_names(tools)}",
                 "why": f"agents have them only after your yes; koi then builds the image by itself. {warning(tools)}"}]
    if state == "failed":
        last = jobs.saved_dict(store, BUILD)
        return [{**row, "what": f"building the project tools failed: {_names(tools)}", "why": str(last.get("why") or ""),
                 "output": str(last.get("output") or ""), "at": last.get("at")}]
    if state == "edited":
        return [{**row, "what": f"the agents' image lacks project tools: {_names(tools)}",
                 "why": "you edited the project's Dockerfile, so koi does not change it; the command shows the lines to "
                        "add and builds after your yes",
                 "how": f"koi -p {cfg.name} run image --for-project"}]
    if state == "files":
        return [{**row, "what": f"koi cannot build these project tools: {_names(tools)}", "why": unreadable,
                 "how": "fix the files or the declaration (koi set project-tool NAME files=...)"}]
    return [{**row, "what": f"agents run on this machine and need project tools here: {_names(tools)}",
             "why": not_checked(tools), "how": "install what is missing on this machine; koi installs nothing here"}]


def find(cfg, store, ident: str) -> dict:
    """The open row with this id; KeyError when there is none, e.g. because the steps changed since they were shown."""
    row = next(iter(items(cfg, store)), None)
    if row is None:
        raise KeyError(f"nothing waits for you on {TICKET}")
    if row["id"] != ident.lower():
        raise KeyError(f"no open item {ident!r} on {TICKET}: the steps changed since they were shown, or the id is wrong. "
                       f"Read them again: koi describe todo {TICKET}")
    return row


# ------------------------------------------------------------------ what a person decides
def approve(cfg, store, ident: str) -> str:
    """Record the yes to exactly the steps with this id, for one build. KeyError: not open any more; ValueError: koi
    cannot build them."""
    row = find(cfg, store, ident)
    if not row["can_build"]:
        raise ValueError(f"koi cannot build this: {row['why']}. {row['how']}")
    digest, files, _ = _current(cfg)
    if digest[:ID_LENGTH] != row["id"]:  # a file changed since the row was read
        raise KeyError(f"the steps changed since they were shown. Read them again: koi describe todo {TICKET}")
    project_tools.approve(store, cfg.project_tools, {n: b.hash for n, b in files.items()})
    store.set(REQUEST, json.dumps({"digest": digest, "at": _now()}))
    return "koi builds the image now and then uses it for this project; if that fails, it is in Needs you"


def dismiss(cfg, store, ident: str) -> str:
    find(cfg, store, ident)
    store.set(DISMISSED, _current(cfg)[0])
    return DISMISSED_TEXT


# ------------------------------------------------------------------ the build
def record(cfg, store, state: str, request: str | None = None, error: Exception | None = None) -> None:
    """Keep what became of a build of `cfg.project_tools`, without secret values. A dismissed row may show again."""
    hide = lambda text: deploy_process.redact(text, tuple(cfg.secrets.values()))
    if request is None:  # built by hand: a yes that waits stays as it is
        request = jobs.saved_dict(store, BUILD).get("request")
    store.set(BUILD, json.dumps({
        "digest": _current(cfg)[0], "state": state, "at": _now(), "request": request,
        "why": hide(str(error)) if error else "", "output": hide(getattr(error, "output", ""))}))
    store.set(DISMISSED, None)


def settled(cfg, store, hashes: dict[str, str]) -> None:
    """A person built the image by hand and it has exactly the declared tools, with files of these `hashes`."""
    project_tools.approve(store, cfg.project_tools, hashes)
    if cfg.project_tools:
        record(cfg, store, "done")


def asked(engine) -> bool:
    """The job has something to do: a yes to build, or a build that ended with koi itself and must be told."""
    cfg, store = engine.cfg, engine.store
    return bool(waiting(cfg, store)) or jobs.saved_dict(store, BUILD).get("state") == "building"


def job(engine, deadline) -> str:
    """One build for one yes, on a worker thread: with its own settings and its own connection to the store."""
    cfg = config_mod.load(engine.cfg.name)
    store = Store(cfg.db_path)
    try:
        return _build(cfg, store)
    finally:
        store.db.close()


def _build(cfg, store) -> str:
    request = waiting(cfg, store)
    if request is None:
        last = jobs.saved_dict(store, BUILD)
        if last.get("state") != "building":
            return "nobody said yes to these steps; nothing to build"
        error = RuntimeError("koi stopped while it built the image; the old image was kept")
        store.set(BUILD, json.dumps({**last, "state": "failed", "why": str(error), "output": ""}))
        raise error
    if not agent_images.BUILD_LOCK.acquire(blocking=False):
        raise jobs.Later("another image build is running", BUSY_HOURS)
    try:
        record(cfg, store, "building", request["at"])  # the yes is used up, whatever happens now
        plan = project_image.plan(cfg, new_versions=False)
        if plan.edited:
            raise RuntimeError("you edited the project's Dockerfile, so koi does not change it: "
                               f"`koi -p {cfg.name} run image --for-project` shows the lines to add")
        if project_tools.digest(cfg.project_tools, plan.hashes) != request["digest"]:
            raise RuntimeError("the files of a project tool changed after your yes; nothing was built")
        done = project_image.already(cfg, plan) or project_image.build_and_use(cfg, plan)
    except Exception as e:
        record(cfg, store, "failed", request["at"], e)
        raise RuntimeError(f"{jobs.saved_dict(store, BUILD)['why']}. Details: koi -p {cfg.name} describe todo {TICKET}") from None
    finally:
        agent_images.BUILD_LOCK.release()
    record(cfg, store, "done", request["at"])
    return done
