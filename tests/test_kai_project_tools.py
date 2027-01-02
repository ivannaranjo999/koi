"""kAI proposes the project's own tools at setup: propose, ask, out of scope, no invented pins (T-669). No Docker."""
from koi.kai import home, setup


def _tools_step(text: str) -> str:
    return " ".join(text.split("- Project tools: ")[1].split("\n- ")[0].split())


def test_the_setup_prompt_proposes_and_asks_before_setting_a_project_tool():
    step = _tools_step(setup.PROMPT.read_text())
    assert step.startswith("only for a program the repository needs that the agent image lacks")
    assert "Show every line, ask, and only after the human's yes run the command" in step
    assert "`koi -p {{name}} set project-tool godot" in step
    assert "never invent one: leave the pin out and say so" in step
    assert "row PROJECT-TOOLS" in step


def test_the_setup_prompt_says_what_is_out_of_scope():
    step = _tools_step(setup.PROMPT.read_text())
    for word in ("a graphics card", "a licence login", "macOS or Windows", "On the local runner"):
        assert word in step


def test_the_brief_tells_kai_to_propose_project_tools_at_setup():
    text = home.BRIEF.read_text()
    assert "At setup, propose the" in text and "ask first" in text
