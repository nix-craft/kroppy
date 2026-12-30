"""Quantized preview pixels, placed with the same mapping as the highlight."""
import io
import time

import numpy as np
import pymupdf
import pytest
from PIL import Image

from krop.imagehighlight import map_image_rects
from krop.imagetarget import _quantize_gray
from krop.preview import orient_for_page, paste_preview, preview_rgba, quantize_pixels


def test_quantize_uses_the_same_levels_as_the_trial_encode():
    arr = np.array([[0, 40, 100, 200, 255]], np.uint8)
    for bpp, target in ((1, "1bpp"), (2, "gray-2"), (4, "gray-4")):
        got = quantize_pixels(arr, target)[0, :, 0]
        expect = _quantize_gray(arr, bpp)[0]
        assert list(got) == list(expect)
    # 1ch 8bpp is the luminance of a color pixel, not a palette.
    color = np.zeros((1, 1, 3), np.uint8)
    color[0, 0] = (255, 0, 0)
    gray = quantize_pixels(color, "gray-8")[0, 0]
    assert gray[0] == gray[1] == gray[2]
    assert 60 < int(gray[0]) < 100


def test_jpeg_preview_is_a_real_round_trip():
    """The preview of a JPEG target is the decoded JPEG, not the untouched pixels."""
    arr = np.zeros((32, 32, 3), np.uint8)
    arr[:, :16] = (255, 0, 0)
    arr[:, 16:] = (0, 0, 255)
    got = quantize_pixels(arr, "jpeg-45")
    assert got.shape == arr.shape
    assert not np.array_equal(got, arr)
    # The same round-trip the trial encode measures.
    from krop.imagetarget import _jpeg_roundtrip
    back, _size = _jpeg_roundtrip(arr, 45)
    assert np.array_equal(got, back)


def test_indexed_preview_has_at_most_n_colors():
    arr = np.zeros((6, 6, 3), np.uint8)
    arr[:3] = (200, 10, 10)
    arr[3:] = (10, 10, 200)
    got = quantize_pixels(arr, "indexed-2")
    colors = {tuple(int(v) for v in pixel) for pixel in got.reshape(-1, 3)}
    assert len(colors) <= 2
    assert quantize_pixels(arr, "keep").shape == arr.shape


def test_orient_follows_the_page_pixmap():
    """Left/right of the image becomes top/bottom after a clockwise page rotation."""
    arr = np.array([[64, 255], [0, 255]], np.uint8)
    turned = orient_for_page(arr, 90)
    assert turned.tolist() == [[0, 64], [255, 255]]
    assert orient_for_page(arr, 180).tolist() == [[255, 0], [255, 64]]
    assert orient_for_page(arr, 270).tolist() == [[255, 255], [64, 0]]
    assert orient_for_page(arr, 0).tolist() == arr.tolist()


def _split_image(rotation):
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=120)
    arr = np.zeros((20, 40), np.uint8)
    arr[:, :20] = 40
    arr[:, 20:] = 200
    pix = pymupdf.Pixmap(pymupdf.csGRAY, 40, 20, arr.tobytes(), False)
    xref = page.insert_image(pymupdf.Rect(30, 20, 110, 60), pixmap=pix)
    if rotation:
        page.set_rotation(rotation)
    return doc, xref, arr


def test_quantized_preview_lands_inside_the_mapped_rect():
    doc, xref, arr = _split_image(0)
    page = doc[0]
    raw = [(r.x0, r.y0, r.x1, r.y1) for r in page.get_image_rects(xref)]
    mapped = map_image_rects(
        raw, page.rotation, page.cropbox.width, page.cropbox.height, 72, (0, 0))
    rgba = np.dstack([quantize_pixels(arr, "1bpp"), np.full(arr.shape, 255, np.uint8)])
    canvas = np.full((int(page.rect.height), int(page.rect.width), 3), 180, np.uint8)
    out = paste_preview(canvas, rgba, mapped[0])
    x, y, w, h, _primary = mapped[0]
    left = out[int(y + h * 0.25), int(x + w * 0.25)]
    right = out[int(y + h * 0.25), int(x + w * 0.75)]
    outside = out[2, 2]
    assert list(left) == [0, 0, 0]
    assert list(right) == [255, 255, 255]
    assert list(outside) == [180, 180, 180]
    doc.close()


def test_rotated_preview_matches_the_mapped_corners():
    doc, xref, arr = _split_image(90)
    page = doc[0]
    raw = [(r.x0, r.y0, r.x1, r.y1) for r in page.get_image_rects(xref)]
    mapped = map_image_rects(
        raw, page.rotation, page.cropbox.width, page.cropbox.height, 72, (0, 0))
    rgb = orient_for_page(quantize_pixels(arr, "1bpp"), 90)
    rgba = np.dstack([rgb, np.full(rgb.shape[:2], 255, np.uint8)])
    pm = page.get_pixmap(dpi=72, alpha=False)
    canvas = np.full((pm.height, pm.width, 3), 180, np.uint8)
    out = paste_preview(canvas, rgba, mapped[0])
    x, y, w, h, _primary = mapped[0]
    top = out[int(y + h * 0.2), int(x + w * 0.5)]
    bottom = out[int(y + h * 0.8), int(x + w * 0.5)]
    # Clockwise: the dark left half is the top of the rotated placement.
    assert list(top) == [0, 0, 0]
    assert list(bottom) == [255, 255, 255]
    pm_top = pm.pixel(int(x + w * 0.5), int(y + h * 0.2))[0]
    pm_bottom = pm.pixel(int(x + w * 0.5), int(y + h * 0.8))[0]
    assert pm_top < 80 and pm_bottom > 180
    doc.close()


def test_three_color_preview_stays_full_resolution_and_near_lossless():
    """A flat blue/black/white picture palettizes cleanly. The preview is not a tiny nearest upsample."""
    from krop.imagetarget import _mae_max, reconstruct
    from krop.preview import limit_edge, preview_rgba
    height, width = 1200, 1600
    arr = np.zeros((height, width, 3), np.uint8)
    arr[:] = (255, 255, 255)
    arr[:500] = (0, 0, 180)
    arr[500:900] = (0, 0, 0)
    arr[120:180, 200:900] = (255, 255, 255)
    arr[600:680, 300:700] = (0, 0, 180)
    for target, mae_lim in (("indexed-4", 1.0), ("indexed-8", 1.0), ("indexed-16", 1.0)):
        got = reconstruct(arr, target)
        assert got.shape == arr.shape
        mae, p995, _mx = _mae_max(arr, got)
        assert mae < mae_lim, (target, mae, p995)
        assert p995 < 8, (target, p995)
    gray = reconstruct(arr, "gray-2")
    assert gray.shape == arr.shape
    gray_mae, _p, _m = _mae_max(arr, gray)
    assert gray_mae < 25, gray_mae
    jpg = reconstruct(arr, "jpeg-85")
    assert jpg.shape == arr.shape
    jpg_mae, _p, _m = _mae_max(arr, jpg)
    assert jpg_mae < 12, jpg_mae
    # Embedding and previewing must not collapse the picture below the on-screen size.
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=500)
    pix = pymupdf.Pixmap(pymupdf.csRGB, width, height, np.ascontiguousarray(arr).tobytes(), False)
    xref = page.insert_image(page.rect, pixmap=pix)
    import tempfile, os
    fd, path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    doc.save(path)
    doc.close()
    try:
        full = preview_rgba(path, xref, "indexed-4", max_edge=None)
        assert full.shape[0] == height and full.shape[1] == width
        mae, p995, _mx = _mae_max(arr, full[:, :, :3])
        assert mae < 1.0, mae
        shown = preview_rgba(path, xref, "indexed-4", max_edge=900)
        assert max(shown.shape[0], shown.shape[1]) >= 900
        assert max(shown.shape[0], shown.shape[1]) <= max(height, width)
        tiny = limit_edge(arr, 32)
        assert max(tiny.shape[:2]) == 32
    finally:
        os.remove(path)


def test_limit_edge_shrinks_a_large_preview_source():
    from krop.preview import limit_edge
    arr = np.zeros((100, 400, 3), np.uint8)
    out = limit_edge(arr, 80)
    assert max(out.shape[:2]) == 80
    assert limit_edge(arr, 1000).shape == arr.shape


def test_limit_edge_area_averages_instead_of_nearest():
    """A checkerboard must blur. Nearest would keep solid black or white blocks."""
    from krop.preview import limit_edge
    arr = np.zeros((8, 8, 3), np.uint8)
    arr[0::2, 1::2] = 255
    arr[1::2, 0::2] = 255
    out = limit_edge(arr, 2)
    assert out.shape[:2] == (2, 2)
    assert 64 < float(out.mean()) < 192


def test_soft_mask_stays_transparent(tmp_path):
    color = np.full((16, 16, 3), (220, 10, 10), np.uint8)
    mask = np.zeros((16, 16), np.uint8)
    mask[:, 8:] = 255
    ib = io.BytesIO()
    Image.fromarray(color, "RGB").save(ib, format="PNG")
    mb = io.BytesIO()
    Image.fromarray(mask, "L").save(mb, format="PNG")
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(72, 72, 200, 200), stream=ib.getvalue(), mask=mb.getvalue())
    path = str(tmp_path / "masked.pdf")
    doc.save(path)
    xref = page.get_images()[0][0]
    doc.close()
    rgba = preview_rgba(path, xref, "keep")
    assert rgba.shape[-1] == 4
    assert int(rgba[4, 2, 3]) == 0
    assert int(rgba[4, 12, 3]) == 255
    canvas = np.full((16, 16, 3), (0, 0, 255), np.uint8)
    out = paste_preview(canvas, rgba, (0, 0, 16, 16))
    assert list(out[4, 2]) == [0, 0, 255]
    assert list(out[4, 12]) == [220, 10, 10]


def test_preview_toggle_shows_quantized_pixels_and_does_not_write(window, tmp_path, qapp):
    from krop.config import PYQT6
    from krop.qt import Qt
    if PYQT6:
        from PyQt6.QtTest import QTest
    else:
        from PyQt5.QtTest import QTest
    doc = pymupdf.open()
    page = doc.new_page()
    arr = np.full((24, 24), 100, np.uint8)
    pix = pymupdf.Pixmap(pymupdf.csGRAY, 24, 24, arr.tobytes(), False)
    page.insert_image(pymupdf.Rect(72, 72, 200, 200), pixmap=pix)
    src = tmp_path / "flat.pdf"
    doc.save(str(src))
    doc.close()
    original = src.read_bytes()
    w = window
    w.show()
    qapp.processEvents()
    assert w.analysisPanel.previewBox.isChecked()
    assert w.analysisPanel.previewBox.text() == "Preview target"
    w.openFile(str(src), False)
    w.actionAnalysis.setChecked(True)
    _end = time.time() + 5
    while time.time() < _end and w.analysisPanel._scheduler.page_count <= 0:
        qapp.processEvents()
        time.sleep(0.02)
    w.analysisPanel.analyze_all()  # lazy open is first pass only
    deadline = time.time() + 10
    ready = []
    while time.time() < deadline:
        qapp.processEvents()
        ready = w.viewer.previewReady()
        if ready and "Document:" in w.analysisPanel.summary.text():
            break
        time.sleep(0.05)
    assert ready, "preview did not arrive"
    xref, target, rotation = ready[0]
    assert target != "keep"
    # The page pixmap itself is MuPDF's render of the replaced image.
    rects = w.viewer.imagePlacementRects(xref)
    assert rects
    x, y, rw, rh = rects[0][:4]
    image = w.viewer.getImage(w.viewer.currentPageIndex)
    px = int(x - w.viewer.irect.left() + rw / 2)
    py = int(y - w.viewer.irect.top() + rh / 2)
    expect = quantize_pixels(np.full((24, 24), 100, np.uint8), target)
    got = image.pixelColor(px, py).red()
    assert abs(got - int(expect[0, 0, 0])) <= 2, (got, int(expect[0, 0, 0]), target)
    assert src.read_bytes() == original

    # Hold Alt to compare with the original. Releasing it brings the preview back.
    try:
        key = Qt.Key.Key_Alt
    except AttributeError:
        key = Qt.Key_Alt
    QTest.keyPress(w.analysisPanel.tree, key)
    qapp.processEvents()
    assert w._preview_hold
    assert w.viewer.previewReady() == []
    QTest.keyRelease(w.analysisPanel.tree, key)
    qapp.processEvents()
    assert not w._preview_hold
    assert w.viewer.previewReady()

    w.analysisPanel.previewBox.setChecked(False)
    qapp.processEvents()
    assert w.viewer.previewReady() == []
    w.analysisPanel.previewBox.setChecked(True)
    qapp.processEvents()
    assert w.viewer.previewReady()

    # keep as is shows the original page, with no preview layer.
    child = w.analysisPanel.tree.topLevelItem(0).child(0)
    combo = w.analysisPanel.target_combo(child)
    combo.setCurrentIndex(combo.findData("keep"))
    qapp.processEvents()
    assert w.analysisPanel.preview_plan(1) == []
    assert w.viewer.previewReady() == []


def test_cached_preview_is_reused_on_page_change_and_crop(window, tmp_path, qapp, monkeypatch):
    """A crop change or Next Page must not re-encode a cached (xref, target)."""
    import time
    from krop import imagetarget, pdfimage
    from tests.test_lazy_schedule import _gray_pdf, _wait

    encodes = []
    renders = []
    real_enc = imagetarget._encode_file_image_now

    def wrap_enc(*a, **k):
        encodes.append((a, k))
        return real_enc(*a, **k)

    monkeypatch.setattr(imagetarget, "_encode_file_image_now", wrap_enc)
    real_render = pdfimage.render_page_array

    def wrap_render(*a, **k):
        renders.append((a, k))
        return real_render(*a, **k)

    monkeypatch.setattr(pdfimage, "render_page_array", wrap_render)

    w = window
    w.show()
    qapp.processEvents()
    w.openFile(_gray_pdf(tmp_path, 2), False)
    w.actionAnalysis.setChecked(True)
    panel = w.analysisPanel
    panel.analyzeAllButton.click()  # analysis starts only from Analyze all
    assert _wait(qapp, lambda: len(getattr(panel, "_pages", {}) or {}) == 2
                 and all(p.get("scan") in ("cheap", "full") for p in panel._pages.values()))
    child = panel.tree.topLevelItem(0).child(0)
    combo = panel.target_combo(child)
    pick = "gray-4" if combo.findData("gray-4") >= 0 else [
        combo.itemData(i) for i in range(combo.count()) if combo.itemData(i) != "keep"][0]
    combo.setCurrentIndex(combo.findData(pick))
    im = panel._pages[1]["images"][0]
    assert _wait(qapp, lambda: next(c for c in im["candidates"] if c["id"] == pick).get("est_bytes") is not None)
    # Let the first preview land, if it is going to.
    _wait(qapp, lambda: bool(encodes) and w.viewer.hasPreview(im["xref"], pick, 0), 8)
    # Analyze all keeps measuring in the background; wait until it is done
    # before counting, so later encodes are not mistaken for cache misses.
    _wait(qapp, lambda: panel._manual_done, 30)
    _wait(qapp, lambda: False, 0.5)
    qapp.processEvents()
    # Count only this image: visiting page 2 may preview page 2's own target,
    # which Analyze all has now chosen.
    mine = lambda items: [e for e in items if len(e[0]) > 1 and e[0][1] == im["xref"]]
    n_enc, n_ren = len(mine(encodes)), len(mine(renders))
    assert n_enc >= 1
    # Next Page, then back, then another preview refresh (as after a crop).
    w.viewer.currentPageIndex = 1
    qapp.processEvents()
    time.sleep(0.15)
    qapp.processEvents()
    w.viewer.currentPageIndex = 0
    qapp.processEvents()
    time.sleep(0.15)
    qapp.processEvents()
    w._updatePreview()
    qapp.processEvents()
    time.sleep(0.15)
    qapp.processEvents()
    assert len(mine(encodes)) == n_enc
    assert len(mine(renders)) == n_ren


def test_stale_token_same_pick_is_installed_not_called_newer_pick():
    """A leftover token is not 'a newer pick' when the plan still wants this target."""
    from krop.vieweritem import ViewerItem

    class Fake(object):
        _same_preview_pick = ViewerItem._same_preview_pick
        install_preview = ViewerItem.install_preview

        def __init__(self):
            self._preview_tokens = {10: 1}
            self._preview_plan = [{"xref": 10, "target": "jbig2"}]
            self._preview_path = "/tmp/x.pdf"
            self._ready_streams = {}
            self._preview_cache = {}
            self._preview_wanted = set()
            self._images = []
            self._busy_token = 2
            self._busy_xref = 10
            self._preview_refusal = None
            self.currentPageIndex = 0

        def _apply_ready_streams(self):
            return True

        def update(self):
            return

        def clearBusy(self):
            self._busy_token = None
            self._busy_xref = None

    v = Fake()
    enc = {"data": b"jbig2"}
    # Token 1 is stale (busy token is 2), but the pick is still jbig2.
    assert v.install_preview("/tmp/x.pdf", 10, "jbig2", enc, token=1) is True
    assert v._preview_refusal is None
    assert v._ready_streams[(10, "jbig2")] is enc
    assert v._busy_xref is None
    # A real change of target is still superseded, but the stream is kept.
    v._preview_plan = [{"xref": 10, "target": "keep"}]
    v._preview_tokens[10] = 3
    assert v.install_preview("/tmp/x.pdf", 10, "jbig2", enc, token=1) is False
    assert v._preview_refusal == "superseded"
    assert v._ready_streams[(10, "jbig2")] is enc


def test_preview_plan_logs_cache_hit_install_and_draw(monkeypatch):
    """setPreviewPlan must log cache hit, install, and draw at info, with page/xref/target/ms."""
    from krop.vieweritem import ViewerItem
    from krop import pdfimage

    lines = []
    monkeypatch.setattr("krop.activitylog.log", lambda kind, msg: lines.append("%s %s" % (kind, msg)))
    monkeypatch.setattr(pdfimage, "cached_encoded", lambda *a, **k: {"data": b"jbig2"})

    class Fake(object):
        setPreviewPlan = ViewerItem.setPreviewPlan
        _hydrate_ready_streams = ViewerItem._hydrate_ready_streams
        currentPageIndex = 0
        _ready_streams = {}
        _preview_cache = {}
        _images = []
        _preview_doc = None
        _preview_choices = ()

        def _apply_ready_streams(self):
            return True

        def update(self):
            return

    v = Fake()
    v.setPreviewPlan("/tmp/x.pdf", [{"xref": 20, "target": "jbig2"}], 0)
    text = "\n".join(lines)
    assert "PREVIEW cache hit page=1 xref=20 target=jbig2" in text
    assert "time=" in text and "ms" in text
    assert "PREVIEW install page=1 xref=20 target=jbig2" in text
    assert "PREVIEW draw page=1 xref=20 target=jbig2" in text
    assert v._preview_cache[(20, "jbig2", 0)] is True


def test_install_preview_logs_skip_when_not_on_page(monkeypatch):
    from krop.vieweritem import ViewerItem

    lines = []
    monkeypatch.setattr("krop.activitylog.log", lambda kind, msg: lines.append("%s %s" % (kind, msg)))

    class Fake(object):
        _same_preview_pick = ViewerItem._same_preview_pick
        install_preview = ViewerItem.install_preview
        _preview_tokens = {}
        _preview_plan = [{"xref": 5, "target": "jbig2"}]
        _preview_path = "/tmp/x.pdf"
        _ready_streams = {}
        _preview_cache = {}
        _images = []
        _busy_xref = None
        currentPageIndex = 2

        def _apply_ready_streams(self):
            return True

        def update(self):
            return

        def clearBusy(self):
            return

    v = Fake()
    assert v.install_preview("/tmp/x.pdf", 7, "jbig2", {"data": b"x"}, token=1) is False
    text = "\n".join(lines)
    assert "PREVIEW skip page=3 xref=7 target=jbig2" in text
    assert "not-on-page" in text


def test_identical_preview_is_not_reinstalled_or_repainted(monkeypatch):
    """A trim that does not change the preview must not reinstall, repaint, or spam the log."""
    from krop.vieweritem import ViewerItem
    from krop import pdfimage

    lines = []
    monkeypatch.setattr("krop.activitylog.log", lambda kind, msg: lines.append("%s %s" % (kind, msg)))
    monkeypatch.setattr(pdfimage, "cached_encoded", lambda *a, **k: {"data": b"jbig2"})
    updates = []

    class Fake(object):
        setPreviewPlan = ViewerItem.setPreviewPlan
        _hydrate_ready_streams = ViewerItem._hydrate_ready_streams
        _log_preview_already_shown = ViewerItem._log_preview_already_shown
        currentPageIndex = 0
        _ready_streams = {}
        _preview_cache = {}
        _images = [object()]
        _preview_doc = None
        _preview_choices = ()
        _preview_path = None
        _preview_plan = None
        _preview_wanted = None

        def _apply_ready_streams(self):
            self._preview_doc = object()
            return True

        def update(self):
            updates.append(1)

    v = Fake()
    plan = [{"xref": 20, "target": "jbig2"}]
    v.setPreviewPlan("/tmp/x.pdf", plan, 0)
    assert len(updates) == 1
    assert sum(1 for x in lines if "PREVIEW install page=1 xref=20 target=jbig2" in x) == 1
    v.setPreviewPlan("/tmp/x.pdf", plan, 0)
    v.setPreviewPlan("/tmp/x.pdf", plan, 0)
    v.setPreviewPlan("/tmp/x.pdf", plan, 0)
    assert len(updates) == 1
    assert sum(1 for x in lines if "PREVIEW install" in x) == 1
    assert sum(1 for x in lines if "PREVIEW already shown page=1 xref=20 target=jbig2" in x) == 1
    assert sum(1 for x in lines if "cache hit" in x) == 1
