# The Docker gate (troubleshooting)

When a run cannot start because Docker itself is broken (daemon down, container networking, missing image,
disk full, permission, cgroup or runtime errors), koi does not blame the ticket. The run is recorded with
outcome `infra`, the ticket keeps its status and its attempt count, and koi closes a machine-wide **gate**:

- no run starts on any project (AI stages and shell-command stages alike); runs already going are untouched;
- you get one notice: `Docker cannot start containers: <reason>. Likely fix: <hint>. koi stopped starting runs and retries by itself.`
- `koi status` and the dashboard show the project as paused with the same text, and it appears in the health alerts (`health:runner`).

koi probes Docker with a throwaway container after 1, 2, 4, 8, then every 15 minutes. When the probe works the
gate opens, you get one `Docker works again: koi resumes runs.` notice, leftover `Created` containers of failed
starts are removed, and the next scheduling pass starts runs again. No action is needed once you fixed Docker.

The gate lives in `~/.koi/state/runner-gate.json`. Deleting the file forces a fresh start (gate open). It only
applies to `runner.kind: docker`; the local runner ignores it. See also `koi doctor` (`container start`).
