# -*- coding: utf-8 -*-
"""A process pool for CPU-bound page analysis.

Measure jobs stay on worker threads in the UI process so they share the
decoded-image cache and can run jpegtran/jbig2 concurrently (those already
release the GIL). Full and cheap page scans spend their time in Python and
PyMuPDF, so they run in spawned processes, up to the worker count.
"""
import os
import threading

_lock = threading.Lock()
_pool = None
_pool_size = 0
_broken = False


def default_worker_count():
    """How many analysis workers to start. Env, then the saved setting, then CPU count."""
    raw = os.environ.get("KROPPY_WORKERS")
    if raw not in (None, ""):
        try:
            return max(1, int(raw))
        except (TypeError, ValueError):
            pass
    try:
        from krop.qt import QSettings
        stored = QSettings().value("Analysis/Workers", "")
        if stored not in (None, ""):
            return max(1, int(stored))
    except Exception:
        pass
    return max(1, int(os.cpu_count() or 1))


def _call_analyze_page(path, index, threshold, cheap):
    from krop.analyze import analyze_page
    return analyze_page(
        path, index, threshold=threshold, defer_heavy=True, cheap=bool(cheap))


def _get_pool(size):
    global _pool, _pool_size, _broken
    with _lock:
        if _broken:
            return None
        size = max(1, int(size or 1))
        if _pool is not None and _pool_size == size:
            return _pool
        close_pool_unlocked()
        try:
            import multiprocessing
            ctx = multiprocessing.get_context("spawn")
            _pool = ctx.Pool(size)
            _pool_size = size
            return _pool
        except Exception:
            _broken = True
            _pool = None
            _pool_size = 0
            return None


def close_pool_unlocked():
    global _pool, _pool_size
    pool = _pool
    _pool = None
    _pool_size = 0
    if pool is None:
        return
    try:
        pool.terminate()
    except Exception:
        pass
    try:
        pool.join()
    except Exception:
        pass


def close_pool():
    with _lock:
        close_pool_unlocked()


def _warmup_worker(_i):
    # Pay for the spawn and the analyze imports once, at startup.
    import krop.analyze  # noqa: F401
    return True


def warm_pool(workers=None):
    """Start the process pool and import on each worker, off the first real job."""
    size = max(1, int(workers or default_worker_count()))
    if size <= 1:
        return
    pool = _get_pool(size)
    if pool is None:
        return
    try:
        list(pool.map(_warmup_worker, range(size)))
    except Exception:
        pass


def run_page_job(job, workers=None):
    """Run analyze_page in the process pool, or in-process if the pool cannot start."""
    path = job.get("path")
    index = job.get("page")
    threshold = job.get("threshold")
    cheap = bool(job.get("cheap"))
    size = max(1, int(workers or default_worker_count()))
    pool = _get_pool(size) if size > 1 else None
    if pool is None:
        return _call_analyze_page(path, index, threshold, cheap)
    return pool.apply(_call_analyze_page, (path, index, threshold, cheap))
