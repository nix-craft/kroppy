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


_worker_docs = {}


def _init_worker():
    """Import analysis libraries in the worker as soon as it is spawned."""
    import krop.analyze
    krop.analyze.require_analysis_deps()


def _open_worker_docs(path):
    """Open (and keep) the PDF in this worker so the first page scan is not the first open."""
    import pikepdf
    import pymupdf
    from krop.analyze import _catalog_images

    path = os.path.abspath(path)
    held = _worker_docs.get(path)
    if held is not None:
        return held
    for old_path, old in list(_worker_docs.items()):
        _close_held(old)
        _worker_docs.pop(old_path, None)
    doc = pymupdf.open(path)
    pdf = pikepdf.open(path)
    try:
        catalog = _catalog_images(doc)
    except Exception:
        catalog = None
    held = {"doc": doc, "pdf": pdf, "catalog": catalog, "path": path}
    _worker_docs[path] = held
    return held


def _close_held(held):
    if not held:
        return
    for key in ("doc", "pdf"):
        try:
            held[key].close()
        except Exception:
            pass


def _close_worker_docs(_arg=None):
    for path, held in list(_worker_docs.items()):
        _close_held(held)
        _worker_docs.pop(path, None)
    return True


def _worker_holds_docs(path):
    return os.path.abspath(path) in _worker_docs


def _call_analyze_page(path, index, threshold, cheap):
    from krop.analyze import analyze_page
    held = _open_worker_docs(path) if path else None
    return analyze_page(
        path, index, threshold=threshold, defer_heavy=True, cheap=bool(cheap),
        preopened=held)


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
            _pool = ctx.Pool(size, initializer=_init_worker)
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


def _warmup_worker(path):
    # Pay for the spawn, the analysis imports, and the first open of this PDF
    # once, before the first page scan.
    _init_worker()
    if path:
        _open_worker_docs(path)
    return True


def warm_pool(workers=None, path=None):
    """Start the process pool, import on each worker, and optionally open path."""
    size = max(1, int(workers or default_worker_count()))
    if size <= 1:
        return
    pool = _get_pool(size)
    if pool is None:
        return
    import time
    t0 = time.perf_counter()
    try:
        list(pool.map(_warmup_worker, [path] * size))
        try:
            from krop.activitylog import log
            log("ANALYZE", "pool warm workers=%s%s time=%.0fms" % (
                size,
                " path opened" if path else " imports",
                (time.perf_counter() - t0) * 1000.0))
        except Exception:
            pass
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
