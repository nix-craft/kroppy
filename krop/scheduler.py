# -*- coding: utf-8 -*-
"""Live priority for analysis, measurement, and preview work.

Tiers are computed when a job is taken, from the page on screen and the
target the user just chose. Nothing is lined up for every page in advance.

P0  the chosen (image, target) measurement and preview
P1  work for the page on screen that produces its default
P2  the rest of that page's ladder, and only after a short idle
P3  other pages, nearest first, and only when P0-P2 are empty and idle
"""
import threading
import time

P0, P1, P2, P3 = 0, 1, 2, 3


def _now():
    return time.monotonic()


class Scheduler(object):
    def __init__(self, idle_delay=1.5, background=True, workers=1, lazy=False):
        self.idle_delay = float(idle_delay)
        self.background = bool(background)
        # Lazy: other pages get only the quick first pass (no idle wait);
        # full scans and measurements run only for the page on screen,
        # until analyze_all is turned on.
        self.lazy = bool(lazy)
        self.analyze_all = False
        # At most workers-1 slots may sit on other pages, so one slot can
        # take a P0 job. With a single worker that slot does P3 only when
        # nothing more urgent exists.
        self.workers = max(1, int(workers))
        self.max_p3 = max(0, self.workers - 1) if self.workers > 1 else 1
        self.focus = 0
        self.urgent = None
        self.page_count = 0
        self.idle_at = _now()
        self.jobs = {}
        self.scanned = {}
        self.queued_pages = set()
        self.prefer_full = set()
        self.in_flight = set()
        self.running = {}
        self.running_work = {}
        self.delivering = {}
        self.running_tier = None
        self.running_page = None
        self.p3_running = 0
        self._seq = 0
        self._lock = threading.Lock()

    def configure(self, page_count, focus):
        with self._lock:
            self.page_count = int(page_count or 0)
            self.focus = self._clamp(focus)
            self.jobs.clear()
            self.scanned.clear()
            self.queued_pages.clear()
            self.prefer_full = set()
            self.analyze_all = False
            self.in_flight = set()
            self.urgent = None
            self.idle_at = _now()
            self.running = {}
            self.running_work = {}
            self.delivering = {}
            self.running_tier = None
            self.running_page = None
            self.p3_running = 0

    def _clamp(self, index):
        index = int(index or 0)
        if self.page_count <= 0:
            return 0
        if index < 0:
            return 0
        if index >= self.page_count:
            return self.page_count - 1
        return index

    def touch(self):
        """A click, a choice, or a page change. Other pages wait again."""
        with self._lock:
            self.idle_at = _now()

    def set_focus(self, index):
        with self._lock:
            self.focus = self._clamp(index)
            self.idle_at = _now()

    def set_urgent(self, xref, target):
        with self._lock:
            if xref is None or not target or target == "keep":
                self.urgent = None
            else:
                self.urgent = (int(xref), str(target))
            self.idle_at = _now()

    def drop_queued_pages(self):
        """Forget page scans that are queued but not started. Started ones finish."""
        with self._lock:
            for key in [k for k, job in self.jobs.items() if job.get("kind") == "page"]:
                job = self.jobs.pop(key)
                self.queued_pages.discard(job.get("page"))

    def drop_queued_previews(self, keep_page=None):
        """Forget queued previews that have not started, except those for keep_page."""
        dropped = []
        with self._lock:
            for key in [k for k, job in self.jobs.items() if job.get("kind") == "preview"
                        and (keep_page is None or job.get("page") != keep_page)]:
                dropped.append(self.jobs.pop(key))
        return dropped

    def drop_queued_measures(self):
        """Forget queued ladder measurements that have not started.

        Measurements the user asked for (a chosen target, or one target for
        every image) and started ones are kept. The dropped ones stay
        pending on their candidates, so they can be queued again later.
        """
        with self._lock:
            for key in [k for k, job in self.jobs.items()
                        if job.get("kind") == "measure" and not job.get("bulk")
                        and job.get("lane") != "choice"]:
                self.jobs.pop(key)

    def set_analyze_all(self, enabled):
        with self._lock:
            self.analyze_all = bool(enabled)

    def _eager_cheap_only(self):
        return self.lazy and not self.analyze_all

    def set_background(self, enabled):
        with self._lock:
            self.background = bool(enabled)

    def set_workers(self, n):
        with self._lock:
            self.workers = max(1, int(n or 1))
            self.max_p3 = max(0, self.workers - 1) if self.workers > 1 else 1

    def add(self, key, payload):
        with self._lock:
            self._seq += 1
            item = dict(payload or {})
            item["_seq"] = self._seq
            item["_key"] = key
            self.in_flight.discard(key)
            self.jobs[key] = item
            if item.get("kind") == "page":
                self.queued_pages.add(item.get("page"))

    def mark_scanned(self, index, mode):
        with self._lock:
            self.scanned[int(index)] = mode
            self.queued_pages.discard(int(index))
            if mode == "full":
                self.prefer_full.discard(int(index))

    def request_full(self, index):
        """Finish this page even if a cheap first pass already ran."""
        with self._lock:
            index = int(index)
            if self._eager_cheap_only():
                return False
            if self.scanned.get(index) == "full" or index in self.queued_pages:
                return False
            self.prefer_full.add(index)
            return True

    def note_not_queued(self, index):
        with self._lock:
            self.queued_pages.discard(int(index))

    def note_finished(self, key):
        with self._lock:
            self.in_flight.discard(key)

    def has_job(self, key):
        with self._lock:
            return key in self.jobs or key in self.in_flight

    def _tier_unlocked(self, job, now):
        kind = job.get("kind")
        page = job.get("page")
        urgent = self.urgent
        if job.get("bulk"):
            # One target for every image, asked for explicitly: run it now.
            return P1
        if kind == "preview" and page != self.focus:
            # Previews are only for the page on screen. Pages left behind
            # are not previewed in the background; Save encodes them.
            return None
        if (kind in ("measure", "preview") and urgent
                and job.get("xref") == urgent[0] and str(job.get("target")) == urgent[1]):
            return P0
        if page == self.focus:
            if job.get("lane") == "extra":
                if now - self.idle_at < self.idle_delay:
                    return None
                return P2
            return P1
        if self._eager_cheap_only():
            if kind == "page" and job.get("cheap"):
                return P3
            return None
        if not (self.background or self.analyze_all):
            return None
        if now - self.idle_at < self.idle_delay and not self.analyze_all:
            return None
        return P3

    def tier(self, job, now=None):
        now = _now() if now is None else now
        with self._lock:
            return self._tier_unlocked(job, now)

    def _distance(self, page):
        if page is None:
            return 0
        return abs(int(page) - int(self.focus))

    def pop(self, now=None):
        """Take the best job under the tiers as they stand right now."""
        now = _now() if now is None else now
        with self._lock:
            best_rank = None
            best_key = None
            for key, job in self.jobs.items():
                tier = self._tier_unlocked(job, now)
                if tier is None:
                    continue
                if tier == P3 and self.workers > 1:
                    reserve = 1 if self._need_reserve_unlocked(now) else 0
                    if self.p3_running >= self.workers - reserve:
                        continue
                rank = (tier, self._distance(job.get("page")), job.get("_seq", 0))
                if best_rank is None or rank < best_rank:
                    best_rank = rank
                    best_key = key
            if best_key is None:
                return None
            job = self.jobs.pop(best_key)
            job["_tier"] = best_rank[0]
            self.in_flight.add(best_key)
            return job

    def should_pause(self, job, now=None):
        """True when something more urgent appeared while this job was running."""
        now = _now() if now is None else now
        with self._lock:
            mine = self._tier_unlocked(job, now)
            if mine is None:
                # A page change or a fresh click made this work ineligible.
                return True
            best = None
            for other in self.jobs.values():
                tier = self._tier_unlocked(other, now)
                if tier is None:
                    continue
                if best is None or tier < best:
                    best = tier
            if best is None:
                return False
            return best < mine

    def _next_unlocked(self, now):
        from krop.analyze import page_visit_order
        focus = self.focus
        if self.page_count <= 0:
            return None
        if self._eager_cheap_only():
            # Lazy: the first pass only, on every page, the page on screen first.
            for index in page_visit_order(self.page_count, focus):
                if index not in self.scanned and index not in self.queued_pages:
                    return (index, "cheap")
            return None
        # A twistie the user just opened, or any page already asked to finish.
        for index in list(self.prefer_full):
            if self.scanned.get(index) != "full" and index not in self.queued_pages:
                return (index, "full")
        if self.scanned.get(focus) != "full" and focus not in self.queued_pages:
            return (focus, "full")
        if any(self._tier_unlocked(job, now) in (P0, P1, P2) for job in self.jobs.values()):
            return None
        if self._other_page_slots_unlocked(now) <= 0:
            return None
        eager = self._eager_cheap_only()
        if not eager and not self.analyze_all and (
                not self.background or now - self.idle_at < self.idle_delay):
            return None
        for index in page_visit_order(self.page_count, focus):
            if index == focus:
                continue
            if index in self.queued_pages:
                continue
            if index not in self.scanned:
                return (index, "cheap")
        if eager:
            return None
        for index in page_visit_order(self.page_count, focus):
            if index == focus:
                continue
            if index in self.queued_pages:
                continue
            if self.scanned.get(index) == "cheap":
                return (index, "full")
        return None

    def next_page_to_submit(self, now=None):
        """The single page to submit next, or None. Never the whole document."""
        now = _now() if now is None else now
        with self._lock:
            return self._next_unlocked(now)

    def explain_next(self, now=None):
        """Why the next page is (or is not) being scheduled, for verbose logs."""
        now = _now() if now is None else now
        with self._lock:
            spec = self._next_unlocked(now)
            if spec is not None:
                index, mode = spec
                return "schedule p%d %s" % (int(index) + 1, mode)
            if self.page_count <= 0:
                return "no pages configured"
            focus = self.focus
            if self.scanned.get(focus) != "full" and focus in self.queued_pages:
                return "focus p%d already queued" % (int(focus) + 1)
            if self.scanned.get(focus) != "full":
                return "focus p%d waiting" % (int(focus) + 1)
            for job in self.jobs.values():
                tier = self._tier_unlocked(job, now)
                if tier in (P0, P1, P2):
                    return "waiting on p%d %s (tier %s)" % (
                        int(job.get("page") or 0) + 1, job.get("kind"), tier)
            if self._other_page_slots_unlocked(now) <= 0:
                queued = [int(p) + 1 for p in self.queued_pages if p != focus]
                return "other-page slots full (%s)" % (queued or "busy")
            if not self.background:
                return "background analysis off"
            remaining = now - self.idle_at
            if remaining < self.idle_delay:
                return "idle %.1fs more before other pages" % (self.idle_delay - remaining)
            queued = []
            cheap = []
            for index in range(self.page_count):
                if index == focus:
                    continue
                if index in self.queued_pages:
                    queued.append(index + 1)
                elif index not in self.scanned:
                    cheap.append(index + 1)
                elif self.scanned.get(index) == "cheap":
                    cheap.append(index + 1)
            if queued:
                return "pages already queued: %s" % queued
            if cheap:
                return "other pages waiting: %s" % cheap
            return "all pages submitted"

    def claim_next_page(self, path, threshold, gen, now=None):
        """Submit at most one page job. Other pages stay unqueued."""
        now = _now() if now is None else now
        with self._lock:
            spec = self._next_unlocked(now)
            if spec is None:
                return None
            index, mode = spec
            self._seq += 1
            key = ("page", int(index))
            self.jobs[key] = {
                "kind": "page", "page": int(index), "cheap": mode == "cheap",
                "path": path, "threshold": threshold, "gen": gen,
                "_seq": self._seq, "_key": key,
            }
            self.queued_pages.add(int(index))
            return key

    def order(self, now=None):
        """Keys in the order pop would take them, without removing them."""
        now = _now() if now is None else now
        with self._lock:
            ranked = []
            for key, job in self.jobs.items():
                tier = self._tier_unlocked(job, now)
                if tier is None:
                    continue
                ranked.append((tier, self._distance(job.get("page")), job.get("_seq", 0), key))
            ranked.sort()
            return [item[3] for item in ranked]

    def _other_page_slots_unlocked(self, now):
        """How many more other-page jobs may be submitted right now."""
        reserve = 1 if self.workers > 1 and self._need_reserve_unlocked(now) else 0
        slots = max(1, self.workers - reserve) if self.workers > 1 else 1
        other = sum(1 for page in self.queued_pages if page != self.focus)
        return max(0, slots - other)

    def _need_reserve_unlocked(self, now):
        """Keep one worker free for the page on screen or a P0 choice."""
        if any(tier == P0 for tier, _page in self.running.values()):
            focus_busy = any(page == self.focus for _tier, page in self.running.values())
            if focus_busy or self.scanned.get(self.focus) == "full":
                if not any(self._tier_unlocked(job, now) == P0 for job in self.jobs.values()):
                    return False
        if any(page == self.focus for _tier, page in self.running.values()):
            if not any(self._tier_unlocked(job, now) in (P0, P1) for job in self.jobs.values()):
                return False
        if self.urgent:
            return True
        if self.scanned.get(self.focus) != "full":
            return True
        for job in self.jobs.values():
            if self._tier_unlocked(job, now) in (P0, P1):
                return True
        return False

    def has_priority(self, tier, now=None):
        now = _now() if now is None else now
        with self._lock:
            for running_tier, _page in self.running.values():
                if running_tier is not None and running_tier <= tier:
                    return True
            if self.running_tier is not None and self.running_tier <= tier:
                return True
            for job in self.jobs.values():
                got = self._tier_unlocked(job, now)
                if got is not None and got <= tier:
                    return True
            return False

    def queue_summary(self):
        """How many jobs sit at each tier right now, plus anything not yet eligible."""
        now = _now()
        with self._lock:
            queued = {"0": 0, "1": 0, "2": 0, "3": 0}
            waiting = 0
            for job in self.jobs.values():
                tier = self._tier_unlocked(job, now)
                if tier is None:
                    waiting += 1
                else:
                    queued[str(int(tier))] += 1
            page = self.running_page
            return {
                "queued": queued,
                "waiting": waiting,
                "workers": int(self.workers),
                "running_count": len(self.running),
                "running_tier": None if self.running_tier is None else int(self.running_tier),
                "running_page": None if page is None else int(page) + 1,
            }

    def _sync_running_unlocked(self):
        self.p3_running = sum(1 for tier, _page in self.running.values() if tier == P3)
        if not self.running:
            self.running_tier = None
            self.running_page = None
            return
        tier, page = min(self.running.values(), key=lambda item: (item[0], item[1] if item[1] is not None else 0))
        self.running_tier = tier
        self.running_page = page

    def set_running(self, tier, page, token=None, activity=None):
        with self._lock:
            if token is None:
                token = "_"
            self.running[token] = (tier, page)
            if activity:
                self.running_work[token] = (str(activity), page)
            else:
                self.running_work.pop(token, None)
            self._sync_running_unlocked()

    def clear_running(self, token=None):
        with self._lock:
            if token is None:
                self.running.clear()
                self.running_work.clear()
            else:
                self.running.pop(token, None)
                self.running_work.pop(token, None)
            self._sync_running_unlocked()

    def finish_running(self, token, page=None, activity=None):
        """End a worker job, keeping its page active until the GUI takes the result."""
        with self._lock:
            self.running.pop(token, None)
            self.running_work.pop(token, None)
            self._sync_running_unlocked()
            if page is None or activity not in ("scanning", "measuring", "first pass"):
                return None
            key = object()
            self.delivering[key] = (str(activity), int(page))
            return key

    def take_delivery(self, key):
        with self._lock:
            self.delivering.pop(key, None)

    def analysis_activity(self):
        """0-based pages with analysis or measurement in progress or awaiting display."""
        with self._lock:
            pages = set()
            for token, (_tier, page) in self.running.items():
                work = self.running_work.get(token)
                activity = work[0] if work else "scanning"
                if page is not None and activity in ("scanning", "measuring", "first pass"):
                    pages.add(int(page))
            for _activity, page in self.delivering.values():
                pages.add(int(page))
            return pages

    def active_work(self):
        """What every busy worker is doing right now: (activity, 0-based page) pairs."""
        with self._lock:
            return [item for _token, item in sorted(self.running_work.items(), key=lambda kv: str(kv[0]))]

    def unscanned_others(self):
        with self._lock:
            for index in range(self.page_count):
                if index == self.focus:
                    continue
                if index not in self.scanned:
                    return True
            return False

    def all_visited(self):
        with self._lock:
            return self.page_count > 0 and all(index in self.scanned for index in range(self.page_count))

    def page_scan_states(self):
        """queued, analyzing, done, or failed for each 0-based page."""
        with self._lock:
            states = []
            running = self.running_page
            for index in range(self.page_count):
                mode = self.scanned.get(index)
                if mode == "error":
                    states.append("failed")
                elif index in self.scanned:
                    states.append("done")
                elif any(page is not None and int(page) == int(index) for _tier, page in self.running.values()) or (
                        running is not None and int(running) == int(index)):
                    states.append("analyzing")
                else:
                    states.append("queued")
            return states
