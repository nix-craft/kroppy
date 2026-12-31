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
    """How many analysis workers to start. Env, then the saved setting, then CPU count.

    While the memory guard is active (krop.memlog) the count is limited to 1.
    """
    return _guard_workers(_configured_worker_count())

def _guard_workers(n):
    try:
        from krop import memlog
        return memlog.limit_workers(n)
    except Exception:
        return n

def _configured_worker_count():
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
    _note_busy(1)
    try:
        return pool.apply(_call_analyze_page, (path, index, threshold, cheap))
    finally:
        _note_busy(-1)


# ---- Busy count, so background jobs only take idle workers ----------------

_busy_lock = threading.Lock()
_busy = 0


def _note_busy(delta):
    global _busy
    with _busy_lock:
        _busy = max(0, _busy + int(delta))


def analysis_busy():
    """How many page scans are running in the pool right now."""
    with _busy_lock:
        return _busy


def current_pool():
    """(pool, size) if the pool is running, else (None, 0). Never starts or resizes it."""
    with _lock:
        if _broken or _pool is None:
            return None, 0
        return _pool, _pool_size


# ---- Color (flatten-to-black) scan chunks ---------------------------------

_patched_pdf = {}


def color_scan_pages(path, pages, keep_white=True, patches=None, pdf=None):
    """Count colored vector ops on pages. Returns {page index: changed count}.

    Opens the file on disk with pikepdf (never a copy of the whole document
    in memory). With patches (recorded flatten edits), the counts are for the
    patched pages, like the preview shows.
    """
    from krop.toblack import flatten_pdf, reports_by_page
    import pikepdf
    own = None
    if pdf is None:
        if patches:
            key = (os.path.abspath(path), len(patches))
            pdf = _patched_pdf.get(key)
            if pdf is None:
                for old in list(_patched_pdf.values()):
                    try:
                        old.close()
                    except Exception:
                        pass
                _patched_pdf.clear()
                pdf = pikepdf.open(path)
                apply_patches_pikepdf(pdf, patches)
                _patched_pdf[key] = pdf
        elif path in _worker_docs or os.path.abspath(path) in _worker_docs:
            pdf = _worker_docs[os.path.abspath(path)]["pdf"]
        else:
            pdf = own = pikepdf.open(path)
    try:
        reports, _tot = flatten_pdf(pdf, keep_white=keep_white, pages=list(pages),
                                    dry_run=True)
        by_page = reports_by_page(reports)
        return {int(i): int((by_page.get(int(i)) or {}).get("changed") or 0)
                for i in pages}
    finally:
        if own is not None:
            try:
                own.close()
            except Exception:
                pass


def apply_patches_pikepdf(pdf, patches):
    """Replay toblack.apply_patches edits onto a pikepdf view of the same file."""
    import pikepdf
    for kind, key, data in patches or []:
        try:
            if kind == "stream":
                obj = pdf.get_object((int(key), 0))
                if isinstance(obj, pikepdf.Stream):
                    obj.write(data)
            elif kind == "contents":
                page = pdf.pages[int(key)]
                page.obj.Contents = pdf.make_stream(data)
        except Exception:
            pass


def _call_color_scan(path, pages, keep_white, patches):
    if not patches:
        # Reuse the document this worker already holds for page scans.
        try:
            _open_worker_docs(path)
        except Exception:
            pass
    return color_scan_pages(path, pages, keep_white=keep_white, patches=patches)
