"""Analysis speedups: skip heavy options when 1-bit wins, near-binary once per image."""
import numpy as np
import pymupdf
import pytest

from krop import analyze
from krop import imagetarget as it


def _save(doc, path):
    doc.save(path)
    doc.close()


def _bilevel_pdf(path):
    # Music-like: staff lines and note heads with antialiased edges, stored as
    # a JPEG like the copier's / scanner's color-mode output.
    from PIL import Image, ImageDraw, ImageFilter
    import io
    img = Image.new("L", (1700, 2200), 255)
    d = ImageDraw.Draw(img)
    for system in range(8):
        top = 120 + system * 250
        for line in range(5):
            d.line((100, top + line * 24, 1600, top + line * 24), fill=0, width=3)
        for k in range(14):
            x = 150 + k * 100
            y = top + (k * 7) % 110
            d.ellipse((x, y, x + 30, y + 22), fill=0)
            d.line((x + 30, y + 10, x + 30, y - 70), fill=0, width=3)
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=85)
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_image(page.rect, stream=buf.getvalue())
    _save(doc, path)
    return path


def _color_pdf(path):
    h, w = 120, 160
    y, x = np.mgrid[0:h, 0:w]
    rgb = np.stack([(x * 255 // w), (y * 255 // h), ((x + y) * 255 // (w + h))], axis=2).astype(np.uint8)
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, w, h, rgb.tobytes(), False)
    page.insert_image(page.rect, pixmap=pix)
    _save(doc, path)
    return path


def test_bilevel_winner_leaves_heavy_options_unmeasured(tmp_path):
    path = _bilevel_pdf(str(tmp_path / "bw.pdf"))
    im = analyze.analyze_page(path, 0, defer_heavy=True)["images"][0]
    assert im["recommended_target"] in ("1bpp", "jbig2")
    heavy = [c for c in im["candidates"] if it._is_heavy(c["id"])]
    assert heavy
    assert all(not c.get("pending") and c.get("unmeasured") for c in heavy)
    assert im.get("skipped_heavy", {}).get("winner") == im["recommended_target"]
    # Nothing is pending, so the page counts as finished.
    assert not any(c.get("pending") for c in im["candidates"])


def test_color_page_still_queues_heavy_options(tmp_path):
    path = _color_pdf(str(tmp_path / "color.pdf"))
    im = analyze.analyze_page(path, 0, defer_heavy=True)["images"][0]
    assert im["recommended_target"] not in ("1bpp", "jbig2")
    assert any(c.get("pending") for c in im["candidates"] if it._is_heavy(c["id"]))
    assert not im.get("skipped_heavy")


def test_picking_a_skipped_option_still_measures_it(tmp_path):
    path = _bilevel_pdf(str(tmp_path / "bw.pdf"))
    im = analyze.analyze_page(path, 0, defer_heavy=True)["images"][0]
    cand = next(c for c in im["candidates"] if c["id"] == "indexed-16")
    assert cand.get("unmeasured") and cand.get("est_bytes") is None
    entry = it.encode_file_image(path, im["xref"], "indexed-16", im["bytes"], im.get("filter_name") or "")
    assert entry.get("est_bytes")


def test_near_binary_once_per_image_in_scan_and_encodes(tmp_path, monkeypatch):
    path = _color_pdf(str(tmp_path / "color.pdf"))
    calls = []
    orig = it.is_near_binary

    def counted(sample, *a, **k):
        calls.append(1)
        return orig(sample, *a, **k)

    monkeypatch.setattr(it, "is_near_binary", counted)
    it.clear_source_caches()
    im = analyze.analyze_page(path, 0, defer_heavy=True)["images"][0]
    assert len(calls) <= 2  # full samples and the strided view, each once
    calls.clear()
    pending = [c["id"] for c in im["candidates"] if c.get("pending")]
    assert len(pending) > 2
    for tid in pending:
        it.encode_file_image(path, im["xref"], tid, im["bytes"], im.get("filter_name") or "")
    assert len(calls) == 1
    # The memo keeps only bools.
    assert all(isinstance(v, bool) for v in (it._NEAR_BINARY or {}).values())


def test_near_binary_memo_matches_direct_calls():
    memo = it.NearBinaryMemo()
    a = np.zeros((10, 10), np.uint8)
    b = np.full((10, 10), 128, np.uint8)
    assert memo(a) is True and memo(b) is False and memo(a) is True
    assert len(memo._seen) == 2


def test_unused_desky_stats_are_not_computed(tmp_path, monkeypatch):
    from krop import desky
    path = _color_pdf(str(tmp_path / "color.pdf"))

    def boom(*a, **k):
        raise AssertionError("stats should not be computed")

    monkeypatch.setattr(desky, "color_stats", boom)
    monkeypatch.setattr(desky, "gray_stats", boom)
    im = analyze.analyze_page(path, 0, defer_heavy=True)["images"][0]
    assert "desky" not in im
    assert im.get("kind") == "color"
