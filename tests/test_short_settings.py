"""The short settings page and config template: a new project gets the same effective values as with the long
template, every setting has one line, and no text names a removed setting."""

import re
from pathlib import Path

import pytest

from koi import config, config_template, projects, removed_rows, settings_page, settings_registry
from koi.views.config import _init_keys
from tests import old_template

ROOT = Path(__file__).parents[1]


def _old(tmp_path, **values) -> config.Config:
    path = tmp_path / "old.yaml"
    path.write_text(old_template.TEMPLATE.format(**values))
    return config.load(path, with_secrets=False)


@pytest.mark.parametrize("billing,runner,auto_merge,verify,work", [
    ("subscription", "docker", False, None, "koi/dev"), ("api", "local", True, "make test", "main")])
def test_a_new_project_has_the_same_values_as_with_the_long_template(repo, tmp_path, billing, runner, auto_merge,
                                                                     verify, work):
    projects.init_project(repo, "demo", billing=billing, runner=runner, auto_merge=auto_merge, verify=verify,
                          work_branch=work)
    new = config.load("demo", with_secrets=False)
    old = _old(tmp_path, name="demo", repo=str(repo.resolve()), billing=billing, runner=runner, release_branch="main",
               work_branch=work, auto_merge=str(auto_merge).lower(), verify=f'"{verify}"' if verify else "null")
    old.name = new.name
    assert new == old


def test_a_local_ai_project_gets_its_local_section(repo):
    projects.init_project(repo, "demo", tool="local-ai", local={"model": "qwen", "base_url": "http://box/v1"})
    cfg = config.load("demo", with_secrets=False)
    assert (cfg.tool, cfg.local.model, cfg.local.base_url) == ("local-ai", "qwen", "http://box/v1")


def test_keys_of_older_project_files_still_count_as_written_by_init():
    import yaml

    old = yaml.safe_load(old_template.TEMPLATE.format(
        name="p", repo="/r", billing="api", runner="local", release_branch="main", work_branch="main",
        auto_merge="false", verify="null"))
    written = {f"{section}.{key}" for section, values in old.items() if isinstance(values, dict) for key in values}
    assert written <= _init_keys()


def test_every_setting_is_on_the_page_once():
    wanted = {s.family or s.key for s in settings_registry.REGISTRY.values()}
    listed = [key for rows in settings_page.GROUPS.values() for key in rows]
    assert sorted(listed) == sorted(wanted), "add the setting to settings_page.GROUPS"
    page = (ROOT / "docs" / "settings.md").read_text()
    assert len(page.splitlines()) < 149, "half of what it was; move long text to another page"


def _texts():
    for path in [ROOT / "README.md", ROOT / "DESIGN.md", *ROOT.glob("docs/*.md"), *ROOT.glob("src/koi/**/*.md")]:
        if "docs" not in path.relative_to(ROOT).parts[:-1][1:]:  # src/koi/docs is a link to docs/
            yield str(path.relative_to(ROOT)), path.read_text()
    for s in settings_registry.REGISTRY.values():
        yield f"help of {s.key}", s.help
    yield "config template", config_template.TEMPLATE
    yield "settings table", settings_page.markdown()


def test_no_text_names_a_removed_setting():
    keys = [r.key for r in (*removed_rows.PROJECT, *removed_rows.MACHINE)]
    patterns = [re.compile(r"(?<![\w.])" + re.escape(k).replace(r"\*", r"(?:<\w+>|[\w-]+)") + r"(?!\w|\.\w)")
                for k in keys if "." in k or "_" in k]
    found = [f"{name}:{n}: {line.strip()[:120]}" for name, text in _texts()
             for n, line in enumerate(text.splitlines(), 1)
             if any(p.search(line) for p in patterns)
             and not re.search(r"\b(removed|gone)\b", line)]  # a line may say that a setting is gone
    assert not found, "\n".join(found)
