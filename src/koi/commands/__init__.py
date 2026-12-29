"""koi command handlers, one module per command group.

- daemon: init, up, down, dash, service, project, status
- tickets: idea, ls, show, why, edit, retry, pause, resume; todo_cmd: todo
- reports: usage, cost, models, digest and release for `koi get|describe`, release, system brain, logs
- job_cmd: jobs for `koi get|describe`, `koi job run`
- maintenance: smoke, doctor, update, system ci-check, image and uninstall
- config_cmd: config; role_cmd: role; workflow_cmd: workflow, mcp, skill
- parser: the argparse tree (`_build_parser`, `_hint_for`)

Handlers reach the helpers that stay in koi.cli (_cfg, _pid_alive, ...) as
`cli.<name>` at call time, so tests can patch them on koi.cli.
"""
