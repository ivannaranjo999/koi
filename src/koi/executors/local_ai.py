"""`local-ai`: the Codex CLI as the agent loop, talking to the project's own OpenAI-compatible server (`local:`).

Server and model come from koi's config through `spec.env` (see `koi.local_ai.run_settings`), so nothing in the
user's home is read. Runs cost nothing and use no Claude subscription."""

from __future__ import annotations

from pathlib import Path

from koi.executors import Needs, Usage, register
from koi.executors.codex import CodexExecutor


class LocalAiExecutor(CodexExecutor):
    name = "local-ai"
    needs = Needs(binary="codex", env=(), billing="none")

    def model_args(self, spec) -> list[str]:
        return ["--model", spec.model]

    def provider_args(self, spec) -> list[str]:
        from koi import local_ai  # it imports executors.codex: a top-level import would be circular
        default = local_ai.LocalConfig()
        local = local_ai.LocalConfig(base_url=spec.env.get(local_ai.BASE_URL_ENV) or default.base_url,
                                     model=spec.model,
                                     wire_api=spec.env.get(local_ai.WIRE_API_ENV) or default.wire_api)
        return local_ai.codex_overrides(local, local.base_url, local_ai.KEY_ENV in spec.secret_env)

    def parse_usage(self, workdir: Path) -> Usage | None:
        usage = super().parse_usage(workdir)
        if usage:
            usage.cost_usd = 0.0
        return usage


register(LocalAiExecutor())
