# -*- coding: utf-8 -*-
"""Read-only memory reporting and object-tree browsing for the control socket.

Nothing here evaluates code. Attributes come from __dict__ and slots only,
so properties are never evaluated. The only methods called are the Qt size
getters on QImage/QPixmap (width, height, depth), which have no side
effects. Walks are bounded by node count, depth and time so the GUI thread
cannot hang.
"""
import os
import sys
import time
import types

_SKIP_TYPES = (
    types.ModuleType, types.FunctionType, types.BuiltinFunctionType,
    types.MethodType, types.BuiltinMethodType, type, types.CodeType,
    types.FrameType, types.TracebackType, types.GeneratorType,
)
_ATOMS = (int, float, bool, complex, bytes, bytearray, str, type(None))


def _read_status(pid):
    out = {}
    try:
        with open("/proc/%d/status" % int(pid)) as fh:
            for line in fh:
                if line.startswith(("VmRSS:", "VmHWM:", "VmSwap:", "VmSize:", "Name:")):
                    key, _, val = line.partition(":")
                    parts = val.split()
                    if key == "Name":
                        out["name"] = val.strip()
                    elif parts:
                        out[key] = int(parts[0]) * 1024
    except (OSError, ValueError):
        pass
    return out


def _children(pid):
    kids = set()
    try:
        tasks = os.listdir("/proc/%d/task" % int(pid))
    except OSError:
        return []
    for tid in tasks:
        try:
            with open("/proc/%d/task/%s/children" % (int(pid), tid)) as fh:
                kids.update(int(x) for x in fh.read().split())
        except (OSError, ValueError):
            pass
    return sorted(kids)


def _descendants(pid, limit=64):
    found, todo = [], [pid]
    while todo and len(found) < limit:
        for kid in _children(todo.pop()):
            if kid not in found:
                found.append(kid)
                todo.append(kid)
    return found


def _cmdline(pid):
    try:
        with open("/proc/%d/cmdline" % int(pid), "rb") as fh:
            return fh.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()[:120]
    except OSError:
        return ""


def _pool_pids():
    wp = sys.modules.get("krop.workpool")
    pool = getattr(wp, "_pool", None) if wp is not None else None
    pids = []
    for proc in list(getattr(pool, "_pool", None) or []):
        pid = getattr(proc, "pid", None)
        if isinstance(pid, int):
            pids.append(pid)
    return pids


def _instance_dict(obj):
    try:
        d = object.__getattribute__(obj, "__dict__")
    except Exception:
        return {}
    return d if isinstance(d, dict) else {}


def _slots(obj):
    out = {}
    try:
        mro = type(obj).__mro__
    except Exception:
        return out
    for cls in mro:
        slots = cls.__dict__.get("__slots__")
        if not slots:
            continue
        if isinstance(slots, str):
            slots = (slots,)
        for name in slots:
            if name in ("__dict__", "__weakref__") or name in out:
                continue
            descr = cls.__dict__.get(name)
            if descr is None:
                continue
            try:
                out[name] = descr.__get__(obj, cls)
            except Exception:
                pass
    return out


def _attr(obj, name):
    d = _instance_dict(obj)
    if name in d:
        return d[name]
    return _slots(obj).get(name)


def _viewer(window):
    if window is None:
        return None
    v = _attr(window, "_viewer")
    if v is not None:
        return v
    for val in list(_instance_dict(window).values()):
        if "_preview_cache" in _instance_dict(val):
            return val
    return None


def _is_numpy(obj):
    t = type(obj)
    return t.__name__ == "ndarray" and t.__module__.split(".")[0] == "numpy"


def _len_bytes(obj):
    n = getattr(obj, "nbytes", None)
    if isinstance(n, int):
        return n
    try:
        return len(obj)
    except Exception:
        return sys.getsizeof(obj)


def _np_buffer(arr):
    """(key, bytes) of the buffer an array ultimately shares."""
    base = arr
    for _ in range(16):
        try:
            b = base.base
        except Exception:
            b = None
        if b is None:
            break
        if _is_numpy(b):
            base = b
            continue
        return ("obj", id(b)), _len_bytes(b)
    try:
        n = int(base.nbytes)
    except Exception:
        n = 0
    return ("arr", id(base)), n


def _qt_image_bytes(obj):
    name = type(obj).__name__
    if name not in ("QImage", "QPixmap", "QBitmap"):
        return None
    try:
        w = int(obj.width())
        h = int(obj.height())
    except Exception:
        return 0
    bpp = 4
    if name == "QImage":
        try:
            d = int(obj.depth())
            if d > 0:
                bpp = max(1, (d + 7) // 8)
        except Exception:
            pass
    return w * h * bpp


# Attribute names that usually point back to the object that owns this one.
_OWNER_ATTRS = frozenset((
    "parent", "_parent", "parent_widget", "_parent_widget", "parentWidget",
    "parent_item", "_parent_item", "parentItem", "owner", "_owner",
    "mainwindow", "_mainwindow", "main_window", "_main_window",
    "win", "_win", "window", "_window",
))
# Other attributes are owners when the target also holds the referring object.
_PEER_OWNER_ATTRS = frozenset((
    "viewer", "view", "_view", "panel", "_panel", "scene", "_scene",
    "controller", "_controller", "server", "_server", "dock", "_dock",
))
_MAX_BACKREFS = 50


def _join(label):
    label = str(label)
    if label.startswith("[") and label.endswith("]"):
        return label
    return "." + label


def _owner_reference(label, current, child):
    """True for a named reference from an object to its parent or owner."""
    if isinstance(current, (dict, list, tuple, set, frozenset)):
        return False
    if isinstance(child, _ATOMS) or child is None:
        return False
    if label in _OWNER_ATTRS:
        return not isinstance(child, (dict, list, tuple, set, frozenset))
    if label in _PEER_OWNER_ATTRS:
        cid = id(current)
        for value in _instance_dict(child).values():
            if id(value) == cid:
                return True
    return False


class _Sizer(object):
    def __init__(self, deadline, max_nodes=300000, max_depth=40, blocked=None):
        self.deadline = deadline
        self.max_nodes = max_nodes
        self.max_depth = max_depth
        self.seen = set()
        self.buffers = set()
        self.nodes = 0
        self.truncated = False
        # blocked maps id -> object; None keeps plain sizing for cache reports.
        self.blocked = blocked
        self.back_references = []
        self.back_reference_count = 0
        self._on_stack = set()

    def _back(self, obj):
        self.back_reference_count += 1
        if len(self.back_references) < _MAX_BACKREFS:
            path = ""
            for _oid, label in self._path:
                path += _join(label) if path or _join(label).startswith("[") else str(label)
            self.back_references.append({
                "path": path,
                "type": type(obj).__name__,
                "back_reference": True,
            })
        return 0

    def size(self, obj, depth):
        if self.blocked is None:
            return self._size(obj, depth)
        if not hasattr(self, "_path"):
            self._path = []
        oid = id(obj)
        if not isinstance(obj, _ATOMS) and (oid in self.blocked or oid in self._on_stack):
            return self._back(obj)
        self._on_stack.add(oid)
        try:
            return self._size(obj, depth)
        finally:
            self._on_stack.discard(oid)

    def _size(self, obj, depth):
        if self.nodes >= self.max_nodes or ((self.nodes & 511) == 0 and time.monotonic() > self.deadline):
            self.truncated = True
            return 0
        self.nodes += 1
        oid = id(obj)
        if oid in self.seen:
            return 0
        self.seen.add(oid)
        t = type(obj)
        if issubclass(t, _SKIP_TYPES):
            return 0
        if _is_numpy(obj):
            key, n = _np_buffer(obj)
            if key in self.buffers:
                return 0
            self.buffers.add(key)
            return n
        qn = _qt_image_bytes(obj)
        if qn is not None:
            return qn
        try:
            own = sys.getsizeof(obj)
        except Exception:
            own = 0
        if isinstance(obj, _ATOMS):
            return own
        if depth >= self.max_depth:
            self.truncated = True
            return own
        total = own
        if self.blocked is None:
            for _label, child in _children_of(obj):
                total += self.size(child, depth + 1)
            return total
        for label, child in _children_of(obj):
            self._path.append((id(child), label))
            try:
                if _owner_reference(label, obj, child):
                    self._back(child)
                else:
                    total += self.size(child, depth + 1)
            finally:
                self._path.pop()
        return total


def _short(value, limit=60):
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "..."
    if isinstance(value, (int, float, bool, type(None))):
        return value
    if isinstance(value, (bytes, bytearray)):
        return "<%d bytes>" % len(value)
    return "<%s>" % type(value).__name__


def _key_label(key):
    if isinstance(key, str):
        return key if len(key) <= 60 else key[:60] + "..."
    if isinstance(key, (int, float, bool, type(None))):
        return repr(key)
    if isinstance(key, tuple):
        return "(" + ", ".join(str(_key_label(k)) for k in key) + ")"
    return "<%s>" % type(key).__name__


def _children_of(obj):
    """List of (label, child) without calling methods on obj."""
    out = []
    if isinstance(obj, dict):
        try:
            items = list(obj.items())
        except RuntimeError:
            items = []
        for k, v in items:
            out.append((_key_label(k), v))
        return out
    if isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            out.append(("[%d]" % i, v))
        return out
    if isinstance(obj, (set, frozenset)):
        for i, v in enumerate(list(obj)):
            out.append(("{%d}" % i, v))
        return out
    if isinstance(obj, _ATOMS) or isinstance(obj, _SKIP_TYPES) or _is_numpy(obj):
        return out
    d = dict(_instance_dict(obj))
    for k, v in _slots(obj).items():
        d.setdefault(k, v)
    for k, v in d.items():
        out.append((str(k), v))
    return out


def _length(obj):
    if isinstance(obj, (dict, list, tuple, set, frozenset, str, bytes, bytearray)):
        try:
            return len(obj)
        except Exception:
            return None
    if _is_numpy(obj):
        try:
            return int(obj.size)
        except Exception:
            return None
    kids = _children_of(obj)
    return len(kids) if kids else None


def _cache_report(name, cache, budget, lock=None):
    try:
        if lock is not None:
            with lock:
                items = list(cache.items())
        else:
            items = list(cache.items())
    except Exception as exc:
        return {"name": name, "error": str(exc)}
    sizer = _Sizer(time.monotonic() + 1.0)
    total = 0
    for key, value in items:
        total += sizer.size(key, 0) + sizer.size(value, 0)
    rep = {"name": name, "entries": len(items), "bytes": total, "budget": budget}
    if sizer.truncated:
        rep["truncated"] = True
    return rep


def known_caches(window=None):
    caches = []
    pi = sys.modules.get("krop.pdfimage")
    if pi is not None:
        live_lock = None
        try:
            live_lock = pi._live_lock()
        except Exception:
            pass
        caches.append(_cache_report("pdfimage._CACHE", pi._CACHE, getattr(pi, "CACHE_BUDGET", None),
                                    getattr(pi, "_CACHE_LOCK", None)))
        caches.append(_cache_report("pdfimage._APPLIED", pi._APPLIED, None, getattr(pi, "_APPLIED_LOCK", None)))
        caches.append(_cache_report("pdfimage._SAVE", pi._SAVE, None))
        caches.append(_cache_report("pdfimage._LIVE", pi._LIVE, None, live_lock))
    it = sys.modules.get("krop.imagetarget")
    if it is not None:
        lock = getattr(it, "_SOURCE_LOCK", None)
        caches.append(_cache_report("imagetarget._PIXELS", it._PIXELS, getattr(it, "PIXELS_BUDGET", None), lock))
        caches.append(_cache_report("imagetarget._STREAMS", it._STREAMS, getattr(it, "STREAMS_BUDGET", None), lock))
        if hasattr(it, "_ENCODE_WAIT"):
            caches.append(_cache_report("imagetarget._ENCODE_WAIT", it._ENCODE_WAIT, None))
    wp = sys.modules.get("krop.workpool")
    if wp is not None:
        for attr in ("_worker_docs", "_patched_pdf"):
            if hasattr(wp, attr):
                caches.append(_cache_report("workpool." + attr, getattr(wp, attr), None))
    viewer = _viewer(window)
    if viewer is not None:
        pc = _attr(viewer, "_preview_cache")
        if isinstance(pc, dict):
            caches.append(_cache_report("viewer._preview_cache", pc, None))
    return caches


def memory_report(window=None):
    pid = os.getpid()
    st = _read_status(pid)
    proc = {
        "pid": pid,
        "rss": st.get("VmRSS"),
        "peak_rss": st.get("VmHWM"),
        "swap": st.get("VmSwap"),
        "vmsize": st.get("VmSize"),
    }
    if proc["peak_rss"] is None:
        try:
            import resource
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            proc["peak_rss"] = peak if sys.platform == "darwin" else peak * 1024
        except Exception:
            pass
    pool = set(_pool_pids())
    workers = []
    total_rss = total_swap = 0
    for kid in _descendants(pid):
        ks = _read_status(kid)
        workers.append({"pid": kid, "rss": ks.get("VmRSS"), "peak_rss": ks.get("VmHWM"),
                        "swap": ks.get("VmSwap"), "pool_worker": kid in pool,
                        "cmd": _cmdline(kid)})
        total_rss += ks.get("VmRSS") or 0
        total_swap += ks.get("VmSwap") or 0
    caches = known_caches(window)
    return {
        "process": proc,
        "children": workers,
        "children_rss": total_rss,
        "children_swap": total_swap,
        "caches": caches,
        "cache_bytes": sum(int(c.get("bytes") or 0) for c in caches),
        "units": "bytes",
    }


def roots(window):
    caches = {}
    for mod, names in (("krop.pdfimage", ("_CACHE", "_APPLIED", "_SAVE", "_LIVE")),
                       ("krop.imagetarget", ("_PIXELS", "_STREAMS", "_ENCODE_WAIT")),
                       ("krop.workpool", ("_worker_docs", "_patched_pdf"))):
        m = sys.modules.get(mod)
        if m is None:
            continue
        for n in names:
            if hasattr(m, n):
                caches[mod.split(".")[1] + "." + n] = getattr(m, n)
    viewer = _viewer(window)
    if viewer is not None:
        pc = _attr(viewer, "_preview_cache")
        if isinstance(pc, dict):
            caches["viewer._preview_cache"] = pc
    return {"window": window, "caches": caches}


def parse_path(path):
    """Split a path into ('attr', name) and ('key', text) steps.

    Examples: window.viewer._preview_cache, caches.pdfimage._CACHE,
    caches["pdfimage._CACHE"][('/x.pdf', 12, 'jbig2')].
    """
    import re
    text = str(path or "").strip()
    steps = []
    i, n = 0, len(text)
    name_re = re.compile(r"[^.\[\]]+")
    while i < n:
        c = text[i]
        if c == ".":
            i += 1
            continue
        if c == "[":
            j = i + 1
            depth = 1
            quote = None
            while j < n:
                ch = text[j]
                if quote:
                    if ch == quote:
                        quote = None
                elif ch in "'\"":
                    quote = ch
                elif ch in "[(":
                    depth += 1
                elif ch in "])":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if depth:
                raise ValueError("unbalanced [ in path")
            steps.append(("key", text[i + 1:j].strip()))
            i = j + 1
            continue
        m = name_re.match(text, i)
        if not m:
            raise ValueError("bad path at %r" % text[i:])
        steps.append(("attr", m.group(0).strip()))
        i = m.end()
    return steps


def _parse_key(text):
    import ast
    try:
        return ast.literal_eval(text)
    except Exception:
        return text


def _step(obj, kind, value):
    if kind == "attr":
        if isinstance(obj, dict):
            if value in obj:
                return obj[value]
            for k in list(obj):
                if _key_label(k) == value:
                    return obj[k]
        d = _instance_dict(obj)
        if value in d:
            return d[value]
        s = _slots(obj)
        if value in s:
            return s[value]
        if isinstance(obj, (list, tuple)) and value.isdigit():
            return obj[int(value)]
        raise KeyError("no attribute or key %r" % value)
    key = _parse_key(value)
    if isinstance(obj, (list, tuple)):
        return obj[int(key)]
    if isinstance(obj, dict):
        try:
            if key in obj:
                return obj[key]
        except TypeError:
            pass
        for k in list(obj):
            if _key_label(k) == value or _key_label(k) == _key_label(key):
                return obj[k]
        raise KeyError("no key %s" % value)
    raise KeyError("cannot index a %s" % type(obj).__name__)


def inspect(window, path="", limit=30, time_limit=1.5):
    start = time.monotonic()
    try:
        time_limit = float(time_limit or 1.5)
    except (TypeError, ValueError):
        time_limit = 1.5
    deadline = start + max(0.1, min(time_limit, 5.0))
    try:
        limit = int(limit or 30)
    except (TypeError, ValueError):
        limit = 30
    limit = max(1, min(limit, 200))
    rootmap = roots(window)
    obj = rootmap
    shown = []
    steps = parse_path(path)
    idx = 0
    ancestors = []
    while idx < len(steps):
        ancestors.append(obj)
        kind, value = steps[idx]
        if kind == "attr" and isinstance(obj, dict) and idx + 1 < len(steps) \
                and steps[idx + 1][0] == "attr":
            joined = value + "." + steps[idx + 1][1]
            if joined in obj:
                obj = obj[joined]
                shown.append(joined)
                idx += 2
                continue
        try:
            obj = _step(obj, kind, value)
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            where = ".".join(shown) or "(root)"
            raise KeyError("%s: %s" % (where, exc.args[0] if exc.args else exc))
        shown.append(value if kind == "attr" else "[%s]" % value)
        idx += 1
    is_root = obj is rootmap
    kids = list(rootmap.items()) if is_root else _children_of(obj)
    rows = []
    truncated = False

    def make_sizer(start, when):
        blocked = {id(x): x for x in ancestors}
        if window is not None and start is not window:
            blocked[id(window)] = window
        return _Sizer(when, blocked=blocked)

    all_back = []
    back_count = 0
    for label, child in kids:
        if time.monotonic() > deadline:
            truncated = True
            break
        sizer = make_sizer(child, deadline)
        direct = False
        if not is_root and not isinstance(child, _ATOMS):
            # Each child is below the inspected object, so a reference back to it
            # is also a back-reference.
            sizer.blocked[id(obj)] = obj
            direct = (child is obj or any(child is x for x in ancestors)
                      or (window is not None and child is window)
                      or _owner_reference(label, obj, child))
            if direct:
                sizer.blocked[id(child)] = child
        sizer._path = [(id(child), label)]
        size = sizer.size(child, 0)
        truncated = truncated or sizer.truncated
        row = {
            "name": label,
            "type": type(child).__name__,
            "len": _length(child),
            "size": size,
            "value": _short(child) if isinstance(child, _ATOMS) else None,
        }
        if direct:
            row["back_reference"] = True
        elif sizer.back_references:
            row["back_references"] = sizer.back_references
        back_count += sizer.back_reference_count
        for ref in sizer.back_references:
            if len(all_back) < _MAX_BACKREFS:
                all_back.append(ref)
        rows.append(row)
    rows.sort(key=lambda r: r["size"], reverse=True)
    sizer = make_sizer(obj, deadline + 0.5)
    total = sum(r["size"] for r in rows) if is_root else sizer.size(obj, 0)
    items = rows[:limit]
    return {
        "path": ".".join(shown),
        "type": "roots" if is_root else type(obj).__name__,
        "len": len(rootmap) if is_root else _length(obj),
        "size": total,
        "children": len(kids),
        "shown": len(items),
        "items": items,
        "back_references": all_back,
        "back_reference_count": back_count,
        "truncated": bool(truncated or sizer.truncated or len(items) < len(kids)),
        "elapsed_ms": int((time.monotonic() - start) * 1000),
        "units": "bytes",
    }
