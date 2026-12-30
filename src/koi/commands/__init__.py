"""koi command handlers, one module per command group.

- daemon: init, up, down, dash, `koi get|create|delete service`, project, status
- tickets: idea, ls, show, why, edit, retry, pause, resume; todo_cmd: todo
- reports: usage, cost, models, digest and release for `koi get|describe`, release, `koi run brain`, logs
- job_cmd: jobs for `koi get|describe`, `koi run job`
- maintenance: smoke, doctor, update, uninstall, `koi run ci-check`, `koi run image`; first_tool_cmd: `koi get|set tool`
- config_cmd: config; role_cmd: role; workflow_cmd: workflow, mcp, skill
- parser: the argparse tree (`_build_parser`, `_hint_for`)

Handlers reach the helpers that stay in koi.cli (_cfg, _pid_alive, ...) as
`cli.<name>` at call time, so tests can patch them on koi.cli.
"""
