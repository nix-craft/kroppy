# -*- coding: utf-8 -*-
"""Encode a storage target as a PDF image and install it in a working copy.

The file the user opened is never written. A second Document, opened from
the same bytes, receives the replacement streams. PyMuPDF then renders that
document, so masks, decode, ICC, and placement stay MuPDF's problem.

Requires PyMuPDF 1.24 or newer (Document.update_stream, Document.xref_set_key).
That is the generation that warns that ``import fitz`` is deprecated. The
same calls exist on the 1.23 series; 1.24 is the floor exercised with the
viewer on Ubuntu 22.04's pip-installed PyMuPDF.
"""
import os
import threading
import zlib
from collections import OrderedDict

MIN_PYMUPDF = (1, 24)

# (path, xref, target) -> {"encoded", "entry", "stages", "nbytes"}
# Encoded payloads are kept compressed-plane form and under a byte budget
# (least recently used payloads are dropped first; the small measurement
# entry stays). A dropped payload is encoded again when it is needed.
_CACHE = OrderedDict()
_CACHE_LOCK = threading.RLock()
CACHE_BUDGET = 512 * 1024 * 1024


def pymupdf_version():
    """PyMuPDF release as a tuple, e.g. (1, 28, 6). Not the fitz binding number."""
    import pymupdf
    ver = getattr(pymupdf, "version", None)
    text = ""
    if isinstance(ver, (tuple, list)) and len(ver) >= 2:
        text = str(ver[1])
    if not text:
        text = str(getattr(pymupdf, "pymupdf_version", "") or "")
    parts = []
    for piece in text.split("."):
        num = ""
        for ch in piece:
            if ch.isdigit():
                num += ch
            else:
                break
        if not num:
            break
        parts.append(int(num))
    return tuple(parts)


def _compact_plane(encoded):
    """Keep a compact decoded plane so Save can crop it after a hard crop.

    The full RGB reconstruction is dropped. Bilevel is a 0/255 plane plus the
    threshold; gray and indexed keep their already-quantized 2-D arrays.
    """
    if encoded.get("plane") is not None:
        return
    recon = encoded.get("recon")
    if recon is None:
        return
    try:
        import numpy as np
        plane = recon[..., 0] if getattr(recon, "ndim", 0) == 3 else recon
        encoded["plane"] = np.ascontiguousarray(plane, dtype=np.uint8)
        bpc = encoded.get("keys", {}).get("BitsPerComponent")
        codec = str(encoded.get("codec") or "")
        if codec in ("JBIG2", "CCITT") or str(bpc) in ("1", "1"):
            encoded["plane_kind"] = "bilevel"
        else:
            encoded.setdefault("plane_kind", "gray")
    except Exception:
        pass


def _cache_key(path, xref, target):
    """Plain encode cache. Cleanup settings are not part of the key.

    Cleanup is stored separately per image by the Clean up buttons
    (see get_applied_cleanup) and does not change a 1-bit encode already cached.
    """
    return (os.path.abspath(path), int(xref), str(target))


_PLANE_KEYS = ("plane", "plane_raw")


def _pack_planes(stored):
    """Store decoded planes zlib-compressed; they are restored on use."""
    for key in _PLANE_KEYS:
        arr = stored.get(key)
        if arr is None or not hasattr(arr, "tobytes"):
            continue
        try:
            import numpy as np
            a = np.ascontiguousarray(arr)
            stored[key + "_z"] = zlib.compress(a.tobytes(), 1)
            stored[key + "_shape"] = tuple(int(x) for x in a.shape)
            stored[key + "_dtype"] = a.dtype.str
            stored.pop(key, None)
        except Exception:
            pass
    # flate_raw is exactly zlib.decompress(data); restored on save.
    if stored.get("flate_raw") is not None and stored.get("data") and \
            str((stored.get("keys") or {}).get("Filter") or "") == "/FlateDecode":
        stored.pop("flate_raw", None)
        stored["_flate_dropped"] = True


def unpack_planes(encoded):
    """Return a shallow copy of a stored encoding with its planes restored."""
    if not isinstance(encoded, dict):
        return encoded
    out = dict(encoded)
    for key in _PLANE_KEYS:
        z = out.get(key + "_z")
        if out.get(key) is None and z is not None:
            try:
                import numpy as np
                arr = np.frombuffer(zlib.decompress(z), dtype=np.dtype(out[key + "_dtype"]))
                out[key] = np.array(arr.reshape(out[key + "_shape"]), copy=True)
            except Exception:
                pass
    if out.get("_flate_dropped") and out.get("flate_raw") is None and out.get("data"):
        try:
            out["flate_raw"] = zlib.decompress(out["data"])
        except Exception:
            pass
    return out


def _nbytes(obj, depth=0):
    if obj is None or depth > 4:
        return 0
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return len(obj)
    n = getattr(obj, "nbytes", None)
    if isinstance(n, int):
        return n
    if isinstance(obj, dict):
        return sum(_nbytes(v, depth + 1) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return sum(_nbytes(v, depth + 1) for v in obj)
    return 64


def _cache_bytes_locked():
    return sum(int(it.get("nbytes") or 0) for it in _CACHE.values())


def _trim_cache_locked(protect=None):
    total = _cache_bytes_locked()
    if total <= CACHE_BUDGET:
        return
    for key, it in list(_CACHE.items()):
        if total <= CACHE_BUDGET:
            break
        if key == protect or it.get("encoded") is None:
            continue
        total -= int(it.get("nbytes") or 0)
        it["encoded"] = None
        it["nbytes"] = 0


def remember(path, xref, target, encoded, entry, stages=None):
    stored = dict(encoded)
    _compact_plane(stored)
    stored.pop("recon", None)
    _pack_planes(stored)
    key = _cache_key(path, xref, target)
    with _CACHE_LOCK:
        _CACHE[key] = {
            "encoded": stored, "entry": entry, "stages": list(stages or []),
            "nbytes": _nbytes(stored),
        }
        _CACHE.move_to_end(key)
        _trim_cache_locked(protect=key)


def _plain_cached(path, xref, target):
    key = _cache_key(path, xref, target)
    with _CACHE_LOCK:
        item = _CACHE.get(key)
        if item is not None and item.get("encoded") is not None:
            _CACHE.move_to_end(key)
        return item


def payload_cached(path, xref, target):
    """True when the plain encoded payload for this target is still held."""
    try:
        item = _plain_cached(path, xref, target)
    except Exception:
        return False
    return item is not None and item.get("encoded") is not None


def cached_entry(path, xref, target, applied=True):
    if applied:
        rec = get_applied_cleanup(path, xref)
        if rec and _applied_fits(rec, target):
            return rec.get("entry") or cached_entry(path, xref, target, applied=False)
    item = _plain_cached(path, xref, target)
    return None if item is None else item.get("entry")


def cached_encoded(path, xref, target, applied=True):
    if applied:
        rec = get_applied_cleanup(path, xref)
        if rec and _applied_fits(rec, target):
            return rec.get("encoded")
    item = _plain_cached(path, xref, target)
    if item is None or item.get("encoded") is None:
        return None
    return unpack_planes(item.get("encoded"))


def cached_stages(path, xref, target):
    item = _plain_cached(path, xref, target)
    return [] if item is None else list(item.get("stages") or [])


# Cleanup applied by the Clean up this page / all pages buttons, keyed by
# (source path, xref). Independent of the plain 1-bit encode cache.
_APPLIED = {}
_APPLIED_LOCK = threading.Lock()
_BILEVEL_TARGETS = ("jbig2", "1bpp")


def _applied_key(path, xref):
    return (os.path.abspath(path or ""), int(xref))


def _applied_fits(rec, target):
    if not rec:
        return False
    target = str(target or "")
    applied = str(rec.get("target") or "")
    if target == applied:
        return True
    # A 1-bit encoding can be used for the other 1-bit target, and for
    # keep when the image was already 1-bit and then cleaned.
    if target in _BILEVEL_TARGETS and applied in _BILEVEL_TARGETS:
        return True
    if target == "keep" and applied in _BILEVEL_TARGETS:
        return True
    return False


def get_applied_cleanup(path, xref):
    if path is None or xref is None:
        return None
    try:
        key = _applied_key(path, xref)
    except (TypeError, ValueError):
        return None
    with _APPLIED_LOCK:
        rec = _APPLIED.get(key)
        rec = None if rec is None else dict(rec)
    if rec is not None and isinstance(rec.get("encoded"), dict):
        rec["encoded"] = unpack_planes(rec["encoded"])
    return rec


def set_applied_cleanup(path, xref, record):
    if path is None or xref is None or not record:
        return
    key = _applied_key(path, xref)
    record = dict(record)
    if isinstance(record.get("encoded"), dict):
        enc = dict(record["encoded"])
        _pack_planes(enc)
        record["encoded"] = enc
    with _APPLIED_LOCK:
        _APPLIED[key] = record


def drop_applied_cleanup(path, xref):
    """Remove a cleaned result for this image. Returns the dropped record, or None."""
    if path is None or xref is None:
        return None
    try:
        key = _applied_key(path, xref)
    except (TypeError, ValueError):
        return None
    with _APPLIED_LOCK:
        return _APPLIED.pop(key, None)


def clear_applied_cleanup(path=None):
    """Drop every cleaned result, or only those for one source file."""
    with _APPLIED_LOCK:
        if path is None:
            _APPLIED.clear()
            return
        prefix = os.path.abspath(path)
        for key in [k for k in _APPLIED if k[0] == prefix]:
            _APPLIED.pop(key, None)


_SAVE = {}


def arm_save(sha, encoded):
    """Remember one chosen encoding so save can write those exact bytes."""
    if sha and encoded and encoded.get("data"):
        enc = dict(encoded)
        _pack_planes(enc)
        _SAVE[str(sha)] = enc


def release_heavy_caches(close_live=False):
    """Free decoded sources and working copies that analysis or save no longer needs.

    Encoded payloads and measurement entries stay (they are budgeted).
    """
    try:
        from krop import imagetarget
        imagetarget.clear_source_caches()
    except Exception:
        pass
    if close_live:
        with _live_lock():
            live = list(_LIVE.values())
            _LIVE.clear()
        for wc in live:
            try:
                if wc.doc is not None:
                    wc.doc.close()
                wc.doc = None
            except Exception:
                pass


def clear_file_caches():
    """A new file was opened: drop everything remembered for earlier files."""
    with _CACHE_LOCK:
        _CACHE.clear()
    _SAVE.clear()
    release_heavy_caches(close_live=True)


def apply_cached_choices(output_path, dedup=False):
    """Replace images in a saved PDF with the chosen desky bytes, then optionally dedup.

    Matching is by the source stream's sha256, so the bytes are reused unchanged.
    No-op when nothing was chosen and dedup is off.
    """
    if not _SAVE and not dedup:
        return 0
    import pikepdf
    from krop.desky import dedup as dedup_images
    pdf = pikepdf.open(output_path, allow_overwriting_input=True)
    n = 0
    try:
        if _SAVE:
            import hashlib
            name = pikepdf.Name
            for obj in pdf.objects:
                if not isinstance(obj, pikepdf.Stream):
                    continue
                if str(obj.get("/Subtype")) != "/Image":
                    continue
                sha = hashlib.sha256(obj.read_raw_bytes()).hexdigest()
                enc = _SAVE.get(sha)
                if not enc:
                    continue
                _install_pikepdf(obj, _flate_for_save(unpack_planes(enc)), name)
                n += 1
        if dedup:
            dedup_images(pdf)
        if n or dedup:
            pdf.save(output_path)
    finally:
        pdf.close()
        _SAVE.clear()
    return n


def list_file_images(path):
    """Unique images per page, in get_images order, with stream filter/bpc/size."""
    import hashlib
    import pymupdf
    doc = pymupdf.open(path)
    out = []
    try:
        count = doc.page_count
        for index in range(count):
            page_no = index + 1
            seen = set()
            order = 0
            try:
                images = doc[index].get_images(full=True)
            except Exception:
                images = []
            for im in images:
                xref = int(im[0])
                if xref in seen:
                    continue
                seen.add(xref)
                try:
                    raw = doc.xref_stream_raw(xref) or b""
                except Exception:
                    raw = b""
                try:
                    filt = doc.xref_get_key(xref, "Filter")[1] or str(im[8] or "")
                except Exception:
                    filt = str(im[8] or "")
                try:
                    bpc_key = doc.xref_get_key(xref, "BitsPerComponent")[1]
                    bpc = int(str(bpc_key).lstrip("/")) if bpc_key not in (None, "", "null") else int(im[4] or 0)
                except Exception:
                    bpc = int(im[4] or 0)
                out.append({
                    "page": page_no,
                    "index": order,
                    "xref": xref,
                    "filter": _short_filter(filt),
                    "bpc": bpc,
                    "bytes": len(raw),
                    "sha": hashlib.sha256(raw).hexdigest() if raw else "",
                    "width": int(im[2] or 0),
                    "height": int(im[3] or 0),
                    "colorspace": str(im[5] or ""),
                })
                order += 1
    finally:
        doc.close()
    return out


def _short_filter(value):
    text = str(value or "").replace(" ", "")
    text = text.strip("[]()<>")
    parts = [p for p in text.replace(",", "/").split("/") if p]
    return "+".join(parts) if parts else "-"


def _fmt_size(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "?"
    if n < 1024:
        return "%d B" % n
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%.2f MB" % (n / (1024.0 * 1024.0))


def _source_page_for(out_page, source_pages):
    """1-based source page for a 1-based output page, or None if unmapped."""
    if not source_pages:
        return out_page
    i = int(out_page) - 1
    if i < 0 or i >= len(source_pages):
        return None
    try:
        return int(source_pages[i]) + 1
    except (TypeError, ValueError):
        return None


def apply_targets_to_file(output_path, plan, source_pages=None, dedup=False, progress=None, crop_rects=None):
    """Encode each output image to its Analysis target after hard crop, then install.

    Matching is by source page and image order, because a hard crop rewrites
    streams (and may change xrefs). Images whose target is keep are skipped.
    A still-pending target is encoded now, not skipped. Failures are logged
    and that image is left unchanged so the rest of the save can finish.
    """
    import os
    import time
    from krop.activitylog import log
    from krop.imagetarget import encode_file_image

    release_heavy_caches()
    before_size = os.path.getsize(output_path) if os.path.isfile(output_path) else 0
    images = list_file_images(output_path)
    log("SAVE", "apply targets file=%s size=%s (%d bytes) images=%d plan=%d" % (
        output_path, _fmt_size(before_size), before_size, len(images), len(plan or [])))

    by_src = {}
    for item in plan or []:
        try:
            page = int(item.get("page") or 0)
            index = int(item.get("index") or 0)
        except (TypeError, ValueError):
            log("SAVE", "skip malformed plan entry %r" % (item,))
            continue
        by_src.setdefault((page, index), item)

    if not images and not (plan or []) and not dedup:
        log("SAVE", "no images and no targets; nothing to encode")
        return 0

    used_keys = set()
    armed = 0
    skipped = 0
    errors = 0
    pending_now = 0
    reused = 0
    tasks = []
    crop_jobs = []
    for img in images:
        src_page = _source_page_for(img["page"], source_pages)
        key = (src_page, img["index"]) if src_page is not None else None
        item = by_src.get(key) if key is not None else None
        if item is not None:
            used_keys.add(key)
            target = str(item.get("target") or "")
            pending = bool(item.get("pending"))
        else:
            target = ""
            pending = False
        prefix = "page=%s xref=%s" % (img["page"], img["xref"])
        if src_page is not None and src_page != img["page"]:
            prefix += " source-page=%s" % src_page
        before = "before filter=%s bpc=%s size=%s (%d bytes)" % (
            img["filter"], img["bpc"], _fmt_size(img["bytes"]), img["bytes"])
        if not target:
            log("SAVE", "skip %s %s no Analysis target; left unchanged" % (prefix, before))
            skipped += 1
            continue
        if target == "keep":
            applied = None
            try:
                src_path = (item or {}).get("path")
                src_xref = (item or {}).get("xref")
                applied = get_applied_cleanup(src_path, src_xref)
            except Exception:
                applied = None
            if not applied:
                log("SAVE", "skip %s target=keep %s" % (prefix, before))
                skipped += 1
                continue
            # Keep a cleaned 1-bit image: write the cleaned stream (or crop
            # and re-apply the same cleanup) instead of leaving it unchanged.
            target = str(applied.get("target") or "jbig2")
            log("SAVE", "keep with cleanup %s using target=%s" % (prefix, target))
        # Reuse the stream already encoded for the preview when the image bytes
        # in the output are the same as the source (the crop did not change it).
        cached = None
        if item is not None and item.get("path") and item.get("xref") is not None:
            try:
                cached = cached_encoded(item.get("path"), item.get("xref"), target)
            except Exception:
                cached = None
        if cached and cached.get("data"):
            if img.get("sha") and cached.get("source_sha") == img.get("sha"):
                arm_save(img["sha"], cached)
                n_after = len(cached["data"])
                log("SAVE", "reused %s target=%s cached preview stream (crop unchanged) %s → size=%s (%d bytes)" % (
                    prefix, target, before, _fmt_size(n_after), n_after))
                reused += 1
                armed += 1
                continue
            rect = _crop_rect_for(img, crop_rects)
            if rect:
                crop_jobs.append((img, target, prefix, cached, rect, before, item))
                continue
            log("SAVE", "re-encode %s target=%s: cached stream is for a different crop (source xref %s)" % (
                prefix, target, item.get("xref")))
        if pending:
            pending_now += 1
            log("SAVE", "pending %s target=%s encoded at save time; %s" % (
                prefix, target, before))
        else:
            log("SAVE", "encode %s target=%s %s" % (prefix, target, before))
        tasks.append((img, target, prefix))

    workers = 1
    try:
        from krop.workpool import default_worker_count
        workers = max(1, int(default_worker_count()))
    except Exception:
        workers = max(1, int(os.cpu_count() or 1))

    if crop_jobs:
        crop_workers = min(workers, len(crop_jobs))
        _report(progress, "Cropping cached encodings", 0, len(crop_jobs))
        crop_results = _crop_cached_parallel(crop_jobs, crop_workers, progress, log)
        log("SAVE", "cropped-bitmap reuse phase images=%d workers=%d (threads) wall=%.3fs" % (
            len(crop_jobs), crop_workers, crop_results.get("wall", 0.0)))
        for i, (img, target, prefix, _cached, rect, before, item) in enumerate(crop_jobs):
            res = (crop_results.get("items") or [None])[i] or {}
            cropped = res.get("cropped")
            if cropped and cropped.get("data") and not res.get("error"):
                arm_save(img.get("sha"), cropped)
                n_after = len(cropped["data"])
                log("SAVE", "reused (cropped cached bitmap) %s target=%s time=%.3fs rect=%s → size=%s (%d bytes)" % (
                    prefix, target, float(cropped.get("crop_ms") or res.get("elapsed") or 0),
                    rect, _fmt_size(n_after), n_after))
                if cropped.get("cleanup"):
                    try:
                        from krop.cleanup import log_cleanup
                        log_cleanup(img.get("page"), img.get("xref"), cropped.get("cleanup"))
                    except Exception:
                        pass
                reused += 1
                armed += 1
            else:
                log("SAVE", "re-encode %s target=%s: cached stream is for a different crop (source xref %s)" % (
                    prefix, target, item.get("xref") if item else None))
                log("SAVE", "encode %s target=%s %s" % (prefix, target, before))
                tasks.append((img, target, prefix))

    if tasks:
        encode_workers = min(workers, len(tasks))
        _report(progress, "Encoding images", 0, len(tasks))
        results = _encode_parallel(output_path, tasks, encode_workers, progress, log)
        log("SAVE", "encode phase images=%d workers=%d (threads) wall=%.3fs" % (
            len(tasks), encode_workers, results.get("wall", 0.0)))
    else:
        encode_workers = 1
        results = {"items": [], "wall": 0.0}

    for i, (img, target, prefix) in enumerate(tasks):
        res = results["items"][i] or {}
        err = res.get("error")
        elapsed = float(res.get("elapsed") or 0.0)
        if err is not None:
            log("ERROR", "encode failed %s target=%s after %.3fs: %r\n%s" % (
                prefix, target, elapsed, err, res.get("trace") or ""))
            errors += 1
            continue
        try:
            entry = res.get("entry")
            enc = cached_encoded(output_path, img["xref"], target)
            if not enc or not enc.get("data"):
                note = ""
                if isinstance(entry, dict):
                    note = entry.get("note") or entry.get("gate") or ""
                log("SAVE", "error %s target=%s encode produced no stream after %.3fs%s" % (
                    prefix, target, elapsed, (": " + note) if note else ""))
                errors += 1
                continue
            sha = enc.get("source_sha") or img.get("sha")
            arm_save(sha, enc)
            keys = enc.get("keys") or {}
            after_filt = _short_filter(keys.get("Filter") or enc.get("codec") or "")
            try:
                after_bpc = int(keys.get("BitsPerComponent") or 0)
            except (TypeError, ValueError):
                after_bpc = 0
            after_n = len(enc["data"])
            log("SAVE", "encoded %s target=%s worker=%s start=+%.3fs end=+%.3fs time=%.3fs after filter=%s bpc=%s size=%s (%d bytes)" % (
                prefix, target, res.get("worker"), res.get("start", 0.0), res.get("end", 0.0),
                elapsed, after_filt, after_bpc or "-", _fmt_size(after_n), after_n))
            armed += 1
        except Exception as err:
            import traceback
            log("ERROR", "recording encode failed %s target=%s: %r\n%s" % (
                prefix, target, err, traceback.format_exc().rstrip()))
            errors += 1

    for key, item in by_src.items():
        if key in used_keys:
            continue
        log("SAVE", "unmatched plan page=%s index=%s xref=%s target=%s (not in output)" % (
            item.get("page"), item.get("index"), item.get("xref"), item.get("target")))

    applied = 0
    _report(progress, "Installing encoded images", len(tasks), len(tasks))
    try:
        applied = apply_cached_choices(output_path, dedup=dedup)
    except Exception as err:
        import traceback
        log("ERROR", "installing chosen encodings failed: %r\n%s" % (
            err, traceback.format_exc().rstrip()))
        errors += 1

    after_size = os.path.getsize(output_path) if os.path.isfile(output_path) else 0
    after_images = []
    try:
        after_images = list_file_images(output_path)
    except Exception as err:
        log("SAVE", "could not re-read output images: %r" % err)
    after_by = {(im["page"], im["index"]): im for im in after_images}
    for img in images:
        got = after_by.get((img["page"], img["index"]))
        if not got:
            continue
        if (got["filter"], got["bpc"], got["bytes"]) != (img["filter"], img["bpc"], img["bytes"]):
            log("SAVE", "installed page=%s xref=%s (was xref=%s) after filter=%s bpc=%s size=%s (%d bytes)" % (
                got["page"], got["xref"], img["xref"], got["filter"], got["bpc"],
                _fmt_size(got["bytes"]), got["bytes"]))
        else:
            # Only interesting when we tried to encode this image.
            src_page = _source_page_for(img["page"], source_pages)
            item = by_src.get((src_page, img["index"])) if src_page is not None else None
            if item and str(item.get("target") or "") not in ("", "keep"):
                log("SAVE", "unchanged page=%s xref=%s target=%s filter=%s bpc=%s size=%s (%d bytes)" % (
                    img["page"], img["xref"], item.get("target"), img["filter"],
                    img["bpc"], _fmt_size(img["bytes"]), img["bytes"]))

    log("SAVE", "done applied=%d armed=%d reused=%d skipped=%d pending-at-save=%d errors=%d file %s → %s (%d → %d bytes)" % (
        applied, armed, reused, skipped, pending_now, errors,
        _fmt_size(before_size), _fmt_size(after_size), before_size, after_size))
    return applied


def _crop_rect_for(img, crop_rects):
    """(L, T, R, B) in source-image pixels for this output image, or None."""
    if not crop_rects:
        return None
    page = int(img.get("page") or 0)
    index = int(img.get("index") or 0)
    for rec in crop_rects:
        try:
            if int(rec.get("page") or 0) == page and int(rec.get("index") or 0) == index:
                rect = rec.get("rect")
                if rect and len(rect) == 4:
                    return tuple(int(v) for v in rect)
        except (TypeError, ValueError):
            continue
    return None


def crop_cached_encoding(cached, rect, target):
    """Crop a cached decoded plane and re-encode only the final stream.

    Used after a hard crop: the JPEG decode, quantize and compare are skipped.
    Returns a new encoding dict, or None when this target cannot be cropped
    from the cache (caller should re-encode from the cropped output).
    """
    import time
    t0 = time.perf_counter()
    try:
        import numpy as np
        from krop.desky import encode_bilevel_plane, flate_best, pack_indexed, _image_keys, _parms_pdf, _blob
    except Exception:
        return None
    if cached.get("plane") is None and cached.get("plane_z") is not None:
        cached = unpack_planes(cached)
    plane = cached.get("plane")
    if plane is None:
        _compact_plane(cached)
        plane = cached.get("plane")
    if plane is None:
        return None
    try:
        L, T, R, B = [int(v) for v in rect]
    except (TypeError, ValueError):
        return None
    # Prefer the uncleaned plane so cleanup, if the user already ran it,
    # can be applied after the hard crop rather than cropped from a cleaned
    # full-page plane (edges at the crop box would be wrong).
    src = cached.get("plane_raw")
    if src is None:
        src = plane
    h, w = int(src.shape[0]), int(src.shape[1])
    if L < 0 or T < 0 or R > w or B > h or R <= L or B <= T:
        return None
    cropped = np.ascontiguousarray(src[T:B, L:R])
    tid = str(target)
    kind = cached.get("plane_kind")
    out = None
    cleanup_stats = None
    try:
        if tid in ("jbig2", "1bpp") or kind == "bilevel":
            opts = cached.get("cleanup_opts")
            if opts is None:
                try:
                    rec = get_applied_cleanup(cached.get("source_path"), cached.get("source_xref"))
                    if rec:
                        opts = rec.get("opts")
                except Exception:
                    opts = None
            if opts is not None and getattr(opts, "enabled", lambda: False)():
                try:
                    from krop.cleanup import apply_cleanup
                    ink = np.asarray(cropped, dtype=np.uint8) <= 127
                    ink, cleanup_stats = apply_cleanup(ink, opts, dpi=600)
                    cropped = np.ascontiguousarray((~ink).astype(np.uint8) * 255)
                except Exception:
                    cleanup_stats = None
            out = encode_bilevel_plane(
                cropped, prefer_jbig2=(tid == "jbig2"), thresh=cached.get("thresh"))
            if out is not None:
                out["cleanup"] = cleanup_stats
                if cleanup_stats is not None and opts is not None:
                    out["cleanup_key"] = opts.key()
                    out["cleanup_opts"] = opts
        elif tid in ("gray-2", "gray-4", "gray-8") or kind == "gray":
            bits = int(cached.get("plane_bits") or (tid.split("-")[1] if tid.startswith("gray-") else 8))
            bpc = 8 if bits >= 8 else bits
            rows = np.ascontiguousarray(pack_indexed(cropped, bpc))
            data, parms, raw = flate_best(rows, bpc, cropped.shape[1], level=9)
            keys = _image_keys(cropped.shape[1], cropped.shape[0], bpc, "/DeviceGray", "/FlateDecode")
            if parms:
                keys["DecodeParms"] = _parms_pdf(parms)
            out = _blob(data, keys, "Flate", None, 0, 0.0, False, decode_parms=parms,
                        flate_raw=raw, flate_level=9)
            out["plane"] = cropped
            out["plane_kind"] = "gray"
            out["plane_bits"] = bits
        elif tid.startswith("indexed-") or kind == "indexed":
            pal = cached.get("palette_arr")
            if pal is None and cached.get("palette"):
                pal = np.frombuffer(cached.get("palette"), dtype=np.uint8).reshape(-1, 3)
            if pal is None:
                return None
            last = int(cached.get("palette_last") or max(0, len(pal) - 1))
            bpc = 4 if len(pal) <= 16 else 8
            rows = np.ascontiguousarray(pack_indexed(cropped, bpc))
            data, parms, raw = flate_best(rows, bpc, cropped.shape[1], level=9)
            hexpal = np.ascontiguousarray(pal, dtype=np.uint8).tobytes().hex().upper()
            space = "[/Indexed /DeviceRGB %d <%s>]" % (last, hexpal)
            keys = _image_keys(cropped.shape[1], cropped.shape[0], bpc, space, "/FlateDecode")
            if parms:
                keys["DecodeParms"] = _parms_pdf(parms)
            out = _blob(data, keys, "Flate", None, 0, 0.0, False,
                        decode_parms=parms, palette=np.ascontiguousarray(pal, dtype=np.uint8).tobytes(),
                        palette_last=last, flate_raw=raw, flate_level=9)
            out["plane"] = cropped
            out["plane_kind"] = "indexed"
        else:
            return None
    except Exception:
        return None
    if not out or not out.get("data"):
        return None
    out["crop_ms"] = time.perf_counter() - t0
    out["cropped_from_cache"] = True
    if "thresh" in cached and "thresh" not in out:
        out["thresh"] = cached.get("thresh")
    return out



def _report(progress, label, done, total):
    """Call the save progress callback; it must never break the save."""
    if progress is None:
        return
    try:
        progress(label, int(done), int(total))
    except Exception:
        pass

def _crop_cached_parallel(jobs, workers, progress=None, log=None):
    """Crop cached bitmaps and re-encode only the final stream, in task order.

    Each job is (img, target, prefix, cached, rect, before, item). Results stay
    in the same order as ``jobs`` so later arming and install stay in page order.
    """
    import threading
    import time
    import traceback
    from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

    t0 = time.perf_counter()
    items = [None] * len(jobs)

    def run(i):
        img, target, prefix, cached, rect, _before, _item = jobs[i]
        start = time.perf_counter()
        name = threading.current_thread().name.rsplit("_", 1)[-1]
        if log is not None:
            try:
                log("SAVE", "crop-reuse start %s target=%s worker=%s at +%.3fs" % (
                    prefix, target, name, start - t0))
            except Exception:
                pass
        out = {"worker": name, "start": start - t0}
        try:
            out["cropped"] = crop_cached_encoding(cached, rect, target)
        except Exception as err:
            out["error"] = err
            out["trace"] = traceback.format_exc().rstrip()
        end = time.perf_counter()
        out["end"] = end - t0
        out["elapsed"] = end - start
        return out

    if not jobs:
        return {"items": items, "wall": 0.0}
    done_n = 0
    with ThreadPoolExecutor(max_workers=max(1, int(workers)), thread_name_prefix="save-crop") as pool:
        futures = {pool.submit(run, i): i for i in range(len(jobs))}
        pending = set(futures)
        while pending:
            finished, pending = wait(pending, timeout=0.05, return_when=FIRST_COMPLETED)
            for fut in finished:
                i = futures[fut]
                try:
                    items[i] = fut.result()
                except Exception as err:
                    items[i] = {"error": err, "trace": traceback.format_exc().rstrip()}
                done_n += 1
                img, target, _prefix, _c, _r, _b, _item = jobs[i]
                _report(progress, "Reused cropped page %s of %s (%s)" % (
                    img.get("page"),
                    max(j[0].get("page") or 0 for j in jobs),
                    target), done_n, len(jobs))
            if not finished:
                _report(progress, None, done_n, len(jobs))
    return {"items": items, "wall": time.perf_counter() - t0}




def _encode_parallel(output_path, tasks, workers, progress=None, log=None):
    """Encode each (img, target, prefix) on a thread pool; results in task order.

    The encoders (desky jbig2/jpegtran, numpy, zlib) release the GIL, and the
    encode cache is in-process, so threads are used rather than processes.
    The calling thread waits in short slices and calls ``progress`` between
    them, so a UI caller can keep its event loop running.
    """
    import threading
    import time
    import traceback
    from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
    from krop.imagetarget import encode_file_image

    t0 = time.perf_counter()
    items = [None] * len(tasks)

    def run(i):
        img, target, prefix = tasks[i]
        start = time.perf_counter()
        name = threading.current_thread().name.rsplit("_", 1)[-1]
        if log is not None:
            try:
                log("SAVE", "encode start %s target=%s worker=%s at +%.3fs" % (
                    prefix, target, name, start - t0))
            except Exception:
                pass
        out = {"worker": name, "start": start - t0}
        try:
            out["entry"] = encode_file_image(
                output_path, img["xref"], target, img["bytes"], img["filter"])
        except Exception as err:
            out["error"] = err
            out["trace"] = traceback.format_exc().rstrip()
        end = time.perf_counter()
        out["end"] = end - t0
        out["elapsed"] = end - start
        return out

    if not tasks:
        return {"items": items, "wall": 0.0}
    done_n = 0
    with ThreadPoolExecutor(max_workers=max(1, int(workers)), thread_name_prefix="save") as pool:
        futures = {pool.submit(run, i): i for i in range(len(tasks))}
        pending = set(futures)
        while pending:
            finished, pending = wait(pending, timeout=0.05, return_when=FIRST_COMPLETED)
            for fut in finished:
                i = futures[fut]
                try:
                    items[i] = fut.result()
                except Exception as err:
                    items[i] = {"error": err, "trace": traceback.format_exc().rstrip()}
                done_n += 1
                img, target, _prefix = tasks[i]
                _report(progress, "Encoded page %s of %s (%s)" % (
                    img.get("page"), "?" if not tasks else max(t[0].get("page") or 0 for t in tasks),
                    target), done_n, len(tasks))
            if not finished:
                _report(progress, None, done_n, len(tasks))
    return {"items": items, "wall": time.perf_counter() - t0}


def _flate_for_save(enc):
    """Preview streams use zlib level 6. Save writes the same samples at level 9."""
    raw = enc.get("flate_raw")
    level = enc.get("flate_level")
    if not raw or str(enc.get("keys", {}).get("Filter") or "") != "/FlateDecode":
        return enc
    if level is None or int(level) >= 9:
        return enc
    out = dict(enc)
    out["data"] = zlib.compress(raw, 9)
    out["flate_level"] = 9
    return out


def _install_pikepdf(obj, enc, name):
    filt = str(enc.get("keys", {}).get("Filter") or "/FlateDecode")
    if "/DecodeParms" in obj:
        del obj["/DecodeParms"]
    parms = enc.get("decode_parms")
    obj.write(bytes(enc["data"]), filter=name(filt), decode_parms=pikepdf.Dictionary(parms) if parms else None)
    obj.Width = int(enc["keys"]["Width"])
    obj.Height = int(enc["keys"]["Height"])
    obj.BitsPerComponent = int(enc["keys"]["BitsPerComponent"])
    if enc.get("palette") is not None:
        obj.ColorSpace = pikepdf.Array([
            name.Indexed, name.DeviceRGB, int(enc.get("palette_last") or 0),
            pikepdf.String(enc["palette"])])
    else:
        cs = str(enc["keys"].get("ColorSpace") or "/DeviceGray")
        if cs.startswith("/"):
            obj.ColorSpace = name(cs)
    if enc["keys"].get("DecodeParms") and not parms:
        pass


def encode_stream(arr, target_id, max_err=None, raw_jpeg=None, neutral_tol=0, flate_level=6):
    """Full-resolution PDF image stream for target_id.

    Gray, indexed, gray-JPEG and 1-bit/JBIG2 candidates are the encoders from
    desky-scan-tools (krop.desky). ``data`` is the exact content stream.
    """
    import numpy as np
    from krop.desky import encode_target, uses_desky
    from krop.imagetarget import _jpeg_roundtrip, _rgb
    tid = str(target_id or "keep")
    if uses_desky(tid):
        return encode_target(
            arr, tid, max_err=max_err, raw_jpeg=raw_jpeg, neutral_tol=neutral_tol,
            flate_level=flate_level)
    rgb = _rgb(arr)
    height, width = int(rgb.shape[0]), int(rgb.shape[1])
    if tid.startswith("jpeg-") or tid.startswith("gray-jpeg-"):
        quality = int(tid.rsplit("-", 1)[-1])
        src = _as_gray(arr) if tid.startswith("gray-jpeg-") else rgb
        back, _nbytes = _jpeg_roundtrip(src, quality)
        data = _jpeg_bytes(src, quality)
        cs = "/DeviceGray" if tid.startswith("gray-jpeg-") else "/DeviceRGB"
        recon = back if getattr(back, "ndim", 0) == 3 else np.repeat(back[:, :, None], 3, axis=2)
        return _blob(data, _image_keys(width, height, 8, cs, "/DCTDecode"), "DCT", recon)
    if tid.startswith("indexed-"):
        n, _dither, _smooth = _indexed_flags(tid)
        recon = reconstruct(arr, tid)
        return _indexed_stream(recon, n, width, height)
    if tid in ("1bpp", "jbig2"):
        y = _quantize_gray(_as_gray(arr), 1)
        recon = np.repeat(y[:, :, None], 3, axis=2)
        return _bilevel_stream(y, width, height, prefer_jbig2=(tid == "jbig2"))
    if tid in ("gray-2", "gray-4", "gray-8"):
        bpp = int(tid.split("-")[1])
        y = _as_gray(arr)
        if bpp < 8:
            y = _quantize_gray(y, bpp)
        recon = np.repeat(np.ascontiguousarray(y)[:, :, None], 3, axis=2)
        raw = _pack_gray_bits(y, bpp, width)
        return _blob(zlib.compress(raw, 9), _image_keys(width, height, bpp, "/DeviceGray", "/FlateDecode"), "Flate", recon)
    recon = rgb
    raw = np.ascontiguousarray(recon, dtype=np.uint8).tobytes()
    return _blob(zlib.compress(raw, 9), _image_keys(width, height, 8, "/DeviceRGB", "/FlateDecode"), "Flate", recon)


def _blob(data, keys, codec, recon):
    return {"data": bytes(data), "keys": keys, "codec": codec, "recon": recon}


def _image_keys(width, height, bpc, colorspace, filt, extra=None):
    keys = {
        "Type": "/XObject",
        "Subtype": "/Image",
        "Width": str(int(width)),
        "Height": str(int(height)),
        "BitsPerComponent": str(int(bpc)),
        "ColorSpace": colorspace,
        "Filter": filt,
    }
    if extra:
        keys.update(extra)
    return keys


def _jpeg_bytes(arr, quality):
    import io
    import numpy as np
    from PIL import Image
    mode = "L" if getattr(arr, "ndim", 0) == 2 else "RGB"
    data = np.ascontiguousarray(arr if mode == "L" else arr[..., :3], dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(data, mode).save(buf, format="JPEG", quality=int(quality))
    return buf.getvalue()


def _indexed_stream(recon, n, width, height):
    import numpy as np
    flat = np.ascontiguousarray(recon[..., :3]).reshape(-1, 3)
    colors, inverse = np.unique(flat, axis=0, return_inverse=True)
    if colors.shape[0] > 256:
        colors = colors[:256]
        inverse = np.clip(inverse, 0, 255)
    bpc = 1 if colors.shape[0] <= 2 else 2 if colors.shape[0] <= 4 else 4 if colors.shape[0] <= 16 else 8
    idx = inverse.reshape(height, width).astype(np.uint8)
    raw = _pack_index_bits(idx, bpc)
    hexpal = colors.astype(np.uint8).tobytes().hex().upper()
    last = max(0, int(colors.shape[0]) - 1)
    space = "[/Indexed /DeviceRGB %d <%s>]" % (last, hexpal)
    keys = _image_keys(width, height, bpc, space, "/FlateDecode")
    return _blob(zlib.compress(raw, 9), keys, "Flate", recon)


def _pack_index_bits(idx, bpc):
    import numpy as np
    if bpc >= 8:
        return np.ascontiguousarray(idx, dtype=np.uint8).tobytes()
    vals = idx.astype(np.uint16)
    height, width = vals.shape
    if bpc == 1:
        packed = np.packbits(vals, axis=1)
        row_bytes = (width + 7) // 8
        return np.ascontiguousarray(packed[:, :row_bytes]).tobytes()
    if bpc == 2:
        pad = (-width) % 4
        if pad:
            vals = np.pad(vals, ((0, 0), (0, pad)))
        group = vals.reshape(height, -1, 4)
        byte = (group[:, :, 0] << 6) | (group[:, :, 1] << 4) | (group[:, :, 2] << 2) | group[:, :, 3]
        return byte.astype(np.uint8).tobytes()
    pad = width % 2
    if pad:
        vals = np.pad(vals, ((0, 0), (0, 1)))
    group = vals.reshape(height, -1, 2)
    byte = (group[:, :, 0] << 4) | group[:, :, 1]
    return byte.astype(np.uint8).tobytes()


def _pack_gray_bits(y, bpp, width):
    """Pack gray samples that are already 0..255 quantized levels."""
    import numpy as np
    from krop.imagetarget import _pack_gray
    return _pack_gray(np.ascontiguousarray(y, dtype=np.uint8), bpp)


def _bilevel_stream(y, width, height, prefer_jbig2=False):
    import numpy as np
    bits = np.where(np.ascontiguousarray(y) >= 128, 255, 0).astype(np.uint8)
    recon = np.repeat(bits[:, :, None], 3, axis=2)
    if prefer_jbig2:
        payload = _jbig2_bytes(bits)
        if payload:
            keys = _image_keys(width, height, 1, "/DeviceGray", "/JBIG2Decode")
            return _blob(payload, keys, "JBIG2", recon)
    payload = _ccitt_bytes(bits)
    if payload:
        parms = "<< /K -1 /Columns %d /Rows %d >>" % (int(width), int(height))
        keys = _image_keys(width, height, 1, "/DeviceGray", "/CCITTFaxDecode", {"DecodeParms": parms})
        return _blob(payload, keys, "CCITT", recon)
    raw = _pack_index_bits((bits >= 128).astype(np.uint8), 1)
    keys = _image_keys(width, height, 1, "/DeviceGray", "/FlateDecode")
    return _blob(zlib.compress(raw, 9), keys, "Flate", recon)


def _ccitt_bytes(bits):
    import io
    try:
        from PIL import Image
    except Exception:
        return None
    try:
        im = Image.fromarray(bits, "L").convert("1")
        buf = io.BytesIO()
        im.save(buf, format="TIFF", compression="group4")
        raw = buf.getvalue()
        t = Image.open(io.BytesIO(raw))
        off = t.tag_v2[273]
        cnt = t.tag_v2[279]
        if isinstance(off, int):
            return raw[int(off):int(off) + int(cnt)]
        return b"".join(raw[int(o):int(o) + int(c)] for o, c in zip(off, cnt))
    except Exception:
        return None


def _jbig2_bytes(bits):
    import os
    import shutil
    import subprocess
    import tempfile
    import numpy as np
    tool = shutil.which("jbig2")
    if not tool:
        return None
    try:
        packed = np.packbits(bits >= 128, axis=1).tobytes()
        fd, path = tempfile.mkstemp(suffix=".pbm")
        os.close(fd)
        try:
            with open(path, "wb") as fh:
                fh.write(b"P4\n%d %d\n" % (bits.shape[1], bits.shape[0]))
                fh.write(packed)
            proc = subprocess.run([tool, "-p", path], check=False, capture_output=True, timeout=3)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        if proc.returncode != 0 or not proc.stdout:
            return None
        return proc.stdout
    except Exception:
        return None


def install_image(doc, xref, encoded):
    """Replace xref's stream and image dictionary. SMask and Mask stay.

    ``compress=0`` stores the bytes as they are. The stream is already
    Flate, DCT, CCITT, or JBIG2; asking MuPDF to compress it again is a
    second full deflate of data that will not get smaller.
    """
    data = bytes(encoded["data"])
    doc.update_stream(int(xref), data, compress=0)
    for key, value in encoded["keys"].items():
        doc.xref_set_key(int(xref), key, value)
    for key in ("Decode", "ImageMask"):
        try:
            doc.xref_set_key(int(xref), key, "null")
        except Exception:
            pass
    if "DecodeParms" not in encoded["keys"]:
        try:
            doc.xref_set_key(int(xref), "DecodeParms", "null")
        except Exception:
            pass
    return len(data)


def _pixmap_rgb(pix):
    """Own the RGB samples. A contiguous view would alias the pixmap buffer."""
    import numpy as np
    raw = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.stride)[:, :pix.w * pix.n]
    return np.array(raw.reshape(pix.h, pix.w, pix.n)[..., :3], dtype=np.uint8, copy=True)


def _clip_rgb(page, dpi, rect):
    kwargs = {"alpha": False, "dpi": int(dpi)}
    if rect is not None:
        kwargs["clip"] = rect
    return _pixmap_rgb(page.get_pixmap(**kwargs))


def _placement(doc, xref):
    for i, page in enumerate(doc):
        try:
            rects = page.get_image_rects(int(xref))
        except Exception:
            rects = []
        if rects:
            return i, rects[0]
    return 0, None


def render_page_array(path, xref, encoded, dpi=96):
    """Install ``encoded`` and return the page RGB at ``dpi``, plus install/render seconds.

    The working copy stays open. A later target replaces the stream in place
    instead of parsing the PDF again. The array owns its samples.
    """
    import time
    dpi_i = int(round(float(dpi)))
    wc = live_copy(path)
    started = time.perf_counter()
    if encoded:
        wc.rebuild({int(xref): "placed"}, {(int(xref), "placed"): encoded})
    install_s = time.perf_counter() - started
    page_i = wc.page_for(xref)
    started = time.perf_counter()
    rgb = _clip_rgb(wc.doc[page_i], dpi_i, None)
    wc.note_page(page_i)
    render_s = time.perf_counter() - started
    return rgb, install_s, render_s, page_i


def paired_display(path, xref, encoded, dpi=96):
    """(shown, original) renders with the same page, clip, dpi, and matrix.

    ``encoded`` None is the original image (target keep): the two arrays match.
    """
    import pymupdf
    dpi_i = int(round(float(dpi)))
    original = pymupdf.open(path)
    try:
        page_i, rect = _placement(original, xref)
        base = _clip_rgb(original[page_i], dpi_i, rect)
    finally:
        original.close()
    if not encoded:
        return base.copy(), base
    wc = WorkingCopy(path)
    try:
        wc.rebuild({int(xref): "placed"}, {(int(xref), "placed"): encoded})
        shown = _clip_rgb(wc.doc[page_i], dpi_i, rect)
    finally:
        wc.close()
    h = min(shown.shape[0], base.shape[0])
    w = min(shown.shape[1], base.shape[1])
    return shown[:h, :w].copy(), base[:h, :w].copy()


def render_placed_image(path, xref, encoded, dpi=96):
    """MuPDF render of one replaced image, cropped to its placement on the page.

    This is the same raster the viewer draws, not a Pillow downsample of the
    encoded samples. dpi is the viewer resolution times the current zoom.
    """
    import numpy as np
    wc = WorkingCopy(path)
    try:
        wc.rebuild({int(xref): "placed"}, {(int(xref), "placed"): encoded})
        page_i = 0
        rect = None
        for i, page in enumerate(wc.doc):
            try:
                rects = page.get_image_rects(int(xref))
            except Exception:
                rects = []
            if rects:
                page_i = i
                rect = rects[0]
                break
        dpi_i = int(round(float(dpi)))
        pix = wc.doc[page_i].get_pixmap(alpha=False, dpi=dpi_i)
        raw = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.stride)[:, :pix.w * pix.n]
        raw = raw.reshape(pix.h, pix.w, pix.n)[..., :3].copy()
        if rect is None:
            return raw
        scale = float(dpi_i) / 72.0
        x0 = max(0, int(rect.x0 * scale))
        y0 = max(0, int(rect.y0 * scale))
        x1 = min(raw.shape[1], int(rect.x1 * scale))
        y1 = min(raw.shape[0], int(rect.y1 * scale))
        if x1 <= x0 or y1 <= y0:
            return raw
        return raw[y0:y1, x0:x1]
    finally:
        wc.close()


def decode_stream(encoded):
    """RGB (or gray expanded to RGB) pixels MuPDF produces from the stream."""
    import numpy as np
    import pymupdf
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=10, height=10)
        pix = pymupdf.Pixmap(pymupdf.csRGB, 2, 2, b"\x00" * 12, False)
        xref = page.insert_image(pymupdf.Rect(0, 0, 10, 10), pixmap=pix)
        install_image(doc, xref, encoded)
        out = pymupdf.Pixmap(doc, xref)
        if out.colorspace and out.colorspace.n == 4:
            out = pymupdf.Pixmap(pymupdf.csRGB, out)
        if out.n == 1:
            arr = np.array(
                np.frombuffer(out.samples, np.uint8).reshape(out.h, out.stride)[:, :out.w],
                dtype=np.uint8, copy=True)
            return np.repeat(arr[:, :, None], 3, axis=2)
        return _pixmap_rgb(out)
    finally:
        doc.close()


def stream_length(doc, xref):
    """Encoded length as stored, which is the /Length of the stream."""
    kind, value = doc.xref_get_key(int(xref), "Length")
    try:
        return int(value)
    except (TypeError, ValueError):
        return len(doc.xref_stream(int(xref)))


_SNAP_KEYS = (
    "Filter", "DecodeParms", "ColorSpace", "BitsPerComponent",
    "Width", "Height", "Decode", "ImageMask",
)

_LIVE = {}
_LIVE_LOCK = None


def _live_lock():
    global _LIVE_LOCK
    if _LIVE_LOCK is None:
        import threading
        _LIVE_LOCK = threading.Lock()
    return _LIVE_LOCK


def live_copy(path):
    """One working copy per file. Switching targets does not parse the PDF again."""
    path = os.path.abspath(path)
    with _live_lock():
        wc = _LIVE.get(path)
        if wc is None or wc.doc is None:
            wc = WorkingCopy(path)
            _LIVE[path] = wc
        return wc


class WorkingCopy(object):
    """In-memory copy of a PDF. The file on disk is not opened for writing.

    ``rebuild`` replaces streams in the document that is already open. It does
    not close, reopen, garbage-collect, or save the document.
    """

    def __init__(self, path):
        import pymupdf
        self.path = os.path.abspath(path)
        with open(self.path, "rb") as fh:
            self._bytes = fh.read()
        self.doc = pymupdf.open(stream=self._bytes, filetype="pdf")
        self.choices = {}
        self._snap = {}
        self._sig = {}
        self._pages = set()
        self._page_for = {}

    def close(self):
        if self.doc is not None:
            self.doc.close()
            self.doc = None
        if _LIVE.get(self.path) is self:
            _LIVE.pop(self.path, None)

    def page_for(self, xref):
        xref = int(xref)
        cached = self._page_for.get(xref)
        if cached is not None:
            return cached
        page_i, _rect = _placement(self.doc, xref)
        self._page_for[xref] = page_i
        return page_i

    def note_page(self, page_i):
        self._pages.add(int(page_i))

    def drop_cached_pages(self):
        """Drop pages already drawn so the next pixmap sees the new stream."""
        if self.doc is None:
            return
        for page_i in list(self._pages):
            try:
                self.doc.reload_page(self.doc[page_i])
            except Exception:
                pass

    def _snapshot(self, xref):
        xref = int(xref)
        if xref in self._snap:
            return
        try:
            raw = self.doc.xref_stream_raw(xref)
        except Exception:
            raw = None
        keys = {}
        for key in _SNAP_KEYS:
            try:
                keys[key] = self.doc.xref_get_key(xref, key)
            except Exception:
                keys[key] = ("null", "null")
        self._snap[xref] = (None if raw is None else bytes(raw), keys)

    def _restore(self, xref):
        xref = int(xref)
        snap = self._snap.get(xref)
        if not snap or snap[0] is None:
            return False
        raw, keys = snap
        self.doc.update_stream(xref, raw, compress=0)
        for key, (kind, value) in keys.items():
            try:
                if kind == "null" or value in ("null", None, ""):
                    self.doc.xref_set_key(xref, key, "null")
                else:
                    self.doc.xref_set_key(xref, key, value)
            except Exception:
                pass
        return True

    def rebuild(self, choices, blobs):
        """Install each non-keep choice into the open document.

        A choice that was dropped is put back from the original stream bytes.
        The PDF is not opened again and nothing is written to disk.
        """
        wanted = {}
        for xref, target in (choices or {}).items():
            if target and str(target) != "keep":
                wanted[int(xref)] = str(target)
        dropped = False
        changed = False
        for xref in list(self.choices):
            if xref not in wanted:
                self._restore(xref)
                self.choices.pop(xref, None)
                self._sig.pop(xref, None)
                dropped = True
        for xref, target in wanted.items():
            blob = blobs[(xref, target)]
            sig = id(blob.get("data"))
            if self.choices.get(xref) == target and self._sig.get(xref) == sig:
                continue
            self._snapshot(xref)
            install_image(self.doc, xref, blob)
            self.choices[xref] = target
            self._sig[xref] = sig
            changed = True
        if changed or dropped:
            self.drop_cached_pages()
        return self.doc

    def original_bytes(self):
        return self._bytes
