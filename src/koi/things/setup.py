"""The things a person sets up: projects, settings, the workflow, roles, house rules, skills, MCP servers and devices."""
from __future__ import annotations

import argparse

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
    }),
    Thing("workflow", "workflow", "The stages a ticket goes through", verbs={
        "get": Entry("The stages and whether they are valid; -o yaml is the full text, ready for koi workflow set --from -.",
                     "koi.commands.workflow_cmd:get_workflow", args=output.add_option,
                     examples=("koi get workflow", "koi get workflow -o yaml")),
    }),
    Thing("role", "roles", "The prompts of the agents", verbs={
        "get": Entry("Every role with its source; with NAME the prompt in use, ready for koi role set NAME --from -.",
                     "koi.commands.role_cmd:get_roles", args=_named("print the prompt of this role"),
                     examples=("koi get roles", "koi get role reviewer")),
        "describe": Entry("Where the prompt of a role comes from, who uses it and how it differs from the built-in.",
                          "koi.commands.role_cmd:describe_role", args=_named("a name from koi get roles", None, required=True),
                          examples=("koi describe role reviewer",)),
    }),
    Thing("rule", "rules", "House rules every change must follow", verbs={
        "get": Entry("The project's house rules.", "koi.commands.rule_cmd:get_rules", args=_named("only this one"),
                     examples=("koi get rules", "koi get rules -o yaml")),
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
