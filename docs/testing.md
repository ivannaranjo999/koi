# Testing

`python3 -m pytest -q` runs the suite. It needs no account, no Docker and no network.

## End-to-end tool tests

`tests/test_codex_e2e.py` runs real ticket stages on `tool: codex` and through `fallback_tool: codex`: the engine,
the local runner and the generated `run.sh`, with `tests/fixtures/fake_codex/codex` standing in for the Codex CLI.
It is part of the default suite.

`tests/test_codex_docker_e2e.py` does the same in agent containers. It is skipped unless you ask for it on a host
with Docker (the image build downloads packages):

```sh
KOI_DOCKER_TESTS=1 python3 -m pytest -q -m docker
```

It builds the agent image with `--tools claude,codex`, adds a layer that puts the fake in front of the real CLI, and
removes both images afterwards.
