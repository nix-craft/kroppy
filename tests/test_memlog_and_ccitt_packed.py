import os
import numpy as np
import pikepdf
import pytest

from krop import memlog


def test_mem_line_has_totals_and_activity():
    memlog._largest = None
    memlog.begin("save", "hard crop page 3/22")
    try:
        memlog.note_raster(9689, 13786, 16700000, "CCITT decode")
        line = memlog.format_line()
    finally:
        memlog.end("save")
    for part in ("save: hard crop page 3/22", "main ", "workers ", "combined ", "avail ", "swap ",
                 "largest raster 9689x13786"):
        assert part in line, line
    assert not memlog.is_active("save")


def test_guard_limits_workers_when_available_low(monkeypatch):
    total = 32000.0
    monkeypatch.setattr(memlog, "_limited", False)
    monkeypatch.setattr(memlog, "snapshot", lambda: {
        "main": 1000, "workers": 0, "nworkers": 0, "combined": 1000,
        "avail": total * 0.10, "total": total, "swap": 0})
    assert memlog.check_guard() is True
    assert memlog.limit_workers(4) == 1
    monkeypatch.setattr(memlog, "snapshot", lambda: {
        "main": 1000, "workers": 0, "nworkers": 0, "combined": 1000,
        "avail": total * 0.50, "total": total, "swap": 0})
    assert memlog.check_guard() is False
    assert memlog.limit_workers(4) == 4


def test_guard_limits_workers_when_combined_high(monkeypatch):
    total = 32000.0
    monkeypatch.setattr(memlog, "_limited", False)
    monkeypatch.setattr(memlog, "snapshot", lambda: {
        "main": 9000, "workers": 5000, "nworkers": 4, "combined": total * 0.45,
        "avail": total * 0.5, "total": total, "swap": 0})
    assert memlog.check_guard() is True
    from krop.workpool import default_worker_count
    assert default_worker_count() == 1


def _ccitt_pdf(path, w=613, h=421):
    from PIL import Image
    import io
    rng = np.random.default_rng(3)
    a = rng.random((h, w)) > 0.08
    a[40:60, :] = False
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, "TIFF", compression="group4", tiffinfo={278: h})
    t = Image.open(io.BytesIO(buf.getvalue()))
    offs, cnt = t.tag_v2[273], t.tag_v2[279]
    offs = offs[0] if isinstance(offs, tuple) else offs
    cnt = cnt[0] if isinstance(cnt, tuple) else cnt
    payload = buf.getvalue()[offs:offs + cnt]
    pdf = pikepdf.new()
    img = pikepdf.Stream(pdf, payload)
    img.Type, img.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
    img.Width, img.Height, img.BitsPerComponent = w, h, 1
    img.ColorSpace = pikepdf.Name.DeviceGray
    img.Filter = pikepdf.Name.CCITTFaxDecode
    img.DecodeParms = pikepdf.Dictionary(K=-1, Columns=w, Rows=h, BlackIs1=False)
    page = pdf.add_blank_page(page_size=(w, h))
    page.obj.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=img))
    page.obj.Contents = pdf.make_stream(b"q %d 0 0 %d 0 0 cm /Im0 Do Q" % (w, h))
    page.obj.MediaBox = pikepdf.Array([50, 40, w - 70, h - 30])
    pdf.save(path)
    return a


def test_packed_ccitt_crop_matches_source_pixels(tmp_path):
    from krop.hardcrop import hardcrop_file
    src = str(tmp_path / "c.pdf")
    a = _ccitt_pdf(src)
    stats = hardcrop_file(src)
    assert stats["cropped"] == 1, stats
    pdf = pikepdf.open(src)
    xo = [v for v in pdf.pages[0].obj.Resources.XObject.values()][0]
    assert "/CCITTFaxDecode" in str(xo.Filter)
    out = np.asarray(pikepdf.PdfImage(xo).as_pil_image().convert("1"))
    h, w = out.shape
    assert w < a.shape[1] and h < a.shape[0]
    # the crop is lossless: the output equals the matching window of the source
    H, W = a.shape
    windows = [a[t:t + h, l:l + w] for t in range(H - h + 1) for l in range(W - w + 1)]
    assert any(np.array_equal(win, out) or np.array_equal(win, ~out) for win in windows)
