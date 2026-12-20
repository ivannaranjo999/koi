"""koi command handlers, one module per command group.

- daemon: init, up, down, dash, service, project, status
- tickets: goal/idea, new, show, why, queue, done/retry/move, pause, resume, actions
- reports: usage, cost, digest, issues, jobs, models, release, brain, logs
- maintenance: smoke, doctor, ci-check, image, update, uninstall
- config_cmd: config; role_cmd: role; workflow_cmd: workflow, mcp, skills
- parser: the argparse tree (`_build_parser`, `_hint_for`)

Handlers reach the helpers that stay in koi.cli (_cfg, _pid_alive, ...) as
`cli.<name>` at call time, so tests can patch them on koi.cli.
"""
