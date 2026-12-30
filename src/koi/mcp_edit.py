"""`koi edit mcp NAME`: one server's own definition as YAML in the editor.

No secret is ever shown: values of `env` and `headers` are hidden, as in `koi get mcp`, and so is what looks like a secret
elsewhere, because people put tokens there by mistake. A hidden value that stays as shown is saved as it was.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Callable

import yaml

from koi import cli_scope, config_secrets, mcp as mcp_mod, mcp_cli, mcp_health_cli, run_redact, settings
from koi.commands import editor
from koi.deploy_process import redact

HIDDEN = "***"
NOTE = f"# {HIDDEN} is a hidden value: leave it to keep the value, or write a new one. Secrets belong in secret_env or secret_headers.\n"


def _cleaner(pname: str | None) -> Callable[[str], str]:
    """Hides the values of the .env files a server here can use, and what looks like a secret."""
    files = [settings.file_for("secret_shared", None), *([settings.file_for("secret_project", pname)] if pname else [])]
    values = tuple(v for f in files if f.exists() for v in config_secrets.parse_dotenv(f.read_text()).values())
    return lambda text: run_redact.hide_assigned(redact(text, values))


def _each_text(value: Any, change: Callable[[str, bool], str], hide: bool = False) -> Any:
    """`value` with every text in it changed; `hide`: the text belongs to `env` or `headers`."""
    if isinstance(value, dict):
        return {k: _each_text(v, change, hide or k in ("env", "headers")) for k, v in value.items()}
    if isinstance(value, list):
        return [_each_text(v, change, hide) for v in value]
    return change(value, hide) if isinstance(value, str) else value


def hidden(definition: dict, clean: Callable[[str], str]) -> tuple[dict, dict[str, str]]:
    """(the definition to show, what each shown text with a hidden part really is)."""
    real: dict[str, str] = {}

    def show(text: str, hide: bool) -> str:
        shown = first = HIDDEN if hide and text else clean(text)
        if shown == text:
            return text
        n = 1
        while real.get(shown, text) != text:  # two values must not look the same
            n += 1
            shown = f"{first} ({n})"
        real[shown] = text
        return shown

    return _each_text(definition, show), real


def restored(edited: dict, real: dict[str, str], shown: Counter[str]) -> dict:
    """The edited definition with the hidden values back. `shown`: how often each text was in the editor.
    A hidden text that is there more often now was typed for something new, and must not get another key's secret."""
    used: Counter[str] = Counter()

    def back(text: str, _hide: bool) -> str:
        used[text] += 1
        if text in real and used[text] <= shown[text]:
            return real[text]
        if HIDDEN in text and (text in real or text not in shown):
            raise ValueError(f"{text!r} has a hidden part: write the whole value, or leave it as it was shown")
        return text

    return _each_text(edited, back)


def _read(text: str) -> dict:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ValueError(f"this is not valid YAML: {e}") from None
    if not isinstance(data, dict):
        raise ValueError("the definition must be a mapping, such as `command: npx`")
    return {k: v for k, v in data.items() if v not in (None, {}, [])}  # an empty key means: without it


def edit_mcp(args) -> int:
    scope, pname = cli_scope.scope(args)
    name = args.name
    own = mcp_cli._own(scope, pname)
    if name not in own:
        raise mcp_cli.no_server(name, pname)
    old = own[name] or {}
    shown, real = hidden(old, _cleaner(pname))
    texts: Counter[str] = Counter()
    _each_text(shown, lambda text, _hide: texts.update([text]) or text)

    def save(text: str) -> int:
        new = restored(_read(text), real, texts)
        mcp_mod.validate_server(name, mcp_cli.merged(name, new, pname))
        mcp_cli.save(scope, pname, [*mcp_cli._path(scope), name], new, drop=mcp_cli._gone(old, new))
        before = mcp_cli._secret_vars(old)
        mcp_cli._store_secrets(args, scope, pname, [v for v in mcp_cli._secret_vars(new) if v not in before])
        mcp_health_cli.after_change(args, name, pname)
        return 0

    text = yaml.safe_dump(shown, sort_keys=False, allow_unicode=True, width=1000)
    return editor.edit_text(args, f"{name}.yaml", (NOTE if real else "") + text, save)
