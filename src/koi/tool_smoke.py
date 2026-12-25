"""The check of a new agent image before koi uses it: every CLI starts in its new version and every model answers (T-434).

The prompts run through the executor's own command line (`ctx/run.sh`), so an update that drops a flag koi needs
fails here and not in a ticket."""
from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

from koi import executors, paths, tool_versions
from koi.executors import credentials
from koi.runners import RunSpec, write_script
from koi.runners.docker import ROOT

PROMPT_SECONDS = 180


class SmokeError(RuntimeError):
    """The new image does not work; the message says what failed."""


class LimitReached(RuntimeError):
    """A usage limit stopped the check, so it says nothing about the new image."""


def installed(image: str, tool: str, run=subprocess.run) -> tuple[str | None, str]:
    """(version of the tool's CLI in the image or None, what the CLI said)."""
    p = run(["docker", "run", "--rm", "--entrypoint", tool_versions.PACKAGES[tool].binary, image, "--version"],
            capture_output=True, text=True, timeout=60)
    said = (p.stdout or "").strip()
    return (tool_versions.find(said) if p.returncode == 0 else None), " ".join((said or p.stderr or "").split())[-300:]


def model_ran(stream: Path) -> str | None:
    """The model named in the tool's own output (Claude Code: on every answer); None when the tool does not say."""
    found = None
    try:
        lines = stream.read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        message = event.get("message")
        name = (message.get("model") if isinstance(message, dict) else None) or event.get("model")
        if name and not str(name).startswith("<"):  # `<synthetic>`: an error text, not an answer
            found = str(name)
    return found


def ask(cfg, image: str, tool: str, model: str, run=subprocess.run) -> str:
    """One tiny prompt to one model in the image; returns the model that answered."""
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="tool-check-", dir=paths.state_dir()))
    name = f"koi-tool-check-{secrets.token_hex(4)}"
    try:
        for folder in ("repo", "ctx", "out", "home"):
            (work / folder).mkdir()
        (work / "ctx" / "system.md").write_text("Answer with one word. Use no tools.\n")
        (work / "ctx" / "prompt.md").write_text("Reply: ok\n")
        spec = RunSpec(run_id=0, ticket_id="tool-check", role="check", model=model, workdir=work, tools=["Read"],
                       max_turns=1, tool=tool)
        write_script(spec, ROOT)
        cmd = ["docker", "run", "--rm", "--name", name, "--user", f"{os.getuid()}:{os.getgid()}",
               "-v", f"{work}:{ROOT}", "-w", f"{ROOT}/repo", "-e", f"HOME={ROOT}/home"]
        for host, rel in credentials.auth_files(tool):
            (work / "home" / rel).parent.mkdir(parents=True, exist_ok=True)
            cmd += ["-v", f"{host}:{ROOT}/home/{rel}:ro"]
        env = dict(os.environ)
        for key in credentials.secret_env(tool, cfg.billing.mode):
            if cfg.secret(key):
                env[key] = cfg.secret(key)
                cmd += ["-e", key]  # by name: the value never stands on a command line
        try:
            p = run([*cmd, image, "bash", f"{ROOT}/ctx/run.sh"], capture_output=True, text=True, env=env,
                    timeout=PROMPT_SECONDS)
        except subprocess.TimeoutExpired:
            run(["docker", "rm", "-f", name], capture_output=True, text=True)
            raise SmokeError(f"no answer in {PROMPT_SECONDS} s") from None
        usage = executors.get(tool).parse_usage(work) or executors.Usage()
        if usage.limit_hit:
            raise LimitReached(f"{tool} reached its usage limit")
        if p.returncode != 0 or usage.is_error or not usage.text.strip():
            err = work / "out" / "stderr.log"
            why = (usage.api_error or (usage.text if usage.is_error else "") or (err.read_text(errors="replace") if err.exists() else "")
                   or p.stderr or f"no answer (exit code {p.returncode})")
            raise SmokeError(" ".join(str(why).split())[-300:])
        return model_ran(work / "out" / "stream.jsonl") or "answered"
    finally:
        shutil.rmtree(work, ignore_errors=True)


def costs_money(cfg, tool: str) -> bool:
    """Whether a prompt costs the person something: Claude in api billing mode, and every other tool (codex is billed
    per use, copilot takes a premium request of the plan)."""
    return cfg.billing.mode == "api" if tool == executors.DEFAULT else True


def check(cfg, image: str, versions: dict[str, str], run=subprocess.run) -> str:
    """Check every CLI, then one prompt per model of the tools this project uses, cheapest model first.

    Returns what was checked (`haiku ran claude-haiku-5-5; ...`). Raises SmokeError, or LimitReached."""
    from koi.tool_doctor import tools_in_use

    for tool, version in versions.items():
        got, said = installed(image, tool, run)
        if got != version:
            raise SmokeError(f"`{tool} --version` in the new image says {said or 'nothing'!r}, not {version}")
    notes, used = [], tools_in_use(cfg)
    for tool in versions:
        if tool not in used:
            continue
        if costs_money(cfg, tool) and not cfg.runner.tool_check_paid:
            notes.append(f"{tool} prompts skipped (they cost money or quota; runner.tool_check_paid is false)")
            continue
        for model in dict.fromkeys(cfg.models.names(tool)):  # small, medium, large
            label = model or f"{tool} default model"
            try:
                notes.append(f"{label} ran {ask(cfg, image, tool, model, run)}")
            except SmokeError as e:
                raise SmokeError(f"{tool} with model {label}: {e}") from None
    return "; ".join(notes) or "versions checked"
