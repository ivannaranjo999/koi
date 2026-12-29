"""User-facing text names Claude only where it means Claude itself (T-433)."""

import pytest

from koi import cli, settings_schema
from koi.commands.cli_help import top_help
from koi.executors.credentials import login_help


def test_help_tagline_is_tool_neutral():
    parser = cli._build_parser()
    for text in (parser.format_help(), parser.description, top_help()):
        assert "Claude Code agents" not in text
    assert "AI coding agents" in parser.description


def test_models_group_help_does_not_name_claude():
    assert "Claude" not in settings_schema.GROUPS["models"]


@pytest.mark.parametrize("tool, mode, who, fix", [
    ("claude", "subscription", "Claude", "CLAUDE_CODE_OAUTH_TOKEN (run `claude setup-token`) to F"),
    ("claude", "api", "Claude", "ANTHROPIC_API_KEY to F"),
    ("codex", "subscription", "the agent tool (codex)", "OPENAI_API_KEY (or run `codex login`) to F"),
    ("copilot", "subscription", "the agent tool (copilot)", "COPILOT_GITHUB_TOKEN (a fine-grained GitHub token"),
    ("gemini", "subscription", "the agent tool (gemini)", "GEMINI_API_KEY (or run `gemini` once"),
    ("local-ai", "subscription", "the agent tool (local-ai)", "Check the login of local-ai"),
])
def test_login_help_names_the_runs_tool(tool, mode, who, fix):
    name, text = login_help(tool, mode, "F")
    assert name == who and fix in text
