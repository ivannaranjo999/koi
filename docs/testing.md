# Testing

`python3 -m pytest -q` runs the suite. It needs no account, no Docker and no network.

## Output guard

`tests/test_glance_output.py` runs the status commands on the big sample project of `tests/glance_sample.py` and fails
on lines that are too wide or a reason shown twice; the rules are in [glance.md](glance.md#for-contributors).

## End-to-end tool tests

`tests/test_codex_e2e.py` runs real ticket stages on `tool: codex` and through `fallback_tool: codex`: the engine,
the local runner and the generated `run.sh`, with `tests/fixtures/fake_codex/codex` standing in for the Codex CLI.
It is part of the default suite. `tests/test_copilot_e2e.py` does the same for `copilot` with `tests/fixtures/fake_copilot/copilot`,
and `tests/test_gemini_e2e.py` for `gemini` with `tests/fixtures/fake_gemini/gemini`.

`tests/test_first_run_e2e.py` plays a newcomer whose machine has only codex or only claude: `install.sh`, `koi init`,
`koi doctor`, `koi idea` and the real engine until the ticket is done, plus the first steps with a model of your own.
Its machine (empty HOME, a PATH with one fake CLI) is in `tests/first_run_helpers.py`. The fakes `fake_codex/codex` and
`fake_claude/claude` (and `fake_copilot/copilot`, `fake_gemini/gemini`) share the work of each role in `tests/fixtures/fake_agent.py`.

`tests/test_codex_docker_e2e.py` does the same in agent containers. It is skipped unless you ask for it on a host
with Docker (the image build downloads packages):

```sh
KOI_DOCKER_TESTS=1 python3 -m pytest -q -m docker
```

It builds the agent image with `--tools claude,codex`, adds a layer that puts the fake in front of the real CLI, and
removes both images afterwards.
