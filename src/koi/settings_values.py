"""Values of settings: parse text into a typed value, validate it, and check that a key may live in a scope.

Error messages never show the value of a secret."""

from __future__ import annotations

import math
import re
from typing import Any

import yaml

from koi import coauthor, config as config_mod, knowledge, mcp as mcp_mod, mounts as mounts_mod, skills as skills_mod, yamledit
from koi.settings_schema import SCOPES, SECRET_SCOPES, Setting
from koi.settings_sections import OWNER_ONLY, PROJECT_ONLY

_TRUE = {"true", "yes", "on", "1"}
_FALSE = {"false", "no", "off", "0"}


def _what(s: Setting, text: Any) -> str:
    """The offending input, for messages; secrets are never shown."""
    return "" if s.secret else f" (got {text!r})"


def _split_list(text: str) -> list:
    t = text.strip()
    if t.startswith("["):
        try:
            v = yaml.safe_load(t)
        except yaml.YAMLError:
            raise ValueError("not a valid list")
        if not isinstance(v, list):
            raise ValueError("not a valid list")
        return v
    return [x for x in re.split(r"[,\s]+", t) if x]


def parse(setting: Setting, text: Any) -> Any:
    """A CLI string or a JSON value -> the typed value. Raises ValueError with a human message."""
    s = setting
    if not isinstance(text, str):
        if text is None and (s.nullable or s.secret):
            return None
        if s.type == "float" and isinstance(text, int) and not isinstance(text, bool):
            return float(text)
        return text  # validate() checks the type
    raw = text
    text = text.strip()
    if s.secret:
        return raw.rstrip("\r\n")
    if s.nullable and text.lower() in ("", "null", "none", "~"):
        return None
    try:
        if s.type == "int":
            return int(text)
        if s.type == "float":
            v = float(text)
            if not math.isfinite(v):
                raise ValueError
            return v
        if s.type == "bool":
            low = text.lower()
            if low in _TRUE:
                return True
            if low in _FALSE:
                return False
            raise ValueError
        if s.type == "list_int":
            return [int(x) for x in _split_list(text)]
        if s.type == "list_str":
            return [str(x) for x in _split_list(text)]
        if s.type == "map":
            v = yaml.safe_load(text)
            if not isinstance(v, dict):
                raise ValueError
            return v
        if s.type == "list":
            v = yaml.safe_load(text)
            if not isinstance(v, list):
                raise ValueError
            return v
    except (ValueError, yaml.YAMLError):
        raise ValueError(f"{s.key}: expected {_expect(s)}{_what(s, raw)}") from None
    return text


def _expect(s: Setting) -> str:
    if s.key == knowledge.KEY:
        return knowledge.EXPECTED
    return {
        "int": "a whole number", "float": "a number", "bool": "true or false (yes/no, on/off)",
        "list_int": "a list of whole numbers, e.g. 1,2 or [1, 2]", "list_str": "a list, e.g. a,b or [a, b]",
        "enum": "one of " + ", ".join(map(str, s.choices)), "path": "a path", "str": "text",
        "list": "a YAML list, e.g. [/data/a.db, {path: /data/b, mode: ro}]",
        "map": "a mapping (name: {...}); use `koi config edit` for long ones",
    }[s.type]


def validate(setting: Setting, value: Any) -> Any:
    """Check a typed value; returns it (ints become floats for float settings). Raises ValueError."""
    s = setting
    bad = ValueError(f"{s.key}: expected {_expect(s)}{_what(s, value)}")
    if value is None:
        if s.nullable:
            return None
        raise ValueError(f"{s.key}: a value is required" + ("" if s.secret else "; use `koi config unset` "
                                                                                 "to go back to the default"))
    if s.secret:
        if not isinstance(value, str) or not value:
            raise ValueError(f"{s.key}: expected a non-empty secret")
        try:
            yamledit.env_quote(value)
        except ValueError as e:
            raise ValueError(f"{s.key}: {e}") from None
        return value
    if s.type in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise bad
        if s.type == "int" and not isinstance(value, int):
            raise bad
        if s.type == "float":
            value = float(value)
            if not math.isfinite(value):
                raise bad
        if s.min is not None and value < s.min:
            raise ValueError(f"{s.key}: must be at least {s.min}{_what(s, value)}")
        if s.max is not None and value > s.max:
            raise ValueError(f"{s.key}: must be at most {s.max}{_what(s, value)}")
        return value
    if s.type == "bool":
        if not isinstance(value, bool):
            raise bad
        return value
    if s.type == "enum":
        if value not in s.choices:
            raise bad
        return value
    if s.type in ("str", "path"):
        if not isinstance(value, str) or not value.strip() or "\n" in value:
            raise ValueError(f"{s.key}: expected non-empty text on one line{_what(s, value)}")
        if s.key == "git.co_author" and not coauthor.valid_setting(value):
            raise ValueError(f"{s.key}: expected Name <email> or off{_what(s, value)}")
        return value
    if s.type == "map":
        if not isinstance(value, dict):
            raise bad
        if s.key == "tool_limits":
            try:
                config_mod._build_tool_limits(value)
            except ValueError as e:
                raise ValueError(str(e)) from None
        if s.key in OWNER_ONLY:
            OWNER_ONLY[s.key].parse(value)
        if s.key == "skills.roles":
            errs = skills_mod.check_roles(value)
            if errs:
                raise ValueError(f"{s.key}: {'; '.join(errs)}")
        if s.key == "mcp.servers":
            try:
                mcp_mod.load_servers(value)
            except ValueError as e:
                raise ValueError(f"{s.key}: {e}") from None
        return value
    if s.type == "list":
        if value is None:
            return value
        if not isinstance(value, list):
            raise bad
        (knowledge if s.key == knowledge.KEY else mounts_mod).validate(value, s.key)
        return value
    if s.type in ("list_int", "list_str"):
        item = int if s.type == "list_int" else str
        if not isinstance(value, list) or any(isinstance(v, bool) or not isinstance(v, item) for v in value):
            raise bad
        if item is str and any(not v.strip() or "\n" in v for v in value):
            raise bad
        return list(value)
    raise bad


def machine_wide_ok(setting: Setting) -> bool:
    """True when the key may also be written as a machine-wide default (`defaults:` in koi.yaml)."""
    return setting.scope == "project" and not setting.secret and setting.key not in PROJECT_ONLY


def _check_scope(setting: Setting, scope: str) -> None:
    if scope not in SCOPES:
        raise ValueError(f"unknown scope {scope!r} (one of {', '.join(SCOPES)})")
    if scope == "global_default":
        if not machine_wide_ok(setting):
            raise ValueError(f"{setting.key} cannot be set machine-wide (it is a {setting.scope} setting"
                             + (", per project only)" if setting.key in PROJECT_ONLY else ")"))
        return
    ok = scope in SECRET_SCOPES if setting.secret else scope == setting.scope
    if not ok:
        raise ValueError(f"{setting.key} is a {setting.scope} setting, not {scope}")
