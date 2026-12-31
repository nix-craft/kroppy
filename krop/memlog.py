# -*- coding: utf-8 -*-
"""Memory totals and activity in the run log, plus a soft memory guard.

While kroppy is busy (save, analysis, color scan, trim-all, previews) a
background thread writes one compact MEM line about every 5 seconds:

  MEM    save: hard crop page 3/22 | main 412 MB, workers 1,530 MB (4), combined 1,942 MB, avail 18,201 MB (58%), swap 2,689 MB | largest raster 9689x13786 packed 16.0 MB (CCITT decode)

A MEM line is also written at each step boundary (begin/end of an activity).
When idle nothing is logged and the thread only wakes to check the busy count.

Soft guard: if combined RSS exceeds about 40% of RAM, or available memory
drops below 15% of RAM, a MEM WARN line is written and worker counts for new
parallel work are limited to 1 until memory recovers (with hysteresis).
"""
import os, sys, threading, time

INTERVAL = 5.0
HIGH_COMBINED_FRACTION = 0.40
LOW_AVAILABLE_FRACTION = 0.15
RECOVER_COMBINED_FRACTION = 0.35
RECOVER_AVAILABLE_FRACTION = 0.20

_lock = threading.Lock()
_busy = {}            # activity name -> count
_detail = ""          # current step description
_thread = None
_stop = False
_largest = None       # (pixels, w, h, nbytes, what)
_limited = False
_last_warn = 0.0
_log_fn = None
_watchers = {}        # activity -> callable returning True while still busy


def _log(kind, msg):
    try:
        if _log_fn is not None:
            _log_fn(kind, msg)
            return
        from krop.activitylog import log
        log(kind, msg)
    except Exception:
        pass


def _read_rss_kb(pid):
    try:
        with open("/proc/%d/status" % int(pid)) as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except Exception:
        pass
    return 0


def _children(pid):
    kids = []
    try:
        for tid in os.listdir("/proc/%d/task" % int(pid)):
            try:
                with open("/proc/%d/task/%s/children" % (int(pid), tid)) as fh:
                    kids.extend(int(x) for x in fh.read().split())
            except Exception:
                pass
    except Exception:
        pass
    return kids


def _descendants(pid):
    out, todo = [], [int(pid)]
    while todo:
        for kid in _children(todo.pop()):
            if kid not in out:
                out.append(kid)
                todo.append(kid)
    return out


def _meminfo():
    info = {}
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0])
    except Exception:
        pass
    return info


def snapshot():
    """Memory numbers in MB: main, workers, worker count, combined, available, total, swap used."""
    main = _read_rss_kb(os.getpid())
    kids = _descendants(os.getpid())
    workers = sum(_read_rss_kb(k) for k in kids)
    mi = _meminfo()
    total = mi.get("MemTotal", 0)
    avail = mi.get("MemAvailable", 0)
    swap = mi.get("SwapTotal", 0) - mi.get("SwapFree", 0)
    return {
        "main": main / 1024.0, "workers": workers / 1024.0, "nworkers": len(kids),
        "combined": (main + workers) / 1024.0, "avail": avail / 1024.0,
        "total": total / 1024.0, "swap": swap / 1024.0,
    }


def note_raster(w, h, nbytes, what=""):
    """Remember the largest raster allocated during the current step."""
    global _largest
    px = int(w) * int(h)
    with _lock:
        if _largest is None or px > _largest[0]:
            _largest = (px, int(w), int(h), int(nbytes), str(what))


def _fmt_mb(n):
    return "{:,.0f} MB".format(n)


def _activity_text():
    with _lock:
        names = [k for k, v in _busy.items() if v > 0]
        detail = _detail
    text = ", ".join(names) if names else "idle"
    if detail:
        text += ": " + detail
    return text


def format_line(snap=None):
    s = snap or snapshot()
    pct = (100.0 * s["avail"] / s["total"]) if s["total"] else 0.0
    msg = "%s | main %s, workers %s (%d), combined %s, avail %s (%.0f%%), swap %s" % (
        _activity_text(), _fmt_mb(s["main"]), _fmt_mb(s["workers"]), s["nworkers"],
        _fmt_mb(s["combined"]), _fmt_mb(s["avail"]), pct, _fmt_mb(s["swap"]))
    with _lock:
        lr = _largest
    if lr is not None:
        msg += " | largest raster %dx%d %.1f MB (%s)" % (lr[1], lr[2], lr[3] / 1048576.0, lr[4])
    if _limited:
        msg += " | workers limited to 1"
    return msg


def check_guard(snap=None):
    """Update the soft guard; log MEM WARN when entering the limited state."""
    global _limited, _last_warn
    s = snap or snapshot()
    if not s["total"]:
        return _limited
    combined_frac = s["combined"] / s["total"]
    avail_frac = s["avail"] / s["total"]
    if not _limited:
        reasons = []
        if combined_frac > HIGH_COMBINED_FRACTION:
            reasons.append("combined %s is %.0f%% of RAM" % (_fmt_mb(s["combined"]), 100 * combined_frac))
        if avail_frac < LOW_AVAILABLE_FRACTION:
            reasons.append("available %s is %.0f%% of RAM" % (_fmt_mb(s["avail"]), 100 * avail_frac))
        if reasons:
            _limited = True
            _last_warn = time.time()
            _log("MEM", "WARN " + "; ".join(reasons) + "; new parallel work runs one at a time | " + format_line(s))
    else:
        if combined_frac < RECOVER_COMBINED_FRACTION and avail_frac > RECOVER_AVAILABLE_FRACTION:
            _limited = False
            _log("MEM", "recovered; parallel work allowed again | " + format_line(s))
        elif time.time() - _last_warn > 30:
            _last_warn = time.time()
            _log("MEM", "WARN still under memory pressure | " + format_line(s))
    return _limited


def limited():
    """True while the soft guard asks for serialized work."""
    return _limited


def limit_workers(n):
    """Worker count to use for new parallel work (1 while the guard is active)."""
    try:
        n = max(1, int(n))
    except Exception:
        n = 1
    return 1 if _limited else n


def log_now(prefix=""):
    s = snapshot()
    check_guard(s)
    _log("MEM", (prefix + " " if prefix else "") + format_line(s))


def set_detail(text):
    global _detail
    with _lock:
        _detail = str(text or "")


def watch(activity, fn):
    """End activity automatically once fn() returns False (checked about every 0.5 s)."""
    with _lock:
        _watchers[activity] = fn

def _check_watchers():
    with _lock:
        items = [(a, f) for a, f in _watchers.items() if _busy.get(a, 0) > 0]
    for a, f in items:
        try:
            still = bool(f())
        except Exception:
            still = False
        if not still:
            with _lock:
                _watchers.pop(a, None)
                _busy[a] = 1
            end(a)

def _loop():
    last = 0.0
    while not _stop:
        _check_watchers()
        with _lock:
            busy = any(v > 0 for v in _busy.values())
        if busy:
            now = time.time()
            if now - last >= INTERVAL:
                last = now
                try:
                    log_now()
                except Exception:
                    pass
            time.sleep(0.5)
        else:
            last = 0.0
            time.sleep(1.0)


def _ensure_thread():
    global _thread
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_loop, name="kroppy-memlog", daemon=True)
        _thread.start()


def begin(activity, detail=""):
    global _largest
    with _lock:
        _busy[activity] = _busy.get(activity, 0) + 1
        first = sum(_busy.values()) == 1
    if detail:
        set_detail(detail)
    if first:
        with _lock:
            _largest = None
    _ensure_thread()
    try:
        log_now("begin")
    except Exception:
        pass


def end(activity, detail=""):
    global _detail
    if detail:
        set_detail(detail)
    try:
        log_now("end")
    except Exception:
        pass
    with _lock:
        if _busy.get(activity, 0) > 0:
            _busy[activity] -= 1
        if not any(v > 0 for v in _busy.values()):
            _detail = ""


def is_active(activity):
    with _lock:
        return _busy.get(activity, 0) > 0

def busy():
    with _lock:
        return any(v > 0 for v in _busy.values())


class activity(object):
    """with memlog.activity("save"): ..."""
    def __init__(self, name, detail=""):
        self.name = name
        self.detail = detail
    def __enter__(self):
        begin(self.name, self.detail)
        return self
    def __exit__(self, *exc):
        end(self.name)
        return False

_previews = 0

def preview_started(detail=""):
    global _previews
    with _lock:
        _previews += 1
        first = _busy.get("preview", 0) == 0
    if first:
        begin("preview", detail)
    elif detail:
        set_detail(detail)

def preview_finished():
    global _previews
    with _lock:
        _previews = max(0, _previews - 1)
        done = _previews == 0 and _busy.get("preview", 0) > 0
    if done:
        end("preview")
