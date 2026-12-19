"""Mixins of `koi.engine.Engine`, one module per area (T-311). engine.py stays the hub.

- common.py: module-level constants and helpers shared by Engine and the mixins.
- housekeeping.py: HousekeepingMixin (mirror, digests, weekly overhead, brain housekeeping).
- idle.py: IdleMixin (idle work: scans, sweeps, idle jobs, broken-ticket reports).

Mixins never import koi.engine (cycle); they take shared helpers from common.py.
"""
