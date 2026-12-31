"""The "Existing project: small changes only" section of the prompts (T-635)."""
import pytest

from koi import prompts, small_changes
from conftest import git, make_repo, settle
from engine_helpers import happy_agent, make_engine, run_until_quiet
from test_conflicts import _replace, _scenario, resolving_agent

SAMPLES = {
    "bare": ({"main.c": "x"}, (), (), ()),
    "perl": ({"HISTORY.txt": "1.0", "t/basic.t": "ok", "t/lib/Helper.pm": "1", "lib/history.py": "",
              "src/news.md": "a page"}, ("HISTORY.txt",), ("t/",), ()),
    "own_format": ({"CHANGELOG.md": "v2 - x", "tests/test_a.py": "", "docs/use.md": "u", "README.md": "r",
                    "sub/README.md": "s", "app_test.go": ""},
                   ("CHANGELOG.md",), ("tests/", "app_test.go"), ("docs/", "README.md")),
}


def _sample(tmp_path, files):
    (tmp_path / "sample").mkdir()
    repo = make_repo(tmp_path / "sample")
    git("rm", "-qr", ".", cwd=repo)
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git("add", "-A", cwd=repo)
    git("commit", "-qm", "sample", cwd=repo)
    return repo


@pytest.mark.parametrize("name", SAMPLES)
def test_facts_of_sample_repositories(tmp_path, name):
    files, changelog, tests, docs = SAMPLES[name]
    repo = _sample(tmp_path, files)
    for rev in (None, "HEAD"):
        found = small_changes.facts(repo, rev)
        assert (found.changelog, sorted(found.tests), found.docs) == (changelog, sorted(tests), docs)


def test_fragment_folder_counts_as_changelog(tmp_path):
    repo = _sample(tmp_path, {"changelog.d/1.fix": "x", "a.py": ""})
    assert small_changes.facts(repo).changelog == ("changelog.d/",)


def test_what_the_ticket_added_does_not_count(tmp_path):
    repo = _sample(tmp_path, {"a.py": ""})
    (repo / "CHANGELOG.md").write_text("new")
    git("add", "-A", cwd=repo)
    git("commit", "-qm", "ticket", cwd=repo)
    assert small_changes.facts(repo, "HEAD~1").changelog == ()


def test_block_names_the_facts():
    block = small_changes.prompt_block(small_changes.Facts(), "builder")
    assert block.startswith(small_changes.TITLE)
    assert "add no line and do not create one" in block and "set up none" in block and "write none" in block
    assert "As the reviewer" not in block
    full = small_changes.Facts(("HISTORY.txt",), ("t/",), ("a", "b", "c", "d", "e"))
    block = small_changes.prompt_block(full, "reviewer")
    assert "`HISTORY.txt`: add to it in its own format" in block and "`t/`" in block and "and 1 more" in block
    assert "A change larger than the ticket needs is a reason to request changes" in block


def test_block_of_the_resolver_and_of_unreadable_files():
    block = small_changes.prompt_block(small_changes.Facts(), "resolver")
    assert "smallest change" in block and "Changelog" not in block
    assert "create none" in small_changes.prompt_block(None, "builder")


def test_no_section_for_a_normal_project(cfg, tmp_path):
    events = []
    assert small_changes.for_run(cfg, cfg.repo, "builder", "HEAD", lambda *a: events.append(a)) == ""
    cfg.code.small_changes = True
    assert small_changes.for_run(cfg, tmp_path, "builder", "HEAD", lambda *a: events.append(a))
    assert events[0][0] == "stage_context_error"


def test_prompts_without_the_section_are_unchanged():
    args = ("builder", "T-1", "/r", [], False, "b", False)
    assert prompts.user_prompt(*args, small_changes="") == prompts.user_prompt(*args)
    merge = ("T-1", "/r", ["a.py"], None)
    assert prompts.resolver_prompt(*merge, small_changes="") == prompts.resolver_prompt(*merge)
    assert "## Block\n" in prompts.user_prompt(*args, small_changes="## Block\n")
    assert "## Block\n" in prompts.resolver_prompt(*merge, small_changes="## Block\n")


@pytest.mark.parametrize("role", ["builder", "uiux", "reviewer"])
def test_roles_point_to_the_section(role):
    text = prompts.system_prompt(role)
    assert '"Existing project: small changes only", it wins' in text
    assert "small-changes section" in text
    assert "small-changes section" in prompts.system_prompt(["reviewer", "diffreview"]).split("diff review")[1]


def _run_prompts(cfg, small, ask_followups=False):
    """ctx/prompt.md of each role in one FakeRunner pass."""
    cfg.code.small_changes = small
    prompts_seen = {}

    def agent(role, spec):
        prompts_seen[role] = (spec.workdir / "ctx" / "prompt.md").read_text()
        happy_agent(role, spec)

    engine = make_engine(cfg, agent)
    engine.board.create("Fix it", "do it", status="planned")
    run_until_quiet(engine)
    return prompts_seen


@pytest.mark.parametrize("small", [True, False])
def test_runs_get_the_section_only_in_an_existing_project(cfg, small):
    seen = _run_prompts(cfg, small)
    assert set(seen) == {"builder", "reviewer"}
    for role, text in seen.items():
        assert (small_changes.TITLE in text) == small, role
    # the builder's own new files do not count: the reviewer sees the facts of the base
    assert ("koi found none: add no line" in seen["reviewer"]) == small
    assert ("`followups`" in seen["reviewer"]) != small


def test_the_resolver_gets_the_section(cfg, tmp_path):
    cfg.code.small_changes = True
    seen = []
    resolve = resolving_agent()

    def agent(role, spec):
        if role == "resolver":
            seen.append((spec.workdir / "ctx" / "prompt.md").read_text())
        resolve(role, spec)

    engine, ticket, _ = _scenario(cfg, tmp_path, agent, {"app.py": _replace(1, "base\n")},
                                  {"app.py": _replace(1, "feature\n")})
    engine.merge(ticket)
    settle(engine)
    assert small_changes.TITLE in seen[0]
