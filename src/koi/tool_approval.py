"""The yes to a project's declared tools: the PROJECT-TOOLS row of Needs you and the build after it. No AI.

The row comes from the difference between the declared steps (`project_tools.digest`) and those a person said yes to. Its
id is the start of that digest, so a yes can only be for the steps that were shown: changed steps have another id.
The CLI and the dashboard only record the yes (`approve`); the job `project_tools` of the running koi builds once for it.

State keys in the project's store. Each has one writer at a time, so a yes during a build is never lost:
`project_tools.APPROVED` (digest) and `REQUEST` (one build a person asked for) belong to the person, `BUILD` (the last
build and which request it was for) and `BUILT` (the tools in the image) to whoever builds, `DISMISSED` (digest) hides the
row until the steps change.

A tool an agent asks for (`koi.tool_requests`) is one more row: the yes to it declares the tool and is the yes to build it."""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import replace

from koi import agent_images, deploy_process, jobs, project_image, project_tools, run_folders, settings, tool_files, tool_requests
from koi import config as config_mod
from koi.store import Store

TICKET = "PROJECT-TOOLS"  # pseudo ticket id in Needs you
KIND = "project_tools"  # of the row; also the name of the job
REQUEST, BUILD, DISMISSED = "project_tools_request", "project_tools_build", "project_tools_dismissed"
BUILT = "project_tools_built"  # {name: digest of its steps} of the tools in the last good image
ID_LENGTH = 16  # hex digits: nobody can make other steps with the same id
BUSY_HOURS = 0.1  # the wait when another image build runs
ROOT_WARNING = ("The lines of the project tools run as root while the image is built and can download anything from the "
                "internet: say yes only when you know what each one does.")
DISMISSED_TEXT = "dismissed; koi asks again only when the steps change. The agents' image was not changed"
TODO = {"ask": "read the steps, then say yes or dismiss them",
        "failed": "read why it failed, then try again or dismiss it",
        "edited": "add the lines to your Dockerfile, or dismiss it",
        "files": "fix the files of the project tools, or dismiss this",
        "local": "install what is missing on this machine, then dismiss this",
        "request": "read the steps, then say yes or refuse the tool",
        "request_local": "install it on this machine and say so, or refuse the tool"}
YES = {"ask": "Yes, build", "failed": "Try again", "request": "Yes, build", "request_local": "It is installed"}  # the button
NO = {"request": "Refuse", "request_local": "Refuse"}  # the other button; "Dismiss" for every other state
NO_HINT = {"Refuse": "koi does not ask for it again; tickets that waited go on without it",
           "Dismiss": "koi asks again only when the steps change"}
BUILDS = "koi builds the image now and then uses it for this project; if that fails, it is in Needs you"
REFUSED_TEXT = "refused; koi does not ask for these steps again, and a ticket that waited for the tool goes on without it"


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
    if cfg.runner.kind != "docker":  # nothing is built, so nothing is read
        return _digest(cfg.project_tools, {}), {}, ""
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
    """The open rows, shaped like a human action, with `state`, `steps`, the words of the buttons (`_buttons`), `tool_names`
    and, after a failed build, `output`. First the declared tools (one row), then one row for each tool
    agents ask for. Needs no Docker; reads the tools' own files."""
    rows = [*_declared(cfg, store), *(_request(cfg, r) for r in tool_requests.open_items(cfg, store))]
    return [{**row, **_buttons(cfg.name, row)} for row in rows]


def _buttons(project: str, row: dict) -> dict:
    """The words of the two buttons of a row: `yes` ("" = koi cannot do it) and `no`, with the names for a screen reader."""
    yes, no, about = YES.get(row["state"], ""), NO.get(row["state"], "Dismiss"), f"{', '.join(row['tool_names'])} ({project})"
    return {"yes": yes, "yes_label": f"{yes}: {about}" if yes else "", "no": no, "no_label": f"{no}: {about}",
            "no_hint": NO_HINT[no]}


def _request(cfg, r: dict) -> dict:
    """The row of a tool an agent asks for; its id stands for the steps of this tool."""
    tool, local = r["tool"], cfg.runner.kind != "docker"
    ident = tool_requests.digest(tool)[:ID_LENGTH]
    accept, refuse = f"koi approve {TICKET} {ident}", f"koi delete todo {TICKET} {ident}"
    yes = "you installed it on this machine" if local else "koi adds it to the project and builds it into the agents' image"
    after = "koi installs nothing on this machine: run there what you agree with." if local else warning([tool])
    return {"id": ident, "kind": KIND, "blocking": False, "state": "request_local" if local else "request",
            "steps": listing([tool]), "can_build": True, "command": accept, "output": "", "at": r["at"],
            "tool_names": [tool.name], "how": f"{accept} (yes: {yes}) or {refuse} (no: never asked again)",
            "what": f"an agent asks for the project tool {tool.name}",
            "why": f"{r['why']} ({tool_requests.asked_by(r)}). An agent wrote the steps, koi did not check them. {after}"}


def _declared(cfg, store) -> list[dict]:
    tools = cfg.project_tools
    if not tools:
        return []
    digest, files, unreadable = _current(cfg)
    state = _state(cfg, store, digest, unreadable)
    if not state:
        return []
    ident = digest[:ID_LENGTH]
    row = {"id": ident, "kind": KIND, "blocking": False, "state": state, "steps": listing(tools, files),
           "can_build": state in ("ask", "failed"), "how": f"koi approve {TICKET} {ident}", "output": "",
           "tool_names": [t.name for t in tools]}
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
    rows = items(cfg, store)
    if not rows:
        raise KeyError(f"nothing waits for you on {TICKET}")
    row = next((r for r in rows if r["id"] == ident.lower()), None)
    if row is None:
        raise KeyError(f"no open item {ident!r} on {TICKET}: the steps changed since they were shown, or the id is wrong. "
                       f"Read them again: koi describe todo {TICKET}")
    return row


def row_for(cfg, store, names: list[str]) -> dict | None:
    """The open row that decides about one of these tools."""
    return next((r for r in items(cfg, store) if set(names) & set(r["tool_names"])), None) if names else None


# ------------------------------------------------------------------ what the agents have
def built(cfg, store) -> list[project_tools.ProjectTool]:
    """The declared tools agents have: in the image in use, or, with the local runner, settled by the person."""
    if cfg.runner.kind != "docker":
        return list(cfg.project_tools) if store.get(DISMISSED) == _current(cfg)[0] else []
    if cfg.runner.image != project_image.tag(cfg.name):
        return []
    there = jobs.saved_dict(store, BUILT)
    return [t for t in cfg.project_tools if there.get(t.name) == _digest([t], {})]


def standing(cfg, store, name: str) -> str:
    """Where a tool stands: `there` (agents have it), `open` (a person decides, or koi builds it) or `no`."""
    if name in {t.name for t in built(cfg, store)}:
        return "there"
    if row_for(cfg, store, [name]):
        return "open"
    if name not in {t.name for t in cfg.project_tools} or cfg.runner.kind != "docker":
        return "no"
    last = jobs.saved_dict(store, BUILD)
    building = last.get("state") == "building" and last.get("digest") == _current(cfg)[0]
    return "open" if building or waiting(cfg, store) else "no"


def prompt_line(cfg, store) -> str:
    """The project tools agents have, for the prompt of a run; "" without one."""
    shown = project_tools.shown
    return "; ".join(f"`{t.name}`{f' ({shown(t.note)})' if t.note else ''}, check: `{shown(t.check)}`" for t in built(cfg, store))


# ------------------------------------------------------------------ what a person decides
def declare(project: str, tools: list[project_tools.ProjectTool]) -> None:
    """Check the whole list, then write the project file once (a backup is kept; ValueError writes nothing)."""
    rows = [t.data() for t in project_tools.parse([t.data() for t in tools])]
    if rows:
        text = settings.block_text("project", project, project_tools.KEY, rows)
    else:
        text = settings.removed_text("project", project, project_tools.KEY)
    settings.check_text("project", project, text)
    settings.write_file("project", project, text)


def approve(cfg, store, ident: str) -> str:
    """Record the yes to exactly the steps with this id, for one build. KeyError: not open any more; ValueError: koi
    cannot build them."""
    row = find(cfg, store, ident)
    if row["state"] in ("request", "request_local"):
        return _accept(cfg, store, _asked_tool(store, row))
    if not row["can_build"]:
        raise ValueError(f"koi cannot build this: {row['why']}. {row['how']}")
    digest, files, _ = _current(cfg)
    if digest[:ID_LENGTH] != row["id"]:  # a file changed since the row was read
        raise KeyError(f"the steps changed since they were shown. Read them again: koi describe todo {TICKET}")
    return _say_yes(store, cfg.project_tools, files, digest)


def _say_yes(store, tools, files: dict[str, tool_files.Bundle], digest: str) -> str:
    project_tools.approve(store, tools, {n: b.hash for n, b in files.items()})
    store.set(REQUEST, json.dumps({"digest": digest, "at": _now()}))
    return BUILDS


def _asked_tool(store, row: dict) -> project_tools.ProjectTool:
    """The tool of a request row, read again: a yes or no is only for the steps of this row."""
    request = tool_requests.get(store, row["tool_names"][0])
    if request is None or tool_requests.digest(request["tool"])[:ID_LENGTH] != row["id"]:
        raise KeyError(f"the steps changed since they were shown. Read them again: koi describe todo {TICKET}")
    return request["tool"]


def _accept(cfg, store, tool: project_tools.ProjectTool) -> str:
    """The yes to a tool an agent asked for: declare it and let koi build it. The image always gets all declared tools, so
    when nobody said yes to the others yet, their row asks about all of them: this row did not show those steps."""
    local = cfg.runner.kind != "docker"
    before, files, _ = _current(cfg)
    settled = not cfg.project_tools or store.get(DISMISSED if local else project_tools.APPROVED) == before
    cfg = replace(cfg, project_tools=[*cfg.project_tools, tool])
    declare(cfg.name, cfg.project_tools)
    digest = _digest(cfg.project_tools, files)
    if settled and local:
        store.set(DISMISSED, digest)
        return f"saved; agents are told that they can use {tool.name}"
    if settled and not project_image.edited(project_image.read(cfg.name)):
        return _say_yes(store, cfg.project_tools, files, digest)
    store.set(DISMISSED, None)  # this yes asks for the tool: a row dismissed before must not hide the next step
    return f"{tool.name} is a project tool now, and one more step waits for you: koi describe todo {TICKET}"


def dismiss(cfg, store, ident: str) -> str:
    row = find(cfg, store, ident)
    if row["state"] in ("request", "request_local"):
        tool_requests.refuse(store, _asked_tool(store, row))
        return REFUSED_TEXT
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
    if state == "done":
        store.set(BUILT, json.dumps({t.name: _digest([t], {}) for t in cfg.project_tools}))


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
