"""Resolve the issue provider for a project (shared by `koi system issues sync` and `koi doctor`)."""
from __future__ import annotations

from koi import gitops
from koi.issues import providers


def resolve(cfg):
    """Return (provider | None, found | None, problem). `found` is (kind, base_url, repo)."""
    remote = gitops.git("remote", "get-url", cfg.git.remote, cwd=cfg.repo, check=False)
    found = providers.detect(remote, cfg.issues.provider or None, cfg.issues.base_url or None)
    if not found:
        return None, None, "no provider detected from the git remote (set issues.provider / issues.base_url)"
    env = providers.token_env(found[0])
    token = cfg.secret(env)
    if not token:
        return None, found, f"{env} is not set (put it in the project's .env or the environment)"
    return providers.make(found[0], found[1], found[2], token), found, ""
