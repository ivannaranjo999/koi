"""OpenAI Codex CLI (`codex exec --json`) as an executor.

Codex has no system-prompt flag, so the role prompt (`ctx/system.md`) is put in front of the user prompt.
A run has its own empty HOME, so your `~/.codex/config.toml` does not apply; for a local OpenAI-compatible server use
the `local-ai` executor (`local_ai.py`), which builds on this one. koi passes `OPENAI_API_KEY` (by name) and mounts the host `auth.json` (`$CODEX_HOME` or `~/.codex`) read-only. An unauthenticated run fails with Codex's own message in `out/stderr.log`."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

from koi.executors import McpUnsupportedError, Needs, Usage, register


# a fixed ticket or role model may be a Claude name, which the Codex API rejects: then Codex uses its own model
CLAUDE_ALIASES = ("haiku", "sonnet", "opus", "fable")
_CLAUDE_MODEL = re.compile(rf"^({'|'.join(CLAUDE_ALIASES)})$|^claude-")
_REF = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


def is_claude_name(model: str) -> bool:
    return bool(_CLAUDE_MODEL.match(model))


def unnamed(model: str) -> bool:
    """koi has no model name for this run: it is empty, or the recorded "<tool> default"."""
    return not model or model.endswith(" default")


def prompts_on_stdin(args: list[str], root: str) -> str:
    """The `run.sh` line of a CLI without a system-prompt flag: ctx/system.md, then ctx/prompt.md on its stdin."""
    q = shlex.quote
    cmd = " ".join(q(a) for a in args)
    # process substitution (run.sh is bash) keeps `$?` the exit code of the CLI, not of `cat`
    return (f"{cmd} < <(cat {q(root + '/ctx/system.md')} {q(root + '/ctx/prompt.md')})"
            f" > {q(root + '/out/stream.jsonl')} 2> {q(root + '/out/stderr.log')}\n")


def _toml(v) -> str:
    """A TOML value (string, list of strings, inline table of strings); JSON strings are valid TOML strings."""
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{json.dumps(str(k))} = {_toml(x)}" for k, x in v.items()) + "}"
    return json.dumps(str(v))


def mcp_overrides(spec) -> list[str]:
    """`-c mcp_servers.<name>.<key>=<toml>` arguments for the stage's servers (none without `spec.mcp`).

    Secrets stay variable NAMES: a `${NAME}` env value becomes `env_vars` (Codex forwards that variable from its
    own environment), a `${NAME}` header becomes `env_http_headers`. Allow/deny rules become `enabled_tools` /
    `disabled_tools`. `sse` servers cannot be expressed: that is an error before the run starts."""
    servers = (spec.mcp or {}).get("mcpServers") or {}
    rules = spec.mcp_rules or {}
    out: list[str] = []

    def add(name: str, key: str, value) -> None:
        out.extend(["-c", f"mcp_servers.{name}.{key}={_toml(value)}"])

    def tools(kind: str, name: str) -> list[str]:
        pre = f"mcp__{name}__"
        longer = [n for n in servers if n != name and n.startswith(name) and f"mcp__{n}__".startswith(pre)]
        return [r[len(pre):] for r in rules.get(kind) or []
                if r.startswith(pre) and not any(r.startswith(f"mcp__{n}__") for n in longer)]

    for name, e in servers.items():
        if e.get("type") == "sse":
            raise McpUnsupportedError(f"MCP server {name}: codex cannot use sse servers (use http or stdio)")
        if e.get("type") == "stdio":
            add(name, "command", e["command"])
            if e.get("args"):
                add(name, "args", e["args"])
        else:
            add(name, "url", e["url"])
            plain = {k: v for k, v in (e.get("headers") or {}).items() if not _REF.match(str(v))}
            refs = {k: _REF.match(str(v)).group(1) for k, v in (e.get("headers") or {}).items() if _REF.match(str(v))}
            if plain:
                add(name, "http_headers", plain)
            if refs:
                add(name, "env_http_headers", refs)
        env = {k: v for k, v in (e.get("env") or {}).items() if not _REF.match(str(v))}
        refs = [_REF.match(str(v)).group(1) for v in (e.get("env") or {}).values() if _REF.match(str(v))]
        if env:
            add(name, "env", env)
        if refs:
            add(name, "env_vars", sorted(set(refs)))
        if f"mcp__{name}" not in (rules.get("allow") or []):  # a whole-server rule means every tool
            allowed = tools("allow", name)
            if allowed:
                add(name, "enabled_tools", allowed)
        denied = tools("deny", name)
        if denied:
            add(name, "disabled_tools", denied)
    return out


class CodexExecutor:
    name = "codex"
    stage_only = False
    mcp = True  # servers are passed as `-c mcp_servers.<name>.*` overrides
    needs = Needs(binary="codex", env=("OPENAI_API_KEY",), billing="api")

    def model_args(self, spec) -> list[str]:
        """No `--model` when koi has no name for this run (empty, or the recorded "codex default")."""
        model = spec.model or ""
        return [] if unnamed(model) or is_claude_name(model) else ["--model", model]

    def provider_args(self, spec) -> list[str]:
        """Extra `-c` arguments that pick the model provider (none: Codex's own default)."""
        return []

    def script(self, spec, root: str) -> str:
        args = ["codex", "exec", "--json", "--skip-git-repo-check",
                "--sandbox", "workspace-write", "--add-dir", f"{root}/out",
                "-C", f"{root}/repo"]
        args += [*self.model_args(spec), *self.provider_args(spec), *mcp_overrides(spec), "-"]
        return prompts_on_stdin(args, root)

    def finish(self, spec) -> None:
        return None

    def parse_usage(self, workdir: Path) -> Usage | None:
        usage = Usage()  # no_result / is_error until a clean finish
        try:
            lines = (workdir / "out" / "stream.jsonl").read_text(errors="replace").splitlines()
        except OSError:
            return usage
        failed = False
        finished = False
        try:
            for line in lines:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                kind = ev.get("type")
                if kind == "thread.started" and ev.get("thread_id"):
                    usage.session_id = str(ev["thread_id"])
                elif kind == "turn.completed":
                    u = ev.get("usage") or {}
                    usage.input_tokens += int(u.get("input_tokens") or 0)
                    usage.cache_read_tokens += int(u.get("cached_input_tokens") or 0)
                    usage.output_tokens += int(u.get("output_tokens") or 0)
                    usage.num_turns += 1
                    finished = True
                elif kind in ("turn.failed", "error"):
                    failed = True
                    err = ev.get("error") or ev
                    msg = err.get("message") if isinstance(err, dict) else err
                    usage.api_error = str(msg or "error")[:500]
                elif kind == "item.completed":
                    item = ev.get("item") or {}
                    if isinstance(item, dict) and item.get("type") == "agent_message":
                        usage.text = str(item.get("text") or "")
        except (TypeError, ValueError, AttributeError):
            return usage
        if finished and not failed:
            usage.is_error, usage.subtype = False, "success"
        elif failed:
            usage.subtype = "error"
        return usage


register(CodexExecutor())
