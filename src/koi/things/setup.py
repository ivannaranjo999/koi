"""The things a person sets up: projects, settings, the workflow, roles, house rules, skills, MCP servers and devices."""
from __future__ import annotations

import argparse
import textwrap

from koi.things import output
from koi.things.table import Entry, Thing


def _named(what: str, formats: tuple[str, ...] | None = output.FORMATS, required: bool = False):
    """The arguments of a thing with one NAME; `formats`: None when it has no -o."""
    def add(s: argparse.ArgumentParser) -> None:
        s.add_argument("name", nargs=None if required else "?", metavar="NAME", help=what)
        if formats:
            output.add_option(s, formats)
    return add


def _get_config(s: argparse.ArgumentParser) -> None:
    s.add_argument("key", nargs="?", metavar="KEY", help="only the value of this setting (secrets: only whether it is set)")
    s.add_argument("-a", "--all", action="store_true", help="every setting, not only those that differ from their default")
    s.add_argument("--group", metavar="GROUP", help="only this group")
    s.add_argument("--place", metavar="PLACE", help="only this place (commands, gates, rules, data, knowledge, tools, koi)")
    s.add_argument("--show-origin", action="store_true",
                   help="KEY: print `value<TAB>origin` (project, machine-wide or built-in default; secrets: never the value)")
    s.add_argument("--global", dest="glob", action="store_true", help="KEY: only the machine-wide level")
    s.add_argument("--path", action="store_true", help="where the config files are, or the file of KEY")
    output.add_option(s)


def _describe_config(s: argparse.ArgumentParser) -> None:
    s.add_argument("key", metavar="KEY", help="a setting from koi get config -a")


def _describe_mcp(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", nargs="?", metavar="NAME", help="only this server")
    s.add_argument("--period", choices=["today", "week", "month"], default="week", help="the usage to report (default week)")
    output.add_option(s, ("json", "yaml"))


def _pairs_help(keys: dict[str, str]) -> str:
    return "; ".join(f"{k}: {v}" for k, v in keys.items())


def _set_config(s: argparse.ArgumentParser) -> None:
    from koi import settings_text

    s.add_argument("key", nargs="?", metavar="KEY", help="the setting (without it, in a terminal: a menu)")
    s.add_argument("value", nargs="?", metavar="VALUE", help="the new value (asked for when missing, in a terminal)")
    s.add_argument("--stdin", action="store_true", help="read the value from standard input (for secrets)")
    s.add_argument("--default", action="store_true", help="back to the default: takes KEY out of the file")
    s.add_argument("--global", dest="glob", action="store_true",
                   help="the machine-wide level (koi.yaml `defaults:` for project keys, secrets.env for secrets)")
    s.formatter_class = argparse.RawDescriptionHelpFormatter  # keeps the list of settings readable
    s.description = textwrap.fill(s.description or "", 100)
    s.epilog = f"{s.epilog}\n\n{settings_text.epilog()}"


def _edit_config(s: argparse.ArgumentParser) -> None:
    from koi.commands.config_cmd import CONFIG_FILES

    s.add_argument("file", nargs="?", metavar="FILE", choices=CONFIG_FILES, default="project", help="which file, see below")
    s.formatter_class = argparse.RawDescriptionHelpFormatter
    s.epilog = f"{s.epilog}\n\nFILE is one of:\n" + "\n".join(f"  {k:<16} {v}" for k, v in CONFIG_FILES.items())


def _move_to(s: argparse.ArgumentParser) -> None:
    s.add_argument("--move-to", metavar="STAGE", help="where the tickets of a removed stage go")


def _set_workflow(s: argparse.ArgumentParser) -> None:
    from koi.commands import stage_set, workflow_cmd

    s.add_argument("words", nargs="*", metavar="NAME|KEY=VALUE",
                   help=f"a preset ({_pairs_help(workflow_cmd.PRESET_HELP)}), or with --stage: {_pairs_help(stage_set.KEYS)}")
    s.add_argument("--from", dest="from_file", metavar="FILE",
                   help="read the workflow from FILE (- = standard input): a preset name or a YAML list of stages")
    s.add_argument("--stage", metavar="ID", help="change only this stage")
    s.add_argument("--approve", action="store_true",
                   help="--stage ID mcp=...: a person said yes to servers that write outside the repository, in this stage")
    _move_to(s)
    s.add_argument("--dry-run", action="store_true", help="run every check and show the steps before and after, save nothing")


def _set_role(s: argparse.ArgumentParser) -> None:
    from koi.commands.role_cmd import KEYS

    s.add_argument("name", metavar="NAME", help="role name: letters, digits, - and _ (a new one makes a custom role)")
    s.add_argument("pairs", nargs="*", metavar="KEY=VALUE", help=_pairs_help(KEYS))
    s.add_argument("--from", dest="from_file", metavar="FILE", help="read the role's prompt from FILE (- = standard input)")
    s.add_argument("--default", action="store_true", help="delete the project's text, so the built-in prompt is used again")


def _delete_role(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", metavar="NAME", help="a custom role (koi get roles)")
    s.add_argument("-y", "--yes", action="store_true", help="don't ask")


def _rule_text(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", metavar="NAME", help="rule name: lower case letters, digits and -")
    s.add_argument("text", nargs="+", metavar="TEXT", help="the rule, one line of at most 300 characters")


THINGS = (
    Thing("project", "projects", "The projects koi works on", verbs={
        "get": Entry("Every project with its state, or one in short.", "koi.commands.project_get:get_projects",
                     args=_named("only this one"), examples=("koi get projects", "koi get project demo -o json")),
        "describe": Entry("The facts of a project, then the summary agents read.", "koi.commands.project_get:describe_project",
                          args=_named("the project (default: the one whose repo you are in)", None),
                          examples=("koi describe project", "koi describe project demo")),
    }),
    Thing("config", "config", "Settings: values, defaults and where they come from", verbs={
        "get": Entry("The settings that differ from their default, or the value of one KEY.",
                     "koi.commands.config_get:get_config", args=_get_config,
                     examples=("koi get config", "koi get config -a", "koi get config --group runner",
                               "koi get config billing.max_parallel --show-origin", "koi get config --path")),
        "describe": Entry("One setting: what it does, its default, its value and where that comes from.",
                          "koi.commands.config_get:describe_config", args=_describe_config,
                          examples=("koi describe config billing.max_parallel",)),
        "set": Entry("Change a setting, or put it back to its default. Keys without a dot are machine-wide (config/koi.yaml), "
                     "dotted keys belong to the project (config/projects/<n>.yaml), UPPER_CASE secrets are in config/secrets.env (with "
                     "-p NAME: config/projects/<n>.env). A project setting resolves project > machine-wide (--global) > built-in "
                     "default. Comments are kept, the value is checked, the old file is copied to state/config-backups/, and koi "
                     "says when the change applies. Avoid secrets on the command line: use --stdin or let koi ask (hidden).",
                     "koi.commands.config_cmd:set_config", args=_set_config,
                     examples=("koi set config billing.max_parallel 3", "koi set config billing.max_parallel --default",
                               "koi set config GEMINI_API_KEY --stdin", "koi set config")),
        "edit": Entry("Open a config file in $VISUAL/$EDITOR; it is saved only when it is valid.",
                      "koi.commands.config_cmd:edit_config", args=_edit_config, in_kai=False,
                      instead="koi set config KEY VALUE (not for secrets)", examples=("koi edit config", "koi edit config global")),
    }),
    Thing("workflow", "workflow", "The stages a ticket goes through", verbs={
        "get": Entry("The stages and whether they are valid; -o yaml is the full text, ready for koi set workflow --from -.",
                     "koi.commands.workflow_cmd:get_workflow", args=output.add_option,
                     examples=("koi get workflow", "koi get workflow -o yaml")),
        "set": Entry("Switch to a preset, replace the workflow with a file, or change one stage. Only a valid workflow is saved, and "
                     "the steps before and after are printed. Removing a stage that tickets sit in needs --move-to STAGE; "
                     "nothing changes while an agent works on one of those tickets. Comments inside the workflow block are lost.",
                     "koi.commands.workflow_cmd:set_workflow", args=_set_workflow,
                     examples=("koi set workflow design --dry-run", "koi set workflow --from wf.yaml",
                               "koi set workflow --stage review tool=codex", "koi set workflow --stage in_progress mcp=docs,web")),
        "edit": Entry("Open the workflow in $VISUAL/$EDITOR; it is saved only when it is valid.",
                      "koi.commands.workflow_cmd:edit_workflow", args=_move_to, in_kai=False, instead="koi set workflow --from -",
                      examples=("koi edit workflow", "koi edit workflow --move-to in_progress")),
    }),
    Thing("role", "roles", "The prompts of the agents", verbs={
        "get": Entry("Every role with its source; with NAME the prompt in use, ready for koi set role NAME --from -.",
                     "koi.commands.role_cmd:get_roles", args=_named("print the prompt of this role"),
                     examples=("koi get roles", "koi get role reviewer")),
        "describe": Entry("Where the prompt of a role comes from, who uses it and how it differs from the built-in.",
                          "koi.commands.role_cmd:describe_role", args=_named("a name from koi get roles", None, required=True),
                          examples=("koi describe role reviewer",)),
        "set": Entry("Replace the prompt of a role in this project, go back to the built-in one, or choose the skills its runs get.",
                     "koi.commands.role_cmd:set_role", args=_set_role,
                     examples=("koi set role reviewer --from reviewer.md", "koi set role reviewer --default",
                               "koi set role builder skills=my-skill,other", "koi set role builder skills= -p demo")),
        "edit": Entry("Open the prompt in $VISUAL/$EDITOR: a copy of the built-in for this project, or a new custom role.",
                      "koi.commands.role_cmd:edit_role", args=_named("a role; a new name makes a custom role", None, required=True),
                      in_kai=False, instead="koi set role NAME --from -", examples=("koi edit role reviewer",)),
        "delete": Entry("Delete a custom role; its text is lost. A built-in role goes back with koi set role NAME --default.",
                        "koi.commands.role_cmd:delete_role", args=_delete_role, examples=("koi delete role my-tester -y",)),
    }),
    Thing("rule", "rules", "House rules every change must follow", verbs={
        "get": Entry("The project's house rules.", "koi.commands.rule_cmd:get_rules", args=_named("only this one"),
                     examples=("koi get rules", "koi get rules -o yaml")),
        "create": Entry("Add a rule (at most 20).", "koi.commands.rule_cmd:create_rule", args=_rule_text,
                        examples=('koi create rule one-text-builder "One function builds each user-facing text."',)),
        "set": Entry("Change the text of a rule.", "koi.commands.rule_cmd:set_rule", args=_rule_text,
                     examples=('koi set rule one-text-builder "One function builds each text a person reads."',)),
        "edit": Entry("Open the text of a rule in $VISUAL/$EDITOR.", "koi.commands.rule_cmd:edit_rule", in_kai=False,
                      instead='koi set rule NAME "TEXT"', args=_named("a name from koi get rules", None, required=True),
                      examples=("koi edit rule one-text-builder",)),
        "delete": Entry("Remove a rule.", "koi.commands.rule_cmd:delete_rule",
                        args=_named("a name from koi get rules", None, required=True), examples=("koi delete rule one-text-builder",)),
    }),
    Thing("skill", "skills", "Skills: the folders with a SKILL.md that a role's runs get", verbs={
        "get": Entry("Every skill with the roles whose runs get it, how many recent runs got and opened it, and its size.",
                     "koi.skills_cli:get_skills", args=_named("only this one"),
                     examples=("koi get skills", "koi get skills -o json")),
        "describe": Entry("One skill: its roles, runs and files.", "koi.skills_cli:describe_skill",
                          args=_named("a name from koi get skills", None, required=True),
                          examples=("koi describe skill frontend-design",)),
    }),
    Thing("mcp", "mcp", "The MCP servers agents may use", verbs={
        "get": Entry("The servers: where each is defined, its last health result, stages and secrets (only whether they are "
                     "set).", "koi.mcp_get:get_mcp", args=_named("only this server"),
                     examples=("koi get mcp", "koi get mcp -o json")),
        "describe": Entry("Definition, stages, health and usage of the servers: calls, errors and estimated token cost per "
                          "server and tool.", "koi.mcp_get:describe_mcp", args=_describe_mcp,
                          examples=("koi describe mcp", "koi describe mcp --period month -o json")),
    }),
    Thing("device", "devices", "Phones and browsers paired with the dashboard", verbs={
        "get": Entry("The paired devices and when their access ends.", "koi.commands.device_cmd:get_devices",
                     args=output.add_option, examples=("koi get devices",)),
    }),
)
