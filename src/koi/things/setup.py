"""The things a person sets up: projects, settings, the workflow, roles, house rules, skills, MCP servers, project tools and devices."""
from __future__ import annotations

import argparse
import textwrap
from pathlib import Path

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


def _get_role(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", nargs="?", metavar="NAME", help="the card of this role")
    how = s.add_mutually_exclusive_group()
    how.add_argument("--prompt", action="store_true", help="NAME: only the prompt text, as it is, for koi set role NAME --from -")
    output.add_option(how)


def _set_role(s: argparse.ArgumentParser) -> None:
    from koi.commands.role_cmd import KEYS

    s.add_argument("name", metavar="NAME", help="role name: letters, digits, - and _ (a new one makes a custom role)")
    s.add_argument("pairs", nargs="*", metavar="KEY=VALUE", help=_pairs_help(KEYS))
    s.add_argument("--from", dest="from_file", metavar="FILE", help="read the role's prompt from FILE (- = standard input)")
    s.add_argument("--default", action="store_true", help="delete the project's text, so the built-in prompt is used again")


def _delete_role(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", metavar="NAME", help="a custom role (koi get roles)")
    s.add_argument("-y", "--yes", action="store_true", help="don't ask")


def _create_project(s: argparse.ArgumentParser) -> None:
    from koi.commands.argsets import _args_changes, _args_tool

    s.add_argument("name", nargs="?", metavar="NAME", help="project name (with --repo default: the folder name)")
    s.add_argument("--repo", metavar="PATH", help="a git repository you already have")
    s.add_argument("--idea", help="new idea: what the builder makes first")
    s.add_argument("--restore", action="store_true", help="bring back a deleted project NAME whose data was kept")
    s.add_argument("--no-auto-merge", action="store_true", help="new idea: you merge instead of koi")
    s.add_argument("--auto-merge", action="store_true", help="--repo: koi merges by itself")
    s.add_argument("--verify", help="--repo: test command run on merged code before pushing")
    s.add_argument("--runner", choices=["docker", "local"], help="--repo: default docker if it is running, else local")
    s.add_argument("--branch", help="--repo: release branch name (default: detected)")
    _args_changes(s, "--repo: ")
    _args_tool(s)
    s.add_argument("-y", "--yes", action="store_true", help="don't ask, accept the detected defaults")


def _dry_run(s: argparse.ArgumentParser) -> None:
    s.add_argument("--dry-run", action="store_true", help="run every check and say what would go, delete nothing")


def _delete_project(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", metavar="NAME", help="a project (koi get projects)")
    s.add_argument("--purge", action="store_true",
                   help="delete its data for good: settings, .env file, board, brain, history, containers and agent image")
    _dry_run(s)
    s.add_argument("-y", "--yes", action="store_true", help="don't ask")


def _create_skill(s: argparse.ArgumentParser) -> None:
    s.add_argument("source", metavar="PATH|ADDRESS", help="one folder that holds SKILL.md, or its address on GitHub")
    s.add_argument("--force", action="store_true", help="replace a skill of yours with the same name")
    s.add_argument("-y", "--yes", action="store_true",
                   help="copy from GitHub without asking; needs the address with the commit that koi printed")


def _delete_skill(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", metavar="NAME", help="one of your own skills (koi get skills)")
    _dry_run(s)


def _mcp_options(s: argparse.ArgumentParser) -> None:
    """The definition of a server, for create and set."""
    s.add_argument("--transport", choices=["stdio", "http", "sse"], help="default stdio, or http with --url")
    s.add_argument("--command", help="the program of a stdio server")
    s.add_argument("--arg", action="append", help="one argument of the command (repeat; replaces the old list)")
    s.add_argument("--url", help="the url of an http/sse server")
    s.add_argument("--env", action="append", metavar="NAME=VALUE", help="plain environment value (repeat)")
    s.add_argument("--header", action="append", metavar="NAME=VALUE", help="plain header (http/sse; repeat)")
    s.add_argument("--secret-env", action="append", metavar="NAME", help="environment variable holding a secret (repeat)")
    s.add_argument("--secret-header", action="append", metavar="HEADER=NAME", help="header filled from the secret variable NAME (repeat)")
    s.add_argument("--secret-from-env", action="append", metavar="[NAME=]VAR",
                   help="read a secret's value from the environment variable VAR instead of asking")
    s.add_argument("--description", help="one line about the server")
    s.add_argument("--writes-outside-repo", action=argparse.BooleanOptionalAction, default=None,
                   help="the server can change things outside the repository (each stage needs a person's approval)")
    s.add_argument("--no-test", action="store_true", help="skip the health check afterwards")


def _create_mcp(s: argparse.ArgumentParser) -> None:
    s.add_argument("names", nargs="*", metavar="NAME", help="server name (--import: the servers to copy, asked for in a terminal)")
    _mcp_options(s)
    s.add_argument("--import", dest="do_import", action="store_true",
                   help="copy servers you pick from .mcp.json, ~/.claude.json, ~/.claude/settings.json or ~/.codex/config.toml "
                        "(added disabled and unassigned)")
    s.add_argument("--from", dest="from_file", metavar="FILE", type=Path,
                   help="--import: read only this file (.toml = Codex style, otherwise JSON with mcpServers)")
    s.add_argument("--store-secrets", action="store_true",
                   help="--import: copy secret values found in the source into the .env file without asking")


def _set_mcp(s: argparse.ArgumentParser) -> None:
    from koi.mcp_cli import SET_KEYS

    s.add_argument("name", nargs="?", metavar="NAME", help="a server defined at this level")
    s.add_argument("pairs", nargs="*", metavar="KEY=VALUE", help=_pairs_help(SET_KEYS))
    _mcp_options(s)


def _delete_mcp(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", nargs="?", metavar="NAME", help="a server defined at this level")
    _dry_run(s)


def _delete_device(s: argparse.ArgumentParser) -> None:
    s.add_argument("id", nargs="?", metavar="ID", help="its id in koi get devices")
    s.add_argument("--all", action="store_true", help="every device")
    _dry_run(s)


def _set_project_tool(s: argparse.ArgumentParser) -> None:
    s.add_argument("name", metavar="NAME", help="tool name: lower case letters, digits, . _ and -")
    s.add_argument("pairs", nargs="*", metavar="KEY=VALUE", help=_pairs_help({
        "install": "a shell line run as root in the image build (repeat for more lines; replaces the old ones)",
        "check": "a command that succeeds when the tool works", "note": "one line for agents (note= removes it)",
        "files": "a file or folder on this machine the install lines find in /koi-files (repeat for more; files= removes them)",
        "secrets": "the name of a secret in koi's .env files, for the install lines in /run/secrets/NAME (repeat; secrets= removes)"}))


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
        "create": Entry("Start a project: a new repository from an idea, or with --repo one you already have (short questions, "
                        "no kAI; koi init opens the chat instead). Asks for what is missing, in a terminal.",
                        "koi.commands.project_create:create_project", args=_create_project, in_kai=False,
                        examples=('koi create project habit-tracker --idea "A web app to track habits"',
                                  "koi create project --repo ~/src/shop", "koi create project shop --repo . --tool codex -y",
                                  "koi create project shop --restore")),
        "delete": Entry("Stop a project's agents and take it out of koi. Its settings, board, brain and history are kept "
                        "(bring them back with koi create project NAME --restore) unless you say --purge. Its repository "
                        "is never touched.", "koi.commands.project_delete:delete_project", args=_delete_project,
                        in_kai=False, examples=("koi delete project demo --dry-run", "koi delete project demo",
                                                "koi delete project demo --purge")),
    }),
    Thing("config", "config", "Settings: values, defaults and their origin", verbs={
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
        "get": Entry("Every role with its source; with NAME its source, stages, model, skills and whether it differs from "
                     "the built-in; --prompt: only the prompt, ready for koi set role NAME --from -.",
                     "koi.commands.role_cmd:get_roles", args=_get_role,
                     examples=("koi get roles", "koi get role reviewer", "koi get role reviewer --prompt")),
        "describe": Entry("The card of a role (koi get role NAME) and its full prompt.",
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
    Thing("skill", "skills", "Folders with a SKILL.md that agents get to read", verbs={
        "get": Entry("Every skill with the roles whose runs get it, how many recent runs got and opened it, and its size.",
                     "koi.skills_cli:get_skills", args=_named("only this one"),
                     examples=("koi get skills", "koi get skills -o json")),
        "describe": Entry("One skill: its roles, runs and files.", "koi.skills_cli:describe_skill",
                          args=_named("a name from koi get skills", None, required=True),
                          examples=("koi describe skill frontend-design",)),
        "create": Entry("Copy a folder with a SKILL.md into your skills. For one on GitHub koi shows its text, licence, files and "
                        "scripts, asks, and keeps the commit. Then give it to a role: koi set role ROLE skills=NAME.",
                        "koi.skills_add:create_skill", args=_create_skill,
                        examples=("koi create skill ~/src/my-skill",
                                  "koi create skill https://github.com/OWNER/REPO/tree/main/skills/my-skill")),
        "delete": Entry("Delete one of your own skills (refused while a role or stage still uses it).",
                        "koi.skills_cli:delete_skill", args=_delete_skill,
                        examples=("koi delete skill my-skill", "koi delete skill my-skill --dry-run")),
    }),
    Thing("mcp", "mcp", "The MCP servers agents may use", verbs={
        "get": Entry("The servers: where each is defined, its last health result, stages and secrets (only whether they are "
                     "set).", "koi.mcp_get:get_mcp", args=_named("only this server"),
                     examples=("koi get mcp", "koi get mcp -o json")),
        "describe": Entry("Definition, stages, health and usage of the servers: calls, errors and estimated token cost per "
                          "server and tool.", "koi.mcp_get:describe_mcp", args=_describe_mcp,
                          examples=("koi describe mcp", "koi describe mcp --period month -o json")),
        "create": Entry("Define a server, machine-wide or with -p NAME in that project, or copy servers with --import. Secret "
                        "values are asked for with a hidden prompt (or --secret-from-env), stored only in secrets.env or "
                        "projects/<n>.env (mode 600) and never shown. Stages get it with koi set workflow --stage ID mcp=A,B.",
                        "koi.mcp_cli:create_mcp", args=_create_mcp,
                        examples=("koi create mcp docs --url https://x.example/mcp --secret-header Authorization=DOCS_TOKEN",
                                  "koi create mcp files --command npx --arg=-y --arg my-server -p demo", "koi create mcp --import")),
        "set": Entry("Change a server where it is defined (-p NAME: in that project), or switch it on and off.",
                     "koi.mcp_cli:set_mcp", args=_set_mcp,
                     examples=("koi set mcp docs --url https://y.example/mcp", "koi set mcp docs enabled=false -p demo")),
        "edit": Entry("Open a server's own definition as YAML in $VISUAL/$EDITOR; it is saved only when it is valid. Secret "
                      "values are never shown.", "koi.mcp_edit:edit_mcp", in_kai=False, instead="koi set mcp NAME ...",
                      args=_named("a server defined at this level", None, required=True), examples=("koi edit mcp docs -p demo",)),
        "delete": Entry("Delete a server's definition (refused while a stage uses it). Secret values stay in the .env files.",
                        "koi.mcp_cli:delete_mcp", args=_delete_mcp,
                        examples=("koi delete mcp docs", "koi delete mcp docs -p demo --dry-run")),
        "run": Entry("Start a server (or every enabled one) and ask for its tools, without any AI call; koi keeps the result.",
                     "koi.mcp_health_cli:run_mcp", args=_named("only this server", None), in_kai=False,
                     instead="koi get mcp shows the last result", examples=("koi run mcp", "koi run mcp docs -p demo")),
    }),
    Thing("project-tool", "project-tools", "Tools the agents' image should have", cannot={
        "create": "a project tool is declared with: koi set project-tool NAME install=... check=...",
        "edit": "a project tool is changed with: koi set project-tool NAME KEY=VALUE"}, verbs={
        "get": Entry("The project tools this project declares.", "koi.commands.project_tool_cmd:get_project_tools",
                     args=_named("only this one"), examples=("koi get project-tools", "koi get project-tools -o json")),
        "describe": Entry("One project tool: its install lines, check command and note.",
                          "koi.commands.project_tool_cmd:describe_project_tool",
                          args=_named("a name from koi get project-tools", None, required=True),
                          examples=("koi describe project-tool jq",)),
        "set": Entry("Declare a tool the project needs, or change it. Any tool can be declared; a new one needs install and "
                     "check. Each install line runs on its own, as root, when koi builds the image after your yes (koi approve "
                     "PROJECT-TOOLS), so never put a secret in them: name it with secrets=. Your own files come with files=. System "
                     "packages and downloads with a checksum are plain lines. Out of scope: tools that need a graphics card, "
                     "a licence login, macOS or Windows.", "koi.commands.project_tool_cmd:set_project_tool",
                     args=_set_project_tool,
                     examples=('koi set project-tool jq "install=apt-get update && apt-get install -y jq" "check=jq --version"',
                               'koi set project-tool mytool "install=curl -fsSLo /usr/local/bin/mytool https://example.com/mytool" '
                               "'install=echo \"<sha256>  /usr/local/bin/mytool\" | sha256sum -c' "
                               '"install=chmod +x /usr/local/bin/mytool" "check=mytool --version"',
                               'koi set project-tool inhouse files=~/tools/inhouse "install=sh /koi-files/inhouse/install.sh" "check=inhouse --version"',
                               'koi set project-tool jq "note=Use jq to read JSON"')),
        "delete": Entry("Remove a project tool from the project's file.",
                        "koi.commands.project_tool_cmd:delete_project_tool",
                        args=_named("a name from koi get project-tools", None, required=True),
                        examples=("koi delete project-tool jq",)),
    }),
    Thing("device", "devices", "Phones and browsers paired with the dashboard", verbs={
        "get": Entry("The paired devices and when their access ends.", "koi.commands.device_cmd:get_devices",
                     args=output.add_option, examples=("koi get devices",)),
        "create": Entry("Print a one-time code (valid 5 minutes) and the address to enter it on the phone. Needs koi dash --lan.",
                        "koi.commands.device_cmd:create_device", in_kai=False, examples=("koi create device",)),
        "delete": Entry("Sign a paired device out, or all of them.", "koi.commands.device_cmd:delete_device",
                        args=_delete_device, in_kai=False,
                        examples=("koi delete device ID", "koi delete device --all --dry-run")),
    }),
)
