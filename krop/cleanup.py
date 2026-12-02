# -*- coding: utf-8 -*-
"""1-bit cleanup: despeckle, fill solid holes, and straighten edges.

This module is a port of desky-scan-tools/pdf-fill-solid.py (commit 7ff95a3).
The functions fill, _edge_top, and straighten, and the fill/edge stages of
apply_cleanup, must stay in lockstep with that script.

Any change or improvement here MUST also be applied to the standalone
pdf-fill-solid.py (and vice versa). Keep tests/test_cleanup_parity.py passing.
"""
import time

import numpy as np

# Pixel sizes in settings are at 600 dpi and are scaled by (dpi/600).
_REF_DPI = 600.0

# QSettings keys and defaults. Fill/edge defaults match pdf-fill-solid.py;
# despeckle is kroppy-only and is off by default.
DEFAULTS = {
    "Cleanup/Despeckle": False,
    "Cleanup/DespeckleSize": 4,
    "Cleanup/Fill": True,
    "Cleanup/MaxHole": 16,
    "Cleanup/Surround": 0.85,
    "Cleanup/Density": 0.6,
    "Cleanup/Window": 15,
    "Cleanup/Edges": True,
    "Cleanup/EdgeMinRun": 12,
    "Cleanup/EdgeMaxNotch": 1,
    "Cleanup/EdgeBumps": True,
    "Cleanup/EdgePasses": 2,
}


class CleanupSettings(object):
    """Cleanup options, with the same numeric defaults as pdf-fill-solid.py."""

    __slots__ = (
        "despeckle", "despeckle_size", "fill", "max_hole", "surround",
        "density", "window", "edges", "edge_min_run", "edge_max_notch",
        "edge_bumps", "edge_passes",
    )

    def __init__(self, despeckle=False, despeckle_size=4, fill=True,
                 max_hole=16, surround=0.85, density=0.6, window=15,
                 edges=True, edge_min_run=12, edge_max_notch=1,
                 edge_bumps=True, edge_passes=2):
        self.despeckle = bool(despeckle)
        self.despeckle_size = int(despeckle_size)
        self.fill = bool(fill)
        self.max_hole = int(max_hole)
        self.surround = float(surround)
        self.density = float(density)
        self.window = int(window)
        self.edges = bool(edges)
        self.edge_min_run = int(edge_min_run)
        self.edge_max_notch = int(edge_max_notch)
        self.edge_bumps = bool(edge_bumps)
        self.edge_passes = int(edge_passes)

    def enabled(self):
        return bool(
            (self.despeckle and self.despeckle_size > 0)
            or self.fill or self.edges)

    def key(self):
        """Cache key. A change of any setting produces a different key."""
        if not self.enabled():
            return "off"
        return "d%s-%s_f%s-%s-%.4f-%.4f-%s_e%s-%s-%s-%s-%s" % (
            int(self.despeckle), self.despeckle_size,
            int(self.fill), self.max_hole, self.surround, self.density, self.window,
            int(self.edges), self.edge_min_run, self.edge_max_notch,
            int(self.edge_bumps), self.edge_passes)


def _bool(value, default):
    if value in (None, ""):
        return bool(default)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes", "on")


def _int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def _float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


# Tests and the UI can pin the active options so a QSettings miss cannot
# silently apply the script defaults in an unexpected process.
_active = None


def set_active(opts):
    global _active
    _active = opts


def load_settings(settings=None):
    """Read Cleanup/* from QSettings, or from a mapping."""
    if settings is None and _active is not None:
        return _active
    if settings is None:
        try:
            from krop.qt import QSettings
            settings = QSettings()
        except Exception:
            return CleanupSettings()

    def val(key):
        default = DEFAULTS[key]
        try:
            return settings.value(key, default)
        except Exception:
            return default

    return CleanupSettings(
        despeckle=_bool(val("Cleanup/Despeckle"), False),
        despeckle_size=_int(val("Cleanup/DespeckleSize"), 4),
        fill=_bool(val("Cleanup/Fill"), True),
        max_hole=_int(val("Cleanup/MaxHole"), 16),
        surround=_float(val("Cleanup/Surround"), 0.85),
        density=_float(val("Cleanup/Density"), 0.6),
        window=_int(val("Cleanup/Window"), 15),
        edges=_bool(val("Cleanup/Edges"), True),
        edge_min_run=_int(val("Cleanup/EdgeMinRun"), 12),
        edge_max_notch=_int(val("Cleanup/EdgeMaxNotch"), 1),
        edge_bumps=_bool(val("Cleanup/EdgeBumps"), True),
        edge_passes=_int(val("Cleanup/EdgePasses"), 2),
    )


def save_settings(opts, settings=None):
    if settings is None:
        from krop.qt import QSettings
        settings = QSettings()
    pairs = {
        "Cleanup/Despeckle": "true" if opts.despeckle else "false",
        "Cleanup/DespeckleSize": str(int(opts.despeckle_size)),
        "Cleanup/Fill": "true" if opts.fill else "false",
        "Cleanup/MaxHole": str(int(opts.max_hole)),
        "Cleanup/Surround": str(opts.surround),
        "Cleanup/Density": str(opts.density),
        "Cleanup/Window": str(int(opts.window)),
        "Cleanup/Edges": "true" if opts.edges else "false",
        "Cleanup/EdgeMinRun": str(int(opts.edge_min_run)),
        "Cleanup/EdgeMaxNotch": str(int(opts.edge_max_notch)),
        "Cleanup/EdgeBumps": "true" if opts.edge_bumps else "false",
        "Cleanup/EdgePasses": str(int(opts.edge_passes)),
    }
    for key, value in pairs.items():
        settings.setValue(key, value)
    set_active(opts)


def current_cleanup_key():
    return load_settings().key()


def scale_params(opts, dpi):
    """Convert 600-dpi sizes to this image's dpi, as pdf-fill-solid.py process() does."""
    s = (float(dpi or _REF_DPI) / _REF_DPI)
    return {
        "despeckle_n": max(1, int(round(opts.despeckle_size * s * s))) if opts.despeckle else 0,
        "max_hole": max(1, int(round(opts.max_hole * s * s))),
        "window": max(3, int(round(opts.window * s)) | 1),
        "edge_min_run": max(4, int(round(opts.edge_min_run * s))),
    }


# --- port of pdf-fill-solid.py (commit 7ff95a3) ---------------------------

def fill(black, max_hole, surround, density, window):
    """Fill small white holes inside solid black.

    Port of desky-scan-tools/pdf-fill-solid.py (commit 7ff95a3, function fill).
    Any change or improvement here MUST also be applied to the standalone
    pdf-fill-solid.py (and vice versa). Keep tests/test_cleanup_parity.py passing.
    """
    from scipy import ndimage as ndi
    white = ~black
    lab, n = ndi.label(white)                      # 4-connectivity
    if n == 0:
        return black.copy(), 0
    area = np.bincount(lab.ravel(), minlength=n + 1)
    cand = area <= max_hole
    cand[0] = False
    # ring = 8-neighbour dilation minus the component; black fraction of ring
    small = cand[lab]
    sl = lab * small
    dil = ndi.grey_dilation(sl, size=(3, 3))       # label spreads into ring
    ring = (dil > 0) & (sl == 0)
    tot = np.bincount(dil[ring], minlength=n + 1)
    blk = np.bincount(dil[ring & black], minlength=n + 1)
    # (where two small comps are adjacent the larger label wins; fine)
    frac = np.where(tot > 0, blk / np.maximum(tot, 1), 0)
    loc = ndi.uniform_filter(black.astype(np.float32), size=window)
    locmean = ndi.mean(loc, lab, index=np.arange(n + 1)) if n else []
    ok = cand & (frac >= surround) & (np.asarray(locmean) >= density)
    out = black | ok[lab]
    return out, int(area[ok].sum())


def _edge_top(b, L, max_notch, bumps):
    """Straighten 'top' edges (black below, white above) of array b.

    Port of desky-scan-tools/pdf-fill-solid.py (commit 7ff95a3, function _edge_top).
    Any change or improvement here MUST also be applied to the standalone
    pdf-fill-solid.py (and vice versa). Keep tests/test_cleanup_parity.py passing.

    Row y is an edge line at x if, over a window of L px along the row:
      row y is >= 50% black, row y+1 (inside) >= 75% black, and either
      row y-1 (outside) is >= 70% white (edge row) or row y >= 75% (interior).
    Notches: white runs on row y of length <= max_notch, black on both
    sides along the row and black directly behind (y+1) -> filled.
    Bumps: isolated black px on a row <= 30% black, with a >= 50% black
    edge row behind it and a >= 90% white row outside -> removed.  Windows that do not sit on one straight
    row (curves, corners, diagonals) fail the inside/outside tests.
    """
    from scipy import ndimage as ndi
    H, W = b.shape
    f = b.astype(np.float32)
    m = ndi.uniform_filter1d(f, size=L, axis=1, mode="constant")
    add = np.zeros_like(b)
    rem = np.zeros_like(b)
    mo = np.zeros_like(m)
    mo[1:] = m[:-1]          # outside row mean
    mi = np.zeros_like(m)
    mi[:-1] = m[1:]          # inside row mean
    bi = np.zeros_like(b)
    bi[:-1] = b[1:]          # pixel behind
    # edge line: mostly-black row with white outside, or a solid interior row
    line = (m >= 0.5) & (mi >= 0.75) & ((mo <= 0.3) | (m >= 0.75))
    # notch fill: white runs along the row of length <= max_notch
    wh = ~b
    lab, n = ndi.label(wh, structure=[[0, 0, 0], [1, 1, 1], [0, 0, 0]])
    if n:
        ln = np.bincount(lab.ravel(), minlength=n + 1)
        lft = np.zeros_like(b)
        lft[:, 1:] = b[:, :-1]
        rgt = np.zeros_like(b)
        rgt[:, :-1] = b[:, 1:]
        # run is bounded by black at both ends; check via min/max column
        short = (ln <= max_notch)
        short[0] = False
        cand = wh & short[lab] & line & bi
        # every pixel of a run must qualify, and run ends must be black
        okrun = np.ones(n + 1, bool)
        okrun[0] = False
        bad = np.bincount(lab[wh & short[lab] & ~cand], minlength=n + 1) > 0
        okrun &= ~bad
        endL = np.bincount(lab[wh & lft], minlength=n + 1)
        endR = np.bincount(lab[wh & rgt], minlength=n + 1)
        # pixel touching black on left = run start; right = run end
        okrun &= short & (endL > 0) & (endR > 0)
        add = wh & okrun[lab] & cand
    if bumps:
        lft = np.zeros_like(b)
        lft[:, 1:] = b[:, :-1]
        rgt = np.zeros_like(b)
        rgt[:, :-1] = b[:, 1:]
        out = np.zeros_like(b)
        out[1:] = b[:-1]
        rem = b & ~lft & ~rgt & ~out & bi & (m <= 0.3) & (mi >= 0.5) & (mo <= 0.1)
    return add, rem


def straighten(black, L, max_notch, bumps=True):
    """Straighten horizontal and vertical edges.

    Port of desky-scan-tools/pdf-fill-solid.py (commit 7ff95a3, function straighten).
    Any change or improvement here MUST also be applied to the standalone
    pdf-fill-solid.py (and vice versa). Keep tests/test_cleanup_parity.py passing.
    """
    add = np.zeros_like(black)
    rem = np.zeros_like(black)
    for k in range(4):                     # top, left, bottom, right edges
        r = np.rot90(black, k)
        a_, r_ = _edge_top(np.ascontiguousarray(r), L, max_notch, bumps)
        add |= np.rot90(a_, -k)
        rem |= np.rot90(r_, -k)
    rem &= ~add
    return (black | add) & ~rem, int(add.sum()), int(rem.sum())


def apply_cleanup(black, opts=None, dpi=600):
    """Despeckle, then fill holes, then straighten edges.

    ``black`` is a boolean array, True where there is ink. The fill and
    edge stages are a port of pdf-fill-solid.py process() (commit 7ff95a3);
    any change there or here MUST be applied to both, and the parity test
    must be kept passing. Despeckle uses krop.desky.despeckle and is
    kroppy-only.
    """
    t0 = time.perf_counter()
    out = np.asarray(black, dtype=bool)
    if out.ndim > 2:
        out = out[..., 0] > 0
    stats = {
        "despeckled": 0, "filled": 0, "straightened": 0,
        "added": 0, "removed": 0,
    }
    opts = opts if opts is not None else load_settings()
    if opts is None or not opts.enabled():
        stats["ms"] = (time.perf_counter() - t0) * 1000.0
        return out, stats
    scaled = scale_params(opts, dpi)
    if opts.despeckle and scaled["despeckle_n"] > 0:
        from krop.desky import despeckle
        before = out
        cleaned = despeckle(out, scaled["despeckle_n"])
        stats["despeckled"] = int((before & ~cleaned).sum())
        out = cleaned
    if opts.fill:
        out, changed = fill(
            out, scaled["max_hole"], opts.surround, opts.density, scaled["window"])
        stats["filled"] = int(changed)
    if opts.edges:
        L = scaled["edge_min_run"]
        total_ad = 0
        total_rm = 0
        for _ in range(max(1, int(opts.edge_passes))):
            out, ad, rm = straighten(out, L, opts.edge_max_notch, opts.edge_bumps)
            total_ad += ad
            total_rm += rm
            if ad + rm == 0:
                break
        stats["added"] = int(total_ad)
        stats["removed"] = int(total_rm)
        stats["straightened"] = int(total_ad + total_rm)
    stats["ms"] = (time.perf_counter() - t0) * 1000.0
    return out, stats


def log_cleanup(page, xref, stats, skipped=None):
    """Write a CLEANUP line for one image."""
    try:
        from krop.activitylog import log
        if skipped:
            log("CLEANUP", "skip page=%s xref=%s %s" % (page, xref, skipped))
            return
        log("CLEANUP", "page=%s xref=%s despeckled=%s filled=%s straightened=%s time=%.0fms" % (
            page, xref,
            int(stats.get("despeckled") or 0),
            int(stats.get("filled") or 0),
            int(stats.get("straightened") or 0),
            float(stats.get("ms") or 0),
        ))
    except Exception:
        pass


# Buttons stay disabled until an image is already on a 1-bit target.
# Do not auto-switch color or gray pages; the user picks JBIG2/CCITT first.
HINT_NEED_STEPS = (
    "Turn on Despeckle, Fill solid holes, or Straighten edges first.")
HINT_NEED_ONEBIT = (
    "Set images to a 1-bit target (JBIG2/CCITT) first, "
    "e.g. Target for all images = 1bpp")


def is_bilevel_target(target_id, image=None):
    """True if the current target is 1-bit (jbig2, 1bpp/CCITT, or keep of one)."""
    tid = str(target_id or "")
    if tid in ("jbig2", "1bpp", "ccitt"):
        return True
    if tid == "keep" and image is not None:
        filt = str(image.get("filter_name") or image.get("filter") or "").upper()
        if "JBIG2" in filt or "CCITT" in filt:
            return True
        kind = str(image.get("kind") or "").lower()
        if kind in ("bilevel", "bw", "1bit", "1bpp"):
            return True
        try:
            if int(image.get("bpp") or 0) == 1:
                return True
        except (TypeError, ValueError):
            pass
    return False


def image_target(image, choices=None):
    """The target currently chosen for this image."""
    image = image or {}
    xref = image.get("xref")
    share = image.get("share_key") or ""
    if choices:
        for key in (share, str(xref) if xref is not None else ""):
            if key and choices.get(key):
                return choices.get(key)
    return image.get("chosen_target") or image.get("target") or "keep"


def bilevel_work_target(image, target_id):
    """Encode target used when running cleanup. keep of a 1-bit image stays 1-bit."""
    tid = str(target_id or "")
    if tid in ("jbig2", "1bpp", "ccitt"):
        return "jbig2" if tid == "jbig2" else "1bpp"
    if tid == "keep" and image is not None:
        filt = str(image.get("filter_name") or image.get("filter") or "").upper()
        if "JBIG2" in filt:
            return "jbig2"
        return "1bpp"
    return tid or "jbig2"


def format_action_results(scope, rows, skipped, wall_ms):
    """Plain-text summary of a Clean up this page / all pages run."""
    n = len(rows or [])
    scope_label = "this page" if scope == "page" else "all pages"
    noun = "image" if n == 1 else "images"
    lines = ["Cleaned %d %s (%s) in %.0f ms" % (n, noun, scope_label, float(wall_ms or 0))]
    tot_d = tot_f = tot_s = 0
    for row in rows or []:
        d = int(row.get("despeckled") or 0)
        f = int(row.get("filled") or 0)
        s = int(row.get("straightened") or 0)
        tot_d += d
        tot_f += f
        tot_s += s
        lines.append(
            "page %s xref %s  despeckled=%s  filled=%s  straightened=%s  %.0fms" % (
                row.get("page"), row.get("xref"), d, f, s, float(row.get("ms") or 0)))
    if rows:
        lines.append("total  despeckled=%s  filled=%s  straightened=%s" % (tot_d, tot_f, tot_s))
    nskip = len(skipped or [])
    if nskip:
        skip_noun = "image" if nskip == 1 else "images"
        lines.append("skipped %d %s (not 1-bit)" % (nskip, skip_noun))
    return "\n".join(lines)

