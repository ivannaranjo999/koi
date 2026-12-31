"""Digest and brain housekeeping methods of Engine."""

from __future__ import annotations

import datetime as dt
import time
from typing import Any

from koi import overhead
from koi import brain_log
from koi import brainmaint, data_requests, datadetect, skeleton
from koi import gitops, routines
from koi.background import BackgroundPool
from koi.engine_parts.common import DIGEST_EVERY_H, DIGEST_HOUR


class HousekeepingMixin:
    _data_pool: BackgroundPool | None = None  # own worker: walking a huge folder must not hold a merge check
    _data_day = ""  # the day data_tick last looked for the project's data

    # ------------------------------------------------------------ data for agents
    def _data_submit(self, key: str, fn) -> None:
        if self._data_pool is None:
            self._data_pool = BackgroundPool(1)
        self._data_pool.submit(key, fn)

    def _record_data_paths(self, run_id: int, tid: str, role: str, result: dict) -> None:
        """Check the run's `data_paths` on the worker; `data_tick` stores them. Never fails the run."""
        try:
            raw, repo = result.get("data_paths"), self.cfg.repo
            entries = data_requests.wanted(self.cfg, data_requests.load(self.store), raw) if raw else []
            if entries:
                self._data_submit(f"paths:{run_id}", lambda: (tid, role, data_requests.measure(repo, entries)))
        except Exception as e:
            self.store.event("data_request_error", f"could not record data_paths: {type(e).__name__}", tid)

    def data_tick(self, today: str | None = None) -> None:
        """Every tick: store what the worker found and tell the person at most once a day. Looks for an undecided
        project's data once a day (and at the first tick). Never raises, never touches tickets."""
        try:
            today = today or dt.date.today().isoformat()
            for fin in self._data_pool.poll() if self._data_pool else []:
                try:  # one bad result must not drop the others: poll() hands each out only once
                    if fin.error is not None:
                        raise fin.error
                    if fin.key == "proposal":
                        data_requests.save_proposal(self.cfg, self.store, fin.result)
                    else:
                        data_requests.add_requests(self.cfg, self.store, *fin.result, today)
                except Exception as e:
                    self.store.event("data_request_error", f"{fin.key} failed: {type(e).__name__}")
            if self._data_day != today:
                self._data_day = today
                if data_requests.needs_proposal(self.cfg, data_requests.load(self.store)):
                    repo = self.cfg.repo
                    self._data_submit("proposal", lambda: datadetect.detect(repo))
            text = data_requests.take_notice(self.cfg, self.store, today)
            if text:
                self.notify(f"{self.cfg.name}: {text}", kind="human_action")
        except Exception as e:
            self.store.event("data_request_error", f"data paths: {type(e).__name__}")

    def build_digest(self, now: dt.datetime | None = None):
        from koi import digest
        from koi.commands.daemon import _gate_info, _other_queues, _speed_facts
        from koi.commands.reports import _digest_usage
        try:
            usage = _digest_usage()
        except Exception:
            usage = None
        return digest.build(self.cfg, self.store, self.board, now=now, usage=usage, gate_info=_gate_info(),
                            facts=_speed_facts(), others=_other_queues([self.cfg.name]))

    def send_digest(self, now: dt.datetime | None = None) -> None:
        """Record the digest as an event and make now the start of the next one. Never raises."""
        try:
            from koi import digest
            now = now or dt.datetime.now(dt.timezone.utc)
            t0 = time.monotonic()
            self.notify(digest.render(self.build_digest(now)), kind="digest")
            self.store.set("digest_last", now.astimezone(dt.timezone.utc).isoformat())
            routines.report(self, "daily_digest", True, "digest sent", time.monotonic() - t0)
        except Exception as e:
            self.store.event("digest_failed", f"digest failed: {type(e).__name__}")
            routines.report(self, "daily_digest", False, f"digest failed: {type(e).__name__}")

    def maybe_daily_digest(self, now: dt.datetime | None = None) -> None:
        """Once a day after DIGEST_HOUR (local), at most every 20 h, only when something happened."""
        try:
            now = now or dt.datetime.now(dt.timezone.utc)
            if now.astimezone().hour < DIGEST_HOUR:
                return
            last = self.store.get("digest_last")
            if last and now - dt.datetime.fromisoformat(last) < dt.timedelta(hours=DIGEST_EVERY_H):
                return
            d = self.build_digest(now)
            if d.merged or d.cost > 0 or d.needs_you:
                self.send_digest(now)
        except Exception as e:
            self.store.event("digest_failed", f"digest failed: {type(e).__name__}")
            routines.report(self, "daily_digest", False, f"digest failed: {type(e).__name__}")

    def _weekly_overhead_safe(self) -> None:
        """Every tick (paused or not, merges or not); a failure must never break the tick."""
        if not self.cfg.brain.enabled:
            return
        try:
            self.weekly_overhead(dt.datetime.now(dt.timezone.utc))
        except Exception as e:
            self.store.event("overhead_weekly_failed", f"weekly overhead failed: {type(e).__name__}")
            routines.report(self, "weekly_overhead", False, f"failed: {type(e).__name__}")

    def weekly_overhead(self, now: dt.datetime) -> bool:
        """Once per 7 days append one overhead line (no AI) to the brain Log. True when written."""
        last = self.store.get("overhead_weekly_at")
        if last and now - dt.datetime.fromisoformat(last) < dt.timedelta(days=7):
            return False
        since = (now - dt.timedelta(days=7)).isoformat()
        line = overhead.weekly_line(overhead.report(self.store, self.board, since, repo=self.cfg.repo))
        if line:
            brain_log.record_note(self.cfg.brain_dir, line, now.date().isoformat())
        self.store.set("overhead_weekly_at", now.isoformat())  # after the write: a failed write retries
        routines.report(self, "weekly_overhead", True, "overhead line written" if line else "nothing to report")
        return bool(line)

    def brain_housekeeping(self, force: bool = False) -> dict[str, Any] | None:
        """AI-free brain upkeep: fix and check the map notes, refresh the code skeleton, write the attention
        file. Throttled (10 min, same HEAD skipped unless `force`). Never raises, never touches tickets."""
        if not self.cfg.brain.enabled:
            return None
        try:
            now = dt.datetime.now(dt.timezone.utc)
            if not force:
                last = self.store.get("brain_maint_at")
                if last and (now - dt.datetime.fromisoformat(last)).total_seconds() < 600:
                    return None
            # Weekly line first: an idle project (same HEAD) must still get it. Cheap: a stored marker.
            self.weekly_overhead(now)
            head = gitops.git("rev-parse", "HEAD", cwd=self.cfg.repo, check=False).strip()
            if not force and head and head == self.store.get("brain_maint_sha"):
                return None
            self.store.set("brain_maint_at", now.isoformat())
            t0 = time.monotonic()
            day = now.date().isoformat()
            bdir = self.cfg.brain_dir
            fixed: list[str] = []
            lines: list[str] = []
            split: list[str] = []
            if bdir.is_dir():
                fixed = brainmaint.fix(bdir, self.cfg.repo, day)
                # After the fix: the rows it adds can push a note over the limit.
                split = brainmaint.split_oversize(bdir, self.cfg.brain.max_note_lines, day)
                if split:
                    text = "; ".join(split)
                    self.store.event("brain_split", f"brain maintenance: {text}")
                    self.store.decision("brain_split", f"{len(split)} oversize notes", text, None)
                lines = brainmaint.attention(
                    brainmaint.check(bdir, self.cfg.repo, self.cfg.brain.max_note_lines), bdir)
            written: list[str] = []
            if self.cfg.brain.skeleton:
                written = skeleton.refresh(self.cfg.repo, self.cfg.dir / "skeleton", day)
            brainmaint.write_attention(self.cfg.dir / "brain-attention.md", lines)
            self.store.set("brain_maint_sha", head)
            self.store.event("brain_maint", f"fixed {len(fixed)}, split {len(split)}, attention {len(lines)}, "
                                            f"skeleton rewritten {len(written)}")
            routines.report(self, "brain_upkeep", True, f"fixed {len(fixed)}, split {len(split)}, attention {len(lines)}, "
                                                         f"skeleton rewritten {len(written)}", time.monotonic() - t0)
            return {"fixed": fixed, "split": split, "attention": lines, "skeleton": written}
        except Exception as e:  # housekeeping is a bonus, never a failure
            try:
                self.store.event("brain_error", f"brain housekeeping failed: {e}")
                routines.report(self, "brain_upkeep", False, f"brain housekeeping failed: {e}")
            except Exception:
                pass
            return None
