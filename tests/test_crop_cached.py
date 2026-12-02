# -*- coding: utf-8 -*-
"""After a hard crop, Save crops the cached bilevel bitmap and only re-encodes jbig2/CCITT."""
import numpy as np


def _score(w=80, h=64):
    arr = np.full((h, w), 240, dtype=np.uint8)
    arr[8:40, 10:50] = 20
    arr[12:16, 14:48] = 240
    return arr


def test_crop_cached_bilevel_matches_cropped_plane_pixels():
    from krop.desky import encode_bilevel, encode_bilevel_plane
    from krop.pdfimage import remember, cached_encoded, crop_cached_encoding

    arr = _score()
    full = encode_bilevel(arr, prefer_jbig2=True)
    assert full and full.get("data")
    remember("/tmp/crop-cached.pdf", 7, "jbig2", full, {"id": "jbig2"})
    cached = cached_encoded("/tmp/crop-cached.pdf", 7, "jbig2")
    assert cached.get("plane") is not None
    assert cached.get("recon") is None
    rect = (10, 8, 50, 40)
    L, T, R, B = rect
    got = crop_cached_encoding(cached, rect, "jbig2")
    assert got and got.get("data") and got.get("cropped_from_cache")
    assert got.get("crop_ms") is not None
    expect = encode_bilevel_plane(
        cached["plane"][T:B, L:R], prefer_jbig2=True, thresh=cached.get("thresh"))
    # Pixel-identical to encoding the cropped cached bitmap (no re-quantize).
    assert np.array_equal(got["recon"][..., 0], expect["recon"][..., 0])
    assert got["keys"]["Width"] == str(R - L)
    assert got["keys"]["Height"] == str(B - T)


def test_apply_targets_reuses_cropped_cached_bitmap(tmp_path, monkeypatch):
    import os
    import pymupdf
    from krop.desky import encode_bilevel
    from krop.pdfimage import (
        remember, apply_targets_to_file, list_file_images, crop_cached_encoding,
    )

    lines = []
    monkeypatch.setattr("krop.activitylog.log", lambda kind, msg: lines.append("%s %s" % (kind, msg)))

    arr = _score()
    full = encode_bilevel(arr, prefer_jbig2=True)
    src = str(tmp_path / "src.pdf")
    # Source file (for the cache key) and a cropped output image of the visible rect.
    L, T, R, B = 10, 8, 50, 40
    cropped = arr[T:B, L:R]
    remember(src, 11, "jbig2", full, {"id": "jbig2"})

    out = str(tmp_path / "out.pdf")
    doc = pymupdf.open()
    page = doc.new_page(width=R - L, height=B - T)
    pix = pymupdf.Pixmap(pymupdf.csGRAY, R - L, B - T, cropped.tobytes(), False)
    page.insert_image(page.rect, pixmap=pix)
    doc.save(out)
    doc.close()
    info = list_file_images(out)
    assert len(info) == 1
    # Different sha than the source cache, as after a hard crop.
    encodes = []
    import krop.imagetarget as imagetarget
    real = getattr(imagetarget, "encode_file_image", None)

    def wrapped(*a, **k):
        encodes.append(a)
        return real(*a, **k) if real else None

    monkeypatch.setattr("krop.imagetarget.encode_file_image", wrapped)
    applied = apply_targets_to_file(out, [{
        "page": 1, "index": 0, "xref": info[0]["xref"], "target": "jbig2",
        "path": src, "xref": 11, "pending": False,
    }], crop_rects=[{"page": 1, "index": 0, "src_w": arr.shape[1], "src_h": arr.shape[0],
                     "rect": (L, T, R, B)}])
    assert applied == 1
    assert encodes == []
    text = "\n".join(lines)
    assert "reused (cropped cached bitmap)" in text
    assert "re-encode" not in text
    after = list_file_images(out)
    assert "JBIG2" in after[0]["filter"].upper() or "JBIG" in after[0]["filter"].upper()


def test_crop_cached_falls_back_for_jpeg():
    from krop.pdfimage import crop_cached_encoding
    # No plane that can be cropped into a JPEG stream.
    assert crop_cached_encoding({"data": b"x", "codec": "DCT"}, (0, 0, 4, 4), "jpeg-45") is None


def test_crop_cached_reuse_runs_in_parallel(monkeypatch):
    """Cropped-bitmap re-encodes use the worker count and keep job order."""
    import threading
    import time
    from krop import pdfimage

    active = {"now": 0, "peak": 0}
    lock = threading.Lock()
    real = pdfimage.crop_cached_encoding

    def slow_crop(cached, rect, target):
        with lock:
            active["now"] += 1
            active["peak"] = max(active["peak"], active["now"])
        time.sleep(0.15)
        with lock:
            active["now"] -= 1
        return {
            "data": b"x%d" % rect[0],
            "crop_ms": 0.15,
            "keys": {"Width": "1", "Height": "1", "BitsPerComponent": "1", "Filter": "/JBIG2Decode"},
            "codec": "JBIG2",
        }

    monkeypatch.setattr(pdfimage, "crop_cached_encoding", slow_crop)
    jobs = []
    for i in range(6):
        img = {"page": i + 1, "xref": i, "sha": "s%d" % i, "index": 0}
        jobs.append((img, "jbig2", "page=%s" % (i + 1), {"data": b"full", "plane": True},
                     (i, 0, i + 1, 1), "before", {"xref": 10 + i}))
    lines = []
    res = pdfimage._crop_cached_parallel(
        jobs, 3, progress=lambda label, d, t: None,
        log=lambda kind, line: lines.append(line))
    items = res["items"]
    assert [it["cropped"]["data"] for it in items] == [b"x%d" % i for i in range(6)]
    assert active["peak"] >= 2
    assert res["wall"] < 6 * 0.15
    assert sum(1 for line in lines if "crop-reuse start" in line) == 6
    assert all(it.get("worker") for it in items)


def test_apply_targets_logs_crop_reuse_phase(tmp_path, monkeypatch):
    from krop.desky import encode_bilevel
    from krop.pdfimage import remember, apply_targets_to_file, list_file_images
    import pymupdf

    lines = []
    monkeypatch.setattr("krop.activitylog.log", lambda kind, msg: lines.append("%s %s" % (kind, msg)))
    monkeypatch.setattr("krop.workpool.default_worker_count", lambda: 4)
    arr = _score()
    full = encode_bilevel(arr, prefer_jbig2=True)
    src = str(tmp_path / "src.pdf")
    remember(src, 11, "jbig2", full, {"id": "jbig2"})
    L, T, R, B = 10, 8, 50, 40
    cropped = arr[T:B, L:R]
    out = str(tmp_path / "out.pdf")
    doc = pymupdf.open()
    page = doc.new_page(width=R - L, height=B - T)
    pix = pymupdf.Pixmap(pymupdf.csGRAY, R - L, B - T, cropped.tobytes(), False)
    page.insert_image(page.rect, pixmap=pix)
    doc.save(out)
    doc.close()
    info = list_file_images(out)
    apply_targets_to_file(out, [{
        "page": 1, "index": 0, "target": "jbig2", "path": src, "xref": 11, "pending": False,
    }], crop_rects=[{"page": 1, "index": 0, "rect": (L, T, R, B)}])
    text = "\n".join(lines)
    assert "reused (cropped cached bitmap)" in text
    assert "cropped-bitmap reuse phase images=1 workers=1 (threads) wall=" in text
