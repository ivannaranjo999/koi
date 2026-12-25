import pytest



def test_cheap_defaults_and_overrides():
    from koi import config as c
    assert c.DEFAULT_ROLES["programmer"].max_turns == 30 and c.DEFAULT_ROLES["uiux"].max_turns == 30
    assert c.DEFAULT_ROLES["reviewer"].max_turns == 25 and c.DEFAULT_ROLES["tester"].max_turns == 15
    assert c.DEFAULT_ROLES["planner"].max_turns == 40 and c.DEFAULT_ROLES["resolver"].max_turns == 30
    r = c._default_routing()
    assert r["programmer"]["large"] == r["uiux"]["large"] == "medium" and r["planner"]["large"] == "large"
    m = c._build_models({})
    assert m.escalate_after == 2
    assert c._build_models({"escalate_after": 1}).escalate_after == 1
    assert c._build_models({"routing": {"programmer": {"large": "large"}}}).routing["programmer"]["large"] == "large"
    import pytest
    with pytest.raises(ValueError):
        c._build_models({"escalate_after": 0})


def _load_yaml(tmp_path, extra=""):
    from koi import config as c
    p = tmp_path / "p.yaml"
    p.write_text(f"project:\n  name: wf\n  repo: {tmp_path}\n{extra}")
    return c.load(p, with_secrets=False)


def test_workflow_key_absent_gives_default(tmp_path):
    from koi.workflow import default_workflow
    assert _load_yaml(tmp_path).workflow.ids == default_workflow().ids


def test_workflow_preset_and_list(tmp_path):
    assert _load_yaml(tmp_path, "workflow: solo\n").workflow.ids == ["backlog", "in_progress", "done"]
    cfg = _load_yaml(tmp_path, "workflow:\n  - {id: a, roles: [planner]}\n  - {id: done, kind: automatic}\n")
    assert cfg.workflow.ids == ["a", "done"]


def test_invalid_workflow_lists_errors(tmp_path):
    import pytest
    with pytest.raises(ValueError, match="invalid workflow.*no end stage|invalid workflow.*end stage"):
        _load_yaml(tmp_path, "workflow:\n  - {id: a, roles: [planner], on_pass: a}\n")
    with pytest.raises(ValueError, match="unknown workflow preset"):
        _load_yaml(tmp_path, "workflow: nope\n")


def test_tool_defaults_to_claude_and_old_files_still_load(tmp_path):
    assert _load_yaml(tmp_path).tool == "claude"
    assert _load_yaml(tmp_path, "tool: null\n").tool == "claude"


def test_project_tool_is_read_when_registered(tmp_path, fake_tool):
    assert _load_yaml(tmp_path, "tool: fake\n").tool == "fake"


def test_unknown_project_tool_fails_the_load(tmp_path):
    with pytest.raises(ValueError, match="tool must be one of claude"):
        _load_yaml(tmp_path, "tool: nope\n")
    with pytest.raises(ValueError, match="tool must be one of"):
        _load_yaml(tmp_path, "tool: [claude]\n")


def test_template_has_the_tool_key(tmp_path):
    from koi import config as c
    text = c.TEMPLATE.format(name="p", repo=tmp_path, billing="subscription", runner="docker", release_branch="main",
                             work_branch="main", auto_merge="false", verify="null")
    p = tmp_path / "p.yaml"
    p.write_text(text)
    assert c.load(p, with_secrets=False).tool == "claude"


def _global(text):
    from koi import paths
    paths.global_config().parent.mkdir(parents=True, exist_ok=True)
    paths.global_config().write_text(text)


def test_project_beats_machine_default_beats_builtin(tmp_path):
    from koi import config as c
    assert _load_yaml(tmp_path).limits.max_attempts == c.LimitsConfig().max_attempts  # built-in
    _global("defaults:\n  billing: {max_parallel: 3}\n  limits: {max_attempts: 7}\n  git: {push: true}\n"
            "  roles:\n    programmer: {max_parallel: 4}\n")
    cfg = _load_yaml(tmp_path)  # machine default
    assert (cfg.billing.max_parallel, cfg.limits.max_attempts, cfg.git.push) == (3, 7, True)
    assert cfg.roles["programmer"].max_parallel == 4
    assert cfg.roles["programmer"].model == c.DEFAULT_ROLES["programmer"].model  # other leaves untouched
    cfg = _load_yaml(tmp_path, "billing: {max_parallel: 1}\nlimits: {max_attempts: 2}\ngit: {push: false}\n"
                               "roles:\n  programmer: {max_parallel: 2}\n")  # project wins
    assert (cfg.billing.max_parallel, cfg.limits.max_attempts, cfg.git.push) == (1, 2, False)
    assert cfg.roles["programmer"].max_parallel == 2


def test_old_global_max_parallel_is_a_per_project_default_not_a_total(tmp_path):
    _global("max_parallel: 2\n")
    from koi import config as c
    assert c.load_global().max_agents_total is None
    assert _load_yaml(tmp_path).billing.max_parallel == 2
    assert _load_yaml(tmp_path, "billing: {max_parallel: 3}\n").billing.max_parallel == 3
    _global("max_parallel: 2\ndefaults:\n  billing: {max_parallel: 5}\n")
    assert _load_yaml(tmp_path).billing.max_parallel == 5  # explicit default wins


def test_deep_merge_replaces_scalars_and_lists_and_keeps_inputs():
    from koi import config as c
    base = {"a": {"x": 1, "l": [1]}, "b": 1}
    out = c.deep_merge(base, {"a": {"l": [2], "y": 2}})
    assert out == {"a": {"x": 1, "l": [2], "y": 2}, "b": 1} and base["a"]["l"] == [1]


def test_fallback_defaults_and_validation(tmp_path):
    c = _load_yaml(tmp_path)
    assert (c.fallback_tool, c.fallback_stages, c.fallback_max_complexity) == ("", [], "small")
    c = _load_yaml(tmp_path, "fallback_tool: codex\nfallback_stages: [in_progress]\nfallback_max_complexity: medium\n")
    assert (c.fallback_tool, c.fallback_stages, c.fallback_max_complexity) == ("codex", ["in_progress"], "medium")
    with pytest.raises(ValueError, match="fallback_tool must be empty or one of claude"):
        _load_yaml(tmp_path, "fallback_tool: nope\n")
    with pytest.raises(ValueError, match="fallback_max_complexity"):
        _load_yaml(tmp_path, "fallback_max_complexity: huge\n")
    with pytest.raises(ValueError, match="fallback_stages"):
        _load_yaml(tmp_path, "fallback_stages: x\n")


def test_code_section_defaults_and_override(tmp_path):
    from koi.config import CodeConfig
    c = _load_yaml(tmp_path)  # no `code:` section still loads
    assert (c.code.max_file_lines, c.code.max_test_file_lines) == (400, 800)
    assert c.code.size_exclude == CodeConfig().size_exclude and "*.lock" in c.code.size_exclude
    c = _load_yaml(tmp_path, "code:\n  max_file_lines: 300\n")
    assert (c.code.max_file_lines, c.code.max_test_file_lines) == (300, 800)


def test_sweep_and_solo_on_by_default(tmp_path):
    from koi.config import LaneConfig, SweepConfig
    assert SweepConfig().enabled is True and LaneConfig().solo is True
    c = _load_yaml(tmp_path)
    assert c.sweep.enabled is True and c.lane.solo is True


def test_sweep_and_solo_explicit_false_wins(tmp_path):
    c = _load_yaml(tmp_path, "sweep:\n  enabled: false\nlane:\n  solo: false\n")
    assert c.sweep.enabled is False and c.lane.solo is False


def test_sweep_and_solo_global_default_and_project_override(tmp_path):
    from koi import paths
    g = paths.global_config()
    g.parent.mkdir(parents=True, exist_ok=True)
    g.write_text("defaults:\n  sweep:\n    enabled: false\n  lane:\n    solo: false\n")
    p = tmp_path / "wf.yaml"
    p.write_text(f"project:\n  name: wf\n  repo: {tmp_path}\n")
    from koi import config as c
    one = c.load(p, with_secrets=False)
    assert one.sweep.enabled is False and one.lane.solo is False
    p.write_text(f"project:\n  name: wf\n  repo: {tmp_path}\nsweep:\n  enabled: true\n")
    two = c.load(p, with_secrets=False)
    assert two.sweep.enabled is True and two.lane.solo is False


def test_template_has_commented_sweep_and_lane():
    import yaml
    from koi import config as c
    text = c.TEMPLATE.format(name="x", repo="/r", billing="subscription", runner="local", release_branch="main", work_branch="main", auto_merge="false", verify="null")
    assert "# sweep:" in text and "#   solo: false" in text
    d = yaml.safe_load(text)
    assert "sweep" not in d and "lane" not in d


def test_proof_section_loads(tmp_path):
    cfg = _load_yaml(tmp_path, "proof: {mode: warn, run_command: 'koi --help'}\n")
    assert (cfg.proof.mode, cfg.proof.run_command, cfg.proof.url) == ("warn", "koi --help", "")


def test_proof_default_is_require(tmp_path):
    assert _load_yaml(tmp_path).proof.mode == "require"


def test_proof_bad_mode_raises(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        _load_yaml(tmp_path, "proof: {mode: sometimes}\n")


def test_unquoted_off_loads_as_off(tmp_path):
    import pytest
    assert _load_yaml(tmp_path, "proof:\n  mode: off\n").proof.mode == "off"
    assert _load_yaml(tmp_path, "proof:\n  mode: 'off'\n").proof.mode == "off"
    assert _load_yaml(tmp_path, "issues:\n  mode: off\n").issues.mode == "off"
    with pytest.raises(ValueError):
        _load_yaml(tmp_path, "proof:\n  mode: on\n")


def test_architecture_review_is_on_without_the_key_and_can_be_turned_off(tmp_path):
    assert _load_yaml(tmp_path, "tool: claude\n").architecture_review.enabled is True
    assert _load_yaml(tmp_path, "architecture_review: {enabled: false}\n").architecture_review.enabled is False
