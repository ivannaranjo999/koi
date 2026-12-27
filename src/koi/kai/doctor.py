"""`koi doctor` inside kAI's container: the checks that are true there.

It names what it cannot see instead of reporting it as broken, and it does not save health alerts: `koi status`
and the dashboard show those as facts about the host.
"""
from __future__ import annotations

from koi import codesize, doctor, friction_doctor

CHECKS = (doctor.check_repo, doctor.check_usage, doctor.check_layout, doctor.check_tickets, doctor.check_routing,
          doctor.check_dashboard_lan, doctor.check_brain_pending, doctor.check_skills, doctor.check_skill_use, doctor.check_sweep_lane,
          doctor.check_routines, codesize.doctor_check, friction_doctor.check_friction)
_NOTES = ("secrets", "host")  # passed rows that say what is not checked here: never only a name


def run_checks(cfg) -> list[doctor.Check]:
    checks = [c for fn in CHECKS for c in fn(cfg)]
    return checks + [
        doctor.Check("secrets", True, "hidden from kAI, so not checked (logins, tokens, file permissions)",
                     required=False),
        doctor.Check("host", True, "not checked here: Docker, agent image, agent tools, MCP servers, CI commands, "
                     "issue mirror, data paths, knowledge sources, runtime parity", required=False)]


def report(cfg, show_all: bool = False) -> tuple[str, int]:
    checks = run_checks(cfg)
    failed = sum(c.required and not c.ok for c in checks)
    warn = sum(not c.required and not c.ok for c in checks)
    unseen = "".join(f"\nnote: {c.detail}" for c in checks if c.name in _NOTES and not show_all)
    text = (f"{doctor.table(checks, show_all)}{unseen}\n\n{cfg.name}: {len(checks)} checks, {failed} failed, {warn} warning(s)"
            f"\nFor every check, run this on your computer: koi -p {cfg.name} doctor")
    return text, 1 if failed else 0
