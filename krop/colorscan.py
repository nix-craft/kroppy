# -*- coding: utf-8 -*-
"""Background scan for colored vector ops (Flatten to black), in page chunks.

The Scan colors button starts this job; it never blocks the window. Chunks go to
idle workers of the analysis process pool (see workpool), at most one chunk
in flight while page scans keep the pool busy, so analysis is not starved.
Without a pool (one worker, or the pool is not up yet) chunks run on this
job's own thread with its own pikepdf handle. Pages near the current page go
first. Every signal carries the job's generation; receivers drop stale ones.
"""
import os
import threading
import time

from krop.qt import QObject, pyqtSignal

NEAR = 8           # pages either side of the focus page scanned first
CHUNK = 4          # pages per pool job

# Scans keep a reference here until their thread is done, so a scan whose
# window was closed is never deleted while its thread can still emit.
# Pruned from the GUI thread on the next start().
_LIVE = set()


def scan_order(count, focus=0, near=NEAR):
    """Focus page, then its neighbours by distance, then the rest from the focus on."""
    count = int(count)
    if count <= 0:
        return []
    focus = min(max(0, int(focus or 0)), count - 1)
    first = sorted((i for i in range(max(0, focus - near), min(count, focus + near + 1))),
                   key=lambda i: (abs(i - focus), i))
    seen = set(first)
    rest = [i for i in list(range(focus, count)) + list(range(0, focus)) if i not in seen]
    return first + rest


def chunks(order, size=CHUNK):
    """The focus page alone (so it is known at once), then chunks of size."""
    if not order:
        return []
    out = [[order[0]]]
    rest = order[1:]
    for k in range(0, len(rest), max(1, int(size))):
        out.append(rest[k:k + size])
    return out


class ColorScan(QObject):
    """One scan of one file. Signals are queued to the GUI thread."""
    chunk_done = pyqtSignal(int, object)     # generation, {page: changed}
    progress = pyqtSignal(int, int, int)     # generation, done, total
    activity_changed = pyqtSignal(int)
    finished = pyqtSignal(int, bool, object) # generation, cancelled, error text

    def __init__(self, gen, path, count, keep_white=True, focus=0, pages=None,
                 patches=None, workers=None, chunk_size=CHUNK, parent=None):
        QObject.__init__(self, parent)
        self.gen = int(gen)
        self.path = path
        self.keep_white = bool(keep_white)
        self.patches = list(patches or [])
        self.workers = workers
        self.chunk_size = int(chunk_size)
        self.cancel_event = threading.Event()
        self._count = int(count)
        self._pages = None if pages is None else sorted(set(int(p) for p in pages))
        self.total = self._count if self._pages is None else len(self._pages)
        self._focus = int(focus or 0)
        self._lock = threading.Lock()
        self._refocus = False
        self._thread = None
        self.done = 0
        self.t0 = None
        self._active_pages = set()

    def active_pages(self):
        with self._lock:
            return set(self._active_pages)

    def _mark_active(self, pages, active=True):
        try:
            with self._lock:
                before = set(self._active_pages)
                if active:
                    self._active_pages.update(int(p) for p in pages)
                else:
                    self._active_pages.difference_update(int(p) for p in pages)
                changed = before != self._active_pages
            if changed:
                self.activity_changed.emit(self.gen)
        except RuntimeError:
            pass    # the window closed while the scan was running

    # -- control -----------------------------------------------------------
    def start(self):
        for old in list(_LIVE):
            if not old.is_running():
                _LIVE.discard(old)
        _LIVE.add(self)
        self.t0 = time.perf_counter()
        self._thread = threading.Thread(target=self._run, name="kroppy-color-scan",
                                        daemon=True)
        self._thread.start()
        try:
            from krop import memlog
            if not memlog.is_active("color scan"):
                memlog.begin("color scan")
                memlog.watch("color scan", lambda: any(s.is_running() for s in list(_LIVE)))
        except Exception:
            pass

    def cancel(self):
        self.cancel_event.set()

    def cancelled(self):
        return self.cancel_event.is_set()

    def is_running(self):
        return self._thread is not None and self._thread.is_alive()

    def wait(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)
        return not self.is_running()

    def set_focus(self, idx):
        idx = int(idx or 0)
        with self._lock:
            if idx != self._focus:
                self._focus = idx
                self._refocus = True

    # -- work --------------------------------------------------------------
    def _order(self, remaining):
        with self._lock:
            focus = self._focus
            self._refocus = False
        order = scan_order(self._count, focus)
        if self._pages is not None or remaining is not None:
            keep = set(self._pages if remaining is None else remaining)
            order = [i for i in order if i in keep]
        return chunks(order, self.chunk_size)

    def _emit_chunk(self, result):
        if self.cancelled():
            return
        self.done += len(result)
        self.chunk_done.emit(self.gen, dict(result))
        self.progress.emit(self.gen, self.done, self.total)

    def _run(self):
        error = None
        try:
            self._dispatch()
        except Exception:
            import traceback
            error = traceback.format_exc()
        self.finished.emit(self.gen, self.cancelled(), error)

    def _pool(self):
        from krop import workpool
        want = int(self.workers or workpool.default_worker_count())
        if want <= 1:
            return None, 0
        # Analysis is manual now, so the pool may never start: do not wait for it.
        return workpool.current_pool()

    def _dispatch(self):
        pool, size = self._pool()
        if self.cancelled():
            return
        if pool is None:
            self._run_in_thread()
        else:
            self._run_in_pool(pool, size)

    def _run_in_thread(self):
        import pikepdf
        from krop.workpool import color_scan_pages, apply_patches_pikepdf
        pdf = pikepdf.open(self.path)
        try:
            if self.patches:
                apply_patches_pikepdf(pdf, self.patches)
            remaining = None
            queue = self._order(None)
            while queue and not self.cancelled():
                part = queue.pop(0)
                self._mark_active(part)
                res = color_scan_pages(self.path, part, keep_white=self.keep_white, pdf=pdf)
                self._emit_chunk(res)
                if remaining is None:
                    remaining = set(self._pages if self._pages is not None else range(self._count))
                remaining.difference_update(part)
                if self._refocus:
                    queue = self._order(remaining)
                # Let the GUI thread have the GIL between chunks.
                time.sleep(0.001)
        finally:
            pdf.close()

    def _run_in_pool(self, pool, size):
        import queue as _queue
        from krop import workpool
        results = _queue.Queue()
        cap = max(1, size - 1)
        remaining = set(self._pages if self._pages is not None else range(self._count))
        todo = self._order(None)
        inflight = 0
        flying = set()
        while (todo or inflight) and not self.cancelled():
            # Lower priority than page scans: one chunk always, more only on idle workers.
            idle = size - workpool.analysis_busy() - inflight
            while todo and inflight < cap and (inflight == 0 or idle > 0):
                part = todo.pop(0)
                self._mark_active(part)
                pool.apply_async(
                    workpool._call_color_scan,
                    (self.path, part, self.keep_white, self.patches),
                    callback=lambda r, part=part: results.put((part, r, None)),
                    error_callback=lambda e, part=part: results.put((part, None, e)))
                inflight += 1
                idle -= 1
                flying.update(part)
            try:
                part, res, err = results.get(timeout=0.25)
            except _queue.Empty:
                continue
            inflight -= 1
            flying.difference_update(part)
            remaining.difference_update(part)
            if err is not None:
                raise err
            self._emit_chunk(res)
            if self._refocus:
                todo = self._order(remaining - flying)
        # Cancelled: in-flight chunks finish in the pool and are dropped.
