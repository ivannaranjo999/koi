"""Mixins of `koi.engine.Engine`, one module per area (T-311). engine.py stays the hub.

- common.py: module-level constants and helpers shared by Engine and the mixins.
- architecture.py: ArchitectureMixin (the weekly architecture review: files it, gives the run the scan, files the one cleanup ticket).
- housekeeping.py: HousekeepingMixin (mirror, digests, weekly overhead, brain housekeeping).
- idle.py: IdleMixin (idle work: scans, sweeps, idle jobs, broken-ticket reports).
- integrate.py: IntegrateMixin (integrate early, refresh in-flight, sync remote, conflicts).
- releasing.py: ReleaseMixin (release, unreleased tickets, publish, settle a release that was cut off, self-update).
- release_auto.py: AutoReleaseMixin (automatic release decision).
- deploying.py: DeployMixin (deploys and health checks of `commands.deploy`, on the host).
- remote_fetch.py: RemoteFetchMixin (fetches the copies of `data.remote`, on the host).
- resolver.py: ResolverMixin (merge-conflict resolver agent).
- shipping.py: ShippingMixin (ship groups, ping-pong pairs, publish, identity, agent env).
- hotfix.py: HotfixMixin (hotfix lane merge, tag, merge back).
- merge.py: MergeMixin (merge queue: merge, merge context, rules, verify, background polling).
- merge_complete.py: MergeCompleteMixin (merge completion: merge from, remerge, reuse check, complete merge).
- run_start.py, runs.py, outcomes.py, checks.py, verdicts.py: RunStartMixin, RunsMixin, OutcomesMixin, ChecksMixin, VerdictsMixin (run lifecycle, stage outcomes, full check, verdicts).
- proof_gate.py: ProofGate (collects proof of coding runs; no review without proof or a reason).
- questions.py: QuestionsMixin (planner questions, assumptions, what an answer does to a ticket).
- activity.py: ActivityMixin (the one list of what runs now, with and without AI).
- person_stops.py: PersonStopsMixin (stops the work on a ticket a person closed, paused or moved away).
- drops.py: DropsMixin (keeps the branch of a dropped ticket as a tag, then deletes it).
- approvals.py: ApprovalMixin (approve stages: ask for an OK, pass on, or send the answer to the agent).
- schedule.py, models.py, gate.py: ScheduleMixin, ModelsMixin, GateMixin (candidates and starting runs, model choice, runner gate and pauses).

Mixins never import koi.engine (cycle); they take shared helpers from common.py.
"""
