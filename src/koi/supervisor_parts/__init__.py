"""Mixins of `koi.supervisor.Supervisor`, one module per area (T-509). supervisor.py stays the hub with the one loop.

- scheduling.py: SchedulingMixin (which agents start this tick across all projects, the shared usage gate and its pause).
- state_file.py: StateMixin (state.json: gate, speed and usage facts) and the paths and request files of `koi up`.
- restart.py: RestartMixin (smoke test of koi's own new code, then the restart).
- fairness.py: FairnessMixin and StartOrder (T-519: the projects take free slots in turn, by their last start).

Mixins never import koi.supervisor (cycle); the hub re-exports every name that moved here.
"""
