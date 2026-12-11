"""OpenAI Codex CLI (`codex exec --json`) as an executor.

Codex has no system-prompt flag, so the role prompt (`ctx/system.md`) is put in front of the user prompt.
It reads provider and auth settings from the user's own Codex config (`~/.codex/config.toml`, `OPENAI_API_KEY`
or whatever that config names), which also lets it drive a local OpenAI-compatible server; koi passes no
secrets for it. An unauthenticated run fails with Codex's own message in `out/stderr.log`."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from koi.executors import Needs, Usage, register


class CodexExecutor:
    name = "codex"
    stage_only = False
    needs = Needs(binary="codex", env=(), billing="api")

    def script(self, spec, root: str) -> str:
        q = shlex.quote
        args = ["codex", "exec", "--json", "--skip-git-repo-check",
                "--sandbox", "workspace-write", "--add-dir", f"{root}/out",
                "-C", f"{root}/repo", "--model", spec.model, "-"]
        cmd = " ".join(q(a) for a in args)
        # process substitution (run.sh is bash) keeps `$?` the exit code of codex, not of `cat`
        return (f"{cmd} < <(cat {q(root + '/ctx/system.md')} {q(root + '/ctx/prompt.md')})"
                f" > {q(root + '/out/stream.jsonl')} 2> {q(root + '/out/stderr.log')}\n")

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
