"""`koi doctor` checks for a project's own data: layout, tickets, routing, dashboard, brain notes, routines, issues.

`koi.doctor` re-exports them; it is imported inside functions because it imports this module."""

from __future__ import annotations

from typing import TYPE_CHECKING

from koi import config as config_mod
from koi import migrate
from koi.config import Config

if TYPE_CHECKING:
    from koi.doctor import Check


def check_layout(cfg: Config) -> list[Check]:
    from koi.doctor import Check
    out: list[Check] = []
    left = migrate.leftovers()
    if left:
        out.append(Check("old ~/.koi layout", False, "leftovers: " + ", ".join(left),
                         "start koi (`koi up`) to migrate", required=False))
    unknown = migrate.unknown_leftovers()
    if unknown:
        out.append(Check("unknown ~/.koi items", False, "not part of the layout: " + ", ".join(n for n, _ in unknown),
                         "; ".join(f"{n}: {fix}" for n, fix in unknown), required=False))
    return out


def check_tickets(cfg: Config) -> list[Check]:
    from koi.doctor import Check
    from koi.board import Board
    if not cfg.board_dir.exists():
        return []
    bad = Board.for_config(cfg).broken()
    if not bad:
        return [Check("ticket files", True, "every file is a usable ticket")]
    return [Check("ticket files", False, "; ".join(b.describe() for b in bad),
                  f"edit the file(s) in {cfg.board_dir}: " + "; ".join(f"{b.file}: {b.hint}" for b in bad))]


def check_routing(cfg: Config) -> list[Check]:
    """Informational: a `models.routing` override that only repeats the built-in default."""
    from koi.doctor import Check
    import yaml
    from koi import quality_bias
    from koi.config import _default_routing
    try:
        raw = (yaml.safe_load(cfg.config_path.read_text()) or {}).get("models") or {}
    except (OSError, yaml.YAMLError):
        return []
    defaults = quality_bias.apply_routing(_default_routing(), cfg.models.quality_bias)
    same = [f"{role}.{cx}" for role, table in (raw.get("routing") or {}).items() if isinstance(table, dict)
            for cx, tier in table.items() if defaults.get(role, {}).get(cx) == tier]
    if not same:
        return []
    return [Check("models.routing", True, "redundant overrides equal the default: " + ", ".join(same),
                  "optional: remove them from models.routing", required=False)]


def check_dashboard_lan(cfg: Config) -> list[Check]:
    from koi.doctor import Check
    try:
        on = config_mod.load_global().dashboard_lan
    except Exception:
        return []
    if not on:
        return []
    return [Check("dashboard on the LAN", False, "dashboard reachable on the local network over plain HTTP",
                  "use only a network you trust; turn off with `koi dash --no-lan`; `koi dash revoke --all` signs devices out",
                  required=False)]


def check_brain_pending(cfg: Config) -> list[Check]:
    from koi.doctor import Check
    from koi import ops
    from koi.board import Board
    if not cfg.board_dir.exists():
        return []
    if not cfg.brain.enabled:
        return [Check("brain pending notes", True, "brain is off", required=False)]
    ids = [t.id for t in ops.settled_pending(cfg, Board.for_config(cfg))]
    if not ids:
        return [Check("brain pending notes", True, "none left over", required=False)]
    return [Check("brain pending notes", False, "notes of finished tickets not applied: " + ", ".join(ids),
                  "`koi up` settles them automatically", required=False)]


def check_routines(cfg: Config) -> list[Check]:
    """Warning (never a failure) for routines that are overdue or never ran; silent otherwise."""
    from koi.doctor import Check
    import datetime as dt

    from koi import digest
    from koi.board import Board
    from koi.store import Store
    try:
        rows = digest.attention_routines(cfg, Store(cfg.db_path), Board.for_config(cfg), dt.datetime.now(dt.timezone.utc))
    except Exception:  # noqa: BLE001
        return []
    bad = [f"{r['name']} ({r['chip']})" for r in rows if r["chip"] in ("overdue", "never ran")]
    if not bad:
        return []
    return [Check("routines", False, ", ".join(bad), "see `koi job ls`; run one with `koi job run NAME`", required=False)]


def check_issues(cfg: Config) -> list[Check]:
    """Issue mirror: only when issues.mode is mirror. Never prints the token; a network failure is a warning."""
    from koi.doctor import Check
    if cfg.issues.mode != "mirror":
        return []
    from koi.issues import setup
    try:
        provider, found, problem = setup.resolve(cfg)
    except Exception as e:  # noqa: BLE001
        return [Check("issues", False, f"could not read the git remote: {type(e).__name__}", required=False)]
    if provider is None:
        return [Check("issues", False, problem, "see docs/storage.md (Issue mirror)", required=False)]
    where = f"{found[0]} {found[2]}"
    try:
        ok, msg = provider.check()
    except Exception as e:  # noqa: BLE001
        return [Check("issues", False, f"{where}: token set, check failed ({type(e).__name__})",
                      "network or host problem; the mirror retries by itself", required=False)]
    if not ok:
        return [Check("issues", False, f"{where}: token set, {msg}", "check the token scope (issues write)", required=False)]
    return [Check("issues", True, f"{where}: token set, {msg}")]
